---
name: stream-clipper
description: Clips Twitch, Kick and YouTube streams into 9:16 TikTok, Shorts and Reels clips while the stream is still live, or from a VOD or recorded file. Finds the facecam automatically, flags loud moments and chat spikes, has Claude pick moments and write hooks, and renders a hook card, animated captions and normalized volume. Use for "clip this stream", "start clipping <streamer>", "clip this video", or "rate this clip".
---

# Stream Clipper

All commands run from this folder. `PY` is the user's Python 3.10+. First run: `PY -m pip install -r requirements.txt`, and check that `ffmpeg` and `claude` are on PATH.

## Run it
| What | Command |
|---|---|
| Clip a live stream | `PY clipper.py <stream url>` (long running: start it in the background and check its output) |
| Stream that streamlink can't open | add `--ytdlp` |
| Clip a recorded file | `PY clipper.py --file <path> [--start seconds]` |
| Check a layout | `PY preview.py <video> --at <seconds>`, then look at `previews/` |
| Extra rules for every pick | `--campaign rules.md` (any markdown file, appended to the prompt) |

## How it works
1. Records the stream in 30-second segments.
2. Every 3 minutes Whisper transcribes the last 4.5 minutes. `signals.py` marks loud moments and chat spikes.
3. `claude -p` reads the transcript and frames, using `prompt.md` and `taste.md`, and returns the moments, hooks, titles and caption fixes.
4. `facecam.py` picks the layout, `render.py` renders 1080x1920 with hook card and captions.
5. Clips land in `output_dir` from `config.json`, each with a .json and listed in `clips.md`.

## Working with the user
- Read `taste.md` before judging clips. When the user rates a clip, add it there with their reason.
- Prefer fewer, better clips (`min_score` 80+).
- After changing a layout, run preview.py and look at the image before saying it is fixed.
- Config changes take effect when the clipper restarts.
