"""LCD user interface for the companion — big, cozy, and glanceable.

The physical screen is tiny (240x280), so every screen follows the same
rules: one hero element (usually the companion, drawn LARGE), one line of
big text, at most one hint line, and nothing that would ever need scrolling.
All navigation is voice-first; the single button only ever means
"next / stop" (double-press = confirm), so no screen relies on pointing or
scrolling.  Screens sit on a cozy pixel night-room: moon, stars, soft hills,
and a rug for the companion to sleep on.
"""
from __future__ import annotations
import os
import time

from PIL import Image, ImageDraw, ImageFont

from . import species, sprites

W, H = 240, 280

PAL = {
    "bg": (15, 17, 32), "sky": (19, 21, 40), "horizon": (26, 26, 50),
    "hill": (30, 29, 56), "hill2": (37, 34, 63),
    "floor": (46, 37, 60), "rug": (66, 48, 79), "rug2": (84, 60, 96),
    "panel": (31, 35, 60), "panel_hi": (46, 52, 86), "shadow": (8, 9, 18),
    "cream": (255, 243, 219), "muted": (156, 163, 192), "dim": (104, 111, 140),
    "moon": (242, 234, 205), "moon2": (222, 212, 180),
    "mint": (140, 226, 197), "red": (255, 99, 99),
}
AFFINITY_COLOR = {
    "spark": (255, 176, 74), "logic": (112, 204, 255), "heart": (255, 140, 170),
    "wild": (126, 222, 140), "dream": (190, 160, 255), "order": (255, 214, 110),
}
STARS = [(21, 46), (60, 88), (105, 42), (148, 72), (36, 118), (222, 122),
         (12, 74), (128, 108), (226, 60), (86, 130)]


def _font(size, bold=False):
    paths = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationMono-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation2/LiberationMono-Regular.ttf",
    ]
    for p in paths:
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


