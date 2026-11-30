"""Speech-to-text engines. Input is what Bazarr sends: raw s16le mono 16 kHz PCM."""
import logging
import threading

import numpy as np

log = logging.getLogger(__name__)

SAMPLE_RATE = 16000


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


class MlxEngine(Engine):
    """mlx-whisper on Apple Silicon (Metal). Model stays loaded between calls."""
    name = "mlx"

    def __init__(self):
        self._lock = threading.Lock()  # one GPU job at a time

    def available(self):
        try:
            import mlx_whisper  # noqa: F401
            return True, ""
        except Exception as e:
            return False, f"mlx-whisper not importable ({e}); install with the [mlx] extra on Apple Silicon"

    def transcribe(self, audio, language, task, opts):
        import mlx_whisper
        with self._lock:
            result = mlx_whisper.transcribe(
                audio,
                path_or_hf_repo=opts["model"],
                language=language or None,
                task=task,
                condition_on_previous_text=False,   # keeps segments short and avoids runaway loops
                word_timestamps=True,
                hallucination_silence_threshold=opts.get("hallucination_silence_threshold") or None,
                verbose=None,
            )
        return result["segments"]

    def detect_language(self, audio):
        """Whisper only looks at the first 30s, which is often music or silence. Vote over
        30s windows spread across the file instead."""
        import mlx_whisper
        from collections import Counter
        from mlx_whisper.tokenizer import LANGUAGES
        win = SAMPLE_RATE * 30
        n = len(audio)
        starts = [0] if n <= win * 2 else [int(n * f) for f in (0.15, 0.35, 0.55, 0.75)]
        votes = Counter()
        with self._lock:
            for s in starts:
                clip = audio[s:s + win]
                if np.abs(clip).mean() < 1e-3:  # silent window
                    continue
                r = mlx_whisper.transcribe(clip, path_or_hf_repo=self._model, language=None,
                                           condition_on_previous_text=False, verbose=None)
                if r.get("language") and r.get("text", "").strip():
                    votes[r["language"]] += 1
        code = votes.most_common(1)[0][0] if votes else "und"
        return code, LANGUAGES.get(code, code)

    _model = "mlx-community/whisper-large-v3-turbo"


class FasterWhisperEngine(Engine):
    """Reserved for Linux (CUDA/CPU). Not implemented in this version."""
    name = "faster-whisper"

    def available(self):
        return False, "faster-whisper engine is not implemented yet"


ENGINES = {"mlx": MlxEngine, "faster-whisper": FasterWhisperEngine}
DEFAULT_MODELS = {"mlx": "mlx-community/whisper-large-v3-turbo", "faster-whisper": "large-v3-turbo"}
_instances = {}


def pick_engine(name):
    """'auto' -> mlx on Apple Silicon when importable, else faster-whisper."""
    if name != "auto":
        return name
    import platform
    import sys
    if sys.platform == "darwin" and platform.machine() == "arm64":
        try:
            import mlx_whisper  # noqa: F401
            return "mlx"
        except Exception:
            pass
    return "faster-whisper"


def resolve(asr_cfg):
    """-> (engine, opts) with 'auto' engine/model resolved."""
    name = pick_engine(asr_cfg.get("engine") or "auto")
    opts = dict(asr_cfg)
    if not opts.get("model") or opts["model"] == "auto":
        opts["model"] = DEFAULT_MODELS[name]
    return get_engine(name, opts["model"]), opts


def get_engine(name, model=None):
    if name not in ENGINES:
        raise ValueError(f"unknown asr engine {name!r}; choose from {sorted(ENGINES)}")
    if name not in _instances:
        _instances[name] = ENGINES[name]()
    eng = _instances[name]
    if model:
        eng._model = model
    return eng
