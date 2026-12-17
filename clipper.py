"""Live Clipper: watches a live stream (or a video file) and makes vertical clips as it goes.

  python clipper.py https://www.twitch.tv/ohnepixel          # clip a live stream as it happens
  python clipper.py --file stream.mp4             # clip a recorded video the same way

Clips land in clips/<session>/ with a .mp4, the hook, title and TikTok caption.
"""
import argparse
import datetime as dt
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from brain import pick_moments          # noqa: E402
from render import render_clip          # noqa: E402
from transcribe import transcribe, load  # noqa: E402
from facecam import auto_layout          # noqa: E402
from audio_fx import add_extras          # noqa: E402
from naming import nice_name, prefix_for, rename_clip  # noqa: E402
from signals import LoudHistory, TwitchChat, loudness_per_second, mark_lines, twitch_channel  # noqa: E402

FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
FFPROBE = shutil.which("ffprobe") or "ffprobe"


for _s in (sys.stdout, sys.stderr):  # logs redirected to a file default to cp1252 on Windows:
    try:                             # emojis in hooks would crash print()
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def log(msg):
    print(f"[{dt.datetime.now():%H:%M:%S}] {msg}", flush=True)


def duration(path):
    out = subprocess.run([FFPROBE, "-v", "error", "-show_entries", "format=duration",
                          "-of", "csv=p=0", path], capture_output=True, text=True).stdout.strip()
    try:
        return float(out)
    except ValueError:
        return 0.0


def slug(text, n=40):
    s = re.sub(r"[^a-zA-Z0-9]+", "_", text).strip("_").lower()
    return s[:n] or "clip"


# ---------------------------------------------------------------- recording
class Recorder:
    """streamlink (or yt-dlp) -> ffmpeg -> 30 s .ts segments on disk."""

    def __init__(self, url, seg_dir, cfg, use_ytdlp=False):
        self.seg_dir = seg_dir
        os.makedirs(seg_dir, exist_ok=True)
        if use_ytdlp:
            src = [shutil.which("yt-dlp") or "yt-dlp", "-q", "--no-part", "-o", "-", url]
        else:
            sl = shutil.which("streamlink")
            if not sl:
                raise SystemExit("streamlink not found. Run: pip install streamlink  (or use --ytdlp)")
            src = [sl, "--loglevel", "warning", url, cfg["stream_quality"], "-O"]
        seg = [FFMPEG, "-hide_banner", "-loglevel", "error", "-i", "pipe:0", "-map", "0:v:0", "-map", "0:a:0?",
               "-c", "copy", "-f", "segment", "-segment_time", str(cfg["segment_seconds"]),
               "-segment_format", "mpegts", os.path.join(seg_dir, "seg_%05d.ts")]
        self.p_src = subprocess.Popen(src, stdout=subprocess.PIPE)
        self.p_seg = subprocess.Popen(seg, stdin=self.p_src.stdout)
        self.p_src.stdout.close()
        self.timeline, self.seen = [], set()

    def done(self):
        return self.p_seg.poll() is not None

    def segments(self):
        """[(start, end, path)] of segments that are finished writing (times from stream start)."""
        files = sorted(glob.glob(os.path.join(self.seg_dir, "seg_*.ts")))
        if not self.done():
            files = files[:-1]  # the newest one is still being written
        for f in files:
            if f not in self.seen:
                start = self.timeline[-1][1] if self.timeline else 0.0
                self.timeline.append((start, start + duration(f), f))
                self.seen.add(f)
        return list(self.timeline)

    def stop(self):
        for p in (self.p_src, self.p_seg):
            if p.poll() is None:
                p.terminate()


def build_window_live(segs, ws, we, out_ts):
    chosen = [s for s in segs if s[1] > ws and s[0] < we]
    with open(out_ts, "wb") as o:
        for _, _, f in chosen:
            with open(f, "rb") as i:
                shutil.copyfileobj(i, o)
    return chosen[0][0], chosen[-1][1]


def build_window_file(src, ws, we, out_ts):
    subprocess.run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{ws:.2f}", "-i", src,
                    "-t", f"{we - ws:.2f}", "-map", "0:v:0", "-map", "0:a:0?", "-c", "copy",
                    "-f", "mpegts", out_ts], check=True)
    return ws, ws + duration(out_ts)


