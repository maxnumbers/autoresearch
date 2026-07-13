"""Unit tests for the companion's pure logic (no hardware, no sockets)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from companion import species, sprites
from companion.audio import PreRoll, rms
from companion.state import Companion
from companion.textproc import (PhraseSpotter, TranscriptBuilder, clean_segment,
                                find_phrase, parse_command)


# ---------------------------------------------------------------- textproc
def test_transcript_builder_punctuation():
    b = TranscriptBuilder()
    assert b.add("hello there, this is a test.") == "Hello there, this is a test."
    # joining space is part of the appended string so BLE typing stays exact
    assert b.add("it keeps punctuation nicely") == " It keeps punctuation nicely."
    assert b.text == "Hello there, this is a test. It keeps punctuation nicely."


def test_transcript_builder_short_pause_joins_sentence():
    b = TranscriptBuilder()
    b.add("so I was thinking", long_pause=False)
    b.add("about the garden.", long_pause=True)
    assert b.text == "So I was thinking about the garden."


def test_transcript_builder_strips_dangling_comma():
    b = TranscriptBuilder()
    assert b.add("remember the milk,") == "Remember the milk."


def test_find_phrase_cuts_original_text():
    text = "Remember the milk, stop stop."
    cut = find_phrase(text, "stop stop")
    assert text[:cut].strip() == "Remember the milk,"
    assert find_phrase("nothing to see", "stop stop") is None
    # single "stop" must NOT match
    assert find_phrase("stop the car", "stop stop") is None


def test_phrase_spotter_wake_words():
    sp = PhraseSpotter({"wake": ["wake up", "ember", "amber"]})
    assert sp.spot("hey wake up please") == "wake"
    assert sp.spot("i saw amber light") == "wake"  # alias hits — idle-only matching
    assert sp.spot("nothing here") is None


def test_parse_command():
    assert parse_command("type")[0] == "type"
    assert parse_command("Note.")[0] == "note"
    assert parse_command("go back to sleep")[0] == "sleep"
    assert parse_command("resurrect luna") == ("resurrect", ["luna"])
    cmd, rest = parse_command("okay so about tomorrow")
    assert cmd is None and rest[0] == "okay"


def test_clean_segment():
    assert clean_segment("  hello   world , yes  ") == "hello world, yes"


# ---------------------------------------------------------------- species
def test_sixteen_distinct_starters():
    names = species.starter_names()
    assert len(names) >= 16
    assert len(set(names)) == len(names)


def test_branching_form_names_and_seeds_differ():
    n1 = species.form_name("ember", ["spark"])
    n2 = species.form_name("ember", ["logic"])
    assert n1 == "Emberdash" and n2 == "Embercore"
    assert species.form_seed("ember", ["spark"]) != species.form_seed("ember", ["logic"])
    assert species.form_name("ember", ["spark", "dream"]) == "Lucid Emberdash"
    # deterministic
    assert species.form_seed("pip", []) == species.form_seed("pip", [])


def test_affinity_gains():
    g = species.affinity_gains(["love", "friend", "code", "banana"])
    assert g["heart"] == 2 and g["logic"] == 1 and g["wild"] == 0


# ---------------------------------------------------------------- state
def test_lifecycle_evolve_lock_resurrect(tmp_path):
    c = Companion(tmp_path / "c.json")
    c.hatch("ember")
    assert c.form_name() == "Ember"
    assert not c.evolution_ready()

    # Speak 500 words of sparky text -> ready to evolve on the spark branch.
    c.gain(" ".join(["run fast game play"] * 125))
    assert c.active["xp_words"] == 500
    assert c.evolution_ready()
    assert c.next_branch() == "spark"

    # Lock blocks evolution; unlock restores it.
    c.set_locked(True)
    assert not c.evolution_ready()
    c.set_locked(False)
    assert c.evolution_ready()

    old, new = c.evolve()
    assert (old, new) == ("Ember", "Emberdash")
    assert c.active["stage"] == 1
    assert len(c.data["hall"]) == 1  # pre-evolution form remembered

    # Retire and adopt someone new, then resurrect Ember's line.
    c.retire()
    c.hatch("luna")
    assert c.form_name() == "Luna"
    revived = c.resurrect("ember")
    assert revived == "Emberdash"
    assert c.form_name() == "Emberdash"
    assert c.active["stage"] == 1
    # Luna went to the hall instead of being lost.
    assert any(h["starter"] == "luna" for h in c.data["hall"])


def test_state_persists(tmp_path):
    c = Companion(tmp_path / "c.json")
    c.hatch("quill")
    c.gain("plan the meeting today")
    c2 = Companion(tmp_path / "c.json")
    assert c2.active["starter"] == "quill"
    assert c2.active["xp_words"] == 4


def test_xp_progress_and_summary(tmp_path):
    c = Companion(tmp_path / "c.json")
    c.hatch("mochi")
    c.gain(" ".join(["love"] * 100))
    cur, need = c.xp_progress()
    assert (cur, need) == (100, 400)
    s = c.summary()
    assert s["name"] == "Mochi" and s["top_affinities"][0][0] == "heart"


# ---------------------------------------------------------------- sprites
def test_sprites_render_all_starters_and_states():
    assert set(species.starter_names()) == set(sprites.BODY_PLANS), \
        "every starter needs a hand-authored body plan"
    for name, _aliases, aff, hue, _flavor in species.STARTERS:
        seed = species.form_seed(name, [])
        for state in ("idle", "sleep", "listen", "happy", "think", "err"):
            img = sprites.render_form(seed, hue, 0, aff, state, frame=0, scale=4, plan=name)
            assert img.size == (80, 80)
            assert any(px[3] for px in img.getdata())  # something visible


def test_sprites_deterministic_and_stage_growth():
    seed = species.form_seed("koda", [])
    a = sprites.render_form(seed, 0.3, 0, "wild", "idle", 0, 4, plan="koda")
    b = sprites.render_form(seed, 0.3, 0, "wild", "idle", 0, 4, plan="koda")
    assert list(a.getdata()) == list(b.getdata())
    # Growing up adds visible anatomy (feet, tail, wings, horns, halo).
    big = sprites.render_form(seed, 0.3, 3, "wild", "idle", 0, 4, plan="koda")
    assert sum(1 for px in big.getdata() if px[3]) > sum(1 for px in a.getdata() if px[3])


def test_sprites_starters_visually_distinct():
    seen = set()
    for name, _aliases, aff, _hue, _flavor in species.STARTERS:
        # Same hue for everyone: distinctness must come from the body plan.
        img = sprites.render_form(0, 0.5, 0, aff, "idle", 0, 2, plan=name)
        sig = tuple(1 if px[3] else 0 for px in img.getdata())
        assert sig not in seen, f"{name} silhouette duplicates another starter"
        seen.add(sig)


# ---------------------------------------------------------------- audio
def test_rms_and_preroll():
    import struct
    loud = struct.pack("<1600h", *([3000, -3000] * 800))
    quiet = struct.pack("<1600h", *([10, -10] * 800))
    assert rms(loud) > 1000 > rms(quiet)
    pr = PreRoll(seconds=0.1)  # 3200 bytes
    for _ in range(5):
        pr.add(b"x" * 1600)
    assert pr.size <= 3200
    assert pr.drain() and pr.size == 0
