#!/usr/bin/env python3
"""Add Orange Pi Zero 3W (Allwinner A733) support to PiSugar's Whisplay
runtime (runtime/whisplay.py), so whisplay-daemon and its settings pages
run on this board.

Upstream's runtime only knows Raspberry Pi and Radxa boards and raises
"Unsupported platform" on an Orange Pi.  This patches, idempotently:
  1. an OPI_ZERO3W_PIN_MAP (physical pin -> (gpiochip, line)),
  2. Orange Pi detection in _detect_platform(),
  3. an SPI/pin-map branch in the hardware class __init__.

Pin map derived from the Orange Pi Zero 3W v1.2 header pinout with the
A733's gpiochip layout (chip0 = PA0..PK, chip1 = PL/PM), and verified
against the pins the LCD/button are already known to use on this board
(DC=PB1/33, RST=PB4/36, backlight=PE11/139, button=PB0/32, SPI3).

Usage: patch_pisugar_opi_zero3w.py /path/to/PiSugar-Whisplay/runtime/whisplay.py
"""
from __future__ import annotations
import py_compile
import shutil
import sys
from pathlib import Path

MARK = "OPI_ZERO3W_PIN_MAP"

PIN_MAP_BLOCK = '''

# Based on Allwinner A733 Orange Pi Zero 3W (v1.2 header)
# gpiochip0 (PA=0-31, PB=32-63, PC=64-95, PD=96-127, PE=128-159, ...)
# gpiochip1 (PL=0-31, PM=32-63)
OPI_ZERO3W_PIN_MAP = {
    3: (0, 35),    5: (0, 34),    7: (0, 36),    8: (0, 41),
    10: (0, 42),   11: (0, 32),   12: (0, 37),   13: (0, 33),
    15: (0, 139),  16: (1, 2),    18: (1, 3),    19: (0, 130),
    21: (0, 131),  22: (0, 96),   23: (0, 129),  24: (0, 128),
    26: (0, 132),  27: (1, 5),    28: (1, 4),    29: (0, 140),
    31: (0, 141),  32: (0, 97),   33: (0, 99),   35: (0, 38),
    36: (0, 98),   37: (0, 100),  38: (0, 40),   40: (0, 39),
}
'''

# anchor -> insertion (inserted AFTER the anchor)
MODEL_ANCHOR = '''            elif "Radxa" in model:
                return "radxa", model'''
MODEL_INSERT = '''
            elif "orange" in model.lower():
                return "opi", model'''

COMPAT_ANCHOR = '''        with open("/proc/device-tree/compatible", "r") as f:
            compat = f.read()'''
COMPAT_INSERT = '''
            if "orangepi" in compat.lower() or "orange-pi" in compat.lower():
                parts = compat.split('\\0')
                return "opi", parts[0] if parts else "OrangePi"'''

INIT_ANCHOR = '''        else:
            raise RuntimeError(
                f"Unsupported platform: {self.platform}\\n"'''
INIT_INSERT = '''        elif self.platform == "opi":
            # Orange Pi Zero 3W (Allwinner A733) — same SoC family as the
            # Cubie A7Z, different header routing.  LCD on SPI3 CS0.
            self._pin_map = OPI_ZERO3W_PIN_MAP
            self._spi_bus = 3
            self._spi_cs = 0
            self._spi_speed = 48_000_000
'''

MAP_ANCHOR = "def _detect_radxa_board():"


def patch_text(text: str) -> str:
    if MARK in text:
        return text  # already patched
    missing = [name for name, anchor in
               [("radxa-model branch", MODEL_ANCHOR),
                ("compatible fallback", COMPAT_ANCHOR),
                ("unsupported-platform raise", INIT_ANCHOR),
                ("pin-map section", MAP_ANCHOR)]
               if anchor not in text]
    if missing:
        raise SystemExit(
            "upstream whisplay.py layout changed; could not find: "
            + ", ".join(missing)
            + "\nPatch it manually using the blocks in this script.")
    text = text.replace(MODEL_ANCHOR, MODEL_ANCHOR + MODEL_INSERT, 1)
    text = text.replace(COMPAT_ANCHOR, COMPAT_ANCHOR + COMPAT_INSERT, 1)
    text = text.replace(MAP_ANCHOR, PIN_MAP_BLOCK + "\n\n" + MAP_ANCHOR, 1)
    text = text.replace(INIT_ANCHOR, INIT_INSERT + INIT_ANCHOR, 1)
    return text


def main():
    if len(sys.argv) != 2:
        print(__doc__)
        return 1
    target = Path(sys.argv[1])
    original = target.read_text()
    patched = patch_text(original)
    if patched == original:
        print(f"{target}: already patched")
        return 0
    backup = target.with_suffix(".py.pre-opi.bak")
    shutil.copy(target, backup)
    target.write_text(patched)
    try:
        py_compile.compile(str(target), doraise=True)
    except py_compile.PyCompileError as e:
        shutil.copy(backup, target)
        raise SystemExit(f"patched file failed to compile; reverted.\n{e}")
    print(f"{target}: Orange Pi Zero 3W support added (backup: {backup})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
