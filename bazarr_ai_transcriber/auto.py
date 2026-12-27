"""Nightly gap filler: asks *Bazarr* to fill subtitles nobody published.

For every item Bazarr lists as missing a target language (default zt; one or several) for more than
`wait_days` (so human subtitles get a chance first):
  1. it has a subtitle in another language  -> Bazarr translate (our Lingarr API does the work)
  2. it has no subtitle at all              -> Bazarr downloads the Whisper result for the
                                               audio language (our /asr), then step 1
Bazarr still writes every file and history entry; this module only presses its buttons.
"""
import json
import logging
import os
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

import yaml

from .languages import as_list

log = logging.getLogger(__name__)

WAIT_POLL = 20  # seconds between Bazarr polls while waiting for a download/translation
SAVE_GRACE = 600  # seconds Bazarr gets to save and index a result after we delivered it
NAME_MAX = 255  # bytes in a file name on practically every file system


def name_too_long(video, lang):
    """Would the subtitle next to this video exceed the file name limit? (Bazarr only logs that error.)"""
    code = {"zt": "zh-TW", "pb": "pt-BR"}.get(lang, lang)
    stem = os.path.splitext(os.path.basename(video or ""))[0]
    return len(f"{stem}.{code}.srt".encode()) > NAME_MAX


class OutOfQuota(RuntimeError):
    """Every translation engine is out of quota: stop this run, the rest waits for the next one."""


class Bazarr:
    def __init__(self, url, api_key):
        self.url, self.key = url.rstrip("/"), api_key

    def _req(self, method, path, params=None, form=None, timeout=120):
        url = f"{self.url}/api/{path}"
        if params:
            url += "?" + urllib.parse.urlencode(params, doseq=True)
        data = urllib.parse.urlencode(form, doseq=True).encode() if form is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={"X-API-KEY": self.key})
        if data is not None:
            req.add_header("Content-Type", "application/x-www-form-urlencoded")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read()
        return json.loads(body) if body else None

    def wanted(self):
        eps = self._req("GET", "episodes/wanted", {"start": 0, "length": -1})["data"]
        movies = self._req("GET", "movies/wanted", {"start": 0, "length": -1})["data"]
        items = [{"key": f"ep:{e['sonarrEpisodeId']}", "type": "episode", "id": e["sonarrEpisodeId"],
                  "series": e["sonarrSeriesId"], "title": f"{e['seriesTitle']} {e['episode_number']}",
                  "missing": [m["code2"] for m in e["missing_subtitles"]]} for e in eps]
        items += [{"key": f"movie:{m['radarrId']}", "type": "movie", "id": m["radarrId"], "title": m["title"],
                   "missing": [s["code2"] for s in m["missing_subtitles"]]} for m in movies]
        return items

    def item(self, it):
        if it["type"] == "episode":
            return self._req("GET", "episodes", {"episodeid[]": it["id"]})["data"][0]
        return self._req("GET", "movies", {"radarrid[]": it["id"]})["data"][0]

    def translate(self, it, sub, target):
        form = {"action": "translate", "language": target, "type": it["type"], "id": it["id"],
                "forced": "False", "hi": "True" if sub.get("hi") else "False"}
        if sub.get("path"):
            form["path"] = sub["path"]
        else:
            form["subtitles_id"] = sub["id"]
        self._req("PATCH", "subtitles", form=form)

    def manual_search(self, it):
        if it["type"] == "episode":
            return self._req("GET", "providers/episodes", {"episodeid": it["id"]}, timeout=600)["data"]
        return self._req("GET", "providers/movies", {"radarrid": it["id"]}, timeout=600)["data"]

    def manual_download(self, it, result):
        form = {"hi": "False", "forced": "False", "original_format": "False",
                "provider": result["provider"], "subtitle": result["subtitle"]}
        if it["type"] == "episode":
            form.update(seriesid=it["series"], episodeid=it["id"])
            self._req("POST", "providers/episodes", form=form)
        else:
            form.update(radarrid=it["id"])
            self._req("POST", "providers/movies", form=form)


