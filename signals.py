"""Extra hints for Claude: where the streamer got LOUD and where Twitch CHAT went off.

Transcript lines get markers like
  [LOUD +9dB] [CHAT x4] bro WHAT is he doing
so Claude can spot screams, hype and big reactions that the words alone don't show.
"""
import datetime as dt
import socket
import threading
import time
import wave

import numpy as np


# ------------------------------------------------------------------ loudness
def loudness_per_second(wav_path):
    """dB (RMS) for every second of a 16-bit mono wav."""
    with wave.open(wav_path, "rb") as w:
        rate = w.getframerate()
        raw = w.readframes(w.getnframes())
    x = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    n = len(x) // rate
    if n == 0:
        return np.zeros(0)
    x = x[: n * rate].reshape(n, rate)
    rms = np.sqrt(np.mean(x * x, axis=1)) + 1e-6
    return 20 * np.log10(rms)


class LoudHistory:
    """Keeps loudness for the whole stream so 'loud' is judged against the last 2 minutes."""

    def __init__(self):
        self.db = {}  # absolute second -> dB

    def add(self, abs_start, per_sec):
        base = int(round(abs_start))
        for i, v in enumerate(per_sec):
            self.db[base + i] = float(v)

    def jump(self, a, b, lookback=120):
        """How many dB the loudest second in [a, b) is above the median of the 2 minutes before."""
        a, b = int(a), max(int(a) + 1, int(np.ceil(b)))
        seg = [self.db[t] for t in range(a, b) if t in self.db]
        prev = [self.db[t] for t in range(a - lookback, a) if t in self.db]
        if not seg or len(prev) < 20:
            prev = [self.db[t] for t in range(a - lookback, a + lookback) if t in self.db]
        if not seg or len(prev) < 20:
            return 0.0
        return max(seg) - float(np.median(prev))


# ------------------------------------------------------------------ Twitch chat
class TwitchChat:
    """Reads a Twitch channel's chat anonymously (no login, no key) and counts messages per second."""

    def __init__(self, channel):
        self.channel = channel.lower().lstrip("#")
        self.times = []          # wall-clock time of every message
        self.ok = False
        self._stop = False
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while not self._stop:
            try:
                s = socket.create_connection(("irc.chat.twitch.tv", 6667), timeout=30)
                s.sendall(b"NICK justinfan%d\r\n" % (int(time.time()) % 90000 + 10000))
                s.sendall(f"JOIN #{self.channel}\r\n".encode())
                self.ok = True
                buf = b""
                while not self._stop:
                    data = s.recv(65536)
                    if not data:
                        break
                    buf += data
                    *lines, buf = buf.split(b"\r\n")
                    now = time.time()
                    for line in lines:
                        if line.startswith(b"PING"):
                            s.sendall(b"PONG :tmi.twitch.tv\r\n")
                        elif b" PRIVMSG #" in line:
                            self.times.append(now)
            except OSError:
                self.ok = False
                time.sleep(10)

    def stop(self):
        self._stop = True

    def ratio(self, wall_a, wall_b, lag=8, lookback=600):
        """How many times faster chat moved in [a, b+lag] than its usual pace (5-second buckets)."""
        t = np.array(self.times)
        if len(t) < 30:
            return 0.0
        hist = t[(t >= wall_a - lookback) & (t < wall_b + lag)]
        if len(hist) < 30:
            return 0.0
        edges = np.arange(wall_a - lookback, wall_b + lag + 5, 5)
        counts, _ = np.histogram(hist, bins=edges)
        base = float(np.median(counts[counts > 0])) if np.any(counts > 0) else 0
        k0 = int((wall_a - (wall_a - lookback)) // 5)
        peak = counts[k0:].max() if len(counts[k0:]) else 0
        return peak / base if base else 0.0


def twitch_channel(url):
    if url and "twitch.tv/" in url:
        name = url.split("twitch.tv/")[1].split("/")[0].split("?")[0]
        if name and name != "videos":
            return name
    return None


# ------------------------------------------------------------------ markers
def mark_lines(lines, abs_start, loud, cfg, chat=None, rec_wall_start=None):
    """Adds [LOUD +NdB] / [CHAT xN] in front of transcript lines. lines: [(s, e, text)] window time."""
    out = []
    for s, e, text in lines:
        tags = []
        j = loud.jump(abs_start + s, abs_start + e) if loud else 0
        if j >= cfg.get("loud_db", 6):
            tags.append(f"[LOUD +{j:.0f}dB]")
        if chat is not None and rec_wall_start is not None:
            r = chat.ratio(rec_wall_start + abs_start + s, rec_wall_start + abs_start + e)
            if r >= cfg.get("chat_ratio", 2.5):
                tags.append(f"[CHAT x{r:.0f}]")
        out.append((s, e, (" ".join(tags) + " " if tags else "") + text))
    return out
