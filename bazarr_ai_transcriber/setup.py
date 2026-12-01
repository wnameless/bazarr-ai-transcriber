"""First-run setup wizard (backend): test Bazarr, get Whisper ready, test a translation
engine, then point Bazarr at this service. Everything it saves goes into the same
config.yaml (secrets into chmod-600 files next to it)."""
import json
import logging
import os
import secrets
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import asr, llm, settings
from .auto import read_api_key
from .languages import as_list
from .translate import Translator

log = logging.getLogger(__name__)

# Bazarr language code -> what Bazarr sends us as targetLanguage
BAZARR_TO_TARGET = {"zt": "zh-TW", "zh": "zh-CN"}


LOGIN_HINTS = {"agy": "run `agy` once and sign in", "claude": "run `claude` once and sign in",
               "codex": "run `codex login`", "openai": "check the API key and base URL"}


class SetupError(Exception):
    pass


def _bazarr(url, key, method="GET", path="system/status", form=None, timeout=15):
    full = url.rstrip("/") + "/api/" + path
    data = urllib.parse.urlencode(form, doseq=True).encode() if form is not None else None
    req = urllib.request.Request(full, data=data, method=method, headers={"X-API-KEY": key})
    if data is not None:
        req.add_header("Content-Type", "application/x-www-form-urlencoded")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read()
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise SetupError("Bazarr rejected the API key")
        raise SetupError(f"Bazarr answered HTTP {e.code}")
    except (urllib.error.URLError, OSError) as e:
        raise SetupError(f"can't reach Bazarr at {url}: {getattr(e, 'reason', e)}")
    try:
        return json.loads(body) if body else None
    except ValueError:
        raise SetupError(f"{url} doesn't look like Bazarr (no JSON from /api/{path})")


def _local_ip_towards(host):
    """Our address on the interface that routes to `host` (the address Bazarr would connect to).
    No packet is sent. Using Bazarr's own address matters on machines with a public interface:
    the default route would give the public IP."""
    try:
        target = socket.gethostbyname(host)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect((target, 1))
            return s.getsockname()[0]
    except OSError:
        return None


def _is_private(ip):
    import ipaddress
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return a.is_private or a in ipaddress.ip_network("100.64.0.0/10")  # CGNAT / Tailscale


def _is_loopback(host):
    return host in ("127.0.0.1", "localhost", "::1") or host.startswith("127.")


