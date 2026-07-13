"""LCD user interface for the companion — the cozy digital-pet look.

Design language: deep dusk sky, drifting stars, stepped-corner panels, one
warm accent per affinity, and the companion always on stage.  Every screen
keeps something moving (level meter, twinkle, bobbing sprite) so the device
never feels frozen while it listens.
"""
from __future__ import annotations
import os
import time

from PIL import Image, ImageDraw, ImageFont

from . import species, sprites

W, H = 240, 280

PAL = {
    "bg": (15, 17, 32), "bg_hi": (24, 27, 48), "panel": (31, 35, 60),
    "panel_hi": (44, 50, 82), "shadow": (8, 9, 18),
    "cream": (255, 243, 219), "muted": (146, 154, 184), "dim": (94, 101, 130),
    "mint": (140, 226, 197), "red": (255, 99, 99),
}
AFFINITY_COLOR = {
    "spark": (255, 176, 74), "logic": (112, 204, 255), "heart": (255, 140, 170),
    "wild": (126, 222, 140), "dream": (190, 160, 255), "order": (255, 214, 110),
}
STARS = [(21, 48), (204, 41), (44, 96), (228, 132), (12, 168), (196, 200),
         (60, 230), (150, 36), (110, 250), (230, 236), (30, 130), (176, 96)]


def _font(size, bold=False):
    paths = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationMono-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation2/LiberationMono-Regular.ttf",
    ]
    for p in paths:
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


FONT_HUGE = _font(26, True)
FONT_BIG = _font(19, True)
FONT_MED = _font(14, True)
FONT_SMALL = _font(12)
FONT_TINY = _font(10)


