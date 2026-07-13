#!/usr/bin/env python3
"""Render every UI screen and a starter/evolution sprite sheet to PNGs."""
from __future__ import annotations
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from PIL import Image

from companion import species, sprites
from companion.state import Companion
from companion.ui import UI, PAL


def main():
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("previews")
    out.mkdir(parents=True, exist_ok=True)
    ui = UI(None)

    comp = Companion(out / "_state.json")
    comp.hatch("ember")
    comp.gain(" ".join(["run fast play game code build"] * 60))  # 360 words

    def save(name):
        ui.last_img.save(out / f"{name}.png")

    ui.boot(); save("00_boot")
    ui.adopt("mochi", 3, 16, 1); save("01_adopt")
    ui.idle(comp, 2, ready=False, meter=1); save("02_idle_sleep")
    ui.listening(comp, 1, meter=3); save("03_listening")
    ui.session(comp, "type", "Hello there, this is a test. It keeps punctuation nicely.",
               "and the next words show up live", 4, 2); save("04_session_type")
    ui.session(comp, "note", "Remember to water the ferns tomorrow morning.",
               "", 0, 1); save("05_session_note")
    ui.summary(comp, "note", {"words": 42, "saved_s": 51},
               {"top": "wild", "affinity": {"wild": 4}}, ready=False); save("06_summary")
    comp.gain(" ".join(["run"] * 100))  # push past 400 -> ready
    ui.status(comp); save("07_status")
    ui.idle(comp, 1, ready=True, meter=0); save("08_idle_evo_ready")
    ui.error("ASR socket not ready: /tmp/asr.sock"); save("09_error")

    # Sprite sheet: all 16 starters (top) + two contrasting evolution lines.
    cell = 88
    sheet = Image.new("RGB", (cell * 8, cell * 3 + 20), PAL["bg"])
    for i, (name, _a, aff, hue, _f) in enumerate(species.STARTERS):
        spr = sprites.render_form(species.form_seed(name, []), hue, 0, aff,
                                  "idle", 0, scale=4, plan=name)
        sheet.paste(spr, ((i % 8) * cell + 4, (i // 8) * cell + 4), spr)
    line = [("ember", []), ("ember", ["spark"]), ("ember", ["spark", "dream"]),
            ("ember", ["spark", "dream", "order"]),
            ("mochi", []), ("mochi", ["heart"]), ("mochi", ["heart", "wild"]),
            ("mochi", ["heart", "wild", "logic"])]
    for i, (name, path) in enumerate(line):
        spr = sprites.render_form(species.form_seed(name, path), species.form_hue(name, path),
                                  len(path), path[-1] if path else species.starter(name)[2],
                                  "idle", 0, scale=4, plan=name)
        sheet.paste(spr, ((i % 8) * cell + 4, 2 * cell + 12), spr)
    sheet.save(out / "10_sprite_sheet.png")
    print(f"previews written to {out}")


if __name__ == "__main__":
    main()
