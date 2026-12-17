"""Automatic layout: finds the streamer's face in the clip and picks the framing.

  facecam  - a small face that stays in one spot = a webcam over gameplay.
             Webcam on top, gameplay below (crop box worked out from the face).
  split    - two big faces side by side (Ome.tv / Omegle) = streamer on top, other person below.
  center   - one big face (Just Chatting / IRL) = full-screen vertical crop centred on the face.
  fit      - no stable face = whole frame over a blurred copy.

Uses OpenCV's YuNet face detector (models/yunet.onnx, 0.2 MB). Works on any streamer
without setting anything up. Returns a layout dict that render.py understands.
"""
import os
import shutil
import subprocess

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
MODEL = os.path.join(HERE, "models", "yunet.onnx")
FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
_DETECTOR = None
SAMPLE_W = 1280


def _detector(w, h):
    global _DETECTOR
    import cv2
    if _DETECTOR is None:
        _DETECTOR = cv2.FaceDetectorYN.create(MODEL, "", (w, h), score_threshold=0.6, nms_threshold=0.3)
    _DETECTOR.setInputSize((w, h))
    return _DETECTOR


def _frames(video, t0, t1, n, workdir):
    import cv2
    out = []
    for k in range(n):
        t = t0 + (t1 - t0) * (k + 0.5) / n
        p = os.path.join(workdir, f"face_{k}.jpg")
        subprocess.run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", video,
                        "-frames:v", "1", "-vf", f"scale={SAMPLE_W}:-2", "-q:v", "3", p])
        img = cv2.imread(p) if os.path.exists(p) else None
        if img is not None:
            out.append(img)
        try:
            os.remove(p)
        except OSError:
            pass
    return out


def find_faces(video, t0, t1, workdir, n=10):
    """[(frame_index, cx, cy, w, h, score)] as fractions of the frame."""
    dets = []
    frames = _frames(video, t0, t1, n, workdir)
    for i, img in enumerate(frames):
        h, w = img.shape[:2]
        _, faces = _detector(w, h).detect(img)
        if faces is None:
            continue
        for f in faces:
            x, y, fw, fh, score = f[0], f[1], f[2], f[3], f[-1]
            dets.append((i, (x + fw / 2) / w, (y + fh / 2) / h, fw / w, fh / h, float(score)))
    return dets, len(frames)


def _stable(dets, n_frames, min_share):
    """Faces that sit in the same place in most frames (the streamer's cam, not NPCs)."""
    groups = []
    for d in dets:
        same = [e for e in dets
                if abs(e[1] - d[1]) < 0.6 * d[3] and abs(e[2] - d[2]) < 0.6 * d[4]
                and 0.6 < e[3] / d[3] < 1.6]
        frames_hit = len({e[0] for e in same})
        if frames_hit >= max(2, min_share * n_frames):
            arr = np.array([e[1:5] for e in same])
            med = np.median(arr, axis=0)
            groups.append((frames_hit, float(np.mean([e[5] for e in same])), tuple(med)))
    # de-duplicate groups that describe the same face
    out = []
    for g in sorted(groups, key=lambda g: (-g[0], -g[1])):
        cx, cy, fw, fh = g[2]
        if all(abs(cx - o[2][0]) > 0.5 * fw or abs(cy - o[2][1]) > 0.5 * fh for o in out):
            out.append(g)
    return out


def _clamp_box(x, y, w, h):
    w, h = min(w, 1.0), min(h, 1.0)
    x = min(max(x, 0.0), 1.0 - w)
    y = min(max(y, 0.0), 1.0 - h)
    return [round(float(v), 4) for v in (x, y, w, h)]


def auto_layout(video, t0, t1, cfg, workdir, src_w=1920, src_h=1080):
    """Returns (name, layout_dict)."""
    a = cfg.get("auto", {})
    dets, n = find_faces(video, t0, t1, workdir, a.get("samples", 10))
    faces = _stable(dets, n, a.get("min_share", 0.5)) if n else []
    small = a.get("small_face", 0.085)          # face narrower than this = webcam overlay
    fit = dict(cfg["layouts"].get("fit", {"type": "blurfit", "hook_y": 380, "caption_y": 1400}))
    if not faces:
        return "auto_fit", fit

    big = [f for f in faces if f[2][2] >= small]
    # Ome.tv / Omegle: two big faces in opposite halves
    if len(big) >= 2:
        l, r = sorted(big[:2], key=lambda f: f[2][0])
        if l[2][0] < 0.5 < r[2][0]:
            side = a.get("split_streamer_side", "right")
            top, bot = ([0.5, 0, 0.5, 1], [0, 0, 0.5, 1]) if side == "right" else ([0, 0, 0.5, 1], [0.5, 0, 0.5, 1])
            th = 960
            return "auto_split", {"type": "stack", "top": top, "bottom": bot, "top_height": th,
                                  "hook_y": th - 115, "caption_y": th + 300}

    # A small, fixed face is the streamer's webcam. It always wins over a big face, which during
    # gameplay is usually a game character in a cutscene/close-up (one clip got a full-screen
    # crop of a GTA character because of that).
    cams = [f for f in faces if f[2][2] < small]
    cx, cy, fw, fh = (cams[0] if cams else faces[0])[2]
    if fw >= small:  # one big face and no webcam: just chatting / IRL
        return "auto_center", {"type": "center", "center_x": round(float(cx), 4),
                               "hook_y": 170, "caption_y": 1320}

    # webcam overlay: build a box around the face with the top panel's shape
    th = a.get("cam_height", 760)
    aspect = 1080 / th                                  # width / height of the top panel
    box_w_px = fw * src_w * a.get("cam_zoom", 3.6)       # face width x zoom = shoulders and some room
    box_h_px = box_w_px / aspect
    bw, bh = box_w_px / src_w, box_h_px / src_h
    top = _clamp_box(cx - bw / 2, cy - bh * a.get("face_y", 0.42), bw, bh)
    # gameplay below: skip the side the webcam is on so it doesn't show twice
    cam_cx = top[0] + top[2] / 2
    if cam_cx < 0.35:
        bottom = [0.18, 0, 0.82, 1]
    elif cam_cx > 0.65:
        bottom = [0, 0, 0.82, 1]
    else:
        bottom = [0.09, 0, 0.82, 1]
    return "auto_facecam", {"type": "stack", "top": top, "bottom": bottom, "top_height": th,
                            "hook_y": th - 115, "caption_y": th + 300}
