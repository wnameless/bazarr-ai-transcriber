"""Release check and one-click update.

Looks at the GitHub Releases of the repository this copy was cloned from (git remote
`origin`, or update.repo). Only tagged releases are offered, never the branch tip.
Updating runs scripts/update.sh detached from the service (it restarts the service, so it
must outlive it): checkout the tag, ./install.sh --yes, wait for /healthz to report the
new version, roll back to the previous checkout if it doesn't.

One-click updates are only offered for copies installed by install.sh (install.env points
at this checkout) whose git tree has no local changes; anything else (Docker, pip, edited
checkouts) just gets told that a new version exists.
"""
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

from . import __version__

log = logging.getLogger(__name__)

SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # the checkout (editable install)


def _vkey(v):
    """'v1.10.0' > 'v1.9.6'; a pre-release ('1.2.0rc1') sorts before its release."""
    m = re.match(r"[vV]?(\d+(?:\.\d+)*)(.*)", v.strip())
    if not m:
        return ((0,), (False, v))
    nums = tuple(int(x) for x in m.group(1).split("."))
    return (nums + (0,) * (4 - len(nums)), (m.group(2) == "", m.group(2)))


def newer(a, b):
    return _vkey(a) > _vkey(b)


def _git(*args):
    """git output, or None (no git installed -- e.g. a container -- not a checkout, error)."""
    try:
        r = subprocess.run(["git", "-C", SRC, *args], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def repo_slug(url):
    """git@github.com:owner/repo.git / https://github.com/owner/repo -> owner/repo"""
    m = re.search(r"github\.com[:/]([^/]+)/([^/]+?)(?:\.git)?/?$", url or "")
    return f"{m.group(1)}/{m.group(2)}" if m else None


class Updater:
    def __init__(self, cfg):
        self.cfg = cfg
        self.latest = None       # {"tag","name","notes","url","published"}
        self.checked = None
        self.error = None
        self.error_code = None  # no_repo | no_releases | failed, for the page to word in its language
        self._lock = threading.Lock()
        threading.Thread(target=self._loop, daemon=True, name="update-check").start()

    def c(self):
        return {"check": True, "interval_hours": 12, "repo": None, "api": "https://api.github.com",
                **(self.cfg.get().get("update") or {})}

    @property
    def status_file(self):
        return os.path.join(self.cfg.data_dir, "update.json")

    def repo(self):
        return self.c()["repo"] or repo_slug(_git("remote", "get-url", "origin"))

    # ---------------- can this copy update itself? ----------------
    def installed_by_script(self):
        env = os.path.join(os.path.dirname(self.cfg.path), "install.env")
        try:
            src = re.search(r'^SOURCE="?([^"\n]*)"?', open(env).read(), re.M).group(1)
            return os.path.realpath(src) == os.path.realpath(SRC)
        except (OSError, AttributeError):
            return False

    def blocker(self):
        """Why one-click update isn't possible here (None = it is)."""
        if not os.path.isdir(os.path.join(SRC, ".git")) or not shutil.which("git"):
            return "not a git checkout (update the way you installed it)"
        if not self.installed_by_script():
            return "not installed by install.sh (Docker / pip / manual): update the way you installed it"
        dirty = _git("status", "--porcelain", "--untracked-files=no")
        if dirty is None:
            return "git status failed"
        if dirty:
            return "the checkout has local changes: commit or stash them, or update with git yourself"
        if sys.platform.startswith("linux") and not shutil.which("systemd-run"):
            return "systemd-run not found"
        return None

    # ---------------- check ----------------
    def _loop(self):
        time.sleep(60)
        while True:
            c = self.c()
            if c["check"]:
                try:
                    self.check()
                except Exception:
                    pass
            time.sleep(max(1, float(c["interval_hours"])) * 3600)

    def check(self):
        repo = self.repo()
        if not repo:
            self.error, self.error_code = "no GitHub repository (git remote 'origin' or update.repo)", "no_repo"
            return self.status()
        req = urllib.request.Request(f"{self.c()['api'].rstrip('/')}/repos/{repo}/releases/latest",
                                     headers={"Accept": "application/vnd.github+json",
                                              "User-Agent": f"bazarr-ai-transcriber/{__version__}"})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                rel = json.load(r)
            self.latest = {"tag": rel["tag_name"], "name": rel.get("name") or rel["tag_name"],
                           "notes": (rel.get("body") or "")[:4000], "url": rel.get("html_url"),
                           "published": rel.get("published_at")}
            self.error = self.error_code = None
        except urllib.error.HTTPError as e:
            # 404 also for a private repository: the check is unauthenticated
            self.error = "no releases published yet" if e.code == 404 else f"GitHub answered HTTP {e.code}"
            self.error_code = "no_releases" if e.code == 404 else "failed"
        except Exception as e:
            self.error, self.error_code = f"update check failed: {e}", "failed"
        self.checked = time.time()
        return self.status()

    def progress(self):
        try:
            return json.load(open(self.status_file))
        except (OSError, ValueError):
            return None

    def status(self):
        avail = bool(self.latest and newer(self.latest["tag"], __version__))
        return {"current": __version__, "repo": self.repo(), "latest": self.latest, "available": avail,
                "checked": self.checked, "error": self.error, "error_code": self.error_code, "can_update": self.blocker() is None,
                "blocker": self.blocker(), "progress": self.progress(), "enabled": bool(self.c()["check"])}

    # ---------------- apply ----------------
    def apply(self, tag):
        with self._lock:
            p = self.progress()
            if p and p.get("state") == "running" and time.time() - p.get("time", 0) < 900:
                raise RuntimeError("an update is already running")
            why = self.blocker()
            if why:
                raise RuntimeError(why)
            if not self.latest or tag != self.latest["tag"]:
                raise RuntimeError("only the latest release can be installed from here")
            if not re.fullmatch(r"[\w.\-+]+", tag):
                raise RuntimeError("unexpected tag name")
            with open(self.status_file, "w") as f:
                json.dump({"state": "running", "tag": tag, "message": "starting", "time": time.time()}, f)
            script = os.path.join(SRC, "scripts", "update.sh")
            cmd = [script, tag, self.status_file]
            if sys.platform.startswith("linux"):
                # systemd kills everything in the service's cgroup on restart: run as its own unit
                cmd = ["systemd-run", "--user", "--collect", "--quiet",
                       f"--unit=bazarr-ai-transcriber-update-{int(time.time())}",
                       f"--setenv=PATH={os.environ.get('PATH', '')}", *cmd]
            log.info("starting update to %s", tag)
            # new session: launchd stops the job's process group when the service restarts
            subprocess.Popen(cmd, cwd=SRC, start_new_session=True, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return {"ok": True}
