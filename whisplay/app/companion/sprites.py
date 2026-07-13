"""Pixel-art companion renderer: 16 hand-authored body plans + growth parts.

Each starter has its own silhouette (robot, bunny, flame lizard, owl, cloud,
turtle, ...) drawn as an ASCII template, so species are as visually distinct
as a monster-collecting game.  Evolution stages bolt on visible new anatomy —
feet and a tail at sprout, wings and horns at adept, a halo and aura at
mythic — and the *shape* of those parts comes from the evolution branch's
affinity, so an Emberdash and an Embercore read differently at a glance.

Template legend:  '#' body   'o' belly/patch   'd' shade   'a' accent
                  'w' white  'e' eye anchor    'm' mouth anchor  '.' empty
Rendered at 1px per cell on a 20x20 canvas, upscaled with NEAREST.
"""
from __future__ import annotations
import colorsys
import random

from PIL import Image

CANVAS = 20

BODY_PLANS = {
    # -------- logic: machines --------
    "pip": [  # boxy messenger robot (the original, reborn)
        "....aa....",
        "....##....",
        "##########",
        "#wwwwwwww#",
        "#wewwwwew#",
        "#wwwmwwww#",
        "##########",
        ".d######d.",
        ".#o####o#.",
        ".########.",
        "..##..##..",
    ],
    "pixel": [  # floating screen-face with rabbit-ear antennae
        ".a......a.",
        "..a....a..",
        "##########",
        "#wwwwwwww#",
        "#wewwwwew#",
        "#wwwwwwww#",
        "#wwwmwwww#",
        "##########",
        "..d....d..",
        ".##....##.",
    ],
    "gizmo": [  # round bot on a roller ball
        "....aa....",
        "..######..",
        ".########.",
        "##e####e##",
        "##########",
        "###m######",
        ".########.",
        "..dooood..",
        "...dddd...",
        "....dd....",
    ],
    # -------- heart: soft pets --------
    "mochi": [  # droopy-eared bunny blob
        ".##....##.",
        ".#o#..#o#.",
        ".#o#..#o#.",
        ".########.",
        "##########",
        "##e####e##",
        "##########",
        "###m######",
        "#oo####oo#",
        ".########.",
    ],
    "biscuit": [  # round pup with floppy ears
        ".##########.",
        "###########.",
        "do########od",
        "do#e####e#od",
        "d##########d",
        ".####m#####.",
        ".#o######o#.",
        "..########..",
        "...##..##...",
    ],
    "poppy": [  # perky puppy, one ear up one ear folded
        "..#.....##..",
        ".##....####.",
        ".##########.",
        "############",
        "##e####e####",
        "############",
        "####m#######",
        ".#o######o#.",
        "..########..",
        "..##....##..",
    ],
    # -------- spark: fire & speed --------
    "ember": [  # flame salamander with head tuft
        ".....a......",
        "....aa......",
        "...aaa......",
        "..######....",
        ".########...",
        "##e####e##..",
        "##########d.",
        ".###m#####dd",
        ".#o######d..",
        "..######....",
        "..##..##....",
    ],
    "comet": [  # shooting star with a trail
        "aa..........",
        ".aa...##....",
        "..aa.####...",
        "..a######...",
        "..#e####e#..",
        ".##########.",
        "..#m######..",
        "..a######a..",
        "....#..#....",
    ],
    "bolt": [  # zappy imp with lightning ears
        ".a......a...",
        "..a....a....",
        ".aa....aa...",
        "..######....",
        ".########...",
        "##e####e##..",
        "##########..",
        "..#m####....",
        "..######....",
        "..#a..a#....",
    ],
    # -------- wild: flora & fauna --------
    "willow": [  # little walking tree, canopy + trunk
        "...######...",
        ".##########.",
        "############",
        "##e######e##",
        "############",
        ".####m#####.",
        "...dddd.....",
        "...dood.....",
        "...dddd.....",
        "..dd..dd....",
    ],
    "fern": [  # sprout with a big head-leaf
        ".....aa.....",
        "...aaaa.....",
        ".aaaa.......",
        "....#.......",
        "..######....",
        ".########...",
        "##e####e##..",
        "##########..",
        ".###m####...",
        ".#o####o#...",
        "..######....",
    ],
    "koda": [  # stout bear cub, round ears
        ".##.....##..",
        "############",
        "############",
        "##e####e####",
        "############",
        "###doodd####",
        "###dmodd####",
        "############",
        ".#o######o#.",
        "..##...##...",
    ],
    # -------- dream: night sky --------
    "luna": [  # crescent-moon cat, tail curls like a moon
        "..##....#...",
        "..###..##...",
        "..########..",
        "..#e####e#..",
        "..########..",
        "...#m####...",
        "..########a.",
        ".#o######.a.",
        "..######..a.",
        "..##..##.aa.",
    ],
    "nimbus": [  # raincloud pup with drizzle feet
        "...######...",
        ".##########.",
        "############",
        "##e######e##",
        "############",
        ".###m######.",
        ".##########.",
        "..a..a..a...",
        "..a..a..a...",
    ],
    # -------- order: steadfast --------
    "atlas": [  # little turtle-golem with a shell
        "....####....",
        "...######...",
        "..#e####e#..",
        "..########..",
        "d##########d",
        "dooooooooood",
        "do#o##o#o#od",
        "dooooooooood",
        ".###m######.",
        "..##....##..",
    ],
    "quill": [  # round owl with ear tufts and wing lines
        ".#........#.",
        "##........##",
        ".##########.",
        "############",
        "#we######ew#",
        "#wew####wew#",
        "############",
        "d####m#####d",
        "d#o######o#d",
        ".##########.",
        "..##....##..",
    ],
}

