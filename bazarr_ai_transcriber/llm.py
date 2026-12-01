"""LLM engines behind one call: ask(prompt, json_schema) -> dict.

Subscription CLIs are driven only through their official headless modes (no token
extraction): agy -p, claude -p, codex exec. API-token providers go through one
OpenAI-compatible engine (OpenAI, DeepSeek, Gemini API, OpenRouter, Ollama, LiteLLM...).

Model names may be patterns ("gemini-*-neon") resolved against the engine's live
model list, newest version first, cached for a day. Effort is low|medium|high and
is mapped per engine; if a model rejects it the call is retried without effort.
"""
import fnmatch
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.request

log = logging.getLogger(__name__)
MODEL_CACHE_SECONDS = 24 * 3600


class EngineError(RuntimeError):
    pass


class ModelError(EngineError):
    """The model name was rejected / not found (try re-resolving or a fallback)."""


class QuotaError(EngineError):
    """Out of quota / rate-limited. The fallback chain moves on and cools this step down."""


QUOTA_WORDS = ("quota", "rate limit", "rate-limit", "ratelimit", "resource_exhausted", "resource exhausted",
               "too many requests", "usage limit", "limit reached", "limit exceeded", "exceeded your",
               "credits", "out of capacity", " 429", "http 429", "try again later")


def _quota_problem(text):
    t = (text or "").lower()
    return any(k in t for k in QUOTA_WORDS)


def _version_key(name):
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", name)]


def resolve(pattern, available):
    """Exact name, or a glob over the live model list (newest version wins)."""
    if not any(ch in pattern for ch in "*?["):
        return pattern
    hits = [m for m in available if fnmatch.fnmatchcase(m, pattern)]
    if not hits:
        raise ModelError(f"no model matches {pattern!r} (available: {', '.join(available[:20])})")
    return sorted(hits, key=_version_key, reverse=True)[0]


class Engine:
    name = "base"

    def __init__(self, cfg):
        self.cfg = cfg
        self.bin = os.path.expanduser(cfg.get("bin") or self.name)  # CLI engines: executable name or path
        self._models = None
        self._models_at = 0
        self._lock = threading.Lock()

    def _which(self):
        return shutil.which(self.bin)

    # --- model list / resolution -------------------------------------------------
    def list_models(self):
        return []

    def models(self, refresh=False):
        with self._lock:
            if refresh or self._models is None or time.time() - self._models_at > MODEL_CACHE_SECONDS:
                try:
                    self._models = self.list_models()
                    self._models_at = time.time()
                except Exception as e:
                    log.warning("[%s] could not list models: %s", self.name, e)
                    self._models = self._models or []
            return self._models

    def candidates(self):
        return [self.cfg.get("model")] + list(self.cfg.get("fallback") or [])

    def resolved_model(self, pattern, refresh=False):
        return resolve(pattern, self.models(refresh=refresh))

    def available(self):
        return True, ""

    # --- the one call --------------------------------------------------------------
    def ask(self, prompt, schema, timeout=300):
        """Try the configured model, re-resolve once, then fallbacks. -> (dict, model, effort)."""
        effort = self.cfg.get("effort")
        last = None
        for pattern in [p for p in self.candidates() if p]:
            for refresh in (False, True):
                try:
                    model = self.resolved_model(pattern, refresh=refresh)
                except ModelError as e:
                    last = e
                    continue
                try:
                    return self._call(prompt, schema, model, effort, timeout), model, effort
                except ModelError as e:
                    last = e
                    if effort and "effort" in str(e).lower():  # model doesn't take effort: retry without
                        try:
                            return self._call(prompt, schema, model, None, timeout), model, None
                        except ModelError as e2:
                            last = e2
                    log.warning("[%s] model %s rejected: %s", self.name, model, e)
                except EngineError as e:
                    if not _quota_problem(str(e)):
                        raise
                    # quota is often per model (e.g. a flash model may still have quota): try the next one
                    log.warning("[%s] model %s out of quota / rate-limited: %s", self.name, model, e)
                    last = e if isinstance(e, QuotaError) else QuotaError(str(e))
                    break
        raise last or EngineError("no model configured")

    def _call(self, prompt, schema, model, effort, timeout):
        raise NotImplementedError


