"""Active jobs + persisted history (for the status page)."""
import json
import os
import threading
import time
import uuid
from collections import deque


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
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(list(self.history), f, ensure_ascii=False)
            os.replace(tmp, self.path)

    def snapshot(self):
        with self.lock:
            return {"active": [dict(j) for j in self.active.values()], "history": [dict(j) for j in self.history]}
