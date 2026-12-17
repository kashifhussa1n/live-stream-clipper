"""Re-render a saved clip from its source video (new layout/hook code, same moment, hook and captions).

  python rerender.py "<clip>.json" --file <source video> [--layout name]

Works for clips cut from a file (VOD): the json's stream_time is the time in that file.
The clip keeps its name; the old .mp4 is replaced.
"""
import argparse
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from clipper import apply_caption_fixes, build_window_file, log  # noqa: E402
from facecam import auto_layout  # noqa: E402
from render import render_clip  # noqa: E402
from transcribe import transcribe, load  # noqa: E402
from audio_fx import add_extras  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("json")
    ap.add_argument("--file", required=True)
    ap.add_argument("--layout")
    ap.add_argument("--recaption", action="store_true", help="large-v3-turbo captions for this clip only, streamer speech only")
    ap.add_argument("--stable-timing", action="store_true", help="stable-ts word timing for captions")
    ap.add_argument("--nixuj-font", action="store_true", help="outline hook in Oswald Bold (the nixuj_playz look)")
    ap.add_argument("--cam-zoom", type=float, help="facecam crop size vs face width (default config auto.cam_zoom, 3.6); bigger = wider, less blurry")
    ap.add_argument("--sharpen", action="store_true", help="sharpen the facecam panel (no AI)")
    ap.add_argument("--upscale", action="store_true", help="AI-upscale the facecam panel (Real-ESRGAN)")
    ap.add_argument("--hook-style", help="white / outline / tiktok (default: the clip's saved hook_style, else config)")
    args = ap.parse_args()
    cfg = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))
    info = json.load(open(args.json, encoding="utf-8"))
    h, m, s = (int(x) for x in info["stream_time"].split(":"))
    a = h * 3600 + m * 60 + s
    dur = float(info["end"]) - float(info["start"])
    shift = a - float(info["start"])              # window time -> file time
    if args.stable_timing:
        cfg["stable_timestamps"] = True
    if args.nixuj_font:
        cfg["hook"].update(outline_font="Oswald-VariableFont_wght.ttf", outline_variation="Bold", outline_size=68, outline_stroke=0.09, outline_max_width=900)
        cfg["caption"].update(font="OswaldClip", bold=False, size=90, outline=6, max_chars=16)
    if args.cam_zoom:
        cfg["auto"]["cam_zoom"] = args.cam_zoom
    if args.sharpen:
        cfg["sharpen_facecam"] = True
    if args.upscale:
        cfg["upscale_facecam"] = True
    style = args.hook_style or info.get("hook_style")
    if style:
        cfg["hook"]["style"] = style
        info["hook_style"] = style
    lead = 20.0  # transcribe with 20 s of context before the clip so Whisper hears whole sentences
    work = os.path.join(cfg["output_dir"], "_temp", "rerender")
    os.makedirs(work, exist_ok=True)
    chunk = os.path.join(work, "chunk.ts")
    ws, _ = build_window_file(args.file, a - lead, a + dur + lead, chunk)
    if args.recaption:
        # accurate speech-only captions: large-v3-turbo on just this clip + game lines dropped
        from recaption import caption_words
        streamer = info.get("streamer") or os.path.basename(os.path.dirname(os.path.dirname(os.path.abspath(args.json))))
        words, dropped = caption_words(chunk, lead, lead + dur, streamer, f"{info.get('hook', '')} / {info.get('why', '')}")
        info["caption_engine"] = "large-v3-turbo + speech-only"
        info["caption_dropped_game_lines"] = dropped
        log(f"captions: {len(words)} words, dropped game lines: {dropped}")
    else:
        load(cfg)
        words, _ = transcribe(chunk, cfg, work)
        fixes = [dict(f, at=float(f.get("at", 0)) + shift - ws) for f in info.get("caption_fixes") or []]
        words = apply_caption_fixes(words, fixes, lead, lead + dur)
    if args.layout:
        name, layout = args.layout, args.layout
    else:
        name, layout = auto_layout(chunk, lead, lead + dur, cfg, work)
    log(f"layout: {name}")
    out_dir = os.path.dirname(os.path.abspath(args.json))
    tmp_name = "rerender_tmp"
    path = render_clip(chunk, lead, lead + dur, words, info.get("hook", ""), layout, cfg, out_dir, tmp_name)
    boom = info.get("boom_at")
    boom = float(boom) - float(info["start"]) if isinstance(boom, (int, float)) else None
    info["music_track"] = add_extras(path, info.get("music", "none"), cfg, info.get("music_track"), boom_at=boom)
    info["boom_applied"] = boom is not None
    info["layout"] = name
    final = os.path.join(out_dir, info["file"])
    os.replace(path, final)
    for ext in (".ass", "_hook.png"):
        try:
            os.remove(os.path.join(out_dir, tmp_name + ext))
        except OSError:
            pass
    with open(args.json, "w", encoding="utf-8") as f:
        json.dump(info, f, indent=2, ensure_ascii=False)
    shutil.rmtree(work, ignore_errors=True)
    log(f"re-rendered {final} (music: {info['music_track'] or 'none'})")


if __name__ == "__main__":
    main()
