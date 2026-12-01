"""Language catalogue for the web UI: Whisper's languages + Bazarr's language table.

Codes are Bazarr's code2 (ISO 639-1 plus Bazarr's own: zt = Traditional Chinese,
pb = Brazilian Portuguese, ea = Latin American Spanish). Whisper-only languages keep
Whisper's code (haw, yue, jw).
"""

# code: (English, 繁體中文); the first 100 are Whisper's (openai/whisper tokenizer.LANGUAGES)
NAMES = {
    "en": ("English", "英文"), "zh": ("Chinese Simplified", "簡體中文"), "de": ("German", "德文"),
    "es": ("Spanish", "西班牙文"), "ru": ("Russian", "俄文"), "ko": ("Korean", "韓文"), "fr": ("French", "法文"),
    "ja": ("Japanese", "日文"), "pt": ("Portuguese", "葡萄牙文"), "tr": ("Turkish", "土耳其文"),
    "pl": ("Polish", "波蘭文"), "ca": ("Catalan", "加泰隆尼亞文"), "nl": ("Dutch", "荷蘭文"),
    "ar": ("Arabic", "阿拉伯文"), "sv": ("Swedish", "瑞典文"), "it": ("Italian", "義大利文"),
    "id": ("Indonesian", "印尼文"), "hi": ("Hindi", "印地文"), "fi": ("Finnish", "芬蘭文"),
    "vi": ("Vietnamese", "越南文"), "he": ("Hebrew", "希伯來文"), "uk": ("Ukrainian", "烏克蘭文"),
    "el": ("Greek", "希臘文"), "ms": ("Malay", "馬來文"), "cs": ("Czech", "捷克文"), "ro": ("Romanian", "羅馬尼亞文"),
    "da": ("Danish", "丹麥文"), "hu": ("Hungarian", "匈牙利文"), "ta": ("Tamil", "坦米爾文"),
    "no": ("Norwegian", "挪威文"), "th": ("Thai", "泰文"), "ur": ("Urdu", "烏爾都文"), "hr": ("Croatian", "克羅埃西亞文"),
    "bg": ("Bulgarian", "保加利亞文"), "lt": ("Lithuanian", "立陶宛文"), "la": ("Latin", "拉丁文"),
    "mi": ("Maori", "毛利文"), "ml": ("Malayalam", "馬拉雅拉姆文"), "cy": ("Welsh", "威爾斯文"),
    "sk": ("Slovak", "斯洛伐克文"), "te": ("Telugu", "泰盧固文"), "fa": ("Persian", "波斯文"),
    "lv": ("Latvian", "拉脫維亞文"), "bn": ("Bengali", "孟加拉文"), "sr": ("Serbian", "塞爾維亞文"),
    "az": ("Azerbaijani", "亞塞拜然文"), "sl": ("Slovenian", "斯洛維尼亞文"), "kn": ("Kannada", "康納達文"),
    "et": ("Estonian", "愛沙尼亞文"), "mk": ("Macedonian", "馬其頓文"), "br": ("Breton", "布列塔尼文"),
    "eu": ("Basque", "巴斯克文"), "is": ("Icelandic", "冰島文"), "hy": ("Armenian", "亞美尼亞文"),
    "ne": ("Nepali", "尼泊爾文"), "mn": ("Mongolian", "蒙古文"), "bs": ("Bosnian", "波士尼亞文"),
    "kk": ("Kazakh", "哈薩克文"), "sq": ("Albanian", "阿爾巴尼亞文"), "sw": ("Swahili", "史瓦希里文"),
    "gl": ("Galician", "加利西亞文"), "mr": ("Marathi", "馬拉地文"), "pa": ("Punjabi", "旁遮普文"),
    "si": ("Sinhala", "僧伽羅文"), "km": ("Khmer", "高棉文"), "sn": ("Shona", "修納文"), "yo": ("Yoruba", "約魯巴文"),
    "so": ("Somali", "索馬利文"), "af": ("Afrikaans", "南非荷蘭文"), "oc": ("Occitan", "奧克文"),
    "ka": ("Georgian", "喬治亞文"), "be": ("Belarusian", "白俄羅斯文"), "tg": ("Tajik", "塔吉克文"),
    "sd": ("Sindhi", "信德文"), "gu": ("Gujarati", "古吉拉特文"), "am": ("Amharic", "阿姆哈拉文"),
    "yi": ("Yiddish", "意第緒文"), "lo": ("Lao", "寮文"), "uz": ("Uzbek", "烏茲別克文"), "fo": ("Faroese", "法羅文"),
    "ht": ("Haitian Creole", "海地克里奧爾文"), "ps": ("Pashto", "普什圖文"), "tk": ("Turkmen", "土庫曼文"),
    "nn": ("Nynorsk", "新挪威文"), "mt": ("Maltese", "馬爾他文"), "sa": ("Sanskrit", "梵文"),
    "lb": ("Luxembourgish", "盧森堡文"), "my": ("Burmese", "緬甸文"), "bo": ("Tibetan", "藏文"),
    "tl": ("Tagalog", "他加祿文"), "mg": ("Malagasy", "馬達加斯加文"), "as": ("Assamese", "阿薩姆文"),
    "tt": ("Tatar", "韃靼文"), "haw": ("Hawaiian", "夏威夷文"), "ln": ("Lingala", "林加拉文"), "ha": ("Hausa", "豪薩文"),
    "ba": ("Bashkir", "巴什基爾文"), "jw": ("Javanese", "爪哇文"), "su": ("Sundanese", "巽他文"), "yue": ("Cantonese", "粵語"),
    # Bazarr's own codes
    "zt": ("Chinese Traditional", "繁體中文"), "pb": ("Portuguese (Brazil)", "葡萄牙文（巴西）"),
    "ea": ("Spanish (Latino)", "西班牙文（拉丁美洲）"),
}
WHISPER = set(list(NAMES)[:100])
# Bazarr code -> Whisper code: Whisper recognises the language, not the script (zh covers zt);
# Whisper writes Javanese as jw where Bazarr (ISO 639-1) uses jv
WHISPER_ALIASES = {"zt": "zh", "jv": "jw"}
NAMES["jv"] = NAMES.pop("jw")


def catalog(bazarr=None):
    """bazarr: Bazarr's system/languages list (or None if unreachable).
    -> [{code, en, zh, whisper, enabled, known}]: enabled = in Bazarr's enabled languages, known = in
    Bazarr's language table at all (both None when Bazarr couldn't be asked)."""
    out, seen = [], set()
    for l in bazarr or []:
        code = l.get("code2")
        if not code or code in seen:
            continue
        seen.add(code)
        en, zh = NAMES.get(code, (l.get("name") or code, None))  # our plain names over "Malay (macrolanguage)"
        out.append({"code": code, "en": en, "zh": zh, "whisper": WHISPER_ALIASES.get(code, code) in WHISPER,
                    "enabled": bool(l.get("enabled")), "known": True})
    for code, (en, zh) in NAMES.items():
        if code not in seen:
            out.append({"code": code, "en": en, "zh": zh, "whisper": WHISPER_ALIASES.get(code, code) in WHISPER,
                        "enabled": None if bazarr is None else False, "known": None if bazarr is None else False})
    return out


def as_list(v):
    """auto.target_language may be one code ("zt") or a list ([zt, en])."""
    if v is None:
        return []
    if isinstance(v, str):
        return [x.strip() for x in v.split(",") if x.strip()]
    return [str(x).strip() for x in v if str(x).strip()]