FONT_HUGE = _font(28, True)
FONT_BIG = _font(21, True)
FONT_MED = _font(16, True)
FONT_TEXT = _font(14)      # transcript body — the thing that must be readable
FONT_SMALL = _font(13)
FONT_TINY = _font(11)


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
                comp.form_affinity(), state, frame, scale, plan=c["starter"])
        return self._sprite_cache[key]

    def _accent(self, comp):
        return AFFINITY_COLOR[comp.form_affinity()]

    def _cozy(self, frame=0):
        """The night room: sky, moon, stars, hills, and a rug."""
        img = Image.new("RGB", (W, H), PAL["bg"])
        d = ImageDraw.Draw(img)
        d.rectangle((0, 110, W, 170), fill=PAL["sky"])
        d.rectangle((0, 150, W, 200), fill=PAL["horizon"])
        for i, (x, y) in enumerate(STARS):
            tw = (i + frame) % 3
            c = PAL["cream"] if tw == 0 else (PAL["muted"] if tw == 1 else PAL["dim"])
            d.rectangle((x, y, x + 1, y + 1), fill=c)
        d.ellipse((188, 40, 218, 70), fill=PAL["moon"])
        d.ellipse((194, 46, 205, 57), fill=PAL["moon2"])
        d.ellipse((-70, 158, 130, 250), fill=PAL["hill"])
        d.ellipse((110, 168, 330, 260), fill=PAL["hill2"])
        d.rectangle((0, 200, W, H), fill=PAL["floor"])
        d.ellipse((36, 200, 204, 240), fill=PAL["rug"])
        d.ellipse((58, 207, 182, 233), fill=PAL["rug2"])
        d.rectangle((0, 0, W - 1, H - 1), outline=PAL["shadow"], width=3)
        return img, d

    def _plain(self):
        img = Image.new("RGB", (W, H), PAL["bg"])
        d = ImageDraw.Draw(img)
        for x, y in STARS:
            d.rectangle((x, y, x + 1, y + 1), fill=PAL["dim"])
        d.rectangle((0, 0, W - 1, H - 1), outline=PAL["shadow"], width=3)
        return img, d

    def _show(self, img):
        self.last_img = img
        if self.lcd:
            self.lcd.show(img)

    def _topbar(self, d, comp, right=""):
        acc = self._accent(comp)
        _panel(d, (6, 6, W - 6, 36), PAL["panel"], acc, glow=True)
        d.text((14, 11), comp.form_name().upper()[:13], font=FONT_MED, fill=PAL["cream"])
        if right:
            bbox = d.textbbox((0, 0), right, font=FONT_SMALL)
            d.text((W - 14 - (bbox[2] - bbox[0]), 13), right, font=FONT_SMALL, fill=acc)

    def _xpbar(self, d, comp, y, ready, label=True):
        cur, need = comp.xp_progress()
        acc = self._accent(comp)
        segs = 14
        filled = min(segs, int(segs * cur / max(1, need)))
        x = 22
        for i in range(segs):
            d.rectangle((x, y, x + 10, y + 7), fill=acc if i < filled else PAL["panel_hi"])
            x += 14
        if label:
            text = "READY! say 'evolve'" if ready else f"LV {comp.level()} · {species.STAGE_NAMES[comp.active['stage']].upper()}"
            _center(d, (W // 2, y + 18), text, FONT_SMALL, acc if ready else PAL["muted"])

    def _meter(self, d, xy, level, acc):
        x, y = xy
        for i in range(5):
            h = 5 + i * 4
            d.rectangle((x + i * 9, y - h, x + i * 9 + 6, y), fill=acc if level > i else PAL["panel_hi"])

    def _footer(self, d, text, acc, y0=244):
        _panel(d, (6, y0, W - 6, H - 8), PAL["panel"], acc)
        _center(d, (W // 2, (y0 + H - 8) // 2), text[:28], FONT_SMALL, PAL["cream"])

    # ------------------------------------------------------------------
    # Screens
    def boot(self, msg="warming up the den..."):
        img, d = self._cozy()
        _center(d, (W // 2, 100), "WHISPLAY", FONT_HUGE, PAL["cream"])
        _center(d, (W // 2, 132), "COMPANION", FONT_BIG, PAL["mint"])
        _center(d, (W // 2, 250), msg[:30], FONT_SMALL, PAL["muted"])
        self._show(img)

    def adopt(self, name, idx, total, frame):
        st = species.starter(name)
        acc = AFFINITY_COLOR[st[2]]
        img, d = self._cozy(frame)
        _panel(d, (6, 6, W - 6, 36), PAL["panel"], acc, glow=True)
        d.text((14, 11), "NEW FRIEND", font=FONT_MED, fill=PAL["cream"])
        bbox = d.textbbox((0, 0), f"{idx + 1}/{total}", font=FONT_SMALL)
        d.text((W - 14 - (bbox[2] - bbox[0]), 13), f"{idx + 1}/{total}", font=FONT_SMALL, fill=acc)
        spr = sprites.render_form(species.form_seed(name, []), st[3], 0, st[2],
                                  "idle", frame, scale=8, plan=name)
        img.paste(spr, ((W - spr.width) // 2, 42), spr)
        _center(d, (W // 2, 212), name.upper(), FONT_HUGE, acc)
        _center(d, (W // 2, 232), st[4][:32], FONT_TINY, PAL["muted"])
        self._footer(d, "say its name · press = next", acc)
        self._show(img)

    def idle(self, comp, frame, ready, meter=0):
        acc = self._accent(comp)
        img, d = self._cozy(frame)
        right = "LOCKED ♥" if comp.active["locked"] else f"LV {comp.level()}"
        self._topbar(d, comp, right=right)
        spr = self._sprite(comp, "sleep" if frame % 8 < 6 else "idle", frame, scale=9)
        img.paste(spr, ((W - spr.width) // 2, 38), spr)
        z = ["z", "z Z", "z Z z"][frame % 3]
        d.text((W // 2 + 62, 58 - (frame % 3) * 4), z, font=FONT_MED, fill=PAL["muted"])
        self._xpbar(d, comp, 222, ready, label=False)
        hint = "EVOLUTION READY! wake me up" if ready else f'say "{comp.active["starter"]}" or "wake up"'
        self._footer(d, hint, acc)
        if meter:  # "I hear something" cue, tucked under the moon
            self._meter(d, (198, 92), meter, acc)
        self._show(img)

    def listening(self, comp, frame, meter, prompt="how can I help?"):
        acc = self._accent(comp)
        img, d = self._cozy(frame)
        self._topbar(d, comp, right="AWAKE")
        spr = self._sprite(comp, "listen", frame, scale=7)
        img.paste(spr, ((W - spr.width) // 2, 38), spr)
        _center(d, (W // 2, 192), prompt[:24], FONT_MED, PAL["cream"])
        self._meter(d, (W // 2 - 22, 218), meter, acc)
        _panel(d, (6, 228, W - 6, H - 8), PAL["panel"], acc)
        for i, (word, aff) in enumerate((("TYPE", "logic"), ("NOTE", "dream"),
                                         ("STATUS", "order"), ("EVOLVE", "heart"))):
            _center(d, (36 + i * 56, 241), word, FONT_TINY, AFFINITY_COLOR[aff])
        _center(d, (W // 2, 259), "or just start talking", FONT_SMALL, PAL["cream"])
        self._show(img)

    def session(self, comp, mode, committed, partial, meter, frame, footer=""):
        acc = AFFINITY_COLOR["logic"] if mode == "type" else AFFINITY_COLOR["dream"]
        img, d = self._plain()
        self._topbar(d, comp, right="TYPE" if mode == "type" else "NOTE")
        spr = self._sprite(comp, "listen" if partial else "idle", frame, scale=3)
        img.paste(spr, (10, 42), spr)
        self._meter(d, (80, 84), meter, acc)
        d.text((80, 46), "LIVE", font=FONT_MED, fill=acc)
        # Transcript card: committed text is cream (already typed/saved with
        # real punctuation); the in-flight partial streams below in grey.
        _panel(d, (6, 108, W - 6, 238), PAL["panel"], acc, glow=True)
        lines = _wrap(committed, 25)[-5:]
        y = 118
        for line in lines:
            d.text((14, y), line, font=FONT_TEXT, fill=PAL["cream"])
            y += 18
        if partial:
            for line in _wrap("… " + partial, 25)[-2:]:
                if y > 218:
                    break
                d.text((14, y), line, font=FONT_TEXT, fill=PAL["muted"])
                y += 18
        elif not lines:
            d.text((14, y), "listening...", font=FONT_TEXT, fill=PAL["muted"])
        self._footer(d, footer or 'say "stop stop" to finish', acc)
        self._show(img)

    def summary(self, comp, mode, stats, gains, ready, frame=0):
        acc = self._accent(comp)
        img, d = self._cozy(frame)
        self._topbar(d, comp, right="SAVED ♥" if mode == "note" else "SENT")
        spr = self._sprite(comp, "happy", frame, scale=6)
        img.paste(spr, ((W - spr.width) // 2, 38), spr)
        _center(d, (W // 2, 168), "TUCKED AWAY" if mode == "note" else "TYPED OUT", FONT_BIG, acc)
        _center(d, (W // 2, 192), f"{stats['words']} words · saved {int(stats['saved_s'])}s",
                FONT_SMALL, PAL["cream"])
        if gains and gains.get("top"):
            _center(d, (W // 2, 208), f"+{gains['affinity'][gains['top']]} {gains['top']}",
                    FONT_SMALL, AFFINITY_COLOR[gains["top"]])
        self._xpbar(d, comp, 224, ready, label=False)
        self._footer(d, "READY TO EVOLVE!" if ready else "thank you for the words!", acc)
        self._show(img)

    def status(self, comp, frame=0):
        s = comp.summary()
        acc = self._accent(comp)
        img, d = self._plain()
        self._topbar(d, comp, right=f"LV {s['level']}")
        spr = self._sprite(comp, "happy" if s["ready"] else "idle", frame, scale=4)
        img.paste(spr, (8, 44), spr)
        d.text((96, 48), s["stage"].upper(), font=FONT_MED, fill=acc)
        d.text((96, 70), f"{s['xp_words']} words", font=FONT_SMALL, fill=PAL["cream"])
        d.text((96, 88), ("locked ♥" if s["locked"] else
                          (f"next: {s['next_branch']}" if s["next_branch"] else "final form")),
               font=FONT_SMALL, fill=PAL["muted"])
        d.text((96, 106), f"memories: {s['hall_count']}", font=FONT_SMALL, fill=PAL["muted"])
        _panel(d, (6, 132, W - 6, 210), PAL["panel"], acc)
        y = 140
        top = s["top_affinities"]
        peak = max(1, top[0][1] if top else 1)
        for aff, n in top:
            col = AFFINITY_COLOR[aff]
            d.text((14, y), aff.upper()[:5], font=FONT_SMALL, fill=col)
            d.rectangle((66, y + 3, 66 + int(120 * n / peak), y + 11), fill=col)
            d.text((198, y), str(n)[:4], font=FONT_SMALL, fill=PAL["cream"])
            y += 22
        self._xpbar(d, comp, 218, s["ready"], label=False)
        self._footer(d, "READY! say 'evolve'" if s["ready"] else '"stay" locks this form', acc)
        self._show(img)

    def ceremony(self, comp_before_seed, comp, old_name, new_name):
        """Blocking ~3s evolution animation (flash -> reveal)."""
        acc = self._accent(comp)
        seed, hue, stage, aff = comp_before_seed
        starter = comp.active["starter"]
        for i in range(14):
            img, d = self._cozy(i)
            if i < 4:  # gathering light
                spr = sprites.render_form(seed, hue, stage, aff, "happy", i,
                                          scale=8, plan=starter)
                img.paste(spr, ((W - spr.width) // 2, 44), spr)
                _center(d, (W // 2, 232), "something is happening...", FONT_SMALL, PAL["cream"])
            elif i < 8:  # flash
                d.rectangle((0, 0, W, H), fill=(min(255, 90 + i * 22),) * 3)
            else:  # reveal
                spr = self._sprite(comp, "happy", i, scale=8)
                img.paste(spr, ((W - spr.width) // 2, 44), spr)
                _center(d, (W // 2, 216), "EVOLUTION!", FONT_BIG, acc)
                _center(d, (W // 2, 240), new_name[:20].upper(), FONT_MED, PAL["cream"])
            self._show(img)
            time.sleep(0.18)

    def farewell_return(self, comp, title, sub, frame=0):
        acc = self._accent(comp)
        img, d = self._cozy(frame)
        self._topbar(d, comp)
        spr = self._sprite(comp, "happy", frame, scale=7)
        img.paste(spr, ((W - spr.width) // 2, 40), spr)
        _center(d, (W // 2, 204), title[:16], FONT_BIG, acc)
        _center(d, (W // 2, 228), sub[:30], FONT_SMALL, PAL["muted"])
        self._show(img)

    def error(self, msg):
        img, d = self._plain()
        _panel(d, (6, 6, W - 6, 36), PAL["panel"], PAL["red"], glow=True)
        d.text((14, 11), "NEEDS HELP", font=FONT_MED, fill=PAL["red"])
        y = 80
        for line in _wrap(msg, 25)[:6]:
            d.text((14, y), line, font=FONT_TEXT, fill=PAL["cream"])
            y += 18
        self._footer(d, "recovering shortly...", PAL["red"])
        self._show(img)
