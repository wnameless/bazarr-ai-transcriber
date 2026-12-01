"""Settings editable from the web UI, written back into the same YAML file.

The YAML file stays the source of truth: the UI edits it in place with ruamel.yaml's
round-trip mode (comments, order and untouched keys survive), so hand edits / edits by
an AI agent and UI edits mix freely. A save carries the file version (mtime) it was based
on; if the file changed on disk in between, the save is refused instead of overwriting.
Only the fields listed in FIELDS are exposed; everything else (server, paths, API key
locations) stays file-only.
"""
import copy
import io
import os
import re

import yaml
from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq

from . import languages
from .config import DEFAULTS, _merge

EFFORTS = ["", "low", "medium", "high", "xhigh"]
ENGINES = ["agy", "claude", "codex", "openai"]

# (path, type, extra). Labels/help live in the page (translated there).
FIELDS = [
    # translate
    ("translate.engine", "enum", {"choices": ENGINES}),
    ("translate.engines.agy.model", "model", {"engine": "agy"}),
    ("translate.engines.agy.effort", "enum", {"choices": EFFORTS}),
    ("translate.engines.claude.model", "model", {"engine": "claude"}),
    ("translate.engines.claude.effort", "enum", {"choices": EFFORTS}),
    ("translate.engines.codex.model", "model", {"engine": "codex"}),
    ("translate.engines.codex.effort", "enum", {"choices": EFFORTS}),
    ("translate.engines.openai.base_url", "str", {}),
    ("translate.engines.openai.api_key_env", "str", {}),
    ("translate.engines.openai.model", "model", {"engine": "openai"}),
    ("translate.engines.openai.effort", "enum", {"choices": EFFORTS}),
    ("translate.batch_size", "int", {"min": 5, "max": 400}),
    ("translate.context_lines", "int", {"min": 0, "max": 50}),
    ("translate.retries", "int", {"min": 1, "max": 10}),
    ("translate.glossary", "bool", {}),
    ("translate.series_glossary", "bool", {}),
    ("translate.check_alignment", "enum", {"choices": ["auto", "on", "off"]}),
    ("translate.full_context", "bool", {}),
    ("translate.timeout", "int", {"min": 30, "max": 3600}),
    ("translate.quota_fallback.enabled", "bool", {}),
    ("translate.quota_fallback.cooldown_minutes", "int", {"min": 1, "max": 1440}),
    ("translate.quota_fallback.chain", "chain", {}),
    # nightly
    ("auto.enabled", "bool", {}),
    ("auto.time", "time", {}),
    ("auto.wait_days", "float", {"min": 0, "max": 365}),
    ("auto.max_per_run", "int", {"min": 1, "max": 100}),
    ("auto.target_language", "langs", {"min_items": 1}),
    ("auto.source_priority", "langs", {}),
    ("auto.skip_source_languages", "langs", {}),
    ("auto.transcribe", "bool", {}),
    ("auto.transcribe_timeout", "int", {"min": 60, "max": 86400}),
    ("auto.translate_timeout", "int", {"min": 60, "max": 86400}),
    ("auto.bazarr.url", "str", {}),
    ("update.check", "bool", {}),
    # whisper
    ("asr.engine", "enum", {"choices": ["auto", "whisper.cpp", "faster-whisper"]}),
    ("asr.model", "str", {}),
    ("asr.device", "enum", {"choices": ["auto", "cuda", "cpu"]}),
    ("asr.bin", "str", {}),
    ("asr.hallucination_silence_threshold", "float", {"min": 0, "max": 30}),
    ("asr.segment.max_chars", "int", {"min": 4, "max": 200}),
    ("asr.segment.line_chars", "int", {"min": 4, "max": 100}),
    ("asr.segment.latin_max_chars", "int", {"min": 10, "max": 300}),
    ("asr.segment.latin_line_chars", "int", {"min": 10, "max": 150}),
    ("asr.segment.max_duration", "float", {"min": 1, "max": 30}),
]
RESTART_ONLY = {"translate.max_concurrent_jobs", "server.host", "server.port", "data_dir"}
_BY_PATH = {p: (t, x) for p, t, x in FIELDS}


class Conflict(Exception):
    pass


def _get(d, path):
    for k in path.split("."):
        if not isinstance(d, dict) or k not in d:
            return None
        d = d[k]
    return d


def _yaml():
    y = YAML()
    y.preserve_quotes = True
    y.width = 4096
    y.indent(mapping=2, sequence=4, offset=2)
    y.representer.add_representer(type(None), lambda r, _: r.represent_scalar("tag:yaml.org,2002:null", "null"))
    return y


def version(path):
    return str(os.stat(path).st_mtime_ns) if path and os.path.exists(path) else "0"


def describe(cfg):
    data = cfg.get()
    return {
        "path": cfg.path, "version": version(cfg.path), "error": cfg.error,
        "fields": [{"path": p, "type": t, **x} for p, t, x in FIELDS],
        "locked": [p for p, _, _ in FIELDS if _is_locked(cfg, p)],
        "values": {p: languages.as_list(_get(data, p)) if t == "langs" else _plain(_get(data, p)) for p, t, _ in FIELDS},
    }


def _plain(v):
    if isinstance(v, list):
        return [_plain(x) for x in v]
    if isinstance(v, dict):
        return {k: _plain(x) for k, x in v.items()}
    return v


def _is_locked(cfg, path):
    """Set by an environment variable (BAT_* / BAT__*), which always wins over the file."""
    return any(path == l or path.startswith(l + ".") for l in getattr(cfg, "locked", []))


