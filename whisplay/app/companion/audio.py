"""Microphone capture and speech gating.

The mic stays open for the whole app lifetime (wake word needs always-on
audio).  A small RMS-based gate decides when speech starts/stops; pauses are
what trigger segment finalization — that is where the ASR's good punctuation
comes from.  A pre-roll ring buffer means the first syllable of "wake up"
is never lost.
"""
from __future__ import annotations
import os
import re
import shlex
import struct
import subprocess
import time
from collections import deque
from pathlib import Path

SAMPLE_RATE = 16000
BYTES_PER_S = SAMPLE_RATE * 2  # S16_LE mono


def resolve_device(device: str, asound_conf: str = "/etc/asound.conf") -> str:
    """Resolve --device auto to something that actually exists on this board.

    Preference order: the shared `whisplay_in` PCM published by
    setup_audio.sh (dsnoop — lets the app and the ASR service capture at
    the same time), else the first capture card ALSA reports, else
    "default".  An explicit device string passes through untouched.
    """
    if device != "auto":
        return device
    try:
        if "whisplay_in" in Path(asound_conf).read_text():
            return "whisplay_in"
    except OSError:
        pass
    try:
        out = subprocess.run(["arecord", "-l"], capture_output=True, text=True,
                             timeout=5).stdout
        m = re.search(r"^card (\d+):", out, re.M)
        if m:
            return f"plughw:{m.group(1)},0"
    except (OSError, subprocess.SubprocessError):
        pass
    return "default"


def rms(pcm: bytes) -> float:
    if len(pcm) < 2:
        return 0.0
    n = len(pcm) // 2
    step = max(1, n // 400)  # subsample: plenty for a gate, cheap on the A733
    samples = struct.unpack_from(f"<{n}h", pcm)
    total = 0
    count = 0
    for i in range(0, n, step):
        total += samples[i] * samples[i]
        count += 1
    return (total / max(1, count)) ** 0.5


class Mic:
    """Long-lived arecord subprocess with non-blocking reads and auto-restart."""

    def __init__(self, device: str, arecord_cmd: str = ""):
        self.device = resolve_device(device)
        self.custom_cmd = arecord_cmd
        self.proc = None
        self.start()

    def _cmd(self):
        if self.custom_cmd:
            return shlex.split(self.custom_cmd)
        return ["arecord", "-q", "-D", self.device, "-f", "S16_LE",
                "-r", str(SAMPLE_RATE), "-c", "1", "-t", "raw"]

    def start(self):
        self.proc = subprocess.Popen(self._cmd(), stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL)
        os.set_blocking(self.proc.stdout.fileno(), False)

    def fileno(self) -> int:
        return self.proc.stdout.fileno()

    def read(self, max_bytes: int = 6400) -> bytes:
        if self.proc.poll() is not None:
            time.sleep(0.2)
            self.start()
            return b""
        try:
            return os.read(self.proc.stdout.fileno(), max_bytes) or b""
        except BlockingIOError:
            return b""

    def close(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.proc.kill()


class SpeechGate:
    """Tracks whether someone is speaking, based on chunk RMS."""

    def __init__(self, threshold: float = 500.0, hang_s: float = 0.35):
        self.threshold = threshold
        self.hang_s = hang_s
        self.last_voice = 0.0
        self.level = 0.0

    def update(self, pcm: bytes, now: float) -> bool:
        """Feed a chunk; returns True if this chunk contains speech energy."""
        self.level = rms(pcm)
        if self.level >= self.threshold:
            self.last_voice = now
            return True
        return False

    def speaking(self, now: float) -> bool:
        return (now - self.last_voice) <= self.hang_s

    def silence_for(self, now: float) -> float:
        return now - self.last_voice

    def meter(self) -> int:
        """0..5 bars for the UI level meter."""
        if self.level <= 0:
            return 0
        x = self.level / (self.threshold * 3)
        return max(0, min(5, int(x * 5 + 0.5)))


class PreRoll:
    """Ring buffer holding the last ~seconds of audio for wake-word pre-roll."""

    def __init__(self, seconds: float = 0.6):
        self.buf: deque[bytes] = deque()
        self.max_bytes = int(seconds * BYTES_PER_S)
        self.size = 0

    def add(self, pcm: bytes):
        self.buf.append(pcm)
        self.size += len(pcm)
        while self.size > self.max_bytes and self.buf:
            self.size -= len(self.buf.popleft())

    def drain(self) -> bytes:
        out = b"".join(self.buf)
        self.buf.clear()
        self.size = 0
        return out
