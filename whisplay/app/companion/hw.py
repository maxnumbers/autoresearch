"""Whisplay HAT hardware: ST7789 LCD over SPI and the (optional) button.

gpiod/spidev only exist on the device; imports are guarded so the whole app
runs on a dev machine with --mock-lcd --no-button.
"""
from __future__ import annotations
import time

try:
    import gpiod
    import spidev
    HAVE_HW = True
except ImportError:  # dev machine / CI
    HAVE_HW = False

W, H = 240, 280


class LCD:
    def __init__(self, chip_name, dc_line, rst_line, led_line, spi_bus, spi_dev, speed):
        self.chip = gpiod.Chip(chip_name)
        self.dc = self._out(dc_line, 0, "companion-dc")
        self.rst = self._out(rst_line, 1, "companion-rst")
        self.led = self._out(led_line, 0, "companion-led")  # active-low backlight ON
        self.spi = spidev.SpiDev()
        self.spi.open(spi_bus, spi_dev)
        self.spi.mode = 0
        self.spi.max_speed_hz = speed
        self.spi.bits_per_word = 8
        self.init()

    def _out(self, line, val, name):
        l = self.chip.get_line(line)
        l.request(consumer=name, type=gpiod.LINE_REQ_DIR_OUT, default_vals=[val])
        return l

    def write(self, data):
        b = bytes(data)
        for i in range(0, len(b), 4096):
            self.spi.writebytes(list(b[i:i + 4096]))

    def cmd(self, c, data=b""):
        self.dc.set_value(0)
        self.write([c])
        if data:
            self.dc.set_value(1)
            self.write(data)

    def init(self):
        self.led.set_value(0)
        self.rst.set_value(1); time.sleep(.10)
        self.rst.set_value(0); time.sleep(.10)
        self.rst.set_value(1); time.sleep(.12)
        self.cmd(0x11); time.sleep(.12)
        self.cmd(0x36, [0xC0]); self.cmd(0x3A, [0x05])
        self.cmd(0xB2, [0x0C, 0x0C, 0x00, 0x33, 0x33]); self.cmd(0xB7, [0x35])
        self.cmd(0xBB, [0x32]); self.cmd(0xC2, [0x01]); self.cmd(0xC3, [0x15])
        self.cmd(0xC4, [0x20]); self.cmd(0xC6, [0x0F]); self.cmd(0xD0, [0xA4, 0xA1])
        self.cmd(0xE0, [0xD0, 0x08, 0x0E, 0x09, 0x09, 0x05, 0x31, 0x33, 0x48, 0x17, 0x14, 0x15, 0x31, 0x34])
        self.cmd(0xE1, [0xD0, 0x08, 0x0E, 0x09, 0x09, 0x15, 0x31, 0x33, 0x48, 0x17, 0x14, 0x15, 0x31, 0x34])
        self.cmd(0x21); self.cmd(0x29); time.sleep(.05)

    def show(self, img):
        img = img.convert("RGB")
        self.cmd(0x2A, [0, 0, 0, W - 1])
        y0, y1 = 20, H - 1 + 20
        self.cmd(0x2B, [(y0 >> 8) & 255, y0 & 255, (y1 >> 8) & 255, y1 & 255])
        self.dc.set_value(0); self.write([0x2C]); self.dc.set_value(1)
        pix = img.tobytes()
        out = bytearray(W * H * 2)
        j = 0
        for i in range(0, len(pix), 3):
            r, g, b = pix[i], pix[i + 1], pix[i + 2]
            v = ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)
            out[j] = v >> 8
            out[j + 1] = v & 255
            j += 2
        self.write(out)

    def close(self):
        for obj in [self.spi, self.dc, self.rst, self.led, self.chip]:
            try:
                obj.close() if hasattr(obj, "close") else obj.release()
            except Exception:
                pass


class RGBLed:
    """Whisplay HAT RGB status LED as plain on/off GPIO channels.

    spec is "chip:line" for R,G,B.  Orange Pi Zero 3W default "0:96,1:3,1:2"
    (header pins 22/18/16 -> PD0, PL3, PL2; PL pins live on gpiochip1).
    No PWM — each channel switches at mid-brightness, which is plenty for a
    status light and costs zero CPU.
    """

    def __init__(self, spec: str):
        self._chips = {}
        self.lines = []
        for part in spec.split(","):
            c, l = part.strip().split(":")
            chip = self._chips.get(c)
            if chip is None:
                chip = self._chips[c] = gpiod.Chip(f"gpiochip{c}")
            line = chip.get_line(int(l))
            line.request(consumer="companion-rgb", type=gpiod.LINE_REQ_DIR_OUT,
                         default_vals=[0])
            self.lines.append(line)

    def set(self, rgb):
        for line, v in zip(self.lines, rgb):
            line.set_value(1 if v >= 96 else 0)

    def close(self):
        for line in self.lines:
            try:
                line.release()
            except Exception:
                pass
        for chip in self._chips.values():
            try:
                chip.close()
            except Exception:
                pass


class Button:
    """Optional now — every function has a voice path — but kept as a fallback."""

    def __init__(self, chip_name, line):
        self.chip = gpiod.Chip(chip_name)
        self.line = self.chip.get_line(line)
        self.line.request(consumer="companion-button", type=gpiod.LINE_REQ_DIR_IN,
                          flags=gpiod.LINE_REQ_FLAG_BIAS_PULL_DOWN)
        self._last = 0

    def value(self) -> int:
        return self.line.get_value()

    def pressed(self) -> bool:
        """Edge-detected, debounced press (non-blocking poll)."""
        cur = self.value()
        fired = False
        if self._last == 0 and cur == 1:
            time.sleep(0.05)
            fired = self.value() == 1
        self._last = cur
        return fired

    def close(self):
        try:
            self.line.release()
            self.chip.close()
        except Exception:
            pass
