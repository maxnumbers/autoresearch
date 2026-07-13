"""Procedural pixel-art companion renderer.

Hand-drawn sprites can't cover 16 starters x branching evolutions, so forms
are grown from a deterministic genome seed: a mirrored cellular body, eyes,
belly, and per-affinity accessories, rendered at 1px-per-cell and upscaled
with NEAREST so it stays crisp on the 240x280 LCD.  Same seed -> same
creature, forever.
"""
from __future__ import annotations
import colorsys
import random

from PIL import Image

GRID = 16          # logical canvas (square)
CX = GRID // 2     # mirror axis (left half generated, mirrored right)


def _rgb(h, l, s):
    r, g, b = colorsys.hls_to_rgb(h % 1.0, max(0.0, min(1.0, l)), max(0.0, min(1.0, s)))
    return int(r * 255), int(g * 255), int(b * 255)


def palette(hue: float):
    return {
        "body": _rgb(hue, 0.62, 0.62),
        "shade": _rgb(hue, 0.42, 0.55),
        "belly": _rgb(hue, 0.82, 0.55),
        "line": _rgb(hue, 0.16, 0.45),
        "accent": _rgb(hue + 0.45, 0.65, 0.75),
        "eye": (24, 22, 38),
        "shine": (250, 250, 255),
    }


def _body_mask(rng: random.Random, stage: int):
    # Silhouette varies per genome: squat, tall, round, or lopsided-cute.
    rx = 3.0 + 0.6 * stage + rng.uniform(-0.4, 0.7)
    ry = 3.4 + 0.7 * stage + rng.uniform(-0.6, 0.8)
    cy = 8.5 + rng.uniform(-0.7, 0.5)
    mask = [[False] * GRID for _ in range(GRID)]
    for y in range(2, GRID):
        for x in range(CX):
            d = ((x - (CX - 0.5)) / rx) ** 2 + ((y - cy) / ry) ** 2
            p = 0.95 if d < 0.6 else (0.62 if d < 1.0 else (0.10 if d < 1.45 else 0.0))
            if rng.random() < p:
                mask[y][x] = mask[y][GRID - 1 - x] = True
    # One smoothing pass keeps blobs cohesive but preserves character.
    out = [[False] * GRID for _ in range(GRID)]
    for y in range(GRID):
        for x in range(GRID):
            n = sum(mask[y + dy][x + dx]
                    for dy in (-1, 0, 1) for dx in (-1, 0, 1)
                    if 0 <= y + dy < GRID and 0 <= x + dx < GRID)
            out[y][x] = n >= 5 if mask[y][x] else n >= 6
    # Guarantee a face plate so eyes always sit on body.
    for y in range(6, 11):
        for x in range(CX - 3, CX + 3):
            out[y][x] = True
    return out


def _accessory(px, mask, affinity, pal, rng):
    top = min(y for y in range(GRID) for x in range(GRID) if mask[y][x])
    if affinity == "spark":      # lightning antenna
        for dy, dx in ((1, 0), (2, 1), (3, 0), (4, 1)):
            px[CX + dx - 1, max(0, top - dy)] = pal["accent"]
    elif affinity == "logic":    # antenna with a signal dot
        for dy in (1, 2):
            px[CX, max(0, top - dy)] = pal["line"]
        px[CX, max(0, top - 3)] = pal["accent"]
    elif affinity == "heart":    # round ears
        for x in (CX - 3, CX + 2):
            px[x, max(0, top - 1)] = pal["body"]
            px[x, max(0, top - 2)] = pal["belly"]
    elif affinity == "wild":     # pointed horns
        for x, d in ((CX - 3, 1), (CX + 2, 1), (CX - 3, 2), (CX + 2, 2)):
            px[x, max(0, top - d)] = pal["shade"]
    elif affinity == "dream":    # floating sparkles
        for x, y in ((CX - 5, top), (CX + 4, max(0, top - 2)), (CX - 4, max(0, top - 3))):
            if rng.random() < 0.9:
                px[x, y] = pal["shine"]
    elif affinity == "order":    # flat crown
        for x in range(CX - 2, CX + 2):
            px[x, max(0, top - 1)] = pal["accent"]
        px[CX - 1, max(0, top - 2)] = pal["accent"]


