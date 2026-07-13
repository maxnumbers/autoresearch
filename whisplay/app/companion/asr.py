"""Client for the Nemotron streaming ASR unix socket.

Protocol (unchanged from the existing service):
  -> {"stream": true, "id": ..., "sample_rate": 16000}\n
  -> {"audio_b64": ...}\n            (repeat)
  -> {"finish": true, "reason": ...}\n  then shutdown(WR)
  <- {"ok": ..., "text": ..., "final": bool}\n  (partials, then one final)

The app opens one SegmentStream per spoken phrase: partials paint the LCD
live (streaming feel), and the *final* — which carries the ASR's best,
bulk-quality punctuation — is what actually gets committed/typed.  A new
segment opens immediately after, and audio captured in between is buffered
by the caller, so there is no dead air.
"""
from __future__ import annotations
import base64
import json
import os
import socket
import time


class StreamReader:
    def __init__(self, sock):
        self.sock = sock
        self.buf = bytearray()
        sock.setblocking(False)

    def read(self):
        while True:
            try:
                chunk = self.sock.recv(65536)
            except (BlockingIOError, TimeoutError):
                break
            except OSError:
                break
            if not chunk:
                break
            self.buf.extend(chunk)
        out = []
        while True:
            try:
                idx = self.buf.index(10)
            except ValueError:
                break
            raw = bytes(self.buf[:idx])
            del self.buf[:idx + 1]
            if raw:
                out.append(json.loads(raw.decode()))
        return out


def wait_for_socket(path: str, timeout_s: float, on_wait=None) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if os.path.exists(path):
            try:
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s.settimeout(1.0)
                s.connect(path)
                s.close()
                return
            except OSError:
                pass
        if on_wait:
            on_wait()
        time.sleep(0.5)
    raise TimeoutError(f"ASR socket not ready: {path}")


class SegmentStream:
    """One live transcription segment (open -> feed -> finish -> final)."""

    def __init__(self, path: str, req_id: str, timeout: float = 90.0):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(timeout)
        self.sock.connect(path)
        self.f = self.sock.makefile("rwb", buffering=0)
        self.reader = StreamReader(self.sock)
        self.f.write((json.dumps({"stream": True, "id": req_id,
                                  "sample_rate": 16000}) + "\n").encode())
        self.partial = ""
        self.final = None       # str once the final arrives
        self.finishing = False
        self.error = None

    def fileno(self) -> int:
        return self.sock.fileno()

    def feed(self, pcm: bytes):
        if pcm and not self.finishing:
            self.f.write((json.dumps({"audio_b64": base64.b64encode(pcm).decode()}) + "\n").encode())

    def poll(self) -> bool:
        """Drain events; returns True if the partial text changed."""
        changed = False
        for ev in self.reader.read():
            if not ev.get("ok", True):
                self.error = ev.get("error", "ASR stream error")
                self.final = self.final or ""
                continue
            txt = (ev.get("text") or "").strip()
            if ev.get("final"):
                self.final = txt
            elif txt and txt != self.partial:
                self.partial = txt
                changed = True
        return changed

    def finish(self, reason: str = "pause"):
        if self.finishing:
            return
        self.finishing = True
        try:
            self.f.write((json.dumps({"finish": True, "reason": reason}) + "\n").encode())
            self.sock.shutdown(socket.SHUT_WR)
        except OSError as e:
            self.error = str(e)
            self.final = self.final or self.partial

    def wait_final(self, timeout_s: float = 6.0) -> str:
        """Block (briefly) for the final; falls back to the last partial."""
        deadline = time.monotonic() + timeout_s
        while self.final is None and time.monotonic() < deadline:
            self.poll()
            if self.final is None:
                time.sleep(0.03)
        if self.final is None:
            self.final = self.partial
        return self.final

    def close(self):
        for obj in (self.f, self.sock):
            try:
                obj.close()
            except OSError:
                pass
