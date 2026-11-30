"""Speech-to-text engines. Input is what Bazarr sends: raw s16le mono 16 kHz PCM."""
import logging
import re
import threading

import numpy as np

log = logging.getLogger(__name__)

SAMPLE_RATE = 16000

# Whisper's language codes -> English names (what whisper-asr-webservice returns)
LANGUAGE_NAMES = {
    "en": "english", "zh": "chinese", "de": "german", "es": "spanish", "ru": "russian", "ko": "korean",
    "fr": "french", "ja": "japanese", "pt": "portuguese", "tr": "turkish", "pl": "polish", "ca": "catalan",
    "nl": "dutch", "ar": "arabic", "sv": "swedish", "it": "italian", "id": "indonesian", "hi": "hindi",
    "fi": "finnish", "vi": "vietnamese", "he": "hebrew", "uk": "ukrainian", "el": "greek", "ms": "malay",
    "cs": "czech", "ro": "romanian", "da": "danish", "hu": "hungarian", "ta": "tamil", "no": "norwegian",
    "th": "thai", "ur": "urdu", "hr": "croatian", "bg": "bulgarian", "lt": "lithuanian", "la": "latin",
    "fa": "persian", "sk": "slovak", "te": "telugu", "sl": "slovenian", "sr": "serbian", "tl": "tagalog",
    "yue": "cantonese", "bn": "bengali", "lv": "latvian", "et": "estonian", "mn": "mongolian",
}


def pcm_to_float(pcm: bytes) -> np.ndarray:
    return np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0


class Engine:
    name = "base"

    def available(self):
        return True, ""

    def transcribe(self, audio, language, task, opts):
        """-> list of segments [{"text","start","end","words":[{"word","start","end"}]}]"""
        raise NotImplementedError

    def detect_language(self, audio):
        """-> (alpha2, english_name)"""
        raise NotImplementedError


def _preload_cuda_libs():
    """CTranslate2 dlopens libcublas / libcudnn by name. When they come from the pip
    nvidia-* packages they aren't on the loader path, so load them globally first
    (saves users from setting LD_LIBRARY_PATH). No-op without those packages."""
    import ctypes
    import glob
    import os
    import sys
    if not sys.platform.startswith("linux"):
        return
    try:
        import nvidia
    except ImportError:
        return
    for base in list(getattr(nvidia, "__path__", [])):
        for lib in sorted(glob.glob(os.path.join(base, "*", "lib", "lib*.so*"))):
            try:
                ctypes.CDLL(lib, mode=ctypes.RTLD_GLOBAL)
            except OSError:
                pass


