"""Ask Claude (through the Claude Code CLI, so it runs on your Claude Pro login) to pick moments."""
import json
import os
import re
import shutil
import subprocess
import time

HERE = os.path.dirname(os.path.abspath(__file__))


def claude_bin():
    exe = shutil.which("claude") or shutil.which("claude.cmd")
    if not exe:
        raise SystemExit("Can't find the `claude` command. Install Claude Code and log in first (see README).")
    return exe


def _transcript_text(lines):
    return "\n".join(f"[{s:7.1f} - {e:7.1f}] {t}" for s, e, t in lines)


def build_prompt(cfg, lines, frames, already, is_final, window_len):
    tpl = open(os.path.join(HERE, "prompt.md"), encoding="utf-8").read()
    if cfg.get("layout_mode", "auto") == "auto":
        layouts = '- auto: the framing is chosen automatically from the video (facecam found by face detection). Put "auto".'
    else:
        layouts = "\n".join(f"- {k}: {v.get('description', v['type'])}" for k, v in cfg["layouts"].items())
    frames_txt = "\n".join(f"- {os.path.basename(p)} (at {t:.0f}s)" for t, p in frames) or "(none)"
    already_txt = ", ".join(f"{a:.0f}-{b:.0f}s" for a, b in already) or "none"
    tail = "" if is_final else (
        f"This excerpt is still live and continues after {window_len:.0f}s. Skip any moment whose payoff "
        f"happens after {window_len - 25:.0f}s: it will be in the next excerpt.")
    taste_path = os.path.join(HERE, "taste.md")
    taste = open(taste_path, encoding="utf-8").read().strip() if os.path.exists(taste_path) else "(none yet)"
    vals = {"taste": taste,
        "window_minutes": f"{window_len / 60:.1f}", "frames": frames_txt, "layouts": layouts,
        "already": already_txt, "tail_rule": tail, "clip_min": cfg["clip_min_seconds"],
        "clip_max": cfg["clip_max_seconds"], "min_score": cfg["min_score"],
        "transcript": _transcript_text(lines),
    }
    for k, v in vals.items():
        tpl = tpl.replace("{" + k + "}", str(v))
    if cfg.get("campaign_text"):
        tpl += ("\n\n## CAMPAIGN RULES (paid campaign: these are mandatory and override anything above)\n"
                + cfg["campaign_text"].strip()
                + "\n\nReply with ONLY the JSON described in Output above.\n")
    return tpl


def _extract_json(text):
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return {"moments": []}
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return {"moments": []}


def pick_moments(cfg, lines, frames, already, is_final, window_len, workdir):
    if not lines:
        return []
    prompt = build_prompt(cfg, lines, frames, already, is_final, window_len)
    cmd = [claude_bin(), "-p", "--output-format", "json", "--allowedTools", "Read"]
    if cfg.get("claude_model"):
        cmd += ["--model", cfg["claude_model"]]
    # On a usage/rate limit (429), wait and retry instead of skipping the window. A live
    # recording keeps going meanwhile, so the clipper just falls behind and catches up later.
    wait = int(cfg.get("rate_limit_wait_seconds", 300))
    for attempt in range(int(cfg.get("rate_limit_retries", 48))):
        r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8",
                           cwd=workdir, timeout=600)
        out = (r.stderr or "") + (r.stdout or "")
        limited = '"api_error_status":429' in out or "rate_limit" in out
        if r.returncode == 0 and not limited:
            break
        if limited:
            m = re.search(r"resets? [^\"\\]{3,40}", out)
            print(f"[claude] usage limit hit{' (' + m.group(0) + ')' if m else ''}; "
                  f"retrying this window in {wait // 60} min", flush=True)
            time.sleep(wait)
            continue
        print("[claude] error:", out[-800:])
        return []
    else:
        print("[claude] still rate-limited after all retries; skipping this window", flush=True)
        return []
    try:
        outer = json.loads(r.stdout)
        text = outer.get("result", "")
    except json.JSONDecodeError:
        text = r.stdout
    try:  # last prompt + answer, for debugging "nothing clip-worthy" runs
        with open(os.path.join(workdir, "brain_last.txt"), "a", encoding="utf-8") as f:
            f.write(prompt[-6000:] + "\n\n===== ANSWER =====\n" + text)
    except OSError:
        pass
    moments = _extract_json(text).get("moments", [])
    good = []
    for m in moments:
        try:
            s, e = float(m["start"]), float(m["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if e - s < cfg["clip_min_seconds"] * 0.8 or e - s > cfg["clip_max_seconds"] * 1.2:
            continue
        if float(m.get("score", 0)) < cfg["min_score"]:
            print(f"  (turned down, score {m.get('score')}: {m.get('hook', '')})", flush=True)
            continue
        m["start"], m["end"] = max(0.0, s), min(e, window_len)
        good.append(m)
    return sorted(good, key=lambda m: -float(m.get("score", 0)))
