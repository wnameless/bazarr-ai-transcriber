"""Subtitle translation on top of any LLM engine.

Only cue text is sent (Bazarr keeps the timing). Each batch is numbered and the
model must answer JSON matching LINES_SCHEMA; a batch whose ids don't line up, has
empty lines or loops on one line is retried, then split in half. A glossary of
names/terms is built once from the whole file and sent with every batch.
"""
import logging
import time

from .llm import QuotaError

log = logging.getLogger(__name__)

LANG_NAMES = {"ja": "日文", "ko": "韓文", "en": "英文", "zh": "簡體中文", "zh-CN": "簡體中文", "zh-TW": "台灣繁體中文",
              "fr": "法文", "de": "德文", "es": "西班牙文", "it": "義大利文", "pt": "葡萄牙文", "th": "泰文",
              "vi": "越南文", "id": "印尼文", "ru": "俄文", "yue": "粵語"}
TARGET_STYLE = {"zh-TW": "台灣繁體中文（台灣用語、口語自然、精簡，適合字幕閱讀）",
                "zh-CN": "簡體中文（中國大陸用語、口語自然、精簡，適合字幕閱讀）"}

GLOSSARY_STYLE = {"zh-TW": "台灣慣用的", "zh-CN": "中國大陸慣用的"}
# Japanese names keep their kanji, but in the target script: models tend to copy 亜樹 instead of 亞樹
SCRIPT_RULE = {"zh-TW": "日文漢字要改成台灣繁體字形（例如 亜→亞、沢→澤、桜→櫻、浜→濱）",
               "zh-CN": "日文漢字要改成簡體字形（例如 亜→亚、沢→泽、桜→樱、浜→滨）"}

LINES_SCHEMA = {
    "type": "object",
    "properties": {"lines": {"type": "array", "items": {
        "type": "object",
        "properties": {"id": {"type": "integer"}, "text": {"type": "string"}},
        "required": ["id", "text"], "additionalProperties": False}}},
    "required": ["lines"], "additionalProperties": False,
}
# with the alignment check each line also echoes the start of its source line ("head"), so a model that
# re-flows sentences across lines (every translation one cue late) is caught even when the ids still add up
LINES_SCHEMA_ALIGNED = {
    "type": "object",
    "properties": {"lines": {"type": "array", "items": {
        "type": "object",
        "properties": {"id": {"type": "integer"}, "head": {"type": "string"}, "text": {"type": "string"}},
        "required": ["id", "head", "text"], "additionalProperties": False}}},
    "required": ["lines"], "additionalProperties": False,
}
GLOSSARY_SCHEMA = {
    "type": "object",
    "properties": {"terms": {"type": "array", "items": {
        "type": "object",
        "properties": {"source": {"type": "string"}, "target": {"type": "string"}},
        "required": ["source", "target"], "additionalProperties": False}}},
    "required": ["terms"], "additionalProperties": False,
}
# additionalProperties: false on every object, and every property required: OpenAI's strict structured
# output (Codex CLI's --output-schema) rejects the schema otherwise; the other engines accept it as is


class Misaligned(ValueError):
    def __init__(self, ids):
        super().__init__(f"lines out of step at {', '.join(map(str, ids[:5]))}")
        self.ids = ids


def _norm(t):
    return "".join(ch for ch in t.lower() if ch.isalnum())


def misaligned(batch, heads):
    """1-based ids whose echoed head doesn't match their own source line, when that looks like a shift
    rather than the odd sloppy echo: two neighbours in a row, or three anywhere in the batch."""
    bad = []
    for i, (line, head) in enumerate(zip(batch, heads), 1):
        s, h = _norm(line), _norm(head)
        if not s:  # music notes, dashes: nothing to compare
            continue
        if not h or not (s.startswith(h[:6]) or h[:6] in s[:40]):
            bad.append(i)
    consecutive = any(b - a == 1 for a, b in zip(bad, bad[1:]))
    return bad if consecutive or len(bad) >= 3 else []


