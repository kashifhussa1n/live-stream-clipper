"""Audio extras for finished clips: an intro sound effect at 0:00 on every clip, and background
music (picked by mood from music/library.json) under clips Claude tagged with a music mood.

  python audio_fx.py <clip.mp4 | folder> ...          # add extras to clips that don't have them yet
  python audio_fx.py --watch <folder> ...             # keep watching folders (for clippers started before this existed)

A clip's .json says what it gets: "music": "funny" (or another mood) / "none", and "audio_fx": true once done.
The video stream is copied; only the audio is remixed, so it's quick and safe to run on finished clips.
"""
import argparse
import glob
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time

for _s in (sys.stdout, sys.stderr):  # emoji-safe logs on Windows
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from naming import nice_name, prefix_for, rename_clip  # noqa: E402


def _ff():
    return shutil.which("ffmpeg") or "ffmpeg"


def _duration(path):
    out = subprocess.run([shutil.which("ffprobe") or "ffprobe", "-v", "error", "-show_entries",
                          "format=duration", "-of", "csv=p=0", path], capture_output=True, text=True).stdout
    try:
        return float(out.strip())
    except ValueError:
        return 0.0


def _abs(p):
    return p if os.path.isabs(p) else os.path.join(HERE, p)


def music_library(cfg):
    mcfg = cfg.get("music") or {}
    lib = _abs(os.path.join(mcfg.get("dir", "music"), "library.json"))
    if not os.path.exists(lib):
        return []
    tracks = json.load(open(lib, encoding="utf-8"))
    out = []
    for t in tracks:
        f = _abs(os.path.join(mcfg.get("dir", "music"), t["file"]))
        if os.path.exists(f):
            out.append(dict(t, path=f))
    return out


def pick_track(cfg, mood):
    if not mood or str(mood).lower() in ("none", "no", "false", ""):
        return None
    tracks = [t for t in music_library(cfg) if str(mood).lower() in [m.lower() for m in t.get("moods", [])]]
    return random.choice(tracks) if tracks else None


def add_extras(mp4, mood, cfg, keep_track=None, boom_at=None):
    """Remix mp4's audio in place: + intro SFX at 0, + music for `mood` (ducked under speech),
    + one vine boom at `boom_at` seconds (clip time) with the rest of the audio dipped under it.
    Returns the track file name used for music (or None)."""
    scfg = cfg.get("intro_sfx") or {}
    mcfg = cfg.get("music") or {}
    sfx = _abs(scfg["file"]) if scfg.get("file") and os.path.exists(_abs(scfg["file"])) else None
    track = pick_track(cfg, mood)
    if keep_track:  # re-render: reuse the same music file if it is still in the library
        same = [t for t in music_library(cfg) if os.path.basename(t['path']) == keep_track]
        track = same[0] if same else track
    if not sfx and not track:
        return None
    dur = _duration(mp4)
    inputs = ["-i", mp4]
    graph, mix = [], ["[voice]"]
    graph.append("[0:a]asplit=2[voice][sc]" if track else "[0:a]anull[voice]")
    n = 1
    if sfx:
        inputs += ["-i", sfx]
        graph.append(f"[{n}:a]volume={scfg.get('volume_db', 0)}dB,aresample=48000[sfx]")
        mix.append("[sfx]")
        n += 1
    if track:
        inputs += ["-stream_loop", "-1", "-ss", str(track.get("start", 0)), "-i", track["path"]]
        fade = float(mcfg.get("fade_out", 1.5))
        chain = (f"[{n}:a]atrim=0:{dur:.3f},asetpts=PTS-STARTPTS,aresample=48000,"
                 f"volume={mcfg.get('volume_db', -16)}dB,"
                 f"afade=t=in:d=0.3,afade=t=out:st={max(dur - fade, 0):.3f}:d={fade}[m0]")
        graph.append(chain)
        if mcfg.get("duck", True):  # music dips while the streamer talks
            graph.append("[m0][sc]sidechaincompress=threshold=0.05:ratio=3:attack=20:release=400[music]")
        else:
            graph.append("[m0]anull[music]")
        mix.append("[music]")
    bcfg = cfg.get("vine_boom") or {}
    boom = _abs(bcfg.get("file", "sfx/meme/vine_boom.m4a"))
    if boom_at is not None and bcfg.get("enabled", True) and os.path.exists(boom) \
            and 0.5 <= float(boom_at) < dur - 0.3:
        b = float(boom_at)
        dip = float(bcfg.get("dip", 0.45))          # everything else drops to 45% under the boom
        inputs += ["-i", boom]
        graph.append(f"{''.join(mix)}amix=inputs={len(mix)}:duration=first:normalize=0,"
                     f"volume=enable='between(t,{b:.2f},{b + 1.2:.2f})':volume={dip}[pre]")
        graph.append(f"[{n + (1 if track else 0)}:a]aresample=48000,adelay={int(b * 1000)}|{int(b * 1000)},"
                     f"volume={bcfg.get('volume', 0.9)}[boom]")
        graph.append("[pre][boom]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[a]")
    else:
        graph.append(f"{''.join(mix)}amix=inputs={len(mix)}:duration=first:normalize=0,"
                     f"alimiter=limit=0.89[a]")
    tmp = mp4[:-4] + "_fx.mp4"
    cmd = [_ff(), "-y", "-hide_banner", "-loglevel", "error", *inputs, "-filter_complex", ";".join(graph),
           "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-ar", "48000",
           "-movflags", "+faststart", tmp]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"audio extras failed for {os.path.basename(mp4)}:\n{r.stderr[-1500:]}")
    os.replace(tmp, mp4)
    return os.path.basename(track["path"]) if track else None


