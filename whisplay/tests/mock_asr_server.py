#!/usr/bin/env python3
"""Mock of the Nemotron streaming ASR socket for development and tests.

Speaks the same line-delimited JSON protocol as the real service.  A script
file provides utterances in order; each connection that receives *loud*
audio consumes the next utterance, emits progressive lowercase unpunctuated
partials (like real streaming ASR), and returns the punctuated `final` when
the client sends {"finish": true}.  Connections that only ever hear silence
finalize to "".
"""
from __future__ import annotations
import base64
import json
import os
import socket
import struct
import sys
import threading

LOUD_RMS = 300.0


def rms(pcm: bytes) -> float:
    n = len(pcm) // 2
    if not n:
        return 0.0
    samples = struct.unpack_from(f"<{n}h", pcm)
    return (sum(s * s for s in samples) / n) ** 0.5


class Script:
    def __init__(self, utterances):
        self.utterances = utterances
        self.idx = 0
        self.lock = threading.Lock()

    def claim(self):
        with self.lock:
            if self.idx < len(self.utterances):
                u = self.utterances[self.idx]
                self.idx += 1
                return u
        return ""


def handle(conn, script: Script):
    f = conn.makefile("rwb", buffering=0)
    utterance = None
    words_sent = 0
    loud_bytes = 0
    try:
        for raw in f:
            raw = raw.strip()
            if not raw:
                continue
            msg = json.loads(raw.decode())
            if msg.get("finish"):
                final = utterance or ""
                f.write((json.dumps({"ok": True, "final": True, "text": final}) + "\n").encode())
                break
            if "audio_b64" in msg:
                pcm = base64.b64decode(msg["audio_b64"])
                if rms(pcm) < LOUD_RMS:
                    continue
                if utterance is None:
                    utterance = script.claim()
                loud_bytes += len(pcm)
                # one more partial word per ~0.15s of loud audio
                want = loud_bytes // 4800
                words = [w.strip(".,!?").lower() for w in (utterance or "").split()]
                if words and want > words_sent:
                    words_sent = min(len(words), want)
                    partial = " ".join(words[:words_sent])
                    f.write((json.dumps({"ok": True, "final": False, "text": partial}) + "\n").encode())
    except (OSError, json.JSONDecodeError):
        pass
    finally:
        try:
            f.close()
            conn.close()
        except OSError:
            pass


def main():
    sock_path = sys.argv[1]
    script_file = sys.argv[2]
    utterances = json.loads(open(script_file).read())
    script = Script(utterances)
    if os.path.exists(sock_path):
        os.unlink(sock_path)
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(sock_path)
    srv.listen(8)
    print(f"mock-asr listening on {sock_path}", flush=True)
    while True:
        conn, _ = srv.accept()
        threading.Thread(target=handle, args=(conn, script), daemon=True).start()


if __name__ == "__main__":
    main()