def _coerce(path, value):
    if path not in _BY_PATH:
        raise ValueError(f"{path}: not editable from the UI")
    t, x = _BY_PATH[path]
    if t == "bool":
        if not isinstance(value, bool):
            raise ValueError(f"{path}: expected true/false")
        return value
    if t in ("int", "float"):
        try:
            v = int(value) if t == "int" else float(value)
        except (TypeError, ValueError):
            raise ValueError(f"{path}: expected a number")
        if t == "float" and float(v).is_integer():
            v = int(v)  # 7, not 7.0
        if "min" in x and v < x["min"] or "max" in x and v > x["max"]:
            raise ValueError(f"{path}: must be between {x.get('min')} and {x.get('max')}")
        return v
    if t == "enum":
        v = "" if value is None else str(value)
        if v not in x["choices"]:
            raise ValueError(f"{path}: choose one of {x['choices']}")
        return v or None
    if t == "time":
        v = str(value).strip()
        if not re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", v):
            raise ValueError(f"{path}: expected HH:MM")
        return v
    if t == "list":
        items = value if isinstance(value, list) else str(value).split(",")
        return [str(i).strip() for i in items if str(i).strip()]
    if t == "langs":
        out = []
        for code in languages.as_list(value):
            if not re.fullmatch(r"[a-z]{2,3}", code):
                raise ValueError(f"{path}: {code!r} is not a language code (e.g. zt, en, ja)")
            if code not in out:
                out.append(code)
        if len(out) < x.get("min_items", 0):
            raise ValueError(f"{path}: pick at least one language")
        return out
    if t in ("str", "model"):
        v = str(value or "").strip()
        if not v and t == "model":
            raise ValueError(f"{path}: model can't be empty")
        return v
    if t == "chain":
        if not isinstance(value, list):
            raise ValueError(f"{path}: expected a list")
        out = []
        for i, st in enumerate(value):
            eng = str(st.get("engine") or "")
            if eng not in ENGINES:
                raise ValueError(f"{path}[{i + 1}]: unknown engine {eng!r}")
            model = str(st.get("model") or "").strip()
            if not model:
                raise ValueError(f"{path}[{i + 1}]: model can't be empty")
            effort = st.get("effort") or ""
            if effort not in EFFORTS:
                raise ValueError(f"{path}[{i + 1}]: bad effort {effort!r}")
            out.append({"engine": eng, "model": model, "effort": effort or None})
        return out
    raise ValueError(f"{path}: unsupported type {t}")


def _set_chain(seq, new):
    """Edit the chain list in place. Rows are matched to existing ones (same engine+model, then
    same engine) so their extra keys (base_url, api_key_file) and comments move with them."""
    old = [r for r in seq if isinstance(r, dict)]
    rows = []
    for st in new:
        row = next((r for r in old if r.get("engine") == st["engine"] and r.get("model") == st["model"]), None) \
            or next((r for r in old if r.get("engine") == st["engine"]), None)
        if row is None:
            row = CommentedMap()
        else:
            old.remove(row)
        for k, v in st.items():
            row[k] = v
        rows.append(row)
    del seq[:]
    seq.extend(rows)


def save(cfg, changes, based_on):
    """changes: {dotted.path: value}. Returns the list of paths actually changed."""
    path = cfg.path
    if not path:
        raise ValueError("server started without a config file path")
    if version(path) != str(based_on):
        raise Conflict("the config file was changed on disk (by hand or another tool) since this page loaded")
    locked = [p for p in changes if _is_locked(cfg, p)]
    if locked:
        raise ValueError(f"set by environment variables, can't be changed here: {', '.join(locked)}")
    clean = {p: _coerce(p, v) for p, v in changes.items()}
    return _write(cfg, clean, based_on)


def write(cfg, changes):
    """Internal writes (setup wizard): any dotted path, values already validated by the caller."""
    locked = [p for p in changes if _is_locked(cfg, p)]
    if locked:
        raise ValueError(f"set by environment variables, can't be changed here: {', '.join(locked)}")
    return _write(cfg, changes, version(cfg.path))


def _write(cfg, clean, based_on):
    path = cfg.path
    current = cfg.get()
    clean = {p: v for p, v in clean.items() if _plain(_get(current, p)) != v}
    if not clean:
        return []

    y = _yaml()
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            doc = y.load(f) or CommentedMap()
    else:
        doc = CommentedMap()
    for p, v in clean.items():
        node = doc
        keys = p.split(".")
        for k in keys[:-1]:
            if k not in node or not isinstance(node[k], dict):
                node[k] = CommentedMap()
            node = node[k]
        last = keys[-1]
        if _BY_PATH.get(p, ("",))[0] == "chain" and isinstance(node.get(last), list):
            _set_chain(node[last], v)
        elif isinstance(v, list):
            seq = CommentedSeq(v)
            if isinstance(node.get(last), CommentedSeq) and node[last].fa.flow_style():
                seq.fa.set_flow_style()
            node[last] = seq
        else:
            node[last] = v

    buf = io.StringIO()
    y.dump(doc, buf)
    text = buf.getvalue()
    _merge(DEFAULTS, yaml.safe_load(text) or {})  # must still parse as plain YAML

    if version(path) != str(based_on):  # re-check right before writing
        raise Conflict("the config file was changed on disk while saving")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    if os.path.exists(path):
        os.chmod(tmp, os.stat(path).st_mode & 0o777)
    os.replace(tmp, path)
    cfg.reload(force=True)
    return sorted(clean)


def defaults():
    return {p: _plain(_get(copy.deepcopy(DEFAULTS), p)) for p, _, _ in FIELDS}
