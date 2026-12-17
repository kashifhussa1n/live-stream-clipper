"""Hook title card rendered to a transparent PNG.

Styles (config hook.style):
- "tiktok" (default): TikTok's classic text look: TikTok Sans, a white rounded box behind EACH line
  (lines of different widths), color emojis.
- "white" / "dark": one rounded box around the whole text.
Emojis are drawn in color with Segoe UI Emoji (fonts/seguiemj.ttf).
"""
import os
import re

from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))

_EMOJI = re.compile(
    "[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U00002B00-\U00002BFF"
    "‼⁉™ℹ↔-↪⌚-⏿Ⓜ▪-◾〰〽㊗㊙]")


def clean_emojis(text):
    """No raqm on this Pillow, so multi-part emojis can't be joined: keep the first part of a
    ZWJ sequence, drop variation selectors and skin tones."""
    text = re.sub("‍\\S*", "", text)          # heart-with-bandage -> heart
    text = re.sub("[︎️\U0001F3FB-\U0001F3FF]", "", text)
    return text


def _runs(text):
    """Split text into [(is_emoji, chunk)]."""
    out, cur, cur_e = [], "", None
    for ch in text:
        e = bool(_EMOJI.match(ch))
        if cur and e != cur_e:
            out.append((cur_e, cur))
            cur = ""
        cur, cur_e = cur + ch, e
    if cur:
        out.append((cur_e, cur))
    return out


class Fonts:
    def __init__(self, cfg):
        h = cfg["hook"]
        self.size = h["size"]
        self.text = ImageFont.truetype(os.path.join(HERE, "fonts", h["font_file"]), h["size"])
        self.stroke = 0  # black outline width (outline style)
        self.em = int(h["size"] * 1.0)   # emoji height in px
        self.gap = int(h["size"] * 0.08)
        self.emoji = None
        # first emoji font that exists: iOS (Apple Color Emoji) if you add it, else Windows'
        for name in h.get("emoji_fonts", ["AppleColorEmoji-Windows.ttf", "AppleColorEmoji-Linux.ttf", "AppleColorEmoji.ttc", "AppleColorEmoji.ttf", "seguiemj.ttf"]):
            p = os.path.join(HERE, "fonts", name)
            if os.path.exists(p):
                self.emoji = self._open_emoji(p)
                if self.emoji:
                    break
        self._cache = {}

    @staticmethod
    def _open_emoji(path):
        # bitmap emoji fonts (Apple sbix, Noto CBDT) only open at their built-in sizes
        for size in (160, 137, 109, 96, 64, 48):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
        return None

    def _emoji_img(self, ch):
        """The emoji as a color image, em px tall."""
        if ch not in self._cache:
            f = self.emoji
            l, t, r, b = f.getbbox(ch)
            im = Image.new("RGBA", (r - l + 4, b - t + 4), (0, 0, 0, 0))
            ImageDraw.Draw(im).text((2 - l, 2 - t), ch, font=f, embedded_color=True)
            im = im.crop(im.getbbox() or (0, 0, 1, 1))
            w = max(1, round(im.width * self.em / im.height))
            self._cache[ch] = im.resize((w, self.em), Image.LANCZOS)
        return self._cache[ch]

    def width(self, draw, s):
        w = 0.0
        for e, c in _runs(s):
            if e and self.emoji:
                w += sum(self._emoji_img(ch).width + self.gap for ch in c)
            else:
                w += draw.textlength(c, font=self.text)
        return w

    def draw(self, d, x, y, s, ink, img=None):
        """Draw s with its text baseline at y + text ascent. img = the image d draws on (for emojis)."""
        asc = self.text.getmetrics()[0]
        cap = self.size * 0.72                                  # cap height of the text font
        for e, c in _runs(s):
            if e and self.emoji and img is not None:
                for ch in c:
                    em = self._emoji_img(ch)
                    ey = y + asc - cap / 2 - em.height / 2      # centered on the capitals
                    img.alpha_composite(em, (int(x + self.gap / 2), int(ey)))
                    x += em.width + self.gap
            else:
                if self.stroke:
                    d.text((x, y), c, font=self.text, fill=ink,
                           stroke_width=self.stroke, stroke_fill=(0, 0, 0, 255))
                else:
                    d.text((x, y), c, font=self.text, fill=ink)
                x += d.textlength(c, font=self.text)


def _wrap(draw, fonts, text, max_w):
    words, lines, cur = text.split(), [], ""
    for w in words:
        trial = (cur + " " + w).strip()
        if fonts.width(draw, trial) <= max_w or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def _balanced(draw, fonts, text, max_w):
    lines = _wrap(draw, fonts, text, max_w)
    width = max_w
    while len(lines) > 1 and width > 200:  # avoid a single lonely word on the last line
        trial = _wrap(draw, fonts, text, width - 10)
        if len(trial) > len(lines):
            break
        width -= 10
        lines = trial
    return lines


