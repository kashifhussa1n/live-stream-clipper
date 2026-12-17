"""Readable clip file names: "Vod 001 - he tried to pet an alligator" / "Live 003 - ..."."""
import os
import re


def nice_name(prefix, n, text, max_chars=60):
    t = (text or "clip").lower()
    t = re.sub(r"[^a-z0-9' ]+", " ", t)      # drop emoji, punctuation and Windows-illegal chars
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) > max_chars:                   # cut at a word boundary
        t = t[:max_chars].rsplit(" ", 1)[0]
    return f"{prefix} {int(n):03d} - {t or 'clip'}"


def prefix_for(folder_or_label):
    return "Live" if str(folder_or_label).rstrip("\\/").lower().endswith("live") else "Vod"


def rename_clip(mp4, new_base):
    """Rename clip.mp4 + clip.json to new_base(.mp4/.json) in the same folder; returns the new mp4 path."""
    d, old = os.path.split(mp4)
    old_base = old[:-4]
    if old_base == new_base:
        return mp4
    for ext in (".mp4", ".json"):
        src = os.path.join(d, old_base + ext)
        if os.path.exists(src):
            os.replace(src, os.path.join(d, new_base + ext))
    return os.path.join(d, new_base + ".mp4")
