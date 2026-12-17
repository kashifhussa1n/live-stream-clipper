"""Turn a moment into a finished 1080x1920 clip: layout + hook card + captions."""
import os
import shutil
import subprocess

from captions import build_ass
from hook import render_hook

HERE = os.path.dirname(os.path.abspath(__file__))
W, H = 1080, 1920
_ENCODER = None


def ffmpeg_bin():
    return shutil.which("ffmpeg") or "ffmpeg"


def pick_encoder():
    """Use the NVIDIA encoder (RTX cards) when it works, else x264."""
    global _ENCODER
    if _ENCODER:
        return _ENCODER
    test = subprocess.run(
        [ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
         "testsrc=size=256x256:rate=30", "-frames:v", "5", "-c:v", "h264_nvenc", "-f", "null", "-"],
        capture_output=True)
    if test.returncode == 0:
        _ENCODER = ["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "20", "-b:v", "0"]
    else:
        _ENCODER = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20"]
    return _ENCODER


def probe_size(path):
    out = subprocess.run(
        [shutil.which("ffprobe") or "ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height", "-of", "csv=p=0:s=x", path],
        capture_output=True, text=True).stdout.strip().splitlines()
    w, h = out[0].split("x")[:2]
    return int(w), int(h)


def _even(v):
    v = int(round(v))
    return v - (v % 2)


def _box(frac, sw, sh):
    x, y, w, h = frac
    return _even(x * sw), _even(y * sh), _even(w * sw), _even(h * sh)


def _cover(label_in, box, tw, th, sw, sh, label_out):
    """Crop `box` from the source, scale it to fill tw x th, crop the overflow."""
    x, y, w, h = _box(box, sw, sh)
    return (f"[{label_in}]crop={w}:{h}:{x}:{y},"
            f"scale={tw}:{th}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={tw}:{th},setsar=1[{label_out}]")


def layout_filter(layout, sw, sh):
    t = layout["type"]
    if t == "center":
        cw = _even(sh * 9 / 16)
        cx = _even(min(max(layout.get("center_x", 0.5) * sw - cw / 2, 0), sw - cw))
        return (f"[0:v]crop={cw}:{sh}:{cx}:0,scale={W}:{H}:flags=lanczos,setsar=1[base]")
    if t == "stack":
        top_h = _even(layout.get("top_height", 960))
        return ";".join([
            "[0:v]split=2[s1][s2]",
            _cover("s1", layout["top"], W, top_h, sw, sh, "top"),
            _cover("s2", layout["bottom"], W, H - top_h, sw, sh, "bot"),
            "[top][bot]vstack=inputs=2[base]",
        ])
    # blurfit (default)
    return ";".join([
        "[0:v]split=2[b1][f1]",
        f"[b1]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
        f"boxblur=luma_radius=28:luma_power=2,eq=brightness=-0.08,setsar=1[bg]",
        f"[f1]scale={W}:-2:flags=lanczos,setsar=1[fg]",
        "[bg][fg]overlay=(W-w)/2:(H-h)/2[base]",
    ])


UPSCALER = os.path.join(HERE, "tools", "realesrgan", "realesrgan-ncnn-vulkan.exe")


def upscale_top(src, start, end, box, tw, th, sw, sh, work, model="realesr-animevideov3", mix=0.5):
    """Crop the webcam box out of src for [start, end], upscale every frame 4x with Real-ESRGAN
    (GPU), then size it to tw x th. Returns the path of the upscaled panel video."""
    frames, up = os.path.join(work, "in"), os.path.join(work, "out")
    os.makedirs(frames, exist_ok=True)
    os.makedirs(up, exist_ok=True)
    x, y, w, h = _box(box, sw, sh)
    subprocess.run([ffmpeg_bin(), "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{start:.3f}",
                    "-t", f"{end - start:.3f}", "-i", src, "-vf", f"crop={w}:{h}:{x}:{y},fps=30",
                    os.path.join(frames, "%06d.png")], check=True)
    r = subprocess.run([UPSCALER, "-i", frames, "-o", up, "-n", model, "-s", "4", "-f", "png"],
                       capture_output=True, text=True, cwd=os.path.dirname(UPSCALER))
    if r.returncode != 0:
        raise RuntimeError("upscaler failed: " + r.stderr[-800:])
    out = os.path.join(work, "top.mp4")
    fit = f"scale={tw}:{th}:force_original_aspect_ratio=increase:flags=lanczos,crop={tw}:{th},setsar=1"
    # mix the AI frames with a plain stretch of the same frames: keeps most of the sharpness while the
    # original stops the AI from smearing the face when he moves fast
    subprocess.run([ffmpeg_bin(), "-y", "-hide_banner", "-loglevel", "error",
                    "-framerate", "30", "-i", os.path.join(up, "%06d.png"),
                    "-framerate", "30", "-i", os.path.join(frames, "%06d.png"),
                    "-filter_complex", f"[0:v]{fit}[ai];[1:v]{fit}[orig];"
                                       f"[ai][orig]blend=all_mode=normal:all_opacity={mix}[v]",
                    "-map", "[v]", "-c:v", "libx264", "-crf", "14", "-preset", "veryfast", "-pix_fmt", "yuv420p", out],
                   check=True)
    return out


def render_clip(src, start, end, words, hook_text, layout_name, cfg, out_dir, name):
    """words: [{text,start,end}] in SOURCE time. Writes out_dir/name.mp4."""
    os.makedirs(out_dir, exist_ok=True)
    layouts = cfg["layouts"]
    if isinstance(layout_name, dict):  # automatic layout from facecam.py
        layout = layout_name
    else:
        layout = layouts.get(layout_name) or layouts[cfg["default_layout"]]
    sw, sh = probe_size(src)

    no_caps = cfg.get("no_captions")  # hook card only: transcript picks moments, nothing burned in
    if not no_caps:
        rel = [{"text": w["text"], "start": w["start"] - start, "end": w["end"] - start}
               for w in words if w["end"] > start and w["start"] < end]
        ass_path = os.path.join(out_dir, name + ".ass")
        build_ass(rel, ass_path, cfg, layout.get("caption_y", 1400), W, H)

    inputs = ["-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", src]
    graph = [layout_filter(layout, sw, sh)]
    if cfg.get("sharpen_facecam") and not cfg.get("upscale_facecam") and layout["type"] == "stack":
        # no AI: clean the stream's compression blocks, then contrast-adaptive sharpening on the webcam
        top_h = _even(layout.get("top_height", 960))
        graph = [";".join(["[0:v]split=2[s1][s2]",
                           _cover("s1", layout["top"], W, top_h, sw, sh, "top0"),
                           f"[top0]hqdn3d=1.5:1.5:3:3,cas={cfg.get('sharpen_strength', 0.8)}[top]",
                           _cover("s2", layout["bottom"], W, H - top_h, sw, sh, "bot"),
                           "[top][bot]vstack=inputs=2[base]"])]
    if cfg.get("upscale_facecam") and layout["type"] == "stack":
        # AI-upscale the webcam panel (Real-ESRGAN on the GPU) instead of stretching a tiny crop
        top_h = _even(layout.get("top_height", 960))
        top_vid = upscale_top(src, start, end, layout["top"], W, top_h, sw, sh,
                              os.path.join(out_dir, name + "_up"), cfg.get("upscale_model", "realesr-animevideov3"),
                              cfg.get("upscale_mix", 0.5))
        inputs += ["-i", top_vid]
        graph = [";".join([_cover("0:v", layout["bottom"], W, H - top_h, sw, sh, "bot"),
                           f"[1:v]scale={W}:{top_h},setsar=1[top]",
                           "[top][bot]vstack=inputs=2[base]"])]
    last = "base"
    if hook_text:
        hook_png = os.path.join(out_dir, name + "_hook.png")
        render_hook(hook_text, hook_png, cfg)
        k = len([x for x in inputs if x == "-i"])  # index the hook image will get
        inputs += ["-i", hook_png]
        secs = cfg["hook"].get("seconds", 0)
        enable = f":enable='lt(t,{secs})'" if secs else ""
        graph.append(f"[base][{k}:v]overlay=0:{layout.get('hook_y', 120)}{enable}[hooked]")
        last = "hooked"

    logo = cfg.get("logo_overlay")  # {"path", "width", "x", "y"}: brand logo on screen for the whole clip
    if logo:
        k = len([x for x in inputs if x == "-i"])
        inputs += ["-i", os.path.abspath(logo["path"])]
        graph.append(f"[{k}:v]scale={logo.get('width', 600)}:-1[lg];"
                     f"[{last}][lg]overlay={logo.get('x', '(W-w)/2')}:{logo.get('y', 'H-h-300')}[logoed]")
        last = "logoed"

    if no_caps:
        graph.append(f"[{last}]null[v]")
        out_file = name + ".mp4"
        cmd = [ffmpeg_bin(), "-y", "-hide_banner", "-loglevel", "error", *inputs,
               "-filter_complex", ";".join(graph), "-map", "[v]", "-map", "0:a?",
               *pick_encoder(), "-pix_fmt", "yuv420p", "-r", "30",
               *(["-af", "loudnorm=I=-14:TP=-1.5:LRA=11"] if cfg.get("loudnorm", True) else []),
               "-ar", "48000", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", out_file]
        cmd = [os.path.abspath(c) if (c == src or c.endswith("_hook.png")) else c for c in cmd]
        r = subprocess.run(cmd, cwd=out_dir, capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(f"ffmpeg failed for {name}:\n{r.stderr[-2000:]}")
        return os.path.join(out_dir, out_file)

    # libass paths: run inside out_dir, refer to files relatively (avoids Windows C:\ escaping).
    try:
        fonts_rel = os.path.relpath(os.path.join(HERE, "fonts"), out_dir).replace("\\", "/")
    except ValueError:  # output on a different drive than the project
        local = os.path.join(out_dir, "fonts")
        if not os.path.isdir(local):
            shutil.copytree(os.path.join(HERE, "fonts"), local)
        fonts_rel = "fonts"
    graph.append(f"[{last}]ass={name}.ass:fontsdir={fonts_rel}[v]")

    out_file = name + ".mp4"
    cmd = [ffmpeg_bin(), "-y", "-hide_banner", "-loglevel", "error", *inputs,
           "-filter_complex", ";".join(graph), "-map", "[v]", "-map", "0:a?",
           *pick_encoder(), "-pix_fmt", "yuv420p", "-r", "30",
           *(["-af", "loudnorm=I=-14:TP=-1.5:LRA=11"] if cfg.get("loudnorm", True) else []),
           "-ar", "48000", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", out_file]
    # make input paths absolute because we change cwd
    cmd = [os.path.abspath(c) if (c == src or c.endswith("_hook.png")) else c for c in cmd]
    r = subprocess.run(cmd, cwd=out_dir, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg failed for {name}:\n{r.stderr[-2000:]}")
    return os.path.join(out_dir, out_file)
