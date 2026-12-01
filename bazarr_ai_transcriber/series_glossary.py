"""Names and terms remembered per series, so every episode translates them the same way.

Each file still gets its own glossary from the model; terms already chosen for earlier episodes of
the same series (same target language) are handed in as fixed, and the new ones are added after a
successful translation. Stored as JSON in the data dir; editing it by hand (to fix a wrong name) works,
it is re-read on every translation.
"""
import json
import os
import re
import threading
import time

MAX_TERMS = 200  # per series and language; oldest beyond this are dropped

# Bazarr titles episodes "Show (2004) - S01E04 - Episode title"
_EPISODE = re.compile(r"^(.*?)\s*-\s*S\d{1,3}E\d{1,4}\b", re.I)


def series_of(title):
    """-> (key, display name) for an episode title, or (None, None) for anything else (movies, unknown)."""
    m = _EPISODE.match(title or "")
    if not m or not m.group(1).strip():
        return None, None
    name = m.group(1).strip()
    key = re.sub(r"[^\w]+", "", re.sub(r"\(\d{4}\)", "", name).lower())
    return (key or None), name


class SeriesGlossary:
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def known(self, title, dst, lines=None):
        """Terms fixed for this series -> [{source, target}]; with lines, only those that occur in them."""
        key, _ = series_of(title)
        if not key:
            return []
        terms = (self._load().get(key) or {}).get("terms", {}).get(dst, [])
        if lines is not None:
            text = "\n".join(lines).lower()
            terms = [t for t in terms if t.get("source", "").lower() in text]
        return [{"source": t["source"], "target": t["target"]} for t in terms if t.get("source") and t.get("target")]

    def add(self, title, dst, terms):
        """Remember terms not seen before for this series; existing ones are never changed. -> number added"""
        key, name = series_of(title)
        if not key or not terms:
            return 0
        with self.lock:
            data = self._load()
            entry = data.setdefault(key, {"name": name, "terms": {}})
            have = entry["terms"].setdefault(dst, [])
            seen = {t["source"].lower() for t in have}
            new = []
            for t in terms:
                if t.get("source") and t.get("target") and t["source"].lower() not in seen:
                    seen.add(t["source"].lower())
                    new.append({"source": t["source"], "target": t["target"]})
            if not new:
                return 0
            entry["terms"][dst] = (have + new)[-MAX_TERMS:]
            entry["name"], entry["updated"] = name, int(time.time())
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
            return len(new)