def render_hook(text, out_path, cfg, canvas_w=1080):
    h = cfg["hook"]
    style = h.get("style", "white")
    text = clean_emojis(text)
    fonts = Fonts(cfg)
    probe = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    if style == "tiktok":
        return _render_tiktok(text, out_path, h, fonts, probe, canvas_w)
    if style == "outline":
        return _render_outline(text, out_path, cfg, probe, canvas_w)

    pad_x, pad_y, radius, line_gap = 34, 22, 26, 8
    lines = _balanced(probe, fonts, text, h["max_width"] - 2 * pad_x)
    ascent, descent = fonts.text.getmetrics()
    line_h = ascent + descent
    text_w = max(fonts.width(probe, l) for l in lines)
    box_w = int(text_w + 2 * pad_x)
    box_h = int(len(lines) * line_h + (len(lines) - 1) * line_gap + 2 * pad_y)
    if style == "dark":
        fill, ink = (0, 0, 0, 235), (255, 255, 255, 255)
    else:
        fill, ink = (255, 255, 255, 255), (12, 12, 12, 255)
    margin = 24
    img = Image.new("RGBA", (canvas_w, box_h + 2 * margin), (0, 0, 0, 0))
    x0 = (canvas_w - box_w) // 2
    shadow = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle(
        [x0, margin + 6, x0 + box_w, margin + 6 + box_h], radius, fill=(0, 0, 0, 120))
    img = Image.alpha_composite(img, shadow.filter(ImageFilter.GaussianBlur(10)))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([x0, margin, x0 + box_w, margin + box_h], radius, fill=fill)
    y = margin + pad_y
    for l in lines:
        lw = fonts.width(d, l)
        fonts.draw(d, x0 + (box_w - lw) / 2, y, l, ink, img)
        y += line_h + line_gap
    img.save(out_path)
    return img.size


def _render_tiktok(text, out_path, h, fonts, probe, canvas_w):
    """A white rounded box behind each line, centered; the boxes overlap so they read as one shape."""
    size = h["size"]
    pad_x, radius = int(size * 0.32), int(size * 0.26)
    lines = _balanced(probe, fonts, text, h["max_width"] - 2 * pad_x)
    ascent, _ = fonts.text.getmetrics()
    cap = size * 0.72
    box_h = int(size * 1.42)
    step = int(size * 1.30)
    margin = 20
    total_h = step * (len(lines) - 1) + box_h
    img = Image.new("RGBA", (canvas_w, total_h + 2 * margin), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    widths = [fonts.width(probe, l) for l in lines]
    for i, w in enumerate(widths):
        bw = int(w + 2 * pad_x)
        x0 = (canvas_w - bw) // 2
        y0 = margin + i * step
        d.rounded_rectangle([x0, y0, x0 + bw, y0 + box_h], radius, fill=(255, 255, 255, 255))
    for i, (l, w) in enumerate(zip(lines, widths)):
        y0 = margin + i * step
        # put the middle of the capitals at the middle of the box (slightly low, like TikTok)
        ty = y0 + box_h / 2 + cap / 2 - ascent - size * 0.06
        fonts.draw(d, (canvas_w - w) / 2, ty, l, (0, 0, 0, 255), img)
    img.save(out_path)
    return img.size


def _render_outline(text, out_path, cfg, probe, canvas_w):
    """Viral Speed-clip-page look (e.g. nixuj_playz): ALL CAPS heavy white text with a thick black
    outline, no box, sitting on the seam between the facecam and the gameplay. Emojis stay in color."""
    h = dict(cfg["hook"])
    h["font_file"] = h.get("outline_font", "Montserrat-Black.ttf")
    h["size"] = h.get("outline_size", 66)
    fonts = Fonts(dict(cfg, hook=h))
    if h.get("outline_variation"):  # variable fonts (Oswald): pick the weight, e.g. "Bold"
        try:
            fonts.text.set_variation_by_name(h["outline_variation"])
        except Exception:
            pass
    fonts.stroke = max(4, int(h["size"] * h.get("outline_stroke", 0.11)))
    text = " ".join(w if _EMOJI.search(w) else w.upper() for w in text.split())
    lines = _balanced(probe, fonts, text, h.get("outline_max_width", 940))
    ascent, descent = fonts.text.getmetrics()
    line_h = int(h["size"] * 1.02)
    margin = fonts.stroke + 16
    total_h = line_h * len(lines) + descent
    img = Image.new("RGBA", (canvas_w, total_h + 2 * margin), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for i, l in enumerate(lines):
        w = fonts.width(probe, l)
        fonts.draw(d, (canvas_w - w) / 2, margin + i * line_h, l, (255, 255, 255, 255), img)
    # soft drop shadow behind the outline, like CapCut's default
    shadow = Image.new("RGBA", img.size, (0, 0, 0, 0))
    shadow.paste((0, 0, 0, 140), mask=img.split()[3])
    shadow = shadow.filter(ImageFilter.GaussianBlur(6))
    out = Image.new("RGBA", img.size, (0, 0, 0, 0))
    out.alpha_composite(shadow, (3, 5))
    out.alpha_composite(img)
    out.save(out_path)
    return out.size