def _center(d, xy, text, fnt, fill):
    bbox = d.textbbox((0, 0), text, font=fnt)
    d.text((xy[0] - (bbox[2] - bbox[0]) // 2, xy[1] - (bbox[3] - bbox[1]) // 2),
           text, font=fnt, fill=fill)


def _panel(d, box, fill, outline, glow=False):
    x0, y0, x1, y1 = box
    d.polygon([(x0 + 4, y0), (x1 - 4, y0), (x1, y0 + 4), (x1, y1 - 4),
               (x1 - 4, y1), (x0 + 4, y1), (x0, y1 - 4), (x0, y0 + 4)],
              fill=fill, outline=outline)
    if glow:
        d.line([(x0 + 5, y0 + 1), (x1 - 5, y0 + 1)], fill=outline)


def _wrap(text, width):
    lines, line = [], ""
    for word in (text or "").split():
        cand = (line + " " + word).strip()
        if len(cand) <= width:
            line = cand
        else:
            if line:
                lines.append(line)
            while len(word) > width:
                lines.append(word[:width])
                word = word[width:]
            line = word
    if line:
        lines.append(line)
    return lines


class UI:
    def __init__(self, lcd):
        self.lcd = lcd  # None in mock mode
        self._sprite_cache = {}
        self.last_img = None

    # ------------------------------------------------------------------
    def _sprite(self, comp, state, frame, scale=8):
        c = comp.active
        key = (c["starter"], tuple(c["path"]), state, frame % 4, scale)
        if key not in self._sprite_cache:
            if len(self._sprite_cache) > 96:
                self._sprite_cache.clear()
            self._sprite_cache[key] = sprites.render_form(
                comp.form_seed(), comp.form_hue(), c["stage"],
                comp.form_affinity(), state, frame, scale)
        return self._sprite_cache[key]

    def _accent(self, comp):
        return AFFINITY_COLOR[comp.form_affinity()]

    def _base(self, frame=0):
        img = Image.new("RGB", (W, H), PAL["bg"])
        d = ImageDraw.Draw(img)
        for i, (x, y) in enumerate(STARS):
            if (i + frame) % 3 == 0:
                d.point((x, y), fill=PAL["dim"])
            else:
                d.point((x, y), fill=PAL["muted"] if (i + frame) % 3 == 1 else PAL["panel_hi"])
        d.rectangle((0, 0, W - 1, H - 1), outline=PAL["shadow"], width=3)
        return img, d

    def _show(self, img):
        self.last_img = img
        if self.lcd:
            self.lcd.show(img)

    def _topbar(self, d, comp, right=""):
        acc = self._accent(comp)
        _panel(d, (8, 8, W - 8, 34), PAL["panel"], acc, glow=True)
        name = comp.form_name().upper()
        d.text((16, 14), name[:16], font=FONT_MED, fill=PAL["cream"])
        if right:
            bbox = d.textbbox((0, 0), right, font=FONT_TINY)
            d.text((W - 16 - (bbox[2] - bbox[0]), 17), right, font=FONT_TINY, fill=acc)

    def _xpbar(self, d, comp, y, ready):
        cur, need = comp.xp_progress()
        acc = self._accent(comp)
        segs = 18
        filled = min(segs, int(segs * cur / max(1, need)))
        x = 20
        for i in range(segs):
            c = acc if i < filled else PAL["panel_hi"]
            d.rectangle((x, y, x + 8, y + 5), fill=c)
            x += 11
        label = "EVOLUTION READY!  say 'evolve'" if ready else f"LV {comp.level()} · {species.STAGE_NAMES[comp.active['stage']].upper()}"
        _center(d, (W // 2, y + 15), label, FONT_TINY, acc if ready else PAL["muted"])

    def _meter(self, d, xy, level, acc):
        x, y = xy
        for i in range(5):
            h = 4 + i * 3
            c = acc if level > i else PAL["panel_hi"]
            d.rectangle((x + i * 7, y - h, x + i * 7 + 4, y), fill=c)

    # ------------------------------------------------------------------
    # Screens
    def boot(self, msg="warming up the den..."):
        img, d = self._base()
        _center(d, (W // 2, 110), "WHISPLAY", FONT_HUGE, PAL["cream"])
        _center(d, (W // 2, 140), "COMPANION", FONT_BIG, PAL["mint"])
        _center(d, (W // 2, 190), msg[:34], FONT_TINY, PAL["muted"])
        self._show(img)

    def adopt(self, name, idx, total, frame):
        st = species.starter(name)
        acc = AFFINITY_COLOR[st[2]]
        img, d = self._base(frame)
        _panel(d, (8, 8, W - 8, 34), PAL["panel"], acc, glow=True)
        _center(d, (W // 2, 20), "CHOOSE YOUR COMPANION", FONT_TINY, PAL["cream"])
        spr = sprites.render_form(species.form_seed(name, []), st[3], 0, st[2],
                                  "idle", frame, scale=8)
        img.paste(spr, ((W - spr.width) // 2, 52), spr)
        _center(d, (W // 2, 196), name.upper(), FONT_BIG, acc)
        _center(d, (W // 2, 214), st[4][:34], FONT_TINY, PAL["muted"])
        d.text((14, 226), "<", font=FONT_MED, fill=PAL["dim"])
        d.text((W - 22, 226), ">", font=FONT_MED, fill=PAL["dim"])
        _center(d, (W // 2, 232), f"{idx + 1}/{total}", FONT_TINY, PAL["dim"])
        _panel(d, (8, 244, W - 8, 272), PAL["panel"], acc)
        _center(d, (W // 2, 258), "say a name to adopt", FONT_SMALL, PAL["cream"])
        self._show(img)

    def idle(self, comp, frame, ready, meter=0):
        acc = self._accent(comp)
        img, d = self._base(frame)
        self._topbar(d, comp, right="LOCKED ♥" if comp.active["locked"] else "")
        spr = self._sprite(comp, "sleep" if frame % 8 < 6 else "idle", frame, scale=8)
        img.paste(spr, ((W - spr.width) // 2, 54), spr)
        z = ["z", "z Z", "z Z z"][frame % 3]
        d.text((W // 2 + 48, 62 - (frame % 3) * 4), z, font=FONT_SMALL, fill=PAL["dim"])
        # cozy floor
        d.rectangle((30, 190, W - 30, 193), fill=PAL["panel_hi"])
        d.rectangle((40, 194, 58, 206), fill=PAL["panel"])
        d.rectangle((W - 66, 194, W - 42, 206), fill=PAL["panel"])
        self._xpbar(d, comp, 212, ready)
        _panel(d, (8, 240, W - 8, 272), PAL["panel"], acc)
        _center(d, (W // 2, 250), f'say "{comp.active["starter"]}" or "wake up"', FONT_TINY, PAL["cream"])
        _center(d, (W // 2, 263), 'while listening: "stop stop" ends', FONT_TINY, PAL["dim"])
        self._meter(d, (16, 232), meter, acc)
        self._show(img)

    def listening(self, comp, frame, meter, prompt="how can I help?"):
        acc = self._accent(comp)
        img, d = self._base(frame)
        self._topbar(d, comp, right="AWAKE")
        spr = self._sprite(comp, "listen", frame, scale=7)
        img.paste(spr, ((W - spr.width) // 2, 46), spr)
        _center(d, (W // 2, 172), prompt[:30], FONT_MED, PAL["cream"])
        self._meter(d, (W // 2 - 17, 200), meter, acc)
        _panel(d, (8, 212, W - 8, 272), PAL["panel"], acc)
        for i, (word, col) in enumerate((("TYPE", AFFINITY_COLOR["logic"]),
                                         ("NOTE", AFFINITY_COLOR["dream"]),
                                         ("STATUS", AFFINITY_COLOR["order"]),
                                         ("EVOLVE", AFFINITY_COLOR["heart"]))):
            _center(d, (38 + i * 55, 228), word, FONT_TINY, col)
        _center(d, (W // 2, 248), "...or just start talking", FONT_TINY, PAL["muted"])
        _center(d, (W // 2, 261), '"sleep" to dismiss', FONT_TINY, PAL["dim"])
        self._show(img)

    def session(self, comp, mode, committed, partial, meter, frame, footer=""):
        acc = AFFINITY_COLOR["logic"] if mode == "type" else AFFINITY_COLOR["dream"]
        img, d = self._base(frame)
        self._topbar(d, comp, right="TYPE ▸ keyboard" if mode == "type" else "NOTE ▸ journal")
        spr = self._sprite(comp, "listen" if partial else "idle", frame, scale=4)
        img.paste(spr, (14, 42), spr)
        self._meter(d, (86, 82), meter, acc)
        d.text((86, 44), "LIVE", font=FONT_TINY, fill=acc)
        d.text((86, 56), "listening...", font=FONT_TINY, fill=PAL["muted"])
        # Transcript card: committed text is cream (already typed/saved with
        # real punctuation); the in-flight partial shimmers below in grey.
        _panel(d, (8, 112, W - 8, 238), PAL["panel"], acc, glow=True)
        lines = _wrap(committed, 28)[-5:]
        y = 122
        for line in lines:
            d.text((16, y), line, font=FONT_SMALL, fill=PAL["cream"])
            y += 15
        if partial:
            for line in _wrap("… " + partial, 28)[-2:]:
                if y > 222:
                    break
                d.text((16, y), line, font=FONT_SMALL, fill=PAL["muted"])
                y += 15
        elif not lines:
            d.text((16, y), "listening...", font=FONT_SMALL, fill=PAL["muted"])
        _panel(d, (8, 244, W - 8, 272), PAL["panel"], acc)
        _center(d, (W // 2, 258), footer or 'say "stop stop" to finish', FONT_TINY, PAL["cream"])
        self._show(img)

    def summary(self, comp, mode, stats, gains, ready, frame=0):
        acc = self._accent(comp)
        img, d = self._base(frame)
        self._topbar(d, comp, right="SAVED ♥" if mode == "note" else "DELIVERED")
        spr = self._sprite(comp, "happy", frame, scale=6)
        img.paste(spr, ((W - spr.width) // 2, 44), spr)
        _center(d, (W // 2, 156), "TUCKED AWAY" if mode == "note" else "TYPED OUT", FONT_BIG, acc)
        _center(d, (W // 2, 178), f"{stats['words']} words · saved {int(stats['saved_s'])}s",
                FONT_SMALL, PAL["cream"])
        if gains and gains.get("top"):
            col = AFFINITY_COLOR[gains["top"]]
            _center(d, (W // 2, 196), f"+{gains['affinity'][gains['top']]} {gains['top']} affinity",
                    FONT_TINY, col)
        self._xpbar(d, comp, 214, ready)
        _panel(d, (8, 244, W - 8, 272), PAL["panel"], acc)
        _center(d, (W // 2, 258), "yum, thank you for the words!", FONT_TINY, PAL["cream"])
        self._show(img)

    def status(self, comp, frame=0):
        s = comp.summary()
        acc = self._accent(comp)
        img, d = self._base(frame)
        self._topbar(d, comp, right=f"LV {s['level']}")
        spr = self._sprite(comp, "happy" if s["ready"] else "idle", frame, scale=5)
        img.paste(spr, (16, 44), spr)
        d.text((108, 48), s["stage"].upper(), font=FONT_MED, fill=acc)
        d.text((108, 66), f"{s['xp_words']} words spoken", font=FONT_TINY, fill=PAL["cream"])
        d.text((108, 80), ("form locked ♥" if s["locked"] else
                           (f"next: {s['next_branch']}" if s["next_branch"] else "final form")),
               font=FONT_TINY, fill=PAL["muted"])
        d.text((108, 94), f"hall of memories: {s['hall_count']}", font=FONT_TINY, fill=PAL["muted"])
        _panel(d, (8, 132, W - 8, 208), PAL["panel"], acc)
        d.text((16, 138), "AFFINITIES", font=FONT_TINY, fill=PAL["muted"])
        y = 152
        top = s["top_affinities"]
        peak = max(1, top[0][1] if top else 1)
        for aff, n in top:
            col = AFFINITY_COLOR[aff]
            d.text((16, y), aff[:6].upper(), font=FONT_TINY, fill=col)
            w = int(130 * n / peak)
            d.rectangle((72, y + 2, 72 + w, y + 8), fill=col)
            d.text((208, y), str(n), font=FONT_TINY, fill=PAL["cream"])
            y += 17
        self._xpbar(d, comp, 216, s["ready"])
        _panel(d, (8, 244, W - 8, 272), PAL["panel"], acc)
        _center(d, (W // 2, 258), '"stay" locks form · "evolve" when ready', FONT_TINY, PAL["cream"])
        self._show(img)

    def ceremony(self, comp_before_seed, comp, old_name, new_name):
        """Blocking ~3s evolution animation (flash -> silhouette -> reveal)."""
        acc = self._accent(comp)
        for i in range(14):
            img, d = self._base(i)
            if i < 4:  # gathering light
                spr = sprites.render_form(comp_before_seed[0], comp_before_seed[1],
                                          comp_before_seed[2], comp_before_seed[3],
                                          "happy", i, scale=8)
                img.paste(spr, ((W - spr.width) // 2, 60), spr)
                _center(d, (W // 2, 210), "something is happening...", FONT_SMALL, PAL["muted"])
            elif i < 8:  # flash
                d.rectangle((0, 0, W, H), fill=(min(255, 90 + i * 22),) * 3)
            else:  # reveal
                spr = self._sprite(comp, "happy", i, scale=8)
                img.paste(spr, ((W - spr.width) // 2, 60), spr)
                _center(d, (W // 2, 200), "EVOLUTION!", FONT_BIG, acc)
                _center(d, (W // 2, 224), f"{old_name} -> {new_name}"[:32], FONT_TINY, PAL["cream"])
            self._show(img)
            time.sleep(0.18)

    def farewell_return(self, comp, title, sub, frame=0):
        acc = self._accent(comp)
        img, d = self._base(frame)
        self._topbar(d, comp)
        spr = self._sprite(comp, "happy", frame, scale=7)
        img.paste(spr, ((W - spr.width) // 2, 52), spr)
        _center(d, (W // 2, 190), title[:20], FONT_BIG, acc)
        _center(d, (W // 2, 214), sub[:34], FONT_TINY, PAL["muted"])
        self._show(img)

    def error(self, msg):
        img, d = self._base()
        _panel(d, (8, 8, W - 8, 34), PAL["panel"], PAL["red"], glow=True)
        _center(d, (W // 2, 20), "NEEDS HELP", FONT_MED, PAL["red"])
        y = 90
        for line in _wrap(msg, 28)[:6]:
            d.text((16, y), line, font=FONT_SMALL, fill=PAL["cream"])
            y += 16
        _panel(d, (8, 244, W - 8, 272), PAL["panel"], PAL["red"])
        _center(d, (W // 2, 258), "recovering shortly...", FONT_TINY, PAL["cream"])
        self._show(img)
