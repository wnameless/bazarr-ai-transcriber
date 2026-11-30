"""bazarr-ai-transcriber [--config PATH]"""
import argparse
import logging

import uvicorn

from .config import Config, default_config_path
from .server import create_app

log = logging.getLogger("bazarr_ai_transcriber")


def main():
    ap = argparse.ArgumentParser(prog="bazarr-ai-transcriber", description=__doc__)
    ap.add_argument("--config", default=None, help=f"default: $BAT_CONFIG or {default_config_path()}")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    server = Config(args.config).get()["server"]
    if server["host"] not in ("127.0.0.1", "localhost", "::1") and not server.get("token"):
        log.warning("listening on %s without server.token: the web UI and translation API are open to every "
                    "address in server.allow", server["host"])
    uvicorn.run(create_app(args.config), host=server["host"], port=int(server["port"]), log_level="info")


if __name__ == "__main__":
    main()