def _run(cmd, cwd, timeout, stdin=None):
    try:
        r = subprocess.run(cmd, cwd=cwd, input=stdin, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise EngineError(f"{cmd[0]} timed out after {timeout}s")
    return r


def _model_problem(text):
    t = text.lower()
    return any(k in t for k in ("invalid model", "unknown model", "model not found", "not supported for model",
                                "unsupported model", "no such model", "does not exist"))


class AgyEngine(Engine):
    """Antigravity CLI. Leaves saved conversations behind, so we delete the ones we created."""
    name = "agy"

    def available(self):
        return (True, "") if self._which() else (False, f"{self.bin} not found (install it, or set engines.agy.bin)")

    def list_models(self):
        r = subprocess.run([self.bin, "models"], capture_output=True, text=True, timeout=60)
        return [ln.split()[0] for ln in r.stdout.splitlines() if ln and not ln.startswith("Fetching")]

    def resolved_model(self, pattern, refresh=False):
        # agy takes a family ("gemini-4-neon") + --effort; the list holds "gemini-4-neon-low" etc.
        families = sorted({re.sub(r"-(low|medium|high|xhigh|max)$", "", m) for m in self.models(refresh)})
        return resolve(pattern, families + self.models())

    def _call(self, prompt, schema, model, effort, timeout):
        with tempfile.TemporaryDirectory(prefix="bat-agy-") as cwd:
            sp = os.path.join(cwd, "schema.json")
            with open(sp, "w") as f:
                json.dump(schema, f)
            cmd = [self.bin, f"--print-timeout={timeout}s", "--json-schema", sp, "--output-format", "json",
                   "--sandbox", "--model", model]
            if effort:
                cmd += ["--effort", effort]
            r = _run(cmd + [f"-p={prompt}"], cwd, timeout + 60)
        out = None
        try:
            out = json.loads(r.stdout)
        except Exception:
            pass
        conv = (out or {}).get("conversation_id")
        if conv:
            subprocess.run([self.bin, "conversations", "clean", "-y", conv], capture_output=True, timeout=60)
        if not out or out.get("status") != "SUCCESS":
            msg = (out or {}).get("error") or r.stderr or r.stdout
            if _model_problem(msg):
                raise ModelError(msg[-300:])
            raise EngineError(f"agy failed: {msg[-300:]}")
        if "structured_output" not in out:
            raise EngineError("agy returned no structured_output")
        return out["structured_output"]


class ClaudeEngine(Engine):
    """Claude Code CLI. Model aliases (sonnet/opus/haiku) track the latest model."""
    name = "claude"

    def available(self):
        return (True, "") if self._which() else (False, f"{self.bin} not found (install it, or set engines.claude.bin)")

    def resolved_model(self, pattern, refresh=False):
        return pattern  # aliases or full ids, resolved by the CLI itself

    def _call(self, prompt, schema, model, effort, timeout):
        with tempfile.TemporaryDirectory(prefix="bat-claude-") as cwd:
            cmd = [self.bin, "-p", "--output-format", "json", "--json-schema", json.dumps(schema),
                   "--no-session-persistence", "--tools", "", "--model", model]
            if effort:
                cmd += ["--effort", effort]
            r = _run(cmd, cwd, timeout, stdin=prompt)
        try:
            out = json.loads(r.stdout)
        except Exception:
            msg = r.stderr or r.stdout
            raise (ModelError if _model_problem(msg) else EngineError)(f"claude failed: {msg[-300:]}")
        if out.get("is_error"):
            msg = str(out.get("result") or out)
            raise (ModelError if _model_problem(msg) else EngineError)(f"claude error: {msg[-300:]}")
        data = out.get("structured_output")
        if data is None:
            try:
                data = json.loads(out.get("result") or "")
            except Exception:
                raise EngineError("claude returned no structured output")
        return data


class CodexEngine(Engine):
    """OpenAI Codex CLI (codex exec). Ephemeral sessions, read-only sandbox."""
    name = "codex"

    def available(self):
        return (True, "") if self._which() else (False, f"{self.bin} not found (install it, or set engines.codex.bin)")

    def list_models(self):
        r = subprocess.run([self.bin, "debug", "models"], capture_output=True, text=True, timeout=60)
        data = json.loads(r.stdout)
        return [m["slug"] for m in data.get("models", []) if m.get("visibility") != "hide"]

    def _call(self, prompt, schema, model, effort, timeout):
        with tempfile.TemporaryDirectory(prefix="bat-codex-") as cwd:
            sp, op = os.path.join(cwd, "schema.json"), os.path.join(cwd, "out.json")
            with open(sp, "w") as f:
                json.dump(schema, f)
            cmd = [self.bin, "exec", "--ephemeral", "--skip-git-repo-check", "-s", "read-only",
                   "--output-schema", sp, "-o", op, "-m", model]
            if effort:
                cmd += ["-c", f'model_reasoning_effort="{effort}"']
            r = _run(cmd + ["-"], cwd, timeout, stdin=prompt)
            if r.returncode != 0 or not os.path.exists(op):
                msg = r.stderr or r.stdout
                raise (ModelError if _model_problem(msg) else EngineError)(f"codex failed: {msg[-300:]}")
            with open(op) as f:
                return json.loads(f.read())


class OpenAIEngine(Engine):
    """Any OpenAI-compatible chat completions API (OpenAI, DeepSeek, Gemini, OpenRouter, Ollama, LiteLLM)."""
    name = "openai"

    def _key(self):
        f = self.cfg.get("api_key_file")
        if f and os.path.exists(os.path.expanduser(f)):
            with open(os.path.expanduser(f)) as fh:
                return fh.read().strip()
        env = self.cfg.get("api_key_env")
        return os.environ.get(env, "") if env else ""

    def available(self):
        local = any(h in self.cfg.get("base_url", "") for h in ("localhost", "127.0.0.1", "host.docker.internal"))
        if not self._key() and not local:
            where = self.cfg.get("api_key_file") or f"${self.cfg.get('api_key_env')}"
            return False, f"no API key ({where})"
        return True, ""

    def _req(self, path, body=None, timeout=60):
        url = self.cfg.get("base_url", "").rstrip("/") + path
        headers = {"Content-Type": "application/json"}
        if self._key():
            headers["Authorization"] = f"Bearer {self._key()}"
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, headers=headers, method="POST" if body is not None else "GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            msg = e.read().decode(errors="replace")
            if e.code == 429 or _quota_problem(msg):
                raise QuotaError(f"HTTP {e.code}: {msg[-300:]}")
            model_issue = e.code == 404 or (e.code == 400 and _model_problem(msg))
            raise (ModelError if model_issue else EngineError)(f"HTTP {e.code}: {msg[-300:]}")

    def list_models(self):
        # Gemini's OpenAI-compatible endpoint returns ids like "models/gemini-2.5-flash"
        return [m["id"].removeprefix("models/") for m in self._req("/models").get("data", [])]

    @staticmethod
    def _as_json_object(body, schema):
        body["response_format"] = {"type": "json_object"}
        body["messages"][0]["content"] += "\n\n只輸出符合這個 JSON Schema 的 JSON：" + json.dumps(schema)

    def _call(self, prompt, schema, model, effort, timeout):
        body = {"model": model, "messages": [{"role": "user", "content": prompt}],
                "response_format": {"type": "json_schema",
                                    "json_schema": {"name": "result", "schema": schema, "strict": False}}}
        # json_mode "object": schema in the prompt + plain JSON mode. For servers that accept json_schema but
        # constrain decoding so hard that small local models degrade (copying the source, padding whitespace)
        if self.cfg.get("json_mode") == "object":
            self._as_json_object(body, schema)
        if effort:
            body["reasoning_effort"] = effort
        try:
            out = self._req("/chat/completions", body, timeout)
        except EngineError as e:
            if body["response_format"]["type"] == "json_schema" and ("response_format" in str(e) or "json_schema" in str(e)):
                self._as_json_object(body, schema)  # provider without json_schema support
                out = self._req("/chat/completions", body, timeout)
            else:
                raise
        text = out["choices"][0]["message"]["content"]
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
        return json.loads(text)


ENGINES = {"agy": AgyEngine, "claude": ClaudeEngine, "codex": CodexEngine, "openai": OpenAIEngine}
_instances = {}
_cooldown = {}  # step label -> unix time until which it is skipped (shared across jobs)


class Chain:
    """Primary engine + quota fallbacks. A step that runs out of quota is skipped for cooldown_minutes."""
    name = "chain"

    def __init__(self, steps, cooldown_minutes=60):
        self.steps = steps  # [(label, Engine)]
        self.cooldown = cooldown_minutes * 60
        self.cfg = steps[0][1].cfg

    def available(self):
        ok = [(lbl, e.available()) for lbl, e in self.steps]
        if any(a[0] for _, a in ok):
            return True, ""
        return False, "; ".join(f"{lbl}: {a[1]}" for lbl, a in ok)

    def status(self):
        now = time.time()
        return [{"step": lbl, "available": e.available()[0], "detail": e.available()[1],
                 "cooling_until": _cooldown[lbl] if _cooldown.get(lbl, 0) > now else None}
                for lbl, e in self.steps]

    def ask(self, prompt, schema, timeout=300):
        last = None
        for lbl, eng in self.steps:
            if _cooldown.get(lbl, 0) > time.time():
                continue
            ok, why = eng.available()
            if not ok:
                continue
            try:
                data, model, effort = eng.ask(prompt, schema, timeout)
                return data, f"{eng.name}:{model}", effort
            except QuotaError as e:
                _cooldown[lbl] = time.time() + self.cooldown
                log.warning("quota fallback: %s out of quota, cooling %d min: %s", lbl, self.cooldown // 60, e)
                last = e
        raise last or QuotaError("every engine in the chain is cooling down or unavailable")


def build(translate_cfg):
    """Engine for the translate section: plain engine, or a Chain when quota_fallback is enabled."""
    name = translate_cfg["engine"]
    primary = get_engine(name, translate_cfg["engines"].get(name, {}))
    qf = translate_cfg.get("quota_fallback") or {}
    if not qf.get("enabled") or not qf.get("chain"):
        return primary
    steps = [(f"{name}:{primary.cfg.get('model')}", primary)]
    for st in qf["chain"]:
        st = dict(st)
        ename = st.pop("engine")
        base = dict(translate_cfg["engines"].get(ename, {}))
        base.update(st)
        base.setdefault("fallback", [])
        steps.append((f"{ename}:{base.get('model')}", get_engine(ename, base)))
    return Chain(steps, qf.get("cooldown_minutes", 60))


def get_engine(name, engine_cfg):
    if name not in ENGINES:
        raise ValueError(f"unknown translate engine {name!r}; choose from {sorted(ENGINES)}")
    key = (name, json.dumps(engine_cfg, sort_keys=True))
    if key not in _instances:
        _instances[key] = ENGINES[name](engine_cfg)
    return _instances[key]
