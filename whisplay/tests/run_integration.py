#!/usr/bin/env python3
"""End-to-end smoke test: real app loop against the mock ASR + fake mic.

Verifies the segmented-streaming design: partials stream live, text commits
at pauses with the final's punctuation, the stop phrase ends a session and
is stripped from the note, and sessions feed companion XP.
"""
from __future__ import annotations
import json
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP = HERE.parent / "app" / "whisplay_companion.py"


def main():
    work = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/tmp/companion-int")
    work.mkdir(parents=True, exist_ok=True)
    sock = str(work / "asr.sock")
    script = work / "utterances.json"
    script.write_text(json.dumps([
        "Hello there, this is a test.",
        "It keeps punctuation nicely.",
        "Remember the milk, stop stop.",
    ]))

    asr = subprocess.Popen([sys.executable, str(HERE / "mock_asr_server.py"), sock, str(script)])
    time.sleep(0.5)
    mic = f"{sys.executable} {HERE / 'fake_mic.py'} silence:0.3 speak:1.8 silence:1.5 speak:1.8 silence:9 speak:2.2 silence:60"
    try:
        proc = subprocess.run(
            [sys.executable, "-u", str(APP),
             "--mock-lcd", "--no-ble", "--no-button-enabled",
             "--stream-socket", sock,
             "--arecord-cmd", mic,
             "--workdir", str(work), "--db", str(work / "usage.sqlite3"),
             "--notes-dir", str(work / "notes"),
             "--pause-s", "0.8", "--session-idle-end-s", "5", "--final-wait-s", "3",
             "--script", "adopt:ember,type,note,status"],
            cwd=str(APP.parent), capture_output=True, text=True, timeout=120)
    finally:
        asr.terminate()
    print(proc.stdout)
    print(proc.stderr, file=sys.stderr)
    assert proc.returncode == 0, f"app exited {proc.returncode}"

    db = sqlite3.connect(str(work / "usage.sqlite3"))
    rows = db.execute("SELECT mode, transcript FROM sessions ORDER BY id").fetchall()
    print("sessions:", rows)
    assert len(rows) == 2, rows
    assert rows[0] == ("type", "Hello there, this is a test. It keeps punctuation nicely."), rows[0]
    assert rows[1] == ("note", "Remember the milk."), rows[1]

    notes = list((work / "notes").glob("*.md"))
    assert len(notes) == 1 and "Remember the milk." in notes[0].read_text()

    comp = json.loads((work / "companion.json").read_text())
    assert comp["active"]["starter"] == "ember"
    assert comp["active"]["xp_words"] == 13, comp["active"]["xp_words"]

    assert "event=session_saved" in proc.stdout
    assert 'stop_phrase=true' in proc.stdout.replace("True", "true"), "stop phrase should end the note"
    print("INTEGRATION OK")


if __name__ == "__main__":
    main()