def read_api_key(c):
    """Bazarr API key: api_key_file, then $api_key_env, then Bazarr's own config.yaml (same host)."""
    if c.get("api_key_file") and os.path.exists(os.path.expanduser(c["api_key_file"])):
        with open(os.path.expanduser(c["api_key_file"])) as f:
            return f.read().strip()
    if c.get("api_key_env") and os.environ.get(c["api_key_env"]):
        return os.environ[c["api_key_env"]]
    if c.get("config_file"):
        with open(os.path.expanduser(c["config_file"])) as f:
            return yaml.safe_load(f)["auth"]["apikey"]
    raise RuntimeError("no Bazarr API key: set auto.bazarr.api_key_file (or api_key_env / config_file)")


class Auto:
    def __init__(self, cfg, state_path):
        self.cfg = cfg
        self.path = state_path
        self.lock = threading.Lock()
        self.running = threading.Lock()
        self.state = {"first_seen": {}, "skipped": {}, "forced": [], "paused": False, "last_run": None,
                      "last_result": [], "processed_today": {}, "current": None}
        try:
            with open(state_path, encoding="utf-8") as f:
                self.state.update(json.load(f))
        except Exception:
            pass
        self.state["current"] = None
        self._preview = (0, None)
        self._refreshing = threading.Lock()
        self.plan_error = None
        self.jobs = None  # set by the server so we can tell when Bazarr actually calls us
        self._find = None  # -> our job behind the current step, for the status page
        self._batch = None  # {"done", "budget"} while a run is going
        self._last_plan = []
        threading.Thread(target=self._loop, daemon=True, name="auto-scheduler").start()

    # ---------------- state ----------------
    def c(self):
        return self.cfg.get()["auto"]

    def save(self):
        with self.lock:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.state, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)

    def bazarr(self):
        b = self.c()["bazarr"]
        return Bazarr(b["url"], read_api_key(b))

    def set_paused(self, paused):
        self.state["paused"] = paused
        self.save()

    def skip(self, key, title=""):
        self.state["skipped"][key] = title or key
        if key in self.state["forced"]:
            self.state["forced"].remove(key)
        self._mark(key, state="skipped", status="skipped")
        self.save()

    def unskip(self, key):
        self.state["skipped"].pop(key, None)
        wd = self.c()["wait_days"]
        at, plan = self._preview
        for p in plan or []:
            if p["key"] == key:
                st = "eligible" if p["age_days"] >= wd else "waiting"
                self._mark(key, state=st, status=st if st == "eligible" else f"waiting {p['wait_left_days']:.1f}d")
        self.save()

    def force(self, key):
        if key not in self.state["forced"]:
            self.state["forced"].append(key)
        self.state["skipped"].pop(key, None)
        self._mark(key, state="forced", status="eligible (forced)")
        self.save()
        self.run_now(manual=False)

    def _mark(self, key, **kw):
        """Update the cached preview right away so the page reflects a button press at once."""
        at, plan = self._preview
        if plan:
            self._preview = (at, [{**p, **kw} if p["key"] == key else p for p in plan])

    # ---------------- schedule ----------------
    def next_run(self):
        hh, mm = (int(x) for x in str(self.c()["time"]).split(":"))
        now = datetime.now()
        t = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        last = self.state.get("last_run")
        if t <= now and last and last >= t.timestamp():
            t += timedelta(days=1)
        elif t <= now and not last:
            t += timedelta(days=1)  # first start after the time: wait for tomorrow
        return t

    def _loop(self):
        while True:
            time.sleep(30)
            try:
                c = self.c()
                if not c.get("enabled") or self.state.get("paused"):
                    continue
                if datetime.now() >= self.next_run():
                    self.run()
            except Exception:
                log.exception("auto scheduler loop error")

    def run_now(self, manual=True):
        """manual: the "Run now" button, which also runs while paused. Process-now only does forced items then."""
        threading.Thread(target=self.run, args=(manual,), daemon=True, name="auto-run").start()

    def preview(self):
        """Cached plan for the status page; never blocks on Bazarr (refreshes in the background)."""
        at, plan = self._preview
        if plan is not None and time.time() - at < 120:
            return plan
        if not self._refreshing.locked():
            def refresh():
                with self._refreshing:
                    try:
                        self.plan()
                        self.plan_error = None
                    except Exception as e:
                        self.plan_error = str(e)[:300]
            t = threading.Thread(target=refresh, daemon=True, name="auto-preview")
            t.start()
            if plan is None:
                t.join(10)  # first load: wait a little so the page isn't empty
        if self.plan_error and self._preview[1] is None:
            raise RuntimeError(self.plan_error)
        return self._preview[1] or []

    # ---------------- planning ----------------
    def plan(self, use_cache=False):
        """-> list of candidates with status (eligible / waiting / skipped / not-applicable)."""
        if use_cache and time.time() - self._preview[0] < 120 and self._preview[1] is not None:
            return self._preview[1]
        c = self.c()
        targets = as_list(c["target_language"])
        now = time.time()
        items = self.bazarr().wanted()
        seen = self.state["first_seen"]
        keys = set()
        out = []
        for it in items:
            want = [t for t in targets if t in it["missing"]]
            if not want:
                continue
            keys.add(it["key"])
            seen.setdefault(it["key"], now)
            age = (now - seen[it["key"]]) / 86400
            left = max(0.0, c["wait_days"] - age)
            if it["key"] in self.state["skipped"]:
                state, status = "skipped", "skipped"
            elif it["key"] in self.state["forced"]:
                state, status = "forced", "eligible (forced)"
            elif age >= c["wait_days"]:
                state, status = "eligible", "eligible"
            else:
                state, status = "waiting", f"waiting {left:.1f}d"
            out.append({**it, "targets": want, "age_days": round(age, 1), "wait_left_days": round(left, 1),
                        "state": state, "status": status})
        for k in list(seen):  # forget items that are no longer missing
            if k not in keys:
                seen.pop(k)
        self.save()
        order = {"forced": 0, "eligible": 1, "waiting": 2, "skipped": 3}
        out.sort(key=lambda x: (order[x["state"]], -x["age_days"]))
        self._preview = (time.time(), out)
        self._last_plan = out
        return out

    def _sources(self, detail, target, made=()):
        """Usable subtitles to translate from: external files first (embedded tracks may be
        image-based PGS/VobSub, which Bazarr can't extract), then by source_priority.
        Languages we just produced by translating (`made`) are never used as a source."""
        prio = as_list(self.c()["source_priority"])
        skip = {target, *made, *as_list(self.c().get("skip_source_languages"))}
        subs = [s for s in detail.get("subtitles", []) if s.get("code2") and s["code2"] not in skip]
        subs.sort(key=lambda s: (not s.get("path"), prio.index(s["code2"]) if s["code2"] in prio else len(prio)))
        return subs

    # ---------------- execution ----------------
    def _set(self, find=None, **kw):
        self._find = find
        self.state["current"] = kw or None

    def current(self):
        """The item being processed, with the id of our running job for it (when there is one)."""
        cur, find = self.state.get("current"), self._find
        job = find() if cur and find else None
        return {**cur, "job": job["id"] if job and job["status"] == "running" else None} if cur else None

    def batch(self):
        """How far the run is: items finished, items still to do (the current one included)."""
        b = self._batch
        if not b:
            return None
        forced = set(self.state["forced"])
        due = sum(p["state"] == "eligible" and p["key"] not in forced and p["key"] not in b["attempted"]
                  for p in self._last_plan)
        cur = self.state.get("current")
        now = 1 if cur and cur["key"] not in forced else 0
        may = b["ignore_pause"] or not self.state.get("paused")
        return {"done": b["done"], "left": len(forced) + now + (min(max(0, b["budget"] - now), due) if may else 0)}

    def run(self, manual=False):
        if not self.running.acquire(blocking=False):
            return
        # Pause stops scheduled runs; "Run now" while paused still runs, but pressing Pause during a run stops it
        ignore_pause = manual and self.state.get("paused")
        results = []
        try:
            c = self.c()
            targets = as_list(c["target_language"])
            bz = self.bazarr()
            today = datetime.now().strftime("%Y-%m-%d")
            done_today = self.state["processed_today"].get(today, 0)
            budget = int(c["max_per_run"])
            attempted = set()
            self._batch = {"done": 0, "budget": budget, "attempted": attempted, "ignore_pause": ignore_pause}
            full = []
            stop = False
            while not stop:
                # re-plan each item: "Process now" pressed during a run jumps the queue
                full = self.plan()
                plan = [p for p in full if p["state"] in ("forced", "eligible") and p["key"] not in attempted]
                # "Process now" is explicit: it ignores Pause and the per-run limit
                plan = [p for p in plan if p["state"] == "forced" or (budget > 0 and (ignore_pause or not self.state.get("paused")))]
                if not plan:
                    break
                it = plan[0]
                attempted.add(it["key"])
                try:
                    res = self.process(bz, it, targets)
                except OutOfQuota as e:
                    results.append({"title": it["title"], "outcome": "stopped",
                                    "detail": f"out of quota on every engine, rest waits for the next run: {e}"[:300]})
                    stop = True
                    res = None
                if res:
                    results.append(res)
                    self.state["last_result"] = results
                    if res["outcome"] != "skipped":
                        done_today += 1
                        if it["state"] != "forced":
                            budget -= 1
                    self._batch.update(done=len(results), budget=budget)
                if it["key"] in self.state["forced"]:
                    self.state["forced"].remove(it["key"])
                self.state["processed_today"] = {today: done_today}
                self._preview = (0, None)
                self.save()
            listed = {p["key"] for p in full}
            for k in [k for k in self.state["forced"] if k not in listed]:
                self.state["forced"].remove(k)  # no longer missing
        except Exception as e:
            log.exception("auto run failed")
            results.append({"title": "(run)", "outcome": "error", "detail": str(e)[:300]})
        finally:
            self.state["last_run"] = time.time()
            self.state["last_result"] = results
            self._batch = None
            self._set()
            self._preview = (0, None)
            self.save()
            self.running.release()

    def _wait_for(self, bz, it, cond, timeout, what, kind, since, video):
        end = time.time() + timeout
        while time.time() < end:
            time.sleep(WAIT_POLL)
            delivered = self._delivered(kind, since, video)  # before asking Bazarr: it may save in between
            detail = bz.item(it)
            if cond(detail):
                return detail
            self._check_saved(delivered, what)
        raise TimeoutError(f"timed out waiting for {what}")

    def _delivered(self, kind, since, video=None):
        """When we handed Bazarr the last result of this kind, or None while one is still being made."""
        if not self.jobs:
            return None
        snap = self.jobs.snapshot()
        if any(j["kind"] == kind for j in snap["active"]):
            return None
        ours = {os.path.splitext(os.path.basename(video))[0], "(unknown)"} if video else None
        return max((j["finished"] for j in snap["history"] if (ours is None or j["title"] in ours)
                    and j["kind"] == kind and j["started"] >= since and j["status"] == "done"), default=None)

    @staticmethod
    def _check_saved(delivered, what):
        if delivered and time.time() - delivered > SAVE_GRACE:
            raise RuntimeError(f"Bazarr received the {what} but did not save it; see Bazarr's log")

    def _job(self, kind, since, name=None):
        """Our newest job of this kind since then. `name`: only the one for this file (subtitle or
        video); jobs somebody else started in the meantime are not ours."""
        if not self.jobs:
            return None
        snap = self.jobs.snapshot()
        found = [j for j in snap["active"] + snap["history"] if j["kind"] == kind and j["started"] >= since]
        if name:
            key = "subtitle" if kind == "translate" else "title"
            found = [j for j in found if j.get(key) == name] or [j for j in found if j.get(key) in (None, "", "(unknown)")]
        return max(found, key=lambda j: j["started"], default=None)

    def _translate(self, bz, it, title, src, target):
        """Ask Bazarr to translate; returns True when the target subtitle shows up."""
        label = f"{src['code2']}{'' if src.get('path') else ' (embedded)'}"
        since = time.time() - 1
        ours = lambda: self._job("translate", since, os.path.basename(src["path"]) if src.get("path") else None)
        self._set(key=it["key"], title=title, step=f"translating {label} → {target}", find=ours)
        bz.translate(it, src, target)
        # Bazarr runs it as a background job; if our API isn't called soon, Bazarr gave up
        # (typically an image-based embedded track) and the next source should be tried.
        deadline = time.time() + self.c().get("translate_start_timeout", 90)
        while self.jobs and not ours():
            if time.time() > deadline:
                return False
            time.sleep(5)
        there = lambda d: (target not in [m["code2"] for m in d.get("missing_subtitles", [])]
                           or any(s.get("code2") == target for s in d.get("subtitles", [])))
        end = time.time() + self.c()["translate_timeout"]
        while time.time() < end:
            time.sleep(WAIT_POLL)
            job = ours()  # None: cleared from the history, so it has finished
            if job and job["status"] == "failed":
                error = job.get("error") or "failed"
                if "quota" in error.lower():
                    raise OutOfQuota(error)
                raise RuntimeError(f"translation failed: {error}")
            # The target can be there before the translation is: a post-processing script that converts
            # Simplified to Traditional Chinese writes one as soon as the source is saved.
            if job and job["status"] == "running":
                continue
            if there(bz.item(it)):
                return True
            self._check_saved(job and job["finished"], f"{target} translation")
        raise TimeoutError(f"timed out waiting for {target} translation")

    def process(self, bz, it, targets):
        """Fill every target language the item is missing. Whisper runs at most once: its
        subtitle stays on the item and is the source for the next target too."""
        t0 = time.time()
        title = it["title"]
        steps, made, bad = [], [], set()
        try:
            detail = bz.item(it)
            missing = [t for t in targets if t in [m["code2"] for m in detail.get("missing_subtitles", [])]]
            if not missing:
                return {"title": title, "outcome": "skipped", "detail": "no longer missing"}
            missing = [t for t in missing if not name_too_long(detail.get("path"), t)]
            if not missing:
                return {"title": title, "outcome": "failed", "seconds": 0,
                        "detail": "the video's file name is too long to save a subtitle next to it; shorten it"}
            for target in missing:
                if self._fill(bz, it, title, target, made, bad, steps, targets):
                    made.append(target)
            outcome = "done" if len(made) == len(missing) else "partial" if made else "failed"
            return {"title": title, "outcome": outcome, "detail": ", ".join(steps), "seconds": round(time.time() - t0)}
        except OutOfQuota:
            raise
        except Exception as e:
            log.exception("auto: %s failed", title)
            steps.append(str(e)[:300])
            return {"title": title, "outcome": "partial" if made else "failed", "detail": ", ".join(steps),
                    "seconds": round(time.time() - t0)}
        finally:
            self._set()

    def _fill(self, bz, it, title, target, made, bad, steps, targets):
        """One target language: translate an existing subtitle, else transcribe then translate."""
        detail = bz.item(it)
        for src in self._sources(detail, target, made):
            sid = src.get("path") or src.get("id")
            if sid in bad:
                continue  # already failed for an earlier target (e.g. an image-based track)
            if self._translate(bz, it, title, src, target):
                steps.append(f"translated {src['code2']}→{target}")
                return True
            bad.add(sid)
            steps.append(f"{src['code2']}{'' if src.get('path') else ' embedded'} not usable")

        if not self.c()["transcribe"]:
            steps.append(f"{target}: no source subtitle, transcribe off")
            return False
        self._set(key=it["key"], title=title, step="searching Whisper")
        audio = [a.get("code2") for a in detail.get("audio_language", []) if a.get("code2")]
        results = [r for r in bz.manual_search(it) if r.get("provider") == "whisperai"]
        pick = next((r for r in results if r.get("language") in audio), None) or \
            next((r for r in results if r.get("language") not in (*targets, "en")), None)
        if not pick:
            steps.append(f"Whisper offered nothing (audio {audio or 'unknown'})")
            return False
        lang = pick.get("language")
        before = {s.get("path") for s in detail.get("subtitles", [])}
        since = time.time() - 1
        video = os.path.splitext(os.path.basename(detail.get("path") or ""))[0]
        self._set(key=it["key"], title=title, step=f"transcribing {lang} audio",
                  find=lambda: self._job("transcribe", since, video))
        bz.manual_download(it, pick)
        detail = self._wait_for(bz, it, lambda d: any(s.get("code2") == lang and s.get("path") and
                                                      s.get("path") not in before for s in d.get("subtitles", [])),
                                self.c()["transcribe_timeout"], f"Whisper {lang} subtitle", "transcribe", since, detail.get("path"))
        steps.append(f"transcribed {lang}")
        src = next(s for s in detail["subtitles"] if s.get("code2") == lang and s.get("path") and s["path"] not in before)
        if not self._translate(bz, it, title, src, target):
            bad.add(src["path"])
            steps.append(f"{target}: translation did not start")
            return False
        steps.append(f"translated {lang}→{target}")
        return True
