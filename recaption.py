"""Accurate, speech-only captions for one clip.

1. faster-whisper large-v3-turbo transcribes just the clip's audio (built-in speech detection,
   15 s chunks). Much better words and timing than the small.en window transcript under loud
   game audio ("bird" -> "bro", "now" -> "no", missing lines, captions ~1 s early).
2. A short text-only Claude call marks which lines are the streamer talking and which are in-game
   characters. The game already shows its own subtitles, so game lines get no captions
   (speech only).

Returns words [{text, start, end}] in the same clock as the clip's source (window time).
"""
import json
import os
import re
import shutil
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
_MODEL = None


def _model():
    global _MODEL
    if _MODEL is None:
        import torch  # its CUDA/cuDNN DLLs are what ctranslate2 needs on Windows
        lib = os.path.join(os.path.dirname(torch.__file__), "lib")
        os.add_dll_directory(lib)
        os.environ["PATH"] = lib + os.pathsep + os.environ["PATH"]
        from faster_whisper import WhisperModel
        _MODEL = WhisperModel("large-v3-turbo", device="cuda", compute_type="int8_float16")
    return _MODEL


def _audio(src, a, b):
    import numpy as np
    raw = subprocess.run([shutil.which("ffmpeg") or "ffmpeg", "-hide_banner", "-loglevel", "error",
                          "-ss", f"{max(a, 0):.3f}", "-i", src, "-t", f"{b - max(a, 0):.3f}", "-vn",
                          "-ac", "1", "-ar", "16000", "-f", "s16le", "-"], capture_output=True).stdout
    return np.frombuffer(raw, np.int16).astype(np.float32) / 32768


def transcribe_clip(src, start, end, pad=1.0):
    """Lines [(start, end, text, words)] for src[start-pad, end+pad], times in src's clock."""
    a = max(0.0, start - pad)
    segs, _ = _model().transcribe(
        _audio(src, a, end + pad), language="en", word_timestamps=True, vad_filter=True,
        vad_parameters=dict(min_silence_duration_ms=300, threshold=0.3), chunk_length=15,
        condition_on_previous_text=False, no_speech_threshold=None, log_prob_threshold=None,
        initial_prompt="bro, deadass, chat, GTA 6, W, L, NPC")
    lines = []
    for s in segs:
        words = [{"text": w.word.strip(), "start": w.start + a, "end": w.end + a}
                 for w in (s.words or []) if w.word.strip()]
        # split into sentences (end punctuation or a pause): one segment can hold a game line AND
        # the streamer's reply, and the speaker check works per line
        cur = []
        for i, w in enumerate(words):
            cur.append(w)
            nxt = words[i + 1] if i + 1 < len(words) else None
            if nxt is None or w["text"][-1:] in ".?!" or nxt["start"] - w["end"] > 0.6:
                lines.append((cur[0]["start"], cur[-1]["end"], " ".join(x["text"] for x in cur), cur))
                cur = []
    return lines


def streamer_lines(lines, streamer, context=""):
    """Indexes of lines spoken by the streamer (Claude, text only). On any failure keep all lines."""
    if not lines:
        return set()
    listing = "\n".join(f"{i}: [{l[0]:.1f}s] {l[2]}" for i, l in enumerate(lines))
    prompt = (
        f"This is the speech transcript of a short clip from {streamer}'s livestream playing a video game.\n"
        f"Clip context: {context}\n"
        "Some lines are the streamer talking into his mic (reactions, comments to chat, swearing, 'bro'), "
        "others are in-game characters / cutscene / NPC dialogue (scripted lines, the game shows these as "
        "on-screen subtitles). A line where the streamer reads a game line out loud or repeats it counts as "
        "the streamer.\n\n"
        f"{listing}\n\n"
        'Reply with ONLY JSON: {"streamer": [indexes of the streamer\'s lines]}')
    exe = shutil.which("claude") or shutil.which("claude.cmd")
    try:
        r = subprocess.run([exe, "-p", "--output-format", "json"], input=prompt, capture_output=True,
                           text=True, encoding="utf-8", timeout=180)
        text = json.loads(r.stdout).get("result", "")
        m = re.search(r"\{.*\}", text, re.S)
        keep = set(int(i) for i in json.loads(m.group(0))["streamer"])
        return {i for i in keep if 0 <= i < len(lines)}
    except Exception as e:  # noqa: BLE001 - never lose captions because the classifier failed
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "recaption_errors.log"), "a", encoding="utf-8") as f:
            f.write(f"{type(e).__name__}: {e}\nstdout: {(locals().get('r').stdout if locals().get('r') else '')[:500]}\n"
                    f"stderr: {(locals().get('r').stderr if locals().get('r') else '')[:500]}\n---\n")
        return set(range(len(lines)))


def caption_words(src, start, end, streamer="the streamer", context=""):
    """Speech-only caption words for src[start, end] (src clock). Also returns the dropped lines."""
    lines = transcribe_clip(src, start, end)
    keep = streamer_lines(lines, streamer, context)
    words = [w for i, l in enumerate(lines) if i in keep for w in l[3]]
    dropped = [l[2] for i, l in enumerate(lines) if i not in keep]
    return words, dropped