# ---------------------------------------------------------------- one window
def apply_caption_fixes(words, fixes, a, b):
    """Apply Claude's corrections for misheard words inside [a, b] (window time).
    fix = {"at": seconds, "wrong": "hat", "right": "ad"}; right "" deletes the word."""
    words = [dict(w) for w in words]
    for fx in fixes or []:
        wrong = re.sub(r"[^\w']", "", str(fx.get("wrong", ""))).lower()
        if not wrong:
            continue
        at = float(fx.get("at", a) or a)
        cands = [i for i, w in enumerate(words)
                 if a - 1 <= w["start"] <= b + 1 and re.sub(r"[^\w']", "", w["text"]).lower() == wrong]
        if not cands:
            continue
        i = min(cands, key=lambda k: abs(words[k]["start"] - at))
        right = str(fx.get("right", "")).strip()
        if right:
            tail = re.search(r"[^\w']*$", words[i]["text"]).group(0)
            words[i]["text"] = right + tail
        else:
            words[i]["text"] = ""
    return [w for w in words if w["text"]]


class Session:
    def __init__(self, cfg, streamer, label, into=None, offset=0.0):
        self.cfg = cfg
        root = cfg.get("output_dir") or HERE
        stamp = f"{dt.datetime.now():%Y%m%d_%H%M}"
        # finished clips: <root>/clips/<streamer>/<stamp>_<label>/   temp files: <root>/_temp/...
        self.dir = into or os.path.join(root, "clips", streamer, f"{stamp}_{label}")
        self.work = os.path.join(root, "_temp", f"{streamer}_{stamp}_{label}")
        os.makedirs(self.dir, exist_ok=True)
        os.makedirs(self.work, exist_ok=True)
        self.offset = offset      # added to shown stream times (resuming a live run with --into)
        self.clipped = []  # absolute (start, end)
        self.loud = LoudHistory()
        self.chat = None          # TwitchChat when clipping a live Twitch stream
        self.rec_wall = None      # wall-clock time the recording started
        self.force_layout = None  # layout name from --layout / config force_layout
        self.count = 0
        self.prefix = prefix_for(os.path.basename(self.dir))  # "Live" or "Vod" in clip file names
        self.log_md = os.path.join(self.dir, "clips.md")
        if into:
            self._resume()

    def _resume(self):
        """Continue numbering after the clips already in the folder and don't re-clip their moments."""
        for js in glob.glob(os.path.join(self.dir, "*.json")):
            m = re.match(r"^(?:\w+ )?(\d{3})[ _]", os.path.basename(js))
            if m:
                self.count = max(self.count, int(m.group(1)))
            try:
                info = json.load(open(js, encoding="utf-8"))
                h, mi, s = (int(x) for x in info["stream_time"].split(":"))
                a = h * 3600 + mi * 60 + s - self.offset
                self.clipped.append((a, a + float(info["end"]) - float(info["start"])))
            except (KeyError, ValueError, OSError):
                pass
        log(f"resuming in {self.dir}: {self.count} clips already, next is #{self.count + 1}")

    def t(self, x):
        return fmt(x + self.offset)

    def overlaps(self, a, b):
        for x, y in self.clipped:
            inter = min(b, y) - max(a, x)
            if inter > 0.4 * min(b - a, y - x):
                return True
        return False

    def choose_layout(self, window_ts, m):
        """Forced layout name, or automatic (facecam detection), or Claude's pick in manual mode."""
        cfg = self.cfg
        if self.force_layout:
            return self.force_layout
        if cfg.get("layout_mode", "auto") == "auto":
            try:
                name, lay = auto_layout(window_ts, m["start"], m["end"], cfg, self.work)
                log(f"  layout: {name}")
                return (name, lay)
            except Exception as e:
                log(f"  auto layout failed ({e}), using {cfg['default_layout']}")
                return cfg["default_layout"]
        return m.get("layout", cfg["default_layout"])

    def process(self, window_ts, abs_start, is_final):
        cfg = self.cfg
        wlen = duration(window_ts)
        log(f"window {self.t(abs_start)}-{self.t(abs_start + wlen)}: transcribing...")
        words, lines = transcribe(window_ts, cfg, self.work)
        try:
            self.loud.add(abs_start, loudness_per_second(os.path.join(self.work, "audio.wav")))
        except Exception as e:  # markers are a bonus, never stop the clipper for them
            log(f"  loudness skipped: {e}")
        lines = mark_lines(lines, abs_start, self.loud, cfg, self.chat, self.rec_wall)
        n_loud = sum("[LOUD" in t for _, _, t in lines)
        n_chat = sum("[CHAT" in t for _, _, t in lines)
        if n_loud or n_chat:
            log(f"  markers: {n_loud} loud moments, {n_chat} chat spikes")

        frames = []
        for k in range(4):
            t = wlen * (k + 0.5) / 4
            p = os.path.join(self.work, f"frame_{k}.jpg")
            subprocess.run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{t:.2f}",
                            "-i", window_ts, "-frames:v", "1", "-vf", "scale=640:-2", p])
            if os.path.exists(p):
                frames.append((t, p))

        already = [(a - abs_start, b - abs_start) for a, b in self.clipped
                   if b > abs_start and a < abs_start + wlen]
        log(f"window {self.t(abs_start)}: asking Claude for the best moments...")
        moments = pick_moments(cfg, lines, frames, already, is_final, wlen, self.work)
        if not moments:
            log("  nothing clip-worthy here.")
        for m in moments:
            a, b = abs_start + m["start"], abs_start + m["end"]
            if self.overlaps(a, b):
                continue
            self.count += 1
            name = f"{self.count:03d}_{slug(m.get('title') or m.get('hook', 'clip'))}"
            log(f"  rendering #{self.count} [{self.t(a)}] score {m.get('score')}: {m.get('hook')}")
            if cfg.get("pick_only"):  # low-res scan: save the pick, render later from a full-quality section
                self.clipped.append((a, b))
                boom = m.get("boom_at")
                pick = dict(m, src_start=a, src_end=b, stream_time=self.t(a),
                            boom_rel=(float(boom) - m["start"]) if isinstance(boom, (int, float)) else None)
                with open(os.path.join(self.dir, f"pick_{self.count:03d}.json"), "w", encoding="utf-8") as f:
                    json.dump(pick, f, indent=2, ensure_ascii=False)
                continue
            try:
                fixed = apply_caption_fixes(words, m.get("caption_fixes"), m["start"], m["end"])
                if m.get("caption_fixes"):
                    log(f"  caption fixes: {m['caption_fixes']}")
                layout = self.choose_layout(window_ts, m)
                m["layout"] = layout[0] if isinstance(layout, tuple) else layout
                path = render_clip(window_ts, m["start"], m["end"], fixed, m.get("hook", ""),
                                   layout[1] if isinstance(layout, tuple) else layout, cfg, self.dir, name)
            except Exception as e:  # keep going on a bad render
                log(f"  render failed: {e}")
                continue
            self.clipped.append((a, b))
            try:  # intro SFX on every clip + background music for funny ones
                boom = m.get("boom_at")
                boom = float(boom) - m["start"] if isinstance(boom, (int, float)) else None
                m["music_track"] = add_extras(path, m.get("music", "none"), cfg, boom_at=boom)
                m["audio_fx"] = True
                m["boom_applied"] = True  # so boom_watch.py never adds a second one
                log(f"  audio: intro sfx + music {m['music_track'] or 'none'}")
            except Exception as e:
                log(f"  audio extras failed: {e}")
            # readable final name, e.g. "Vod 001 - he tried to pet an alligator.mp4"
            # (rendered under a safe name first: ffmpeg's ass filter chokes on spaces and quotes)
            nice = nice_name(self.prefix, self.count, m.get("hook") or m.get("title"))
            try:
                path = rename_clip(path, nice)
            except OSError as e:
                log(f"  rename failed: {e}")
                nice = name
            info = dict(m, stream_time=self.t(a), file=os.path.basename(path), hook_style=cfg["hook"].get("style", "white"))
            with open(os.path.join(self.dir, nice + ".json"), "w", encoding="utf-8") as f:
                json.dump(info, f, indent=2, ensure_ascii=False)
            with open(self.log_md, "a", encoding="utf-8") as f:
                f.write(f"## {os.path.basename(path)}  (score {m.get('score')}, at {self.t(a)})\n"
                        f"- Hook: {m.get('hook')}\n- Title: {m.get('title')}\n"
                        f"- TikTok caption: {m.get('post_caption')}\n- Music: {m.get('music_track') or 'none'}\n- Why: {m.get('why')}\n\n")
            for ext in (".ass", "_hook.png"):
                try:
                    os.remove(os.path.join(self.dir, name + ext))
                except OSError:
                    pass
            log(f"  saved {path}\a")


