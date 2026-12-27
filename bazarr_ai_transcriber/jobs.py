"""Active jobs + persisted history (for the status page)."""
import json
import os
import statistics
import threading
import time
import uuid
from collections import deque


def with_progress(snap, now=None):
    """Adds to every running job: percent (None: unknown), `estimated` when that's a guess from
    the elapsed time, and for a waiting translation how many are `ahead` of it."""
    now = now or time.time()
    ahead = 0
    for j in snap["active"]:
        j["percent"] = None
        if j["kind"] == "translate":
            if j.get("stage") == "translating" and j.get("total"):
                j["percent"] = int(100 * j.get("done", 0) / j["total"])
            j["ahead"] = ahead
            ahead += 1
        elif j["kind"] == "transcribe" and j.get("audio_seconds"):
            # Whisper doesn't report progress: go by how fast the last few were on this machine
            speeds = [float(str(h["speed"]).rstrip("x")) for h in snap["history"]
                      if h["kind"] == "transcribe" and h.get("speed") and h.get("model") == j.get("model")][:5]
            total = j["audio_seconds"] / max(0.1, statistics.median(speeds) if speeds else 10)
            j["percent"] = min(95, int(100 * (now - j["started"]) / max(1, total)))
            j["estimated"] = True
    return snap


def headline(active):
    """The job worth showing on a dashboard, as plain fields; empty strings when idle."""
    j = next((j for j in active if j["kind"] == "translate" and j.get("stage") != "waiting for a slot"),
             next((j for j in active if j["kind"] == "transcribe"), None))
    if not j:
        return {"title": "", "kind": "", "text": "", "percent": None}
    text = f"{j.get('done', 0)} / {j['total']}" if j.get("total") else f"~{j['percent']}%" if j["percent"] is not None else "…"
    return {"title": j["title"], "kind": j["kind"], "text": text, "percent": j["percent"]}


class Jobs:
    def __init__(self, path, size=200):
        self.path = path
        self.lock = threading.Lock()
        self.active = {}
        self.history = deque(maxlen=size)
        try:
            with open(path, encoding="utf-8") as f:
                self.history.extend(json.load(f))
        except Exception:
            pass

    def start(self, kind, title, **info):
        job = {"id": uuid.uuid4().hex[:8], "kind": kind, "title": title, "status": "running",
               "started": time.time(), "stage": "queued", **info}
        with self.lock:
            self.active[job["id"]] = job
        return job

    def update(self, job, **kw):
        with self.lock:
            job.update(kw)

    def finish(self, job, status="done", **kw):
        with self.lock:
            job.update(kw, status=status, finished=time.time(), seconds=round(time.time() - job["started"], 1))
            job.pop("sample", None)  # live preview only; history doesn't keep subtitle text
            self.active.pop(job["id"], None)
            self.history.appendleft(job)
            self._save()

    def remove(self, ids=None):
        """Drop finished jobs from the history: the given ids, or all of them when ids is None.
        Running jobs aren't in the history, so they're never touched. -> number removed"""
        with self.lock:
            before = len(self.history)
            drop = None if ids is None else set(ids)
            keep = [] if drop is None else [j for j in self.history if j.get("id") not in drop]
            self.history.clear()
            self.history.extend(keep)
            if len(keep) != before:
                self._save()
            return before - len(keep)

    def _save(self):  # caller holds the lock
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(list(self.history), f, ensure_ascii=False)
        os.replace(tmp, self.path)

    def snapshot(self):
        with self.lock:
            return {"active": [dict(j) for j in self.active.values()], "history": [dict(j) for j in self.history]}
