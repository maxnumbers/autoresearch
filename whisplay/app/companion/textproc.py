"""Text utilities: normalization, phrase spotting, commands, and punctuation tidy.

The ASR produces its best punctuation on *finalized* segments, so the app
commits text at natural pauses.  These helpers clean each committed segment
and join them so the running transcript reads as real sentences instead of
one run-on stream.
"""
from __future__ import annotations
import re

_WORD_RE = re.compile(r"[a-z0-9']+")
_TERMINALS = ".!?…"


def norm_words(text: str) -> list[str]:
    return _WORD_RE.findall((text or "").lower())


def normalize(text: str) -> str:
    return " ".join(norm_words(text))


def contains_phrase(text: str, phrase: str) -> bool:
    return find_phrase(text, phrase) is not None


def find_phrase(text: str, phrase: str):
    """Locate `phrase` (word sequence, punctuation-insensitive) inside `text`.

    Returns the character offset in the ORIGINAL text where the phrase begins,
    or None.  Used to cut "stop stop" out of a transcript cleanly.
    """
    want = norm_words(phrase)
    if not want:
        return None
    tokens = [(m.group(0).lower(), m.start()) for m in _WORD_RE.finditer((text or "").lower())]
    for i in range(len(tokens) - len(want) + 1):
        if all(tokens[i + j][0] == want[j] for j in range(len(want))):
            return tokens[i][1]
    return None


class PhraseSpotter:
    """Matches any of a set of phrases against streaming partial text."""

    def __init__(self, phrases: dict[str, list[str]]):
        # phrases: label -> list of surface forms
        self.table = [(label, norm_words(p)) for label, forms in phrases.items() for p in forms if norm_words(p)]

    def spot(self, text: str):
        words = norm_words(text)
        for label, want in self.table:
            n = len(want)
            for i in range(len(words) - n + 1):
                if words[i:i + n] == want:
                    return label
        return None


def clean_segment(text: str) -> str:
    text = re.sub(r"\s+", " ", (text or "").strip())
    text = re.sub(r"\s+([.,!?;:])", r"\1", text)
    return text


class TranscriptBuilder:
    """Joins pause-finalized segments into a well-punctuated transcript.

    add() returns the exact string appended, so type-mode can forward that
    same string over BLE and the typed text always matches the saved note.
    """

    def __init__(self):
        self.text = ""
        self._sentence_open = False

    def add(self, segment: str, long_pause: bool = True) -> str:
        seg = clean_segment(segment)
        if not seg:
            return ""
        if not self._sentence_open and seg[0].isalpha():
            seg = seg[0].upper() + seg[1:]
        if seg[-1] in _TERMINALS:
            self._sentence_open = False
        elif long_pause:
            # A clear pause with no ASR punctuation: close the sentence
            # ourselves rather than letting it run on.
            if seg[-1] in ",;:":
                seg = seg[:-1]
            seg += "."
            self._sentence_open = False
        else:
            self._sentence_open = seg[-1] not in _TERMINALS
        out = seg if not self.text else " " + seg
        self.text += out
        return out


# ---------------------------------------------------------------------------
# Voice commands (heard right after the wake word)
# ---------------------------------------------------------------------------
COMMANDS = {
    "type": ["type", "keyboard", "dictate", "dictation", "typing"],
    "note": ["note", "notes", "journal", "memo", "voice note"],
    "status": ["status", "stats", "check in", "how are you"],
    "evolve": ["evolve", "evolution", "evolve now"],
    "stay": ["stay", "stay with me", "lock form", "stay like this"],
    "free": ["free", "unlock", "unlock form", "grow again"],
    "sleep": ["sleep", "never mind", "nevermind", "go back to sleep", "go to sleep"],
    "resurrect": ["resurrect", "come back", "return to me"],
    "new_egg": ["new egg", "new friend", "new companion"],
}


def parse_command(text: str):
    """Return (command, remainder_words) if the utterance begins with a command."""
    words = norm_words(text)
    if not words:
        return None, []
    for cmd, forms in COMMANDS.items():
        for form in forms:
            want = norm_words(form)
            if words[: len(want)] == want:
                return cmd, words[len(want):]
    return None, words