class FasterWhisperEngine(Engine):
    """faster-whisper (CTranslate2): NVIDIA GPU on Linux, or CPU anywhere.

    The CUDA libraries come from pip (nvidia-cublas-cu12 / nvidia-cudnn-cu12, pulled in by
    the [cuda] extra), so only the NVIDIA driver is needed on the host. Models download to
    the Hugging Face cache ($HF_HOME, default ~/.cache/huggingface).
    """
    name = "faster-whisper"

    def __init__(self):
        self._lock = threading.Lock()  # one job at a time; the model stays loaded
        self._loaded = None            # (key, WhisperModel)

    def available(self):
        try:
            import faster_whisper  # noqa: F401
            return True, ""
        except Exception as e:
            return False, f"faster-whisper not importable ({e}); install with the [faster-whisper] extra"

    @staticmethod
    def _device(opts):
        dev = opts.get("device") or "auto"
        if dev in ("auto", "cuda"):
            _preload_cuda_libs()
        if dev == "auto":
            try:
                import ctranslate2
                dev = "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
            except Exception:
                dev = "cpu"
        ct = opts.get("compute_type") or "auto"
        if ct == "auto":
            ct = "float16" if dev == "cuda" else "int8"
        return dev, ct

    def _model_for(self, opts):
        from faster_whisper import WhisperModel
        dev, ct = self._device(opts)
        key = (opts.get("model") or self._model, dev, ct)
        if not self._loaded or self._loaded[0] != key:
            log.info("loading faster-whisper %s on %s (%s)", *key)
            self._loaded = (key, WhisperModel(key[0], device=dev, compute_type=ct))
        return self._loaded[1]

    def transcribe(self, audio, language, task, opts):
        with self._lock:
            model = self._model_for(opts)
            segments, _info = model.transcribe(
                audio,
                language=language or None,
                task=task,
                condition_on_previous_text=False,
                word_timestamps=True,
                hallucination_silence_threshold=opts.get("hallucination_silence_threshold") or None,
            )
            out = []
            for sg in segments:  # a generator: decoding happens while iterating
                out.append({"text": sg.text, "start": sg.start, "end": sg.end,
                            "words": [{"word": w.word, "start": w.start, "end": w.end} for w in (sg.words or [])]})
        return out

    def model_status(self, opts):
        return {"name": opts.get("model") or self._model, "present": None, "downloadable": True,
                "note": "downloads from Hugging Face on first use"}

    def download(self, opts, progress=None):
        with self._lock:
            self._model_for(opts)

    def probe(self, opts):
        import time
        t = time.time()
        with self._lock:
            self._model_for(opts)
        dev, ct = self._device(opts)
        return {"ok": True, "backend": "NVIDIA GPU (CUDA)" if dev == "cuda" else "CPU", "compute_type": ct,
                "seconds": round(time.time() - t, 1)}

    def detect_language(self, audio):
        """Vote over 30s windows spread across the file (the first 30s are often music)."""
        from collections import Counter
        win = SAMPLE_RATE * 30
        n = len(audio)
        starts = [0] if n <= win * 2 else [int(n * f) for f in (0.15, 0.35, 0.55, 0.75)]
        votes = Counter()
        with self._lock:
            model = self._model_for(self._opts)
            for s in starts:
                clip = audio[s:s + win]
                if np.abs(clip).mean() < 1e-3:
                    continue
                code, prob, _ = model.detect_language(clip)
                if code:
                    votes[code] += prob
        code = votes.most_common(1)[0][0] if votes else "und"
        return code, LANGUAGE_NAMES.get(code, code)

    _model = "large-v3-turbo"
    _opts = {}


