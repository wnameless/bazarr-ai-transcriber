"""HTTP server: the two Bazarr-facing APIs, the status page and nightly-run controls."""
import asyncio
import hmac
import ipaddress
import json
import logging
import os
import re
from importlib import resources
from urllib.parse import urlsplit
import threading
import time

from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse

from . import __version__, asr, languages, llm, settings
from .languages import as_list
from .setup import Setup, SetupError
from .update import Updater
from .auto import Auto
from .config import Config
from .jobs import Jobs, headline, with_progress
from .segment import to_srt
from .series_glossary import SeriesGlossary
from .translate import Translator

log = logging.getLogger("bazarr_ai_transcriber")


def create_app(config_path):
    cfg = Config(config_path)
    jobs = Jobs(os.path.join(cfg.data_dir, "history.json"), cfg.get()["history_size"])
    series_gl = SeriesGlossary(os.path.join(cfg.data_dir, "series-glossary.json"))
    tr_slots = threading.BoundedSemaphore(max(1, int(cfg.get()["translate"]["max_concurrent_jobs"])))
    auto = Auto(cfg, os.path.join(cfg.data_dir, "auto.json"))
    auto.jobs = jobs
    wizard = Setup(cfg)
    updater = Updater(cfg)
    app = FastAPI(title="bazarr-ai-transcriber", version=__version__)

    # Bazarr's Whisper provider can't send credentials: /asr and /detect-language are only
    # protected by server.allow. Everything else needs server.token when one is set (Bazarr's
    # Lingarr translator sends it as X-Api-Key; the browser gets a cookie after logging in once).
    NO_TOKEN = {"/asr", "/detect-language", "/healthz", "/login"}

    def _allowed(ip):
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            return False
        if addr.version == 6 and addr.ipv4_mapped:
            addr = addr.ipv4_mapped
        nets = cfg.get()["server"].get("allow") or []
        return any(addr in ipaddress.ip_network(n, strict=False) for n in nets)

    def _authed(request):
        token = cfg.get()["server"].get("token") or ""
        if not token:
            return True
        given = (request.headers.get("x-api-key") or request.cookies.get("bat_token")
                 or (request.headers.get("authorization") or "").removeprefix("Bearer ").strip())
        return bool(given) and hmac.compare_digest(given, token)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        client = request.client.host if request.client else ""
        if not _allowed(client):
            return JSONResponse({"detail": f"address {client} not in server.allow"}, 403)
        # Bazarr (server-to-server) sends no Origin. A browser does: refuse POSTs another site's
        # page fires at this service (it could change settings or start jobs).
        origin = request.headers.get("origin")
        if request.method != "GET" and origin and urlsplit(origin).netloc != request.headers.get("host"):
            return JSONResponse({"detail": "cross-origin request refused"}, 403)
        if request.url.path not in NO_TOKEN and not _authed(request):
            if request.method == "GET" and request.url.path == "/":
                return HTMLResponse(LOGIN, status_code=401)
            return JSONResponse({"detail": "token required (X-Api-Key header)"}, 401)
        return await call_next(request)

    @app.get("/healthz")
    def healthz():
        return {"ok": True, "version": __version__}

    @app.post("/login")
    async def login(request: Request):
        form = await request.form()
        token = cfg.get()["server"].get("token") or ""
        if not token or not hmac.compare_digest(str(form.get("token", "")), token):
            return HTMLResponse(LOGIN.replace("<!--err-->", "<p class=e>Wrong token</p>"), status_code=401)
        r = RedirectResponse("/", status_code=303)
        r.set_cookie("bat_token", token, httponly=True, samesite="strict", max_age=400 * 86400)
        return r

    def asr_engine():
        return asr.resolve({**cfg.get()["asr"], "models_dir": os.path.join(cfg.data_dir, "models")})

    def llm_engine():
        c = cfg.get()["translate"]
        return llm.build(c), c

    def title_of(video_file):
        return os.path.splitext(os.path.basename(video_file))[0] if video_file else "(unknown)"

    # ---------------- whisper-asr-webservice API (Bazarr "Whisper" provider) ----------------
    @app.post("/asr")
    def transcribe(audio_file: UploadFile = File(...), task: str = Query("transcribe"),
                   language: str | None = Query(None), output: str = Query("srt"),
                   encode: bool = Query(True), video_file: str | None = Query(None)):
        if encode:
            raise HTTPException(400, "only encode=false (raw s16le 16 kHz mono PCM, as Bazarr sends) is supported")
        if output not in ("srt", "json"):
            raise HTTPException(400, f"output={output} not supported (srt or json)")
        engine, c = asr_engine()
        ok, why = engine.available()
        if not ok:
            raise HTTPException(503, why)
        audio = asr.pcm_to_float(audio_file.file.read())
        dur = len(audio) / asr.SAMPLE_RATE
        job = jobs.start("transcribe", title_of(video_file), language=language, task=task,
                         engine=engine.name, model=c["model"], audio_seconds=round(dur))
        try:
            jobs.update(job, stage="transcribing")
            segs = engine.transcribe(audio, language, task, c)
            seg_cfg = c["segment"]
            srt, n = to_srt(segs, seg_cfg["max_chars"], seg_cfg["max_duration"], seg_cfg["line_chars"],
                            seg_cfg.get("latin_max_chars", 84), seg_cfg.get("latin_line_chars", 42))
            secs = time.time() - job["started"]
            jobs.finish(job, cues=n, segments=len(segs), speed=f"{dur / max(secs, 1):.1f}x")
        except Exception as e:
            log.exception("transcription failed")
            jobs.finish(job, status="failed", error=str(e)[:300])
            raise HTTPException(500, f"transcription failed: {e}")
        if output == "json":
            return JSONResponse({"segments": segs})
        return PlainTextResponse(srt, media_type="text/plain; charset=utf-8")

    @app.post("/detect-language")
    def detect_language(audio_file: UploadFile = File(...), encode: bool = Query(True),
                        video_file: str | None = Query(None)):
        if encode:
            raise HTTPException(400, "only encode=false is supported")
        engine, _ = asr_engine()
        audio = asr.pcm_to_float(audio_file.file.read())
        job = jobs.start("detect-language", title_of(video_file), engine=engine.name)
        try:
            code, name = engine.detect_language(audio)
            jobs.finish(job, language=code)
        except Exception as e:
            jobs.finish(job, status="failed", error=str(e)[:300])
            raise HTTPException(500, f"language detection failed: {e}")
        return {"detected_language": name, "language_code": code}

    # ---------------- Lingarr content API (Bazarr translator "Lingarr") ----------------
    @app.post("/api/translate/content")
    async def translate_content(request: Request):
        body = await request.json()
        items = [x for x in body.get("lines", []) if isinstance(x, dict) and "position" in x and "line" in x]
        src, dst = body.get("sourceLanguage") or "auto", body.get("targetLanguage") or "zh-TW"
        title = (body.get("title") or "(unknown)").split(" · ")[0]
        if not items:
            return []
        import anyio
        return await anyio.to_thread.run_sync(_translate, items, src, dst, title, body)

    def alignment_on(c):
        v = c.get("check_alignment", "auto")
        if v is True or v == "on":
            return True
        if v is False or v == "off":
            return False
        return c["engine"] == "openai"  # auto

    def _translate(items, src, dst, title, body):
        engine, c = llm_engine()
        ok, why = engine.available()
        if not ok:
            raise HTTPException(503, why)
        job = jobs.start("translate", title, source=src, target=dst, engine=engine.name,
                         lines=len(items), subtitle=os.path.basename(body.get("sourceSubtitlePath") or ""))
        jobs.update(job, stage="waiting for a slot")
        with tr_slots:
            per_series = c["glossary"] and c.get("series_glossary", True)
            lines = [x["line"] for x in items]
            t = Translator(engine, c["batch_size"], c["context_lines"], c["retries"], c["glossary"], c["timeout"],
                           progress=lambda **kw: jobs.update(job, **kw), full_context=c.get("full_context", False),
                           full_context_max_chars=c.get("full_context_max_chars", 60000),
                           known=series_gl.known(title, dst, lines) if per_series else None,
                           check_alignment=alignment_on(c))
            try:
                out = t.translate(lines, src, dst, title)
                if per_series:
                    series_gl.add(title, dst, t.new_terms)
                jobs.finish(job, calls=t.calls, failed_attempts=t.failed_attempts, model=", ".join(sorted(t.models_used)))
            except Exception as e:
                log.exception("translation failed")
                quota = isinstance(e, llm.QuotaError)
                jobs.finish(job, status="failed", calls=t.calls, model=", ".join(sorted(t.models_used)),
                            error=(("quota: " if quota else "") + str(e))[:300])
                raise HTTPException(500, f"translation failed: {e}")
        return [{"position": x["position"], "line": line} for x, line in zip(items, out)]

    # ---------------- status ----------------
    def status():
        a_eng, a_cfg = asr_engine()
        l_eng, l_cfg = llm_engine()
        a_ok, a_why = a_eng.available()
        l_ok, l_why = l_eng.available()
        snap = with_progress(jobs.snapshot())
        return {
            "version": __version__, "config_path": cfg.path, "config_error": cfg.error,
            "asr": {"engine": a_eng.name, "model": a_cfg["model"], "available": a_ok, "detail": a_why},
            "translate": {"engine": l_cfg["engine"], "model": l_eng.cfg.get("model"), "effort": l_eng.cfg.get("effort"),
                          "available": l_ok, "detail": l_why,
                          "chain": l_eng.status() if isinstance(l_eng, llm.Chain) else None},
            **snap, "headline": headline(snap["active"]), "history_size": jobs.history.maxlen,
        }

    def auto_status(preview=True):
        c = cfg.get()["auto"]
        out = {"enabled": c["enabled"], "paused": auto.state["paused"], "time": c["time"],
               "wait_days": c["wait_days"], "max_per_run": c["max_per_run"], "target": as_list(c["target_language"]),
               "next_run": auto.next_run().strftime("%Y-%m-%d %H:%M"), "running": auto.running.locked(),
               "current": auto.current(), "batch": auto.batch(), "last_run": auto.state.get("last_run"),
               "last_result": auto.state.get("last_result", []), "skipped": auto.state.get("skipped", {}),
               "forced": list(auto.state.get("forced", []))}
        if preview:
            try:
                out["plan"] = auto.preview()
            except Exception as e:
                out["plan_error"] = str(e)[:300]
        return out

    @app.get("/api/status")
    def api_status(history: int = Query(50)):
        s = status()
        s["history"] = s["history"][:max(0, history)]
        u = updater.status()
        return {**s, "auto": auto_status(), "now": time.time(),
                "update": {k: u[k] for k in ("available", "latest", "can_update", "blocker", "progress", "current")}}

    @app.get("/", response_class=HTMLResponse)
    def page():
        return HTMLResponse(PAGE, headers={"Cache-Control": "no-cache"})

    # ---------------- nightly-run controls (JSON for the page; plain form posts redirect back) ----------------
    async def _args(request):
        if request.headers.get("content-type", "").startswith("application/json"):
            return await request.json(), True
        return dict(await request.form()), False

    @app.post("/auto/{action}")
    async def auto_action(action: str, request: Request):
        args, is_json = await _args(request)
        key, title = args.get("key"), args.get("title", "")
        if action == "run":
            auto.run_now()
        elif action == "pause":
            auto.set_paused(True)
        elif action == "resume":
            auto.set_paused(False)
        elif action in ("skip", "unskip", "force") and key:
            {"skip": lambda: auto.skip(key, title), "unskip": lambda: auto.unskip(key),
             "force": lambda: auto.force(key)}[action]()
        else:
            raise HTTPException(400, f"bad action {action!r}")
        if not is_json:
            return RedirectResponse("/", status_code=303)
        if action in ("run", "force"):
            await asyncio.sleep(0.3)  # let the run thread take the lock so the reply already says "running"
        return {"ok": True, "auto": auto_status()}

    # ---------------- history ----------------
    @app.post("/api/history/delete")
    async def history_delete(request: Request):
        """{"ids": [...]} removes those finished jobs; {"all": true} clears the whole history."""
        body = await request.json()
        if body.get("all") is True:
            return {"ok": True, "removed": jobs.remove()}
        ids = body.get("ids")
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            raise HTTPException(400, "ids must be a list of job ids")
        return {"ok": True, "removed": jobs.remove(ids)}

    # ---------------- setup wizard ----------------
    def _wiz(fn, *a, **kw):
        try:
            return fn(*a, **kw)
        except SetupError as e:
            return JSONResponse({"ok": False, "error": str(e)}, 400)

    @app.get("/api/setup")
    def setup_status():
        return wizard.status()

    @app.post("/api/setup/{step}")
    async def setup_step(step: str, request: Request):
        if not request.headers.get("content-type", "").startswith("application/json"):
            raise HTTPException(415, "send application/json")
        b = await request.json()
        import anyio
        calls = {
            "bazarr-test": lambda: wizard.bazarr_test(b.get("url"), b.get("api_key")),
            "bazarr-save": lambda: wizard.bazarr_save(b.get("url"), b.get("api_key")),
            "whisper-download": wizard.whisper_download,
            "whisper-test": wizard.whisper_test,
            "engine-test": lambda: wizard.engine_test(b.get("engine"), b.get("overrides"), b.get("api_key")),
            "openai-key": lambda: wizard.save_openai_key(b.get("api_key") or ""),
            "bazarr-apply": lambda: wizard.bazarr_apply(b.get("url"), b.get("whisper", True), b.get("translator", True)),
            "bind": lambda: wizard.bind(b.get("host")),
            "nightly": lambda: wizard.nightly(b.get("enabled"), b.get("time"), b.get("target")),
            "done": wizard.done,
        }
        if step not in calls:
            raise HTTPException(404, f"unknown setup step {step}")
        return await anyio.to_thread.run_sync(lambda: _wiz(calls[step]))

    # ---------------- updates ----------------
    @app.get("/api/update")
    def update_status():
        return updater.status()

    @app.post("/api/update/check")
    def update_check():
        return updater.check()

    @app.post("/api/update/apply")
    async def update_apply(request: Request):
        if not request.headers.get("content-type", "").startswith("application/json"):
            raise HTTPException(415, "send application/json")
        tag = (await request.json()).get("tag") or ""
        if jobs.snapshot()["active"]:
            return JSONResponse({"ok": False, "error": "a job is running; update when it's done"}, 409)
        try:
            return updater.apply(tag)
        except RuntimeError as e:
            return JSONResponse({"ok": False, "error": str(e)}, 409)

    @app.post("/api/restart")
    def restart():
        """Exit and let launchd / systemd start us again (they set BAT_SUPERVISED=1)."""
        if os.environ.get("BAT_SUPERVISED") != "1":
            return JSONResponse({"ok": False, "error": "not running under launchd/systemd: restart it yourself"}, 409)
        if jobs.snapshot()["active"]:
            return JSONResponse({"ok": False, "error": "a job is running; try again when it's done"}, 409)
        log.info("restart requested from the web UI")
        threading.Timer(0.5, lambda: os._exit(0)).start()
        return {"ok": True}

    # ---------------- settings (edits the YAML file in place) ----------------
    @app.get("/api/settings")
    def get_settings():
        return {**settings.describe(cfg), "defaults": settings.defaults()}

    @app.post("/api/settings")
    async def post_settings(request: Request):
        if not request.headers.get("content-type", "").startswith("application/json"):
            raise HTTPException(415, "send application/json")
        body = await request.json()
        try:
            changed = settings.save(cfg, body.get("values") or {}, body.get("version"))
        except settings.Conflict as e:
            return JSONResponse({"ok": False, "conflict": True, "error": str(e), **settings.describe(cfg)}, 409)
        except ValueError as e:
            return JSONResponse({"ok": False, "error": str(e)}, 400)
        log.info("settings saved from the web UI: %s", ", ".join(changed) or "(no change)")
        return {"ok": True, "changed": changed, **settings.describe(cfg)}

    lang_cache = {"t": 0, "v": None}

    @app.get("/api/languages")
    def langs(refresh: bool = False):
        """Whisper + Bazarr languages for the language pickers (Bazarr's list cached 10 min)."""
        if refresh or time.time() - lang_cache["t"] > 600 or lang_cache["v"] is None:
            lang_cache["v"] = wizard.bazarr_languages()
            lang_cache["t"] = time.time()
        return {"languages": languages.catalog(lang_cache["v"]), "bazarr": lang_cache["v"] is not None}

    @app.get("/api/models")
    def models(engine: str, refresh: bool = False):
        try:
            c = cfg.get()["translate"]["engines"].get(engine, {})
            eng = llm.get_engine(engine, c)
            ok, why = eng.available()
            if not ok:
                return {"models": [], "error": why}
            ms = eng.models(refresh=refresh)
            if engine == "agy":  # agy takes family + --effort
                ms = sorted({re.sub(r"-(low|medium|high|xhigh|max)$", "", m) for m in ms})
            elif engine == "claude":
                ms = ms or ["sonnet", "opus", "haiku"]
            return {"models": ms}
        except Exception as e:
            return {"models": [], "error": str(e)[:300]}

    return app



