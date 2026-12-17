"""Animated word-by-word captions (ASS) + swear censoring.

Look: big bold white text with a thick black outline and soft shadow, 1-3 words
at a time, the word being spoken turns yellow, and every new chunk "pops" in.
"""
import re


def _ass_color(hex_rgb, alpha=0):
    h = hex_rgb.lstrip("#")
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H{alpha:02X}{b}{g}{r}".upper()


def censor(text, swear_words):
    def fix(m):
        w = m.group(0)
        if len(w) <= 2:
            return w
        return w[0] + "*" * (len(w) - 2) + w[-1]
    if not swear_words:
        return text
    pattern = r"\b(" + "|".join(re.escape(s) for s in sorted(swear_words, key=len, reverse=True)) + r")\b"
    return re.sub(pattern, fix, text, flags=re.IGNORECASE)


def _fmt(t):
    t = max(0.0, t)
    h = int(t // 3600)
    m = int((t % 3600) // 60)
    s = t - h * 3600 - m * 60
    return f"{h}:{m:02d}:{s:05.2f}"


def _clean(word):
    w = word.strip()
    w = re.sub(r"\s+", " ", w)
    return w


def chunk_words(words, max_words=3, max_chars=14, max_gap=0.45):
    chunks, cur = [], []
    for w in words:
        if not w["text"]:
            continue
        if cur:
            gap = w["start"] - cur[-1]["end"]
            chars = sum(len(x["text"]) + 1 for x in cur) + len(w["text"])
            ends_sentence = cur[-1]["text"][-1:] in ".?!,"
            if len(cur) >= max_words or chars > max_chars or gap > max_gap or ends_sentence:
                chunks.append(cur)
                cur = []
        cur.append(w)
    if cur:
        chunks.append(cur)
    return chunks


def build_ass(words, out_path, cfg, caption_y, play_w=1080, play_h=1920):
    """words: [{text,start,end}] with times relative to clip start."""
    c = cfg["caption"]
    swears = cfg.get("swear_words", []) if cfg.get("censor_swears") else []

    clean = []
    for w in words:
        t = _clean(w["text"])
        t = censor(t, swears)
        if c.get("uppercase", True):
            t = t.upper()
        t = t.replace("{", "(").replace("}", ")").replace("\\", "/")
        if t:
            s = float(w["start"])
            # Whisper often stretches the last word before a pause over the whole silence, so the
            # caption would hang on screen during the pause. No spoken word lasts this long.
            e = min(float(w["end"]), s + c.get("max_word_seconds", 0.4 + 0.07 * len(t)))
            clean.append({"text": t, "start": s, "end": e})

    white = _ass_color(c["color"])
    hi = _ass_color(c["highlight"])
    outline = _ass_color(c["outline_color"])
    shadow = _ass_color("#000000", alpha=0x60)

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {play_w}
PlayResY: {play_h}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{c['font']},{c['size']},{white},{white},{outline},{shadow},{-1 if c.get('bold') else 0},0,0,0,100,100,1,0,1,{c['outline']},{c['shadow']},5,70,70,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = []
    chunks = chunk_words(clean, c.get("max_words", 3), c.get("max_chars", 14))
    for i, ch in enumerate(chunks):
        nxt = chunks[i + 1][0]["start"] if i + 1 < len(chunks) else None
        ch_end = ch[-1]["end"] + 0.35
        if nxt is not None:
            ch_end = nxt if nxt - ch[-1]["end"] < 0.7 else min(ch_end, nxt)
        for j, w in enumerate(ch):
            s = ch[0]["start"] if j == 0 else w["start"]
            e = ch[j + 1]["start"] if j + 1 < len(ch) else ch_end
            if e <= s:
                continue
            parts = []
            for k, x in enumerate(ch):
                if k == j:
                    parts.append(f"{{\\c{hi}}}{x['text']}{{\\c{white}}}")
                else:
                    parts.append(x["text"])
            pos = f"{{\\pos({play_w // 2},{caption_y})}}"
            pop = ""
            if j == 0 and c.get("pop", True):
                pop = "{\\fscx70\\fscy70\\t(0,90,\\fscx108\\fscy108)\\t(90,160,\\fscx100\\fscy100)}"
            lines.append(f"Dialogue: 0,{_fmt(s)},{_fmt(e)},Cap,,0,0,0,,{pos}{pop}{' '.join(parts)}")

    with open(out_path, "w", encoding="utf-8") as f:
        f.write(header + "\n".join(lines) + "\n")
