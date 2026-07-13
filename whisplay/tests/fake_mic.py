#!/usr/bin/env python3
"""Fake `arecord`: writes 16kHz S16_LE mono PCM to stdout in real time.

Usage: fake_mic.py speak:1.5 silence:1.0 speak:2.0 silence:30
"speak" chunks are loud pseudo-noise, "silence" is near-zero.  Runs the
pattern once, then emits silence forever (like a quiet room).
"""
from __future__ import annotations
import random
import struct
import sys
import time

RATE = 16000
CHUNK = 1600  # 0.1s


def emit(seconds: float, loud: bool):
    rng = random.Random(1234)
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        amp = 3000 if loud else 40
        pcm = struct.pack(f"<{CHUNK}h", *(rng.randint(-amp, amp) for _ in range(CHUNK)))
        sys.stdout.buffer.write(pcm)
        sys.stdout.buffer.flush()
        time.sleep(CHUNK / RATE)


def main():
    for arg in sys.argv[1:]:
        kind, dur = arg.split(":")
        emit(float(dur), kind == "speak")
    while True:
        emit(3600, False)


if __name__ == "__main__":
    try:
        main()
    except (BrokenPipeError, KeyboardInterrupt):
        pass
