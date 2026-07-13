"""Species registry: 16 starter companions, affinities, and branching evolutions.

Every starter's name doubles as its wake word ("wake up" always works too).
Evolution branches are derived from the affinity of the words you actually
speak, so two people raising the same starter end up with different lines.
Form names are generated from starter + branch path, which keeps the full
graph (16 starters x 6 branches x 6 epithets = 576 adult forms) authorable.
"""
from __future__ import annotations
import hashlib

# Six affinities.  Word lists are deliberately everyday vocabulary so normal
# dictation feeds growth.
AFFINITY_WORDS = {
    "spark": {"go", "run", "fast", "move", "jump", "play", "game", "win", "start",
              "push", "quick", "ride", "race", "fire", "energy", "gym", "train",
              "workout", "dance", "fight", "ball", "throw", "kick"},
    "logic": {"code", "computer", "build", "data", "number", "system", "test",
              "machine", "program", "fix", "bug", "server", "app", "model",
              "print", "board", "wire", "battery", "python", "linux", "robot",
              "file", "install", "compile", "circuit"},
    "heart": {"love", "friend", "friends", "feel", "happy", "sad", "thanks",
              "thank", "family", "mom", "dad", "heart", "care", "miss", "hug",
              "kind", "sorry", "sweet", "home", "together", "birthday", "smile"},
    "wild":  {"tree", "trees", "nature", "sun", "rain", "river", "animal", "dog",
              "cat", "bird", "grow", "garden", "plant", "mountain", "ocean",
              "walk", "hike", "wind", "flower", "forest", "moon", "sky", "camp"},
    "dream": {"dream", "story", "imagine", "magic", "star", "stars", "night",
              "wonder", "idea", "ideas", "art", "music", "song", "draw", "paint",
              "write", "book", "movie", "poem", "color", "design", "create"},
    "order": {"plan", "time", "list", "schedule", "work", "task", "tasks",
              "meeting", "remember", "today", "tomorrow", "week", "morning",
              "first", "second", "next", "finish", "deadline", "email", "call",
              "buy", "clean", "check"},
}
AFFINITIES = tuple(AFFINITY_WORDS)

# name, aliases (ASR near-misses), base affinity, hue (0..1), flavor line
STARTERS = [
    ("pip",     ["pips", "pep"],            "logic", 0.55, "the original thought messenger"),
    ("pixel",   ["pixels", "pixie"],        "logic", 0.62, "sees the world one dot at a time"),
    ("gizmo",   ["gizmos"],                 "logic", 0.48, "always tinkering with something"),
    ("mochi",   ["mo chi", "moshi"],        "heart", 0.93, "soft, squishy, endlessly loyal"),
    ("biscuit", ["biscuits"],               "heart", 0.08, "warm as a fresh-baked morning"),
    ("poppy",   ["poppies", "puppy"],       "heart", 0.99, "bounces when you say hello"),
    ("ember",   ["embers", "amber"],        "spark", 0.03, "a coal that refuses to sleep"),
    ("comet",   ["comets", "commit"],       "spark", 0.58, "streaks past before you blink"),
    ("bolt",    ["bolts", "volt"],          "spark", 0.13, "crackles when it gets excited"),
    ("willow",  ["willows", "will oh"],     "wild",  0.33, "patient as an old riverbank"),
    ("fern",    ["ferns", "furn"],          "wild",  0.38, "unfurls a little more each day"),
    ("koda",    ["coda", "kota"],           "wild",  0.28, "a small bear with big plans"),
    ("luna",    ["lunar", "loona"],         "dream", 0.72, "hums lullabies to the stars"),
    ("nimbus",  ["nimbles"],                "dream", 0.60, "a raincloud that dreams in color"),
    ("atlas",   ["at last"],                "order", 0.52, "carries your whole day calmly"),
    ("quill",   ["quills", "quil"],         "order", 0.80, "writes everything down twice"),
]

STAGE_NAMES = ("hatchling", "sprout", "adept", "mythic")
# Cumulative spoken words needed to reach each stage.
STAGE_WORDS = (0, 400, 1600, 4800)
MAX_STAGE = len(STAGE_NAMES) - 1

BRANCH_SUFFIX = {"spark": "dash", "logic": "core", "heart": "bloom",
                 "wild": "fang", "dream": "wisp", "order": "crown"}
EPITHET = {"spark": "Astral", "logic": "Clockwork", "heart": "Radiant",
           "wild": "Primal", "dream": "Lucid", "order": "Sovereign"}

# Hue nudged per branch so evolutions visibly shift color.
BRANCH_HUE_SHIFT = {"spark": 0.05, "logic": -0.06, "heart": 0.12,
                    "wild": -0.12, "dream": 0.18, "order": -0.18}


def starter(name: str):
    for s in STARTERS:
        if s[0] == name:
            return s
    raise KeyError(name)


def starter_names() -> list[str]:
    return [s[0] for s in STARTERS]


def wake_aliases(name: str) -> list[str]:
    return [name] + starter(name)[1]


def form_name(name: str, path: list[str]) -> str:
    """Display name for a form. path = affinity chosen at each evolution."""
    base = name.capitalize()
    if not path:
        return base
    evolved = base + BRANCH_SUFFIX[path[0]]
    if len(path) == 1:
        return evolved
    if len(path) == 2:
        return f"{EPITHET[path[1]]} {evolved}"
    return f"{EPITHET[path[-1]]} {evolved} {'★' * (len(path) - 2)}"


def form_hue(name: str, path: list[str]) -> float:
    hue = starter(name)[3]
    for aff in path:
        hue = (hue + BRANCH_HUE_SHIFT[aff]) % 1.0
    return hue


def form_seed(name: str, path: list[str]) -> int:
    """Deterministic sprite genome seed for a form."""
    key = name + ">" + ">".join(path)
    return int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], "big")


def affinity_gains(words: list[str]) -> dict[str, int]:
    gains = {a: 0 for a in AFFINITIES}
    for w in words:
        for aff, vocab in AFFINITY_WORDS.items():
            if w in vocab:
                gains[aff] += 1
    return gains