class WhisperCppEngine(Engine):
    """whisper.cpp through its `whisper-cli` binary: CPU, NVIDIA (CUDA), AMD (ROCm / Vulkan),
    Intel (Vulkan) or Apple (Metal) -- whatever backend that binary was built with.

    asr.model is a ggml model file, or a name ("large-v3-turbo") that is downloaded once
    into <data_dir>/models from the whisper.cpp model repo. asr.bin points at whisper-cli.
    """
    name = "whisper.cpp"
    MODEL_URL = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-{name}.bin"
    # DTW alignment heads for token timestamps (whisper.cpp presets), keyed by model name
    DTW = {"tiny": "tiny", "base": "base", "small": "small", "medium": "medium", "large-v1": "large.v1",
           "large-v2": "large.v2", "large-v3": "large.v3", "large-v3-turbo": "large.v3.turbo",
           "tiny.en": "tiny.en", "base.en": "base.en", "small.en": "small.en", "medium.en": "medium.en"}

    def __init__(self):
        self._lock = threading.Lock()
        self._dl_lock = threading.Lock()

    def _bin(self, opts):
        import os
        return os.path.expanduser((opts or {}).get("bin") or "whisper-cli")

    def available(self):
        import shutil
        b = self._bin(self._opts)
        return (True, "") if shutil.which(b) else (False, f"{b} not found (install whisper.cpp, or set asr.bin)")

    def model_file(self, opts):
        """-> (path, name, url or None). A name maps to <models_dir>/ggml-<name>.bin."""
        import os
        m = opts.get("model") or self._model
        if m == "auto":
            m = self._model
        if os.sep in m or m.endswith(".bin"):
            path = os.path.expanduser(m)
            return path, os.path.basename(path).removeprefix("ggml-").removesuffix(".bin"), None
        d = opts.get("models_dir") or os.path.expanduser("~/.cache/whisper.cpp")
        return os.path.join(d, f"ggml-{m}.bin"), m, self.MODEL_URL.format(name=m)

    def model_status(self, opts):
        import os
        path, name, url = self.model_file(opts)
        return {"path": path, "name": name, "present": os.path.exists(path), "downloadable": bool(url),
                "size": os.path.getsize(path) if os.path.exists(path) else None}

    def download(self, opts, progress=None):
        """Fetch the model if missing. progress(done_bytes, total_bytes)."""
        import os
        import urllib.request
        path, name, url = self.model_file(opts)
        with self._dl_lock:
            if os.path.exists(path):
                return path
            if not url:
                raise RuntimeError(f"model file not found: {path}")
            os.makedirs(os.path.dirname(path), exist_ok=True)
            log.info("downloading whisper.cpp model %s -> %s", url, path)
            tmp = path + ".part"
            with urllib.request.urlopen(url, timeout=60) as r, open(tmp, "wb") as f:
                total = int(r.headers.get("Content-Length") or 0)
                done = 0
                while chunk := r.read(1 << 20):
                    f.write(chunk)
                    done += len(chunk)
                    if progress:
                        progress(done, total)
            os.replace(tmp, path)
        return path

    def _model_path(self, opts):
        path, name, _ = self.model_file(opts)
        self.download(opts)
        return path, name

    def probe(self, opts):
        """Run 2s of near-silence: proves binary + model load, and which backend it used."""
        import time
        t = time.time()
        audio = (np.random.default_rng(0).standard_normal(SAMPLE_RATE * 2) * 1e-3).astype(np.float32)
        with self._lock:
            _, r, _ = self._run(audio, ["-l", "en"], {**opts, "quiet": False}, timeout=300)
        err = (r.stderr + r.stdout).decode(errors="replace")
        # "whisper_backend_init_gpu: using MTL0 backend" / CUDA0 / Vulkan0 / ROCm0 / SYCL0 -- or no such line
        m = re.search(r"whisper_backend_init_gpu: using (\S+) backend", err)
        dev = m.group(1) if m else ""
        names = (("MTL", "Apple GPU (Metal)"), ("Metal", "Apple GPU (Metal)"), ("CUDA", "NVIDIA GPU (CUDA)"),
                 ("ROCm", "AMD GPU (ROCm)"), ("HIP", "AMD GPU (ROCm)"), ("Vulkan", "GPU (Vulkan)"),
                 ("SYCL", "Intel GPU (SYCL)"))
        backend = next((label for pre, label in names if dev.startswith(pre)), dev or "CPU")
        gpu = re.search(r"GPU name:\s+(.+)", err) or re.search(r"Device \d+: ([^,\n]+)", err)
        return {"ok": True, "backend": backend, "device": gpu.group(1).strip() if gpu and dev else None,
                "seconds": round(time.time() - t, 1)}

    def _run(self, audio, args, opts, timeout):
        import os
        import subprocess
        import tempfile
        import wave
        path, name = self._model_path(opts)
        with tempfile.TemporaryDirectory(prefix="bat-wcpp-") as tmp:
            wav = os.path.join(tmp, "a.wav")
            with wave.open(wav, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(SAMPLE_RATE)
                w.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())
            quiet = [] if "-dl" in args or opts.get("quiet") is False else ["-np"]  # -np hides diagnostics
            cmd = [self._bin(opts), "-m", path, "-f", wav, *quiet, "-of", os.path.join(tmp, "out")] + args
            if opts.get("threads"):
                cmd += ["-t", str(opts["threads"])]
            r = subprocess.run(cmd, capture_output=True, timeout=timeout)
            out = os.path.join(tmp, "out.json")
            data = open(out, "rb").read() if os.path.exists(out) else None
        if r.returncode != 0:
            raise RuntimeError(f"whisper-cli failed ({r.returncode}): {r.stderr.decode(errors='replace')[-400:]}")
        return data, r, name

    def transcribe(self, audio, language, task, opts):
        args = ["-ojf", "-mc", "0", "-sns", "-l", language or "auto"]
        if task == "translate":
            args.append("-tr")
        with self._lock:
            _, name = self._model_path(opts)
            dtw = opts.get("dtw", "auto")
            if dtw == "auto":
                dtw = self.DTW.get(name)
            if dtw:
                args += ["-dtw", dtw, "-nfa"]  # DTW timestamps stay empty with flash attention on
            data, _, _ = self._run(audio, args, opts, timeout=max(600, len(audio) / SAMPLE_RATE * 3))
        if data is None:
            raise RuntimeError("whisper-cli wrote no JSON")
        return parse_whisper_cpp_json(data)

    def detect_language(self, audio):
        """Vote over 30s windows spread across the file (the first 30s are often music)."""
        import re
        from collections import Counter
        win = SAMPLE_RATE * 30
        n = len(audio)
        starts = [0] if n <= win * 2 else [int(n * f) for f in (0.15, 0.35, 0.55, 0.75)]
        votes = Counter()
        with self._lock:
            for s in starts:
                clip = audio[s:s + win]
                if np.abs(clip).mean() < 1e-3:
                    continue
                _, r, _ = self._run(clip, ["-l", "auto", "-dl"], self._opts, timeout=300)
                m = re.search(r"auto-detected language: (\w+) \(p = ([\d.]+)\)",
                              (r.stderr + r.stdout).decode(errors="replace"))
                if m:
                    votes[m.group(1)] += float(m.group(2))
        code = votes.most_common(1)[0][0] if votes else "und"
        return code, LANGUAGE_NAMES.get(code, code)

    _model = "large-v3-turbo"
    _opts = {}


