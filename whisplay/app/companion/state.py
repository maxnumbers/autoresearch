"""Companion lifecycle: XP from spoken words, branching evolution, lock,
retirement, and resurrection.  Persisted as JSON so state survives restarts.
"""
from __future__ import annotations
import datetime as dt
import json
from pathlib import Path

from . import species
from .textproc import norm_words


def _now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


class Companion:
    """The active companion plus the Hall of Memories (past forms)."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.data = {"active": None, "hall": []}
        if self.path.exists():
            try:
                self.data = json.loads(self.path.read_text())
            except (json.JSONDecodeError, OSError):
                pass

    # ------------------------------------------------------------------
    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=1))
        tmp.replace(self.path)

    @property
    def active(self):
        return self.data.get("active")

    def hatch(self, starter_name: str):
        """Adopt a starter (also used after retiring one to the hall)."""
        species.starter(starter_name)  # validate
        self.data["active"] = {
            "starter": starter_name,
            "path": [],                 # affinity chosen at each evolution
            "stage": 0,
            "xp_words": 0,
            "affinity": {a: 0 for a in species.AFFINITIES},   # lifetime
            "window": {a: 0 for a in species.AFFINITIES},     # since last evolution
            "locked": False,
            "born_at": _now(),
        }
        self.save()

    # ------------------------------------------------------------------
    # Growth
    def gain(self, transcript: str) -> dict:
        """Feed a finished session's transcript to the companion."""
        c = self.active
        if not c:
            return {}
        words = norm_words(transcript)
        gains = species.affinity_gains(words)
        c["xp_words"] += len(words)
        for a, n in gains.items():
            c["affinity"][a] += n
            c["window"][a] += n
        self.save()
        return {"words": len(words), "affinity": gains,
                "top": max(gains, key=gains.get) if any(gains.values()) else None}

    def evolution_ready(self) -> bool:
        c = self.active
        return bool(c) and not c["locked"] and c["stage"] < species.MAX_STAGE \
            and c["xp_words"] >= species.STAGE_WORDS[c["stage"] + 1]

    def next_branch(self) -> str:
        """The affinity branch the next evolution would take."""
        c = self.active
        window = c["window"]
        if any(window.values()):
            return max(window, key=window.get)
        return species.starter(c["starter"])[2]

    def evolve(self) -> tuple[str, str]:
        """Evolve now (user-triggered). Returns (old_name, new_name)."""
        c = self.active
        old = self.form_name()
        branch = self.next_branch()
        self._remember(c)  # previous form becomes resurrectable
        c["path"].append(branch)
        c["stage"] += 1
        c["window"] = {a: 0 for a in species.AFFINITIES}
        self.save()
        return old, self.form_name()

    def set_locked(self, locked: bool):
        if self.active:
            self.active["locked"] = locked
            self.save()

    # ------------------------------------------------------------------
    # Hall of Memories: retirement + resurrection
    def _remember(self, c):
        snap = {k: (dict(v) if isinstance(v, dict) else (list(v) if isinstance(v, list) else v))
                for k, v in c.items()}
        snap["remembered_at"] = _now()
        snap["form_name"] = species.form_name(c["starter"], c["path"])
        self.data["hall"].append(snap)
        # Keep the hall from growing without bound; oldest memories fade.
        self.data["hall"] = self.data["hall"][-64:]

    def retire(self):
        """Send the active companion to the hall (before adopting a new egg)."""
        if self.active:
            self._remember(self.active)
            self.data["active"] = None
            self.save()

    def resurrectable(self) -> list[dict]:
        return list(reversed(self.data["hall"]))

    def resurrect(self, starter_name: str | None = None) -> str | None:
        """Bring back the most recent hall form (optionally by starter name).

        The current companion, if any, swaps into the hall so nothing is lost.
        Returns the resurrected form's display name, or None if not found.
        """
        hall = self.data["hall"]
        for i in range(len(hall) - 1, -1, -1):
            if starter_name is None or hall[i]["starter"] == starter_name:
                snap = hall.pop(i)
                if self.active:
                    self._remember(self.active)
                snap.pop("remembered_at", None)
                name = snap.pop("form_name", None)
                self.data["active"] = snap
                self.save()
                return name or species.form_name(snap["starter"], snap["path"])
        return None

    # ------------------------------------------------------------------
    # Views
    def form_name(self) -> str:
        c = self.active
        return species.form_name(c["starter"], c["path"]) if c else "?"

    def form_seed(self) -> int:
        c = self.active
        return species.form_seed(c["starter"], c["path"])

    def form_hue(self) -> float:
        c = self.active
        return species.form_hue(c["starter"], c["path"])

    def form_affinity(self) -> str:
        c = self.active
        return c["path"][-1] if c["path"] else species.starter(c["starter"])[2]

    def level(self) -> int:
        c = self.active
        return 1 + (c["xp_words"] // 150) if c else 0

    def xp_progress(self) -> tuple[int, int]:
        """(words_into_stage, words_needed_for_next) — for the XP bar."""
        c = self.active
        if not c or c["stage"] >= species.MAX_STAGE:
            return (1, 1)
        lo = species.STAGE_WORDS[c["stage"]]
        hi = species.STAGE_WORDS[c["stage"] + 1]
        return (min(c["xp_words"], hi) - lo, hi - lo)

    def summary(self) -> dict:
        c = self.active
        if not c:
            return {}
        top3 = sorted(c["affinity"], key=c["affinity"].get, reverse=True)[:3]
        return {
            "name": self.form_name(),
            "starter": c["starter"],
            "stage": species.STAGE_NAMES[c["stage"]],
            "level": self.level(),
            "xp_words": c["xp_words"],
            "locked": c["locked"],
            "ready": self.evolution_ready(),
            "next_branch": self.next_branch() if c["stage"] < species.MAX_STAGE else None,
            "top_affinities": [(a, c["affinity"][a]) for a in top3],
            "hall_count": len(self.data["hall"]),
        }