# How evolution parts are shaped, per branch affinity.
WING_STYLE = {"spark": "jagged", "logic": "fin", "heart": "round",
              "wild": "leaf", "dream": "star", "order": "cape"}


def _rgb(h, l, s):
    r, g, b = colorsys.hls_to_rgb(h % 1.0, max(0.0, min(1.0, l)), max(0.0, min(1.0, s)))
    return int(r * 255), int(g * 255), int(b * 255)


def palette(hue: float):
    return {
        "#": _rgb(hue, 0.62, 0.62),
        "o": _rgb(hue, 0.82, 0.55),
        "d": _rgb(hue, 0.40, 0.55),
        "a": _rgb(hue + 0.45, 0.66, 0.80),
        "w": (247, 247, 252),
        "line": _rgb(hue, 0.16, 0.45),
        "eye": (26, 24, 40),
        "shine": (252, 252, 255),
        "blush": _rgb(0.97, 0.72, 0.75),
    }


class _Grid:
    def __init__(self):
        self.cells = {}  # (x, y) -> palette key or rgb tuple

    def put(self, x, y, key):
        if 0 <= x < CANVAS and 0 <= y < CANVAS:
            self.cells[(x, y)] = key

    def get(self, x, y):
        return self.cells.get((x, y))


def _load_plan(name: str):
    rows = BODY_PLANS[name]
    w = max(len(r) for r in rows)
    h = len(rows)
    x0 = (CANVAS - w) // 2
    y0 = 17 - h  # feet land on row ~17, leaving room above for horns/halo
    g = _Grid()
    eyes, mouth = [], None
    for j, row in enumerate(rows):
        for i, ch in enumerate(row):
            if ch == ".":
                continue
            x, y = x0 + i, y0 + j
            if ch == "e":
                eyes.append((x, y))
                g.put(x, y, "o")
            elif ch == "m":
                mouth = (x, y)
                g.put(x, y, "#")
            else:
                g.put(x, y, ch)
    return g, eyes, mouth


def _bbox(g: _Grid):
    xs = [x for x, _ in g.cells]
    ys = [y for _, y in g.cells]
    return min(xs), min(ys), max(xs), max(ys)