def process_clip(mp4, cfg, log=print):
    js = mp4[:-4] + ".json"
    if not os.path.exists(js):
        return False
    info = json.load(open(js, encoding="utf-8"))
    old_style = re.match(r"^(\d{3})_", os.path.basename(mp4))
    if info.get("audio_fx") and not old_style:
        return False
    if not info.get("audio_fx"):
        info["music_track"] = add_extras(mp4, info.get("music", "none"), cfg)
        info["audio_fx"] = True
    if old_style:  # 001_some_slug.mp4 -> "Vod 001 - some title.mp4"
        d = os.path.dirname(mp4)
        new = nice_name(prefix_for(d), old_style.group(1), info.get("hook") or info.get("title"))
        old_file = os.path.basename(mp4)
        mp4 = rename_clip(mp4, new)
        js = mp4[:-4] + ".json"
        info["file"] = os.path.basename(mp4)
        md = os.path.join(d, "clips.md")
        if os.path.exists(md):
            s = open(md, encoding="utf-8").read().replace(old_file, os.path.basename(mp4))
            open(md, "w", encoding="utf-8").write(s)
    with open(js, "w", encoding="utf-8") as f:
        json.dump(info, f, indent=2, ensure_ascii=False)
    log(f"audio extras: {os.path.basename(mp4)} (sfx + music: {info.get('music_track') or 'none'})")
    return True


def _clips(paths):
    for p in paths:
        if os.path.isdir(p):
            yield from sorted(glob.glob(os.path.join(p, "[0-9][0-9][0-9]_*.mp4")))
        elif p.endswith(".mp4") and not p.endswith("_fx.mp4"):
            yield p


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--watch", action="store_true", help="keep checking the folders every 10 s")
    args = ap.parse_args()
    cfg = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))
    log = lambda m: print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)  # noqa: E731
    while True:
        for mp4 in _clips(args.paths):
            try:
                process_clip(mp4, cfg, log)
            except Exception as e:  # noqa: BLE001
                log(f"ERROR {e}")
        if not args.watch:
            break
        time.sleep(10)


if __name__ == "__main__":
    sys.exit(main())


def add_boom(mp4, at, cfg):
    """Add one vine boom at `at` seconds (clip time) to a finished clip, dipping its audio under it."""
    bcfg = cfg.get("vine_boom") or {}
    boom = _abs(bcfg.get("file", "sfx/meme/vine_boom.m4a"))
    dur = _duration(mp4)
    if not os.path.exists(boom) or not (0.5 <= at < dur - 0.3):
        return False
    dip = float(bcfg.get("dip", 0.45))
    graph = (f"[0:a]volume=enable='between(t,{at:.2f},{at + 1.2:.2f})':volume={dip}[pre];"
             f"[1:a]aresample=48000,adelay={int(at * 1000)}|{int(at * 1000)},volume={bcfg.get('volume', 0.9)}[boom];"
             f"[pre][boom]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[a]")
    tmp = mp4[:-4] + "_boom.mp4"
    r = subprocess.run([_ff(), "-y", "-hide_banner", "-loglevel", "error", "-i", mp4, "-i", boom,
                        "-filter_complex", graph, "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac",
                        "-b:a", "160k", "-ar", "48000", "-movflags", "+faststart", tmp], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(r.stderr[-800:])
    os.replace(tmp, mp4)
    return True
