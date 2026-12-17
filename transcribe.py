"""Whisper with word timestamps. Loads the model once and uses the GPU if torch has CUDA."""
import os
import shutil
import subprocess

_MODEL = None
_DEVICE = None


def load(cfg):
    global _MODEL, _DEVICE
    if _MODEL is None:
        import torch
        import whisper
        _DEVICE = "cuda" if torch.cuda.is_available() else "cpu"
        print(f"[whisper] loading {cfg['whisper_model']} on {_DEVICE.upper()}"
              + ("" if _DEVICE == "cuda" else "  (slow! install CUDA torch, see README)"))
        _MODEL = whisper.load_model(cfg["whisper_model"], device=_DEVICE)
    return _MODEL


def extract_audio(video, wav):
    subprocess.run([shutil.which("ffmpeg") or "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                    "-i", video, "-vn", "-ac", "1", "-ar", "16000", wav], check=True)


_PHANTOMS = {"thanks bro", "thank you", "thanks", "thanks for watching", "thank you for watching",
             "bye", "you", "okay", "subscribe", "please subscribe"}


def _phantom(seg):
    """Whisper invents short phrases ("Thanks bro.", "Thank you.") over music, game audio or silence."""
    text = seg.get("text", "").strip()
    norm = "".join(c for c in text.lower() if c.isalnum() or c == " ").strip()
    dur = seg.get("end", 0) - seg.get("start", 0)
    n = len(norm.split())
    if seg.get("no_speech_prob", 0) > 0.6 and seg.get("avg_logprob", 0) < -0.8:
        return True
    if norm in _PHANTOMS and (dur > 2.5 or seg.get("no_speech_prob", 0) > 0.3):
        return True
    if n and n <= 3 and dur / n > 2.5:  # 1-3 words stretched over many seconds
        return True
    return False


def transcribe(video, cfg, workdir):
    """Returns (words, lines). Times are seconds from the start of `video`."""
    model = load(cfg)
    wav = os.path.join(workdir, "audio.wav")
    extract_audio(video, wav)
    if cfg.get("stable_timestamps"):
        # stable-ts re-checks every word's start/end against the actual audio; plain Whisper tends to
        # put words up to ~1 s early after silences or under game audio (captions ran ahead of speech)
        import stable_whisper
        if not getattr(model, "_stable", False):
            stable_whisper.modify_model(model)
            model._stable = True
        res = model.transcribe(
            wav, language=cfg.get("language", "en"), initial_prompt=cfg.get("vocab") or None,
            condition_on_previous_text=False, fp16=(_DEVICE == "cuda"), regroup=False,
            verbose=None).to_dict()
    else:
        res = model.transcribe(
            wav, language=cfg.get("language", "en"), word_timestamps=True,
            initial_prompt=cfg.get("vocab") or None, condition_on_previous_text=False,
            hallucination_silence_threshold=2.0, fp16=(_DEVICE == "cuda"))
    words, lines = [], []
    for seg in res.get("segments", []):
        if _phantom(seg):
            continue
        lines.append((seg["start"], seg["end"], seg["text"].strip()))
        for w in seg.get("words", []):
            t = w["word"].strip()
            if t:
                words.append({"text": t, "start": float(w["start"]), "end": float(w["end"])})
    return words, lines
