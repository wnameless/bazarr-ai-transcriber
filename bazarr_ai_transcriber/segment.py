"""Turn whisper output (segments with word timestamps) into readable SRT.

With condition_on_previous_text off, whisper's raw segments are short natural
phrases, so each segment becomes a cue; only segments over max_chars/max_duration
are split between words (punctuation or the longest pause). Hallucinations are
dropped: runs of 3+ identical segments, repetition loops, low-variety text, and
"thanks for watching" style credits whisper invents over silence/music.
"""
import re

SENT_END = re.compile(r"[。．！？!?…]$")
SOFT = re.compile(r"[、，,]$")
JUNK = re.compile(r"ご視聴ありがとうございました|チャンネル登録|시청해\s*주셔서\s*감사합니다|구독과\s*좋아요"
                  r"|Thanks? for watching|字幕|MBC 뉴스", re.I)


def squash(t):
    return re.sub(r"\s+", "", t)


# Whisper "words" are BPE pieces for Japanese, so word boundaries are guessed:
# a break right after a particle is natural; a break inside a kanji/katakana run is not.
PARTICLE_END = re.compile(r"(?:[はがをにでともへやのねよなかけ]|から|まで|けど|って|ので|ても|たら|には|では)$")
CJK_WORDY = re.compile(r"[一-鿿゠-ヿ々ー]")
HIRA = re.compile(r"[぀-ゟ]")


def break_bonus(prev_word, next_word):
    """>0 = good place to break between these two tokens, <0 = mid-word."""
    p, n = prev_word.strip(), next_word.strip()
    if not p or not n:
        return 0.0
    if SENT_END.search(p):
        return 1.0
    if SOFT.search(p) or prev_word.endswith(" ") or next_word.startswith(" "):
        return 0.6
    if PARTICLE_END.search(p) and CJK_WORDY.match(n):
        return 0.5
    if CJK_WORDY.search(p[-1]) and (CJK_WORDY.match(n) or HIRA.match(n)):
        return -0.6  # 掃|除, 素|手, トイ|レ
    if HIRA.search(p[-1]) and HIRA.match(n) and not PARTICLE_END.search(p):
        return -0.3  # きれいにな|れば
    return 0.0


LATIN = re.compile(r"[A-Za-z\u00c0-\u024f\u0400-\u04ff]")
CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")


def is_latin(text):
    """Alphabetic script (English, French, Russian...) vs CJK; decides lengths and checks."""
    return len(LATIN.findall(text)) > len(CJK.findall(text))


def hallucinated(text):
    t = squash(text)
    if is_latin(text):
        words = re.findall(r"\w+", text.lower())
        if re.search(r"\b(\w+(?:\W+\w+){0,3})(?:\W+\1\b){3,}", text.lower()):  # "you know you know you know you know"
            return True
        return len(words) >= 8 and len(set(words)) / len(words) < 0.3
    if re.search(r"(.{1,6}?)\1{3,}", t):             # 卵黄卵黄卵黄卵黄…
        return True
    if len(t) >= 6 and len(set(t)) / len(t) < 0.35:  # 黄卵黄卵 / ああああ
        return True
    return False


def fmt(t):
    ms = int(round(max(t, 0) * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def text_of(ws):
    return "".join(w["word"] for w in ws).strip()


def _len(text):
    return len(text) if is_latin(text) else len(squash(text))


def _wrap(ws, line_chars):
    text = text_of(ws)
    if _len(text) <= line_chars or len(ws) < 2:
        return text
    total, best, best_score, pos = len(text), 1, None, 0
    for i in range(1, len(ws)):
        pos += len(ws[i - 1]["word"])
        score = abs(pos - total / 2) / max(total, 1) - break_bonus(ws[i - 1]["word"], ws[i]["word"])
        if best_score is None or score < best_score:
            best, best_score = i, score
    return text_of(ws[:best]) + "\n" + text_of(ws[best:])


def _split_long(ws, max_chars, max_dur):
    text = text_of(ws)
    if len(ws) < 2 or (_len(text) <= max_chars and ws[-1]["end"] - ws[0]["start"] <= max_dur):
        return [ws]
    best, best_score = 1, None
    for i in range(1, len(ws)):
        gap = ws[i]["start"] - ws[i - 1]["end"]
        balance = abs(len(text_of(ws[:i])) - len(text) / 2) / max(len(text), 1)
        score = balance - min(gap, 1.0) * 2 - break_bonus(ws[i - 1]["word"], ws[i]["word"]) * 0.5
        if best_score is None or score < best_score:
            best, best_score = i, score
    return _split_long(ws[:best], max_chars, max_dur) + _split_long(ws[best:], max_chars, max_dur)


def to_srt(segments, max_chars=24, max_duration=6.0, line_chars=16, latin_max_chars=84, latin_line_chars=42):
    """segments: [{"text", "start", "end", "words": [{"word","start","end"}]}] -> (srt_text, n_cues).
    Lengths are per script: CJK cues ~24 chars / 16 per line, alphabetic ~84 / 42 per line."""
    if is_latin(" ".join(seg.get("text", "") for seg in segments[:200])):
        max_chars, line_chars = latin_max_chars, latin_line_chars
    units = []
    for seg in segments:
        ws = [w for w in seg.get("words") or [] if w["word"].strip()]
        if not ws:  # engine without word timestamps: treat the segment as one word
            t = seg.get("text", "").strip()
            if t:
                ws = [{"word": t, "start": seg["start"], "end": seg["end"]}]
        if ws:
            units.append((text_of(ws), ws))

    keep = [True] * len(units)
    i = 0
    while i < len(units):  # a run of 3+ identical segments is a hallucination loop: drop the whole run
        j = i
        while j + 1 < len(units) and squash(units[j + 1][0]) == squash(units[i][0]):
            j += 1
        if j - i + 1 >= 3:
            keep[i:j + 1] = [False] * (j - i + 1)
        i = j + 1

    cues = []
    for (text, ws), k in zip(units, keep):
        if not k or hallucinated(text) or JUNK.search(text):
            continue
        for part in _split_long(ws, max_chars, max_duration):
            if text_of(part):
                cues.append([part[0]["start"], part[-1]["end"], part])

    for i, c in enumerate(cues):  # >= 0.8s on screen, never overlapping the next cue
        nxt = cues[i + 1][0] if i + 1 < len(cues) else c[1] + 1
        c[1] = min(max(c[1], c[0] + 0.8), nxt)

    out = [f"{n}\n{fmt(s)} --> {fmt(e)}\n{_wrap(ws, line_chars)}\n" for n, (s, e, ws) in enumerate(cues, 1)]
    return "\n".join(out), len(cues)
