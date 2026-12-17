# Live Stream Clipper

Paste a Twitch, Kick or YouTube live link. Claude watches the stream **while it is still live** and hands you finished vertical clips with hooks and captions, usually 3 to 6 minutes after the moment happens.

## See what you get

<img src="media/demo.gif" width="270" alt="A clip made by the Live Stream Clipper">

## What's inside
- Clips while the stream is running, or from a VOD or recorded file
- Moments picked by Claude from the transcript, frames, loud reactions and chat spikes
- Automatic facecam detection and 9:16 layout
- Hook text, animated word-by-word captions, title and post caption
- A `taste.md` file so it learns what you like

## What it runs on
- Python 3.10+
- Whisper for transcription (NVIDIA GPU recommended)
- FFmpeg, streamlink and yt-dlp for recording and rendering
- Claude Code (`claude -p`) for picking moments, so no separate API key

## How to use it

1. Download this repo (**Code > Download ZIP**, or `git clone`).
2. Open the folder in [Claude Code](https://claude.com/claude-code), or copy it into `.claude/skills/live-stream-clipper/` in your own project.
3. Run the setup:
```bash
pip install -r requirements.txt
python clipper.py https://www.twitch.tv/<streamer>
```
4. Ask Claude something like:
> Start clipping https://www.twitch.tv/<streamer>

It's a whole kit and not a single prompt file: the code, rules and lessons ship together, so your Claude starts from a pipeline that has already made videos.

## License

Code and docs are [MIT](LICENSE). Sample media, reference frames and third-party assets belong to their respective owners and are not covered by it.