def render_form(seed: int, hue: float, stage: int, affinity: str,
                state: str = "idle", frame: int = 0, scale: int = 8) -> Image.Image:
    """Render one animation frame of a companion form as RGBA."""
    rng = random.Random(seed)
    pal = palette(hue)
    mask = _body_mask(rng, stage)
    img = Image.new("RGBA", (GRID, GRID), (0, 0, 0, 0))
    px = img.load()

    bob = 1 if (frame % 2 and state not in ("sleep", "err")) else 0
    belly_cy, belly_r = 10.5, 1.6 + 0.35 * stage
    for y in range(GRID):
        for x in range(GRID):
            if not mask[y][x]:
                continue
            yy = min(GRID - 1, y + bob)
            d = ((x - (CX - 0.5)) / belly_r) ** 2 + ((y - belly_cy) / belly_r) ** 2
            c = pal["belly"] if d < 1.0 else (pal["shade"] if rng.random() < 0.12 else pal["body"])
            px[x, yy] = c
    # Outline pass.
    for y in range(GRID):
        for x in range(GRID):
            if px[x, y][3]:
                continue
            for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                nx, ny = x + dx, y + dy
                if 0 <= nx < GRID and 0 <= ny < GRID and px[nx, ny][3] and px[nx, ny][:3] != pal["line"]:
                    px[x, y] = pal["line"]
                    break

    # Face: eyes + mouth by state.
    ey = 7 + bob
    exl, exr = CX - 3, CX + 2
    blink = state == "sleep" or (state == "idle" and frame % 4 == 3)
    if state == "err":
        for x0 in (exl, exr):
            px[x0, ey] = px[x0 + 1, ey + 1] = pal["eye"]
            px[x0 + 1, ey] = px[x0, ey + 1] = pal["eye"]
    elif state == "happy":
        for x0 in (exl, exr):
            px[x0, ey] = px[x0 + 1, ey - 1] = pal["eye"]
    elif blink:
        for x0 in (exl, exr):
            px[x0, ey] = px[x0 + 1, ey] = pal["eye"]
    else:
        for x0 in (exl, exr):
            for dy in (0, 1):
                for dx in (0, 1):
                    px[x0 + dx, ey + dy] = pal["eye"]
            px[x0 if state in ("listen", "think") else x0 + 1, ey] = pal["shine"]
    my = ey + 3
    if state in ("listen", "happy"):
        px[CX - 1, my] = px[CX, my] = pal["eye"]          # open mouth
        px[CX - 1, my + 1] = px[CX, my + 1] = pal["belly"]
    elif state == "think":
        px[CX, my] = pal["eye"]
    elif state != "sleep":
        px[CX - 1, my] = px[CX, my] = pal["eye"]

    _accessory(px, mask, affinity, pal, rng)
    if stage >= 2:  # little wing nubs
        wy = 9 + bob
        for x, d in ((1, 0), (GRID - 2, 0), (2, 1), (GRID - 3, 1)):
            px[x, wy + d] = pal["accent"]
    if stage >= 3:  # mythic aura
        for x, y in ((0, 4), (GRID - 1, 4), (1, 1), (GRID - 2, 1), (CX, 0)):
            if frame % 2 == 0:
                px[x, y] = pal["shine"]

    return img.resize((GRID * scale, GRID * scale), Image.NEAREST)


def render_egg(hue: float, frame: int = 0, scale: int = 8) -> Image.Image:
    """A wobbling egg for adoption/resurrection screens."""
    pal = palette(hue)
    img = Image.new("RGBA", (GRID, GRID), (0, 0, 0, 0))
    px = img.load()
    tilt = 1 if frame % 2 else 0
    for y in range(4, 14):
        half = 3 if y in (4, 13) else (4 if y in (5, 6, 12) else 5)
        for x in range(CX - half, CX + half):
            xx = min(GRID - 1, max(0, x + (tilt if y < 8 else 0)))
            px[xx, y] = pal["belly"] if (x + y) % 5 == 0 else pal["body"]
    for y in range(4, 14):
        for x in range(GRID):
            if px[x, y][3]:
                continue
            for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                nx, ny = x + dx, y + dy
                if 0 <= nx < GRID and 0 <= ny < GRID and px[nx, ny][3]:
                    px[x, y] = pal["line"]
                    break
    return img.resize((GRID * scale, GRID * scale), Image.NEAREST)
