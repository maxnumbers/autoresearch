"""SQLite session/note storage (schema-compatible with the original app)."""
from __future__ import annotations
import datetime as dt
import sqlite3
from pathlib import Path


class Store:
    def __init__(self, path, notes_dir):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.notes_dir = Path(notes_dir)
        self.notes_dir.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(self.path), isolation_level=None)
        self.db.execute("CREATE TABLE IF NOT EXISTS sessions(id INTEGER PRIMARY KEY, started_at TEXT, mode TEXT, duration_s REAL, transcript TEXT, words INTEGER, chars INTEGER, typed_time_saved_s REAL, status TEXT)")
        self.db.execute("CREATE TABLE IF NOT EXISTS notes(id INTEGER PRIMARY KEY, session_id INTEGER, created_at TEXT, title TEXT, body TEXT, path TEXT)")

    def save_session(self, mode, started, duration_s, transcript, status="ok"):
        words = len((transcript or "").split())
        chars = len(transcript or "")
        typed_s = words / 40 * 60  # conservative 40 wpm typing estimate
        saved = max(0.0, typed_s - duration_s)
        cur = self.db.execute(
            "INSERT INTO sessions(started_at,mode,duration_s,transcript,words,chars,typed_time_saved_s,status) VALUES(?,?,?,?,?,?,?,?)",
            (started, mode, duration_s, transcript, words, chars, saved, status))
        return cur.lastrowid, {"words": words, "chars": chars, "typed_s": typed_s, "saved_s": saved}

    def save_note(self, session_id, body):
        now = dt.datetime.now().astimezone()
        stamp = now.strftime("%Y-%m-%d %H:%M:%S %z")
        title = "Voice note " + now.strftime("%Y-%m-%d %H%M%S")
        md = f"---\ncreated: {stamp}\nsource: whisplay-companion\nsession_id: {session_id}\n---\n\n# {title}\n\n{body.strip()}\n\n"
        path = self.notes_dir / (now.strftime("%Y-%m-%d_%H%M%S") + "_voice-note.md")
        path.write_text(md)
        self.db.execute("INSERT INTO notes(session_id,created_at,title,body,path) VALUES(?,?,?,?,?)",
                        (session_id, stamp, title, body, str(path)))
        return str(path)
