"""Tests for the Orange Pi Zero 3W adaptations: runtime patcher and DTS."""
import importlib.util
from pathlib import Path

SETUP = Path(__file__).resolve().parents[1] / "setup"

spec = importlib.util.spec_from_file_location(
    "patch_opi", SETUP / "patch_pisugar_opi_zero3w.py")
patch_opi = importlib.util.module_from_spec(spec)
spec.loader.exec_module(patch_opi)

# Mirrors the anchor structure of upstream PiSugar runtime/whisplay.py
# (verified against the real file at commit time).
FIXTURE = '''\
def _detect_platform():
    try:
        with open("/proc/device-tree/model", "r") as f:
            model = f.read().strip('\\0').strip()
            if "Raspberry" in model:
                return "rpi", model
            elif "Radxa" in model:
                return "radxa", model
    except Exception:
        pass
    try:
        with open("/proc/device-tree/compatible", "r") as f:
            compat = f.read()
            if "radxa" in compat.lower():
                parts = compat.split('\\0')
                return "radxa", parts[0] if parts else "Unknown Radxa"
    except Exception:
        pass
    return "unknown", "Unknown"


RADXA_CUBIE_A7Z_PIN_MAP = {
    3: (0, 311),
}


def _detect_radxa_board():
    return "zero3w"


class WhisplayLCD:
    def __init__(self):
        self.platform = PLATFORM
        if self.platform == "rpi":
            self._pin_map = _build_rpi_pin_map()
            self._spi_bus = 0
        elif self.platform == "radxa":
            self._radxa_board = _detect_radxa_board()
            self._pin_map = RADXA_CUBIE_A7Z_PIN_MAP
            self._spi_bus = 1
        else:
            raise RuntimeError(
                f"Unsupported platform: {self.platform}\\n"
                "Install python3-libgpiod: sudo apt install python3-libgpiod"
            )
'''


def test_patch_inserts_opi_support_and_compiles():
    patched = patch_opi.patch_text(FIXTURE)
    assert "OPI_ZERO3W_PIN_MAP" in patched
    assert 'elif "orange" in model.lower():' in patched
    assert 'elif self.platform == "opi":' in patched
    # the new branch must come before the unsupported-platform raise
    assert patched.index('elif self.platform == "opi":') < patched.index("Unsupported platform")
    compile(patched, "<fixture>", "exec")  # still valid python


def test_patch_is_idempotent():
    patched = patch_opi.patch_text(FIXTURE)
    assert patch_opi.patch_text(patched) == patched


def test_pin_map_matches_known_working_lcd_pins():
    """DC/RST/backlight/button lines must equal the values the LCD app
    already uses successfully on this board (PB1/PB4/PE11/PB0)."""
    patched = patch_opi.patch_text(FIXTURE)
    ns = {}
    start = patched.index("OPI_ZERO3W_PIN_MAP")
    end = patched.index("}", start) + 1
    exec("OPI_ZERO3W_PIN_MAP" + patched[start + len("OPI_ZERO3W_PIN_MAP"):end], ns)
    m = ns["OPI_ZERO3W_PIN_MAP"]
    assert m[13] == (0, 33)    # DC  = PB1
    assert m[7] == (0, 36)     # RST = PB4
    assert m[15] == (0, 139)   # backlight = PE11
    assert m[11] == (0, 32)    # button = PB0
    assert m[12] == (0, 37)    # I2S BCLK = PB5
    assert m[35] == (0, 38)    # I2S LRCK = PB6
    assert m[16] == (1, 2) and m[18] == (1, 3)  # LED blue/green on gpiochip1 (PL)
    assert len(m) == 28        # every non-power header pin mapped


def test_opi_dts_avoids_lcd_reset_pin():
    dts = (SETUP / "wm8960-opi-zero3w.dts").read_text()
    body = "\n".join(l for l in dts.splitlines() if not l.strip().startswith(("*", "/*")))
    assert '"PB4"' not in body, "PB4 is the HAT LCD reset on this board"
    assert "&twi0" in body and "&twi7" not in body
    for pin in ("PB5", "PB6", "PB7", "PB8"):
        assert f'"{pin}"' in body
    assert "wm8960-mclk" in body and "24000000" in body
    assert "wlf,shared-lrclk" in body