def lang_name(code):
    return LANG_NAMES.get(code) or LANG_NAMES.get((code or "").split("-")[0]) or code


class Translator:
    def __init__(self, engine, batch_size=80, context=6, retries=3, glossary=True, timeout=300, progress=None,
                 full_context=False, full_context_max_chars=60000, known=None, check_alignment=True):
        self.engine, self.batch_size, self.context = engine, batch_size, context
        self.retries, self.use_glossary, self.timeout = retries, glossary, timeout
        self.full_context, self.full_context_max_chars = full_context, full_context_max_chars
        self.progress = progress or (lambda **kw: None)
        self.calls = 0
        self.failed_attempts = 0
        self.last_error = None
        self.models_used = set()
        self._full = ""
        self.check_alignment = check_alignment
        self.misaligned = 0  # batches rejected because lines were out of step
        self.known = known or []  # terms fixed by earlier episodes of the series (series_glossary)
        self.new_terms = []       # terms found in this file that weren't known yet

    def _ask(self, prompt, schema):
        self.calls += 1
        data, model, effort = self.engine.ask(prompt, schema, timeout=self.timeout)
        self.models_used.add(f"{model}{'/' + effort if effort else ''}")
        return data

    def glossary(self, lines, src, dst, title):
        """known terms + new ones the model finds in this file (self.new_terms)."""
        sample = "\n".join(l.replace("\n", " ") for l in lines)[:30000]
        fixed = ("以下譯名在同一部劇之前的集數已經用過，這次不用再列出：\n"
                 + "\n".join(f"- {t['source']} → {t['target']}" for t in self.known) + "\n\n") if self.known else ""
        prompt = (f"以下是《{title}》的{lang_name(src)}字幕全文（可能是語音辨識產生，會有錯字）。"
                  f"請找出反覆出現的人名、地名、稱謂與專有名詞，給出{GLOSSARY_STYLE.get(dst, lang_name(dst) + '的常用')}譯名"
                  + ("（日文漢字名保留漢字，韓文名用常見漢字或音譯）" if dst.startswith("zh") else "")
                  + (f"；{SCRIPT_RULE[dst]}" if dst in SCRIPT_RULE else "")
                  + "。最多 40 個，只列有把握的。\n\n" + fixed + sample)
        try:
            terms = self._ask(prompt, GLOSSARY_SCHEMA).get("terms", [])
        except Exception as e:
            log.warning("glossary failed, continuing with the known terms only: %s", e)
            return list(self.known)
        have = {t["source"].lower() for t in self.known}
        self.new_terms = [t for t in terms if t.get("source") and t.get("target") and t["source"].lower() not in have][:40]
        return list(self.known) + self.new_terms

    def _batch(self, batch, context, glossary, src, dst, title):
        gl = "\n".join(f"- {t['source']} → {t['target']}" for t in glossary) or "（無）"
        ctx = "\n".join(c.replace("\n", " ") for c in context) or "（開頭）"
        body = "\n".join(f"{i}: {t.replace(chr(10), ' / ')}" for i, t in enumerate(batch, 1))
        prompt = (
            f"你是專業影視字幕譯者。把下列{lang_name(src)}字幕逐行翻成{TARGET_STYLE.get(dst, lang_name(dst))}。\n"
            f"影片：{title}\n規則：\n"
            f"- 一行對一行，id 1 到 {len(batch)} 每個都要回傳，不可合併、拆分或省略。\n"
            "- 原文可能是語音辨識結果，會有錯字或斷句不完整，請依上下文推測合理意思；只有語助詞或雜音的就簡短意譯。\n"
            "- 原文裡的「 / 」代表換行，譯文可以用「 / 」保留換行或合成一行。\n"
            "- 不要加註解、括號說明或原文。\n"
            + (f"- {SCRIPT_RULE[dst]}。\n" if dst in SCRIPT_RULE else "")
            + "- 名詞對照裡的譯名一定要照用。\n"
            + ("- head 照抄該行原文最前面的兩三個字（不翻譯），用來核對每行有沒有對齊。\n" if self.check_alignment else "")
            + (f"\n全文原文（只用來理解劇情、人物與稱呼，不要翻譯這部分）：\n{self._full}\n\n" if self._full else "")
            + f"名詞對照：\n{gl}\n\n前文（僅供參考，不用翻）：\n{ctx}\n\n要翻譯的字幕：\n{body}"
        )
        res = self._ask(prompt, LINES_SCHEMA_ALIGNED if self.check_alignment else LINES_SCHEMA)
        got, heads = {}, {}
        for l in res.get("lines", []):
            try:
                got[int(l["id"])] = str(l["text"]).strip()
                heads[int(l["id"])] = str(l.get("head") or "")
            except (KeyError, ValueError, TypeError):
                continue
        if sorted(got) != list(range(1, len(batch) + 1)):
            raise ValueError(f"id mismatch: expected 1..{len(batch)}, got {len(got)} ids")
        if self.check_alignment:
            off = misaligned(batch, [heads[i] for i in range(1, len(batch) + 1)])
            if off:
                self.misaligned += 1
                raise Misaligned(off)
        texts = [got[i] for i in range(1, len(batch) + 1)]
        if any(not t for t, s in zip(texts, batch) if s.strip()):
            raise ValueError("empty translation in batch")
        run = best = 1
        for a, b in zip(texts, texts[1:]):
            run = run + 1 if a == b else 1
            best = max(best, run)
        if best >= 6:
            raise ValueError("repetition loop in translation")
        return [t.replace(" / ", "\n") for t in texts]

    def _range(self, lines, start, end, glossary, src, dst, title, depth=0):
        batch, context = lines[start:end], lines[max(0, start - self.context):start]
        last_off = None
        for attempt in range(1, self.retries + 1):
            try:
                return self._batch(batch, context, glossary, src, dst, title)
            except QuotaError:
                raise  # every engine is out of quota: retrying or splitting only wastes time
            except Exception as e:
                self.failed_attempts += 1
                self.last_error = f"{type(e).__name__}: {e}"
                log.warning("lines %d-%d attempt %d failed: %s", start + 1, end, attempt, e)
                if isinstance(e, Misaligned):
                    if e.ids == last_off:
                        break  # same lines out of step again: the model answers this prompt the same way, split it
                    last_off = e.ids
                time.sleep(min(30, 5 * attempt))
        if len(batch) > 5 and depth < 3:
            mid = start + len(batch) // 2
            return (self._range(lines, start, mid, glossary, src, dst, title, depth + 1)
                    + self._range(lines, mid, end, glossary, src, dst, title, depth + 1))
        raise RuntimeError(f"could not translate lines {start + 1}-{end}"
                           + (f" (last error: {self.last_error[-300:]})" if self.last_error else ""))

    def translate(self, lines, src, dst, title="(unknown)"):
        """lines: list of cue texts (\\n inside a cue allowed) -> list of translated texts, same length."""
        if self.use_glossary and len(lines) > 20:
            self.progress(stage="glossary", total=len(lines), done=0)
        glossary = (self.glossary(lines, src, dst, title) if len(lines) > 20 else list(self.known)) if self.use_glossary else []
        if self.full_context and len(lines) > self.batch_size:
            self._full = "\n".join(l.replace("\n", " ") for l in lines)[: self.full_context_max_chars]
        self.progress(stage="translating", total=len(lines), done=0,
                      glossary=", ".join(f"{t['source']}→{t['target']}" for t in glossary[:12]))
        out = []
        for start in range(0, len(lines), self.batch_size):
            end = min(start + self.batch_size, len(lines))
            out += self._range(lines, start, end, glossary, src, dst, title)
            # the last line of the batch, so the status page can show what is being translated
            self.progress(done=end, calls=self.calls, sample={"src": lines[end - 1], "dst": out[-1]})
        return out
