"""Preview every layout on a real frame so you can check the crop boxes and caption look.

  python preview.py stream.ts --at 600

Writes previews/<layout>.jpg. If a facecam box is off, change its numbers in config.json
(x, y, width, height as fractions of the frame: 0.5 = half) and run this again.
"""
import argparse
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from render import render_clip, ffmpeg_bin  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("video")
ap.add_argument("--at", type=float, default=60, help="seconds into the video")
ap.add_argument("--hook", default="He did not expect chat to do this")
args = ap.parse_args()

cfg = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))
out = os.path.join(HERE, "previews")
words, t = [], args.at
for w in "no way bro what is he DOING right now".split():
    words.append({"text": w, "start": t, "end": t + 0.3})
    t += 0.35
for name in cfg["layouts"]:
    clip = render_clip(os.path.abspath(args.video), args.at, args.at + 3, words, args.hook,
                       name, cfg, out, "preview_" + name)
    jpg = os.path.join(out, name + ".jpg")
    subprocess.run([ffmpeg_bin(), "-y", "-hide_banner", "-loglevel", "error", "-ss", "1.2", "-i", clip,
                    "-frames:v", "1", jpg])
    for ext in (".mp4", ".ass", "_hook.png"):
        try:
            os.remove(os.path.join(out, "preview_" + name + ext))
        except OSError:
            pass
    print("wrote", jpg)
