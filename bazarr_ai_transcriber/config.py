"""YAML config with hot reload (re-read when the file's mtime changes) and env overrides.

Precedence: built-in DEFAULTS < config file < environment variables.

Environment variables (handy in containers / systemd units):
  BAT_CONFIG     config file path
  BAT_HOST       server.host            BAT_PORT      server.port
  BAT_TOKEN      server.token           BAT_DATA_DIR  data_dir
  BAT__<section>__<key>[__<key>...]=<yaml value>   any other setting, e.g.
                 BAT__translate__engine=openai  BAT__auto__enabled=false
Overridden settings show up as locked on the settings page (the file can't win over them).
"""
import copy
import logging
import os
import sys
import threading

import yaml

log = logging.getLogger(__name__)

APP = "bazarr-ai-transcriber"


def default_config_path():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.environ.get("BAT_CONFIG") or os.path.join(base, APP, "config.yaml")


def default_data_dir():
    if sys.platform == "darwin":
        return os.path.expanduser(f"~/Library/Application Support/{APP}")
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(base, APP)


# Addresses allowed to call the service when it listens beyond localhost. Bazarr's Whisper
# provider can't send a token, so /asr is only protected by this list.
PRIVATE_NETS = ["127.0.0.0/8", "::1/128", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
                "100.64.0.0/10", "fc00::/7", "fe80::/10"]

DEFAULTS = {
    "server": {"host": "127.0.0.1", "port": 6769, "token": "", "allow": PRIVATE_NETS},
    "data_dir": None,  # None = platform default (see default_data_dir)
    "asr": {
        "engine": "auto",  # auto (whisper.cpp if installed, else faster-whisper) | whisper.cpp | faster-whisper
        "model": "auto",   # auto = whisper-large-v3-turbo in the engine's format
        "device": "auto",  # faster-whisper: auto | cuda | cpu
        "compute_type": "auto",
        "bin": "whisper-cli",  # whisper.cpp: executable name or path
        "dtw": "auto",         # whisper.cpp: token-timestamp preset (auto from model name, "" = off)
        "threads": None,       # whisper.cpp: CPU threads (None = its default)
        "segment": {"max_chars": 24, "max_duration": 6.0, "line_chars": 16,
                    "latin_max_chars": 84, "latin_line_chars": 42},
        "hallucination_silence_threshold": 2.0,
    },
    "translate": {
        "engine": "agy",
        "batch_size": 80,
        "context_lines": 6,
        "retries": 3,
        "glossary": True,
        "series_glossary": True,
        # each line echoes the start of its source line; batches out of step are redone. auto = only for the
        # openai engine (local / small models shift lines; the subscription CLIs didn't in tests, and it costs ~30%)
        "check_alignment": "auto",  # remember names per series so every episode uses the same ones
        "full_context": False,
        "full_context_max_chars": 60000,
        "quota_fallback": {"enabled": False, "cooldown_minutes": 60, "chain": []},
        "max_concurrent_jobs": 1,
        "timeout": 300,
        "engines": {
            "agy": {"bin": "agy", "model": "gemini-[0-9]*-hydrogen", "effort": "medium",
                    "fallback": ["gemini-[0-9]*-flash"]},
            "claude": {"bin": "claude", "model": "sonnet", "effort": "medium", "fallback": []},
            "codex": {"bin": "codex", "model": "gpt-[0-9]*-luna", "effort": "medium", "fallback": []},
            "openai": {"base_url": "https://api.openai.com/v1", "api_key_env": "OPENAI_API_KEY",
                       "model": "gpt-4o-mini", "effort": None, "fallback": []},
        },
    },
    "auto": {
        "enabled": True,
        "time": "03:00",
        "wait_days": 7,
        "max_per_run": 5,
        "target_language": ["en"],
        "source_priority": ["ja", "ko", "zh", "zt"],
        "skip_source_languages": [],
        "transcribe": True,
        "transcribe_timeout": 7200,
        "translate_timeout": 3600,
        # API key: api_key_file (one line, chmod 600), or $api_key_env, or Bazarr's own config_file
        "bazarr": {"url": "http://127.0.0.1:6767", "api_key_file": None, "api_key_env": "BAZARR_API_KEY",
                   "config_file": None},
    },
    "history_size": 200,
    # release check: GitHub Releases of the repo this copy was cloned from (or `repo: owner/name`)
    "update": {"check": True, "interval_hours": 12, "repo": None, "api": "https://api.github.com"},
}

_SHORT_ENV = {"BAT_HOST": "server.host", "BAT_PORT": "server.port", "BAT_TOKEN": "server.token",
              "BAT_DATA_DIR": "data_dir"}


def _merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def env_overrides(environ=None):
    """-> ({nested dict of overrides}, [dotted paths])"""
    environ = os.environ if environ is None else environ
    flat = {}
    for name, path in _SHORT_ENV.items():
        if environ.get(name, "") != "":
            flat[path] = environ[name]
    for name, raw in environ.items():
        if name.startswith("BAT__") and len(name) > 5:
            flat[".".join(name[5:].split("__"))] = raw
    nested = {}
    for path, raw in flat.items():
        try:
            val = raw if path == "server.token" else yaml.safe_load(raw)
        except yaml.YAMLError:
            val = raw
        node = nested
        keys = path.split(".")
        for k in keys[:-1]:
            node = node.setdefault(k, {})
        node[keys[-1]] = val
    return nested, sorted(flat)


class Config:
    def __init__(self, path=None):
        self.path = os.path.expanduser(path or default_config_path())
        self._mtime = None
        self._lock = threading.Lock()
        self.error = None
        self._env, self.locked = env_overrides()
        self._data = self._finish(copy.deepcopy(DEFAULTS))
        self.reload(force=True)

    def _finish(self, data):
        data = _merge(data, self._env)
        if not data.get("data_dir"):
            data["data_dir"] = default_data_dir()
        return data

    def reload(self, force=False):
        if not os.path.exists(self.path):
            return
        mtime = os.path.getmtime(self.path)
        if not force and mtime == self._mtime:
            return
        with self._lock:
            try:
                with open(self.path, encoding="utf-8") as f:
                    loaded = yaml.safe_load(f) or {}
                self._data = self._finish(_merge(DEFAULTS, loaded))
                self._mtime = mtime
                self.error = None
                log.info("config loaded from %s", self.path)
            except Exception as e:  # keep the last good config
                self.error = f"{type(e).__name__}: {e}"
                self._mtime = mtime
                log.error("config error, keeping previous config: %s", self.error)

    def get(self):
        self.reload()
        return self._data

    @property
    def data_dir(self):
        d = os.path.expanduser(self.get()["data_dir"])
        os.makedirs(d, exist_ok=True)
        return d