# ---------------------------------------------------------------- parts
def _add_feet(g, rng):
    x0, y0, x1, y1 = _bbox(g)
    cx = (x0 + x1) // 2
    for fx in (cx - 3, cx + 2):
        if not g.get(fx, y1 + 1):
            g.put(fx, y1 + 1, "d")
            g.put(fx + 1, y1 + 1, "d")


def _add_tail(g, affinity, rng):
    x0, y0, x1, y1 = _bbox(g)
    ty = y1 - 3
    if affinity == "spark":        # lightning zigzag
        for k, (dx, dy) in enumerate(((1, 0), (2, -1), (3, 0), (4, -1))):
            g.put(x1 + dx, ty + dy, "a")
    elif affinity == "logic":      # segmented plug
        for dx in (1, 2, 3):
            g.put(x1 + dx, ty, "d" if dx % 2 else "#")
        g.put(x1 + 4, ty, "a")
    elif affinity == "heart":      # heart-tip tail
        g.put(x1 + 1, ty, "#"); g.put(x1 + 2, ty - 1, "a")
        g.put(x1 + 3, ty - 1, "a"); g.put(x1 + 2, ty - 2, "a"); g.put(x1 + 3, ty - 2, "a")
    elif affinity == "wild":       # bushy tail
        for dx in (1, 2):
            for dy in (-1, 0, 1):
                g.put(x1 + dx, ty + dy, "#" if dy else "o")
    elif affinity == "dream":      # trailing wisp dots
        g.put(x1 + 1, ty, "#"); g.put(x1 + 2, ty - 1, "a"); g.put(x1 + 4, ty - 2, "w")
    elif affinity == "order":      # straight standard with tip
        for dx in (1, 2, 3):
            g.put(x1 + dx, ty, "#")
        g.put(x1 + 3, ty - 1, "a")


def _add_wings(g, affinity, big, rng):
    x0, y0, x1, y1 = _bbox(g)
    wy = (y0 + y1) // 2
    span = 4 if big else 3
    style = WING_STYLE[affinity]
    for side, edge in ((-1, x0), (1, x1)):
        for k in range(1, span + 1):
            x = edge + side * k
            if style == "jagged":
                g.put(x, wy - (k % 2), "a")
                g.put(x, wy + 1 - (k % 2), "#")
            elif style == "fin":
                g.put(x, wy, "d")
                g.put(x, wy - 1, "d")
                if k <= 2:
                    g.put(x, wy + 1, "a")
            elif style == "round":
                g.put(x, wy, "#")
                g.put(x, wy - 1, "o")
                if k < span:
                    g.put(x, wy + 1, "#")
            elif style == "leaf":
                g.put(x, wy - k + 1, "a")
                g.put(x, wy - k + 2, "#")
            elif style == "star":
                if k % 2:
                    g.put(x, wy - 1, "w")
                    g.put(x, wy + 1, "a")
                else:
                    g.put(x, wy, "a")
            elif style == "cape":
                g.put(x, wy, "d")
                g.put(x, wy + 1, "d")
                g.put(x, wy + 2, "a")


def _add_horns(g, affinity, rng):
    x0, y0, x1, y1 = _bbox(g)
    cx = (x0 + x1) // 2
    for hx in (cx - 3, cx + 3):
        g.put(hx, y0 - 1, "d")
        g.put(hx + (1 if hx < cx else -1), y0 - 2, "a")


def _add_halo(g, frame):
    x0, y0, x1, y1 = _bbox(g)
    cx = (x0 + x1) // 2
    for dx in (-2, -1, 0, 1):
        g.put(cx + dx, max(0, y0 - 3), "a")
    for x, y in ((x0 - 2, y0 + 1), (x1 + 2, y0 + 1), (cx - 5, y1 - 2), (cx + 5, y1 - 2)):
        if frame % 2 == 0:
            g.put(x, y, "w")