def fmt(t):
    t = int(t)
    return f"{t // 3600}:{(t % 3600) // 60:02d}:{t % 60:02d}"


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description="Clip a live stream (or a video file) into viral vertical clips.")
    ap.add_argument("url", nargs="?", help="Live stream URL (Twitch, Kick, YouTube live)")
    ap.add_argument("--file", help="Clip a video file instead of a live stream")
    ap.add_argument("--start", type=float, default=0, help="(--file) start at this many seconds")
    ap.add_argument("--ytdlp", action="store_true", help="Record with yt-dlp instead of streamlink")
    ap.add_argument("--keep-recording", action="store_true", help="Keep the raw 30s segments")
    ap.add_argument("--layout", help="Force one layout from config.json for every clip (default: automatic)")
    ap.add_argument("--no-chat", action="store_true", help="Don't read Twitch chat")
    ap.add_argument("--campaign", help="Campaign rules file (e.g. rules.md), appended to Claude's prompt")
    ap.add_argument("--into", help="Resume into an existing clip folder (keeps numbering, skips moments already clipped)")
    ap.add_argument("--time-offset", type=float, default=0, help="Seconds added to shown stream times (resuming a live run)")
    ap.add_argument("--hook-style", help="Hook card look: white (box, default), outline (caps + black outline, viral Speed-page look), tiktok")
    ap.add_argument("--pick-only", action="store_true", help="Only pick moments (pick_NNN.json), don't render; for low-res scans")
    ap.add_argument("--min-score",type=int, help="Override config min_score for this run")
    ap.add_argument("--no-captions",action="store_true", help="Hook card only, no word-by-word captions burned in")
    ap.add_argument("--logo", help="Brand logo image kept on screen for the whole clip (campaign requirement)")
    ap.add_argument("--logo-width", type=int, default=640, help="Logo width in px on the 1080x1920 clip")
    ap.add_argument("--logo-y", default="H-h-330", help="Logo top position (ffmpeg expression)")
    ap.add_argument("--streamer",help="Streamer folder name (default: channel name, or the file name up to the first _)")
    args = ap.parse_args()
    if not args.url and not args.file:
        ap.error("give a stream URL or --file")

    cfg = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))
    if args.campaign:
        cpath = args.campaign if os.path.isabs(args.campaign) else os.path.join(HERE, args.campaign)
        if not os.path.exists(cpath) and os.path.exists(args.campaign):
            cpath = args.campaign
        cfg["campaign_text"] = open(cpath, encoding="utf-8").read()
    if args.hook_style:
        cfg["hook"]["style"] = args.hook_style
    if args.no_captions:
        cfg["no_captions"] = True
    if args.min_score:
        cfg["min_score"] = args.min_score
    if args.pick_only:
        cfg["pick_only"] = True
    if args.logo:
        cfg["logo_overlay"] = {"path": args.logo, "width": args.logo_width, "x": "(W-w)/2", "y": args.logo_y}
    W, STEP = cfg["window_seconds"], cfg["step_seconds"]
    if args.file:
        base = slug(os.path.splitext(os.path.basename(args.file))[0], 40)
        streamer = args.streamer or base.split("_")[0]
        label = base[len(streamer):].strip("_") or "file"
    else:
        streamer = args.streamer or slug(args.url.rstrip("/").split("/")[-1], 30)
        label = "live"
    sess = Session(cfg, slug(streamer, 30), label, args.into, args.time_offset)
    sess.force_layout = args.layout or (cfg.get("force_layout") or {}).get(slug(streamer, 30))
    if sess.force_layout:
        log(f"layout forced to {sess.force_layout}")
    log(f"clips will be saved in {sess.dir}")
    if args.campaign:
        log(f"campaign rules: {args.campaign}")
    load(cfg)  # load Whisper before the stream gets going
    window_ts = os.path.join(sess.work, "window.ts")

    if args.file:
        total = duration(args.file)
        ws = args.start
        while ws < total - 20:
            we = min(ws + W, total)
            final = we >= total
            a, _ = build_window_file(args.file, ws, we, window_ts)
            sess.process(window_ts, a, final)
            ws += STEP
        log(f"done: {sess.count} clips in {sess.dir}")
        shutil.rmtree(sess.work, ignore_errors=True)
        return

    chan = None if args.no_chat else twitch_channel(args.url)
    if chan:
        sess.chat = TwitchChat(chan)
        log(f"reading #{chan} chat for hype spikes")
    rec = Recorder(args.url, os.path.join(sess.work, "segments"), cfg, args.ytdlp)
    sess.rec_wall = time.time()
    log(f"recording {args.url} ... first clips in about {W // 60 + 2} minutes. Ctrl+C to stop.")
    ws = 0.0
    try:
        while True:
            segs = rec.segments()
            have = segs[-1][1] if segs else 0.0
            if have >= ws + W:
                a, _ = build_window_live(segs, ws, ws + W, window_ts)
                sess.process(window_ts, a, False)
                ws += STEP
                if not args.keep_recording:
                    for s, e, f in segs:
                        if e < ws - 5:
                            try:
                                os.remove(f)
                            except OSError:
                                pass
            elif rec.done():
                if segs and have > ws + 20:
                    a, _ = build_window_live(segs, ws, have, window_ts)
                    sess.process(window_ts, a, True)
                log(f"stream ended. {sess.count} clips in {sess.dir}")
                if not args.keep_recording:
                    rec.stop()
                    shutil.rmtree(sess.work, ignore_errors=True)
                break
            else:
                time.sleep(5)
    except KeyboardInterrupt:
        log("stopping...")
    finally:
        rec.stop()


if __name__ == "__main__":
    main()