class Setup:
    def __init__(self, cfg):
        self.cfg = cfg
        self.download = {"state": "idle"}  # Whisper model download progress
        self._dl_thread = None

    # ---------------- state ----------------
    @property
    def _marker(self):
        return os.path.join(self.cfg.data_dir, "setup.json")

    def completed(self):
        return os.path.exists(self._marker)

    def needed(self):
        """Show the wizard by itself only on a fresh install: never completed and no working Bazarr key."""
        if self.completed():
            return False
        try:
            read_api_key(self.cfg.get()["auto"]["bazarr"])
            return False
        except Exception:
            return True

    def done(self):
        with open(self._marker, "w") as f:
            json.dump({"completed": time.time()}, f)
        return {"ok": True}

    def _secret_path(self, name):
        return os.path.join(os.path.dirname(self.cfg.path), f"{name}-api-key")

    def _save_secret(self, name, value):
        path = self._secret_path(name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(value.strip() + "\n")
        os.replace(path + ".tmp", path)
        return path

    # ---------------- overview ----------------
    def status(self):
        c = self.cfg.get()
        b = c["auto"]["bazarr"]
        try:
            read_api_key(b)
            has_key = True
        except Exception:
            has_key = False
        eng, opts = asr.resolve(self._asr_opts())
        ok, why = eng.available()
        engines = {}
        for name, ecfg in c["translate"]["engines"].items():
            e = llm.get_engine(name, ecfg)
            a, d = e.available()
            engines[name] = {"available": a, "detail": d, "model": ecfg.get("model"), "effort": ecfg.get("effort"),
                             "base_url": ecfg.get("base_url") if name == "openai" else None,
                             "has_key": name != "openai" or bool(e._key())}
        return {
            "needed": self.needed(), "completed": self.completed(), "platform": sys.platform,
            "server": {"host": c["server"]["host"], "port": c["server"]["port"], "token": bool(c["server"].get("token"))},
            "bazarr": {"url": b["url"], "has_key": has_key},
            "whisper": {"engine": eng.name, "available": ok, "detail": why, "model": eng.model_status(opts),
                        "download": self.download},
            "translate": {"engine": c["translate"]["engine"], "engines": engines},
            "auto": {"enabled": c["auto"]["enabled"], "time": c["auto"]["time"],
                     "target_language": as_list(c["auto"]["target_language"])},
        }

    def _asr_opts(self):
        return {**self.cfg.get()["asr"], "models_dir": os.path.join(self.cfg.data_dir, "models")}

    # ---------------- step 1: Bazarr ----------------
    def bazarr_test(self, url, key=None):
        url = (url or "").strip().rstrip("/")
        if not url.startswith(("http://", "https://")):
            raise SetupError("the Bazarr URL should start with http:// or https://")
        key = (key or "").strip() or self._current_key()
        if not key:
            raise SetupError("enter Bazarr's API key (Bazarr > Settings > General > Security)")
        st = _bazarr(url, key)["data"]
        langs = _bazarr(url, key, path="system/languages") or []
        container = st.get("bazarr_config_directory") == "/config" or "docker" in st.get("operating_system", "").lower()
        return {"ok": True, "version": st.get("bazarr_version"), "os": st.get("operating_system"),
                "container": container, "suggest": self._suggest(url, container),
                "languages": [{"code": l["code2"], "name": l["name"]} for l in langs if l.get("enabled")]}

    def bazarr_languages(self):
        """Bazarr's whole language table (with enabled flags), or None when it can't be reached."""
        try:
            b = self.cfg.get()["auto"]["bazarr"]
            key = self._current_key()
            return _bazarr(b["url"].rstrip("/"), key, path="system/languages") if key else None
        except Exception:
            return None

    def _current_key(self):
        try:
            return read_api_key(self.cfg.get()["auto"]["bazarr"])
        except Exception:
            return ""

    def _suggest(self, bazarr_url, container):
        """Where Bazarr should send its Whisper / translation requests, plus what to watch out for."""
        c = self.cfg.get()["server"]
        port, host = c["port"], c["host"]
        if os.environ.get("BAT_PUBLIC_URL"):  # containers: e.g. http://bazarr-ai-transcriber:9000
            return {"url": os.environ["BAT_PUBLIC_URL"].rstrip("/"), "needs_bind": None, "notes": ["env"]}
        bhost = urllib.parse.urlsplit(bazarr_url).hostname or ""
        ours = _local_ip_towards(bhost) if bhost else None
        same_host = _is_loopback(bhost) or bhost == socket.gethostname() or (ours is not None and ours == bhost)
        notes, needs_bind = [], None
        if same_host and container and sys.platform == "darwin":
            url = f"http://host.docker.internal:{port}"  # Docker Desktop / OrbStack map it to the Mac
        elif same_host and container:
            # Linux: containers can't reach the host's 127.0.0.1; the default docker bridge is 172.17.0.1
            url = f"http://172.17.0.1:{port}"
            needs_bind = "172.17.0.1"
            notes.append("linux_bridge")
        elif same_host:
            url = f"http://127.0.0.1:{port}"
        else:
            ip = ours or "<this machine's IP>"
            url = f"http://{ip}:{port}"
            notes.append("remote")
            if ours and _is_private(ours):
                needs_bind = ours  # just that interface, never 0.0.0.0
            else:
                notes.append("public")  # don't offer to listen on a public address
        if needs_bind and _is_loopback(host):
            notes.append("bind")
        return {"url": url, "needs_bind": needs_bind if needs_bind and _is_loopback(host) else None, "notes": notes}

    def bazarr_save(self, url, key=None):
        res = self.bazarr_test(url, key)
        changes = {"auto.bazarr.url": url.strip().rstrip("/")}
        if (key or "").strip():
            changes["auto.bazarr.api_key_file"] = self._save_secret("bazarr", key)
        settings.write(self.cfg, changes)
        return res

    # ---------------- step 2: Whisper ----------------
    def whisper_download(self):
        if self._dl_thread and self._dl_thread.is_alive():
            return self.download
        eng, opts = asr.resolve(self._asr_opts())
        self.download = {"state": "running", "done": 0, "total": 0}

        def run():
            try:
                eng.download(opts, lambda d, t: self.download.update(done=d, total=t))
                self.download = {"state": "done"}
            except Exception as e:
                log.exception("model download failed")
                self.download = {"state": "failed", "error": str(e)[:300]}

        self._dl_thread = threading.Thread(target=run, daemon=True, name="model-download")
        self._dl_thread.start()
        return self.download

    def whisper_test(self):
        eng, opts = asr.resolve(self._asr_opts())
        ok, why = eng.available()
        if not ok:
            raise SetupError(why)
        if eng.model_status(opts).get("present") is False:
            raise SetupError("download the model first")
        try:
            return eng.probe(opts)
        except Exception as e:
            raise SetupError(f"whisper test failed: {e}")

    # ---------------- step 3: translation ----------------
    def engine_test(self, engine, overrides, api_key=None):
        c = self.cfg.get()["translate"]
        if engine not in c["engines"]:
            raise SetupError(f"unknown engine {engine}")
        ecfg = {**c["engines"][engine], **{k: v for k, v in (overrides or {}).items() if v is not None}}
        if engine == "openai" and api_key:
            ecfg = {**ecfg, "api_key_file": self._save_secret("openai", api_key)}
        e = llm.get_engine(engine, ecfg)
        ok, why = e.available()
        if not ok:
            raise SetupError(why)
        first = (as_list(self.cfg.get()["auto"]["target_language"]) or ["zt"])[0]
        target = BAZARR_TO_TARGET.get(first, first)
        lines = ["Good morning. Did you sleep well?", "Let's meet at the station tomorrow."]
        t = Translator(e, batch_size=10, context=0, retries=1, glossary=False, timeout=180)
        t0 = time.time()
        try:
            out = t.translate(lines, "en", target, "setup test")
        except Exception as ex:
            msg = str(ex)
            low = msg.lower()
            if any(k in low for k in ("401", "unauthorized", "not logged in", "login", "authenticat", "api key")):
                hint = LOGIN_HINTS.get(engine, "")
                raise SetupError(f"{engine} isn't signed in{': ' + hint if hint else ''} ({msg[-200:]})")
            raise SetupError(f"{engine} test failed: {msg[-400:]}")
        return {"ok": True, "lines": out, "source": lines, "seconds": round(time.time() - t0, 1),
                "model": ", ".join(sorted(t.models_used)),
                "saved_key": bool(engine == "openai" and api_key)}

    def save_openai_key(self, value):
        path = self._save_secret("openai", value)
        settings.write(self.cfg, {"translate.engines.openai.api_key_file": path})
        return {"ok": True}

    # ---------------- step 4: point Bazarr here ----------------
    def bazarr_apply(self, our_url, whisper=True, translator=True):
        b = self.cfg.get()["auto"]["bazarr"]
        key = self._current_key()
        if not key:
            raise SetupError("Bazarr isn't set up yet (step 1)")
        our_url = (our_url or "").strip().rstrip("/")
        if not our_url.startswith("http"):
            raise SetupError("enter the URL Bazarr should use to reach this service")
        cur = _bazarr(b["url"], key, path="system/settings")
        form, changes = {}, []
        if whisper:
            providers = list(cur["general"].get("enabled_providers") or [])
            if "whisperai" not in providers:
                providers.append("whisperai")
                changes.append("enable Whisper provider")
            form["settings-general-enabled_providers"] = providers
            w = cur.get("whisperai") or {}
            if w.get("endpoint") != our_url:
                changes.append(f"Whisper endpoint → {our_url}")
            form["settings-whisperai-endpoint"] = our_url
            if int(w.get("timeout") or 0) < 3600:
                form["settings-whisperai-timeout"] = 3600  # a whole film can take minutes
                changes.append("Whisper timeout → 3600s")
            if not w.get("pass_video_name"):
                form["settings-whisperai-pass_video_name"] = "true"  # job titles on our status page
        if translator:
            t = cur.get("translator") or {}
            if t.get("translator_type") != "lingarr":
                changes.append("translator → Lingarr (this service)")
            if t.get("lingarr_url") != our_url:
                changes.append(f"Lingarr URL → {our_url}")
            form["settings-translator-translator_type"] = "lingarr"
            form["settings-translator-lingarr_url"] = our_url
            token = self.cfg.get()["server"].get("token") or ""
            if token:
                form["settings-translator-lingarr_token"] = token
                changes.append("Lingarr API key → server.token")
        if form:
            _bazarr(b["url"], key, method="POST", path="system/settings", form=form)
        return {"ok": True, "changes": changes or ["already set up"]}

    def bind(self, host):
        """Listen beyond localhost (needs a restart). Generates server.token if none is set."""
        changes = {"server.host": host}
        if not self.cfg.get()["server"].get("token"):
            changes["server.token"] = secrets.token_urlsafe(24)
        settings.write(self.cfg, changes)
        return {"ok": True, "restart_needed": True, "token_created": "server.token" in changes}

    def nightly(self, enabled, time_, target):
        changes = {"auto.enabled": bool(enabled)}
        if time_:
            changes["auto.time"] = settings._coerce("auto.time", time_)
        if target:
            changes["auto.target_language"] = settings._coerce("auto.target_language", target)
        settings.write(self.cfg, changes)
        return {"ok": True}