# ---------------------------------------------------------------- faces
def _face(g, eyes, mouth, state, frame, pal_key_under="o"):
    blink = state == "sleep" or (state == "idle" and frame % 4 == 3)
    for ex, ey in eyes:
        if state == "err":
            g.put(ex, ey, "a")
            g.put(ex, ey + 1, "a")
        elif blink:
            g.put(ex, ey, pal_key_under)
            g.put(ex, ey + 1, "eye")
        else:
            g.put(ex, ey, "eye")
            g.put(ex, ey + 1, "eye")
            if state in ("listen", "think", "happy"):
                g.put(ex, ey - 1, "shine")
    if state == "happy" and eyes:
        for ex, ey in eyes:
            g.put(ex - 1, ey + 2, "blush")
            g.put(ex + 1, ey + 2, "blush")
    if not mouth or state == "sleep":
        return
    mx, my = mouth
    if state in ("listen", "happy"):
        g.put(mx, my, "eye"); g.put(mx + 1, my, "eye")
        g.put(mx, my + 1, "blush"); g.put(mx + 1, my + 1, "blush")
    elif state == "err":
        g.put(mx - 1, my + 1, "eye"); g.put(mx, my, "eye"); g.put(mx + 1, my + 1, "eye")
    elif state == "think":
        g.put(mx, my, "eye")
    else:
        g.put(mx, my, "eye"); g.put(mx + 1, my, "eye")


# ---------------------------------------------------------------- render
def render_form(seed: int, hue: float, stage: int, affinity: str,
                state: str = "idle", frame: int = 0, scale: int = 8,
                plan: str = None) -> Image.Image:
    """Render one frame.  `plan` is the starter name; falls back via seed."""
    rng = random.Random(seed)
    if plan is None or plan not in BODY_PLANS:
        plan = list(BODY_PLANS)[seed % len(BODY_PLANS)]
    pal = palette(hue)
    g, eyes, mouth = _load_plan(plan)

    if stage >= 1:
        _add_feet(g, rng)
        _add_tail(g, affinity, rng)
    if stage >= 2:
        _add_wings(g, affinity, big=stage >= 3, rng=rng)
        _add_horns(g, affinity, rng)
    if stage >= 3:
        _add_halo(g, frame)
    _face(g, eyes, mouth, state, frame)

    img = Image.new("RGBA", (CANVAS, CANVAS), (0, 0, 0, 0))
    px = img.load()
    bob = 1 if (frame % 2 and state not in ("sleep", "err")) else 0
    for (x, y), key in g.cells.items():
        c = pal[key] if isinstance(key, str) else key
        yy = min(CANVAS - 1, y + bob)
        px[x, yy] = c
    # Outline pass for a crisp sticker look.
    for y in range(CANVAS):
        for x in range(CANVAS):
            if px[x, y][3]:
                continue
            for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                nx, ny = x + dx, y + dy
                if 0 <= nx < CANVAS and 0 <= ny < CANVAS and px[nx, ny][3] \
                        and px[nx, ny][:3] != pal["line"]:
                    px[x, y] = pal["line"]
                    break
    return img.resize((CANVAS * scale, CANVAS * scale), Image.NEAREST)


def render_egg(hue: float, frame: int = 0, scale: int = 8) -> Image.Image:
    pal = palette(hue)
    img = Image.new("RGBA", (CANVAS, CANVAS), (0, 0, 0, 0))
    px = img.load()
    tilt = 1 if frame % 2 else 0
    for y in range(6, 17):
        half = 3 if y in (6, 16) else (4 if y in (7, 8, 15) else 5)
        for x in range(CANVAS // 2 - half, CANVAS // 2 + half):
            xx = min(CANVAS - 1, max(0, x + (tilt if y < 11 else 0)))
            px[xx, y] = pal["o"] if (x + y) % 5 == 0 else pal["#"]
    for y in range(CANVAS):
        for x in range(CANVAS):
            if px[x, y][3]:
                continue
            for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                nx, ny = x + dx, y + dy
                if 0 <= nx < CANVAS and 0 <= ny < CANVAS and px[nx, ny][3]:
                    px[x, y] = pal["line"]
                    break
    return img.resize((CANVAS * scale, CANVAS * scale), Image.NEAREST)