def _spoken_len(word):
    """Rough time it takes to say a word (for words whose own timestamps are unreliable)."""
    chars = len(word.strip()) or 1
    return 0.07 * chars + 0.15 if _latin(word) else 0.15 * chars + 0.05


def _latin(s):
    """No CJK / kana / hangul: pieces of such words get glued together."""
    return not any(ord(c) >= 0x2E80 for c in s)


def parse_whisper_cpp_json(raw: bytes):
    """whisper-cli -ojf output -> our segment format with per-word timestamps.

    Tokens are BPE pieces and may split a UTF-8 character (common for CJK), which makes the
    JSON text itself invalid UTF-8: decode with surrogateescape, then glue token bytes back
    together until they form whole characters. Latin pieces without a leading space are
    joined to the previous word; CJK pieces stay separate "words", like the other engines.
    """
    import json
    import unicodedata
    doc = json.loads(raw.decode("utf-8", errors="surrogateescape"))
    segs = []
    for sg in doc.get("transcription", []):
        toks = []
        pend, pend_start = b"", None
        for t in sg.get("tokens", []):
            text = t.get("text", "")
            if text.startswith("[_") and text.endswith("]"):  # [_BEG_], [_TT_123] ...
                continue
            start = t.get("t_dtw", -1)
            start = start / 100 if start is not None and start >= 0 else t["offsets"]["from"] / 1000
            end = t["offsets"]["to"] / 1000
            b = pend + text.encode("utf-8", errors="surrogateescape")
            pend_start = pend_start if pend else start
            try:
                piece = b.decode("utf-8")
            except UnicodeDecodeError:
                pend = b
                continue
            pend = b""
            toks.append({"word": piece, "start": pend_start, "end": end})
        words = []
        for tk in toks:
            w = tk["word"]
            # punctuation has unreliable times of its own: glue it to the previous word
            if words and w.strip() and all(unicodedata.category(c)[0] in "PZ" for c in w):
                words[-1]["word"] += w
                continue
            # Latin scripts: a piece without a leading space continues the word ("don" + "'t")
            if words and w and not w[0].isspace() and _latin(w) and _latin(words[-1]["word"]):
                words[-1]["word"] += w
                words[-1]["end"] = tk["end"]
            else:
                words.append(dict(tk))
        for i in range(1, len(words)):  # keep times monotonic
            words[i]["start"] = max(words[i]["start"], words[i - 1]["start"])
        # The first token's DTW time often sits at the start of the decoding window (silence)
        # instead of where speech begins, seconds before the second word: pull it next to it.
        if len(words) > 1:
            gap = words[1]["start"] - words[0]["start"]
            est = _spoken_len(words[0]["word"])
            if gap > est + 0.8:
                words[0]["start"] = words[1]["start"] - est
        # whisper.cpp's token end times run on until the next segment, which would keep every
        # cue on screen until the next line starts. DTW start times are good, so a word ends
        # where the next one starts, and the last word gets a length estimated from its text.
        seg_end = sg["offsets"]["to"] / 1000
        for i, w in enumerate(words):
            if i + 1 < len(words):
                w["end"] = max(w["start"], words[i + 1]["start"])
            else:
                w["end"] = min(seg_end, w["start"] + min(max(_spoken_len(w["word"]) + 0.2, 0.5), 2.0))
        text = "".join(w["word"] for w in words)
        if text.strip() and words:
            segs.append({"text": text, "start": words[0]["start"], "end": words[-1]["end"], "words": words})
    # at least ~1s on screen (estimated ends can be short), never running into the next segment
    for i, sg in enumerate(segs):
        nxt = segs[i + 1]["start"] if i + 1 < len(segs) else sg["start"] + MIN_SEGMENT
        new_end = max(sg["end"], min(sg["start"] + MIN_SEGMENT, nxt))
        if new_end > sg["end"]:
            sg["end"] = sg["words"][-1]["end"] = new_end
    return segs