# UI strings live in i18n/<lang>.json (en is the source; missing keys fall back to it).
# They're inlined into the page once at startup, so the page needs no extra requests.
I18N_ORDER = ["en", "zh-Hant", "zh-Hans", "de", "fr", "es", "pt-BR"]  # menu order; other files go last


def _i18n_bundle():
    folder = resources.files(__package__) / "i18n"
    found = {f.name[:-5]: json.loads(f.read_text(encoding="utf-8")) for f in folder.iterdir() if f.name.endswith(".json")}
    names = sorted(found, key=lambda k: (I18N_ORDER.index(k) if k in I18N_ORDER else len(I18N_ORDER), k))
    # "</" can't appear inside an inline <script>
    return json.dumps({k: found[k] for k in names}, ensure_ascii=False).replace("</", "<\\/")


PAGE = (resources.files(__package__) / "ui.html").read_text(encoding="utf-8").replace("/*@I18N@*/{}", _i18n_bundle(), 1)
LOGIN = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width">
<title>bazarr-ai-transcriber</title><style>body{font:15px system-ui;background:#14161b;color:#dde1e8;display:grid;
place-items:center;height:90vh}form{background:#1c1f26;padding:24px;border-radius:10px;border:1px solid #2b2f38}
input{background:#11131a;color:#dde1e8;border:1px solid #363b46;border-radius:6px;padding:7px;width:260px}
button{margin-left:6px;background:#7aa7ff;border:0;border-radius:6px;padding:7px 14px;font-weight:600}.e{color:#ee8686}</style>
<form method=post action=/login><h3>bazarr-ai-transcriber</h3><!--err--><input type=password name=token
placeholder="server.token" autofocus><button>OK</button></form>"""
