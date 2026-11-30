"""bazarr-ai-transcriber [--config PATH] [serve | config get KEY | config set KEY VALUE | check]"""
import argparse
import json
import logging
import os
import sys

from .config import Config, default_config_path

log = logging.getLogger("bazarr_ai_transcriber")


def serve(args):
    import uvicorn
    from .server import create_app
    server = Config(args.config).get()["server"]
    if server["host"] not in ("127.0.0.1", "localhost", "::1") and not server.get("token"):
        log.warning("listening on %s without server.token: the web UI and translation API are open to every "
                    "address in server.allow", server["host"])
    uvicorn.run(create_app(args.config), host=server["host"], port=int(server["port"]), log_level="info")


def config_cmd(args):
    import yaml
    from . import settings
    cfg = Config(args.config)
    if args.action == "get":
        node = cfg.get()
        for k in args.key.split("."):
            if not isinstance(node, dict) or k not in node:
                sys.exit(f"no such setting: {args.key}")
            node = node[k]
        print(json.dumps(node) if isinstance(node, (dict, list)) else ("" if node is None else node))
    else:
        value = yaml.safe_load(args.value) if args.value != "" else ""
        changed = settings.write(cfg, {args.key: value})
        print(f"{args.key} = {json.dumps(value)}" + ("" if changed else " (unchanged)"))


def check(args):
    """What the installer prints at the end: config, Whisper engine, translation engines."""
    from . import asr, llm
    cfg = Config(args.config)
    c = cfg.get()
    eng, opts = asr.resolve({**c["asr"], "models_dir": os.path.join(cfg.data_dir, "models")})
    ok, why = eng.available()
    print(f"config:      {cfg.path}{'' if os.path.exists(cfg.path) else ' (not created yet)'}")
    print(f"whisper:     {eng.name} - {'ready' if ok else why}")
    for name, ecfg in c["translate"]["engines"].items():
        a, d = llm.get_engine(name, ecfg).available()
        mark = "*" if name == c["translate"]["engine"] else " "
        print(f"translate {mark} {name:7} {'ready' if a else d}")
    sys.exit(0 if ok else 1)


def main():
    ap = argparse.ArgumentParser(prog="bazarr-ai-transcriber", description=__doc__)
    ap.add_argument("--config", default=None, help=f"default: $BAT_CONFIG or {default_config_path()}")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("serve", help="run the service (default)")
    c = sub.add_parser("config", help="read or change one setting in the config file (comments are kept)")
    c.add_argument("action", choices=["get", "set"])
    c.add_argument("key", help="dotted path, e.g. server.port")
    c.add_argument("value", nargs="?", default=None, help="YAML value for set, e.g. 9100, true, '[en, ja]'")
    sub.add_parser("check", help="show whether Whisper and the translation engines are ready")
    args = ap.parse_args()
    logging.basicConfig(level=logging.WARNING if args.cmd in ("config", "check") else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if args.cmd == "config":
        if args.action == "set" and args.value is None:
            ap.error("config set needs a value")
        config_cmd(args)
    elif args.cmd == "check":
        check(args)
    else:
        serve(args)


if __name__ == "__main__":
    main()