MIN_SEGMENT = 1.0


ENGINES = {"whisper.cpp": WhisperCppEngine, "faster-whisper": FasterWhisperEngine}
DEFAULT_MODELS = {"whisper.cpp": "large-v3-turbo", "faster-whisper": "large-v3-turbo"}
_instances = {}


def pick_engine(name, opts=None):
    """'auto' -> whisper.cpp when its whisper-cli is installed, else faster-whisper.

    whisper.cpp is the default everywhere: on a full 46-min episode (M4, Metal) it ran at
    17.6x realtime vs 9.9x for mlx-whisper, with better cue timing and fewer hallucinated
    lines. faster-whisper stays for NVIDIA users who'd rather `pip install` than compile.
    """
    if name != "auto":
        return name
    import os
    import shutil
    if shutil.which(os.path.expanduser((opts or {}).get("bin") or "whisper-cli")):
        return "whisper.cpp"
    try:
        import faster_whisper  # noqa: F401
        return "faster-whisper"
    except Exception:
        pass
    return "whisper.cpp"  # reports what to install

def resolve(asr_cfg):
    """-> (engine, opts) with 'auto' engine/model resolved."""
    name = pick_engine(asr_cfg.get("engine") or "auto", asr_cfg)
    opts = dict(asr_cfg)
    if not opts.get("model") or opts["model"] == "auto":
        opts["model"] = DEFAULT_MODELS[name]
    return get_engine(name, opts["model"], opts), opts


def get_engine(name, model=None, opts=None):
    if name not in ENGINES:
        raise ValueError(f"unknown asr engine {name!r}; choose from {sorted(ENGINES)}")
    if name not in _instances:
        _instances[name] = ENGINES[name]()
    eng = _instances[name]
    if model:
        eng._model = model
    if opts is not None:
        eng._opts = opts
    return eng
