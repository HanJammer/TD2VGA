# -----------------------------------------------------------------------
# Test Drive 2: The Duel VGA patcher, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""TD2VGA stage 2: screens (intro, menu, car logos, track icons, gas station) from the Amiga version as `.VSH` archives.

The game draws these sprites at the positions from their headers (`blit2_own`, `blit2_or_own`), so the Amiga
images can keep their layout. Each archive gets an "on the fly" palette (`Palette(0, ...)`):
four of them fit on one screen (menu: logos of two cars, track icon, the menu itself).
Exceptions: the small car logo (`logS`) - the game draws several at once in the results table, so all
cars have it in a shared palette (`VPLS`, a separate resource in the `<auto>REAR` archive); gas station
(GASSTUFF) - fixed palette in DAC 64-95 (`GAS_FIRST`), because Esc from the station to the menu means five
"on the fly" palettes for four slots.

PC sprites the Amiga does not have separately (texts baked into its full screen) are replaced by
`blank` - 8x1 black pixels in a black spot of the screen (the x position stays when the game
uses it to time an animation, e.g. `bull` on the Accolade screen).
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Sequence

import numpy as np
from PIL import Image

from td2edit.fmt.archive import Archive
from td2edit.fmt.sprite import Sprite
from td2edit.vga.amiga import CAR_NAMES, AmigaDisks, _row_major, ilbm
from td2edit.vga.race import EGA_RGB
from td2edit.vga.vshapes import DYN_BASE, DYN_SIZE, PALETTE_NAME, ROLES, MPSprite, Palette, build_archive

__all__ = ["accolade", "gameopt", "gasstuff", "rear", "icon", "LOGS_PALETTE", "SCENERY", "build_all"]

LOGS_PALETTE = "VPLS"
SCENERY = {"TDS2": "sc1", "CCC": "rock", "EC_": "euro"}     # PC -> Amiga file prefix


# -- helpers ------------------------------------------------------------------------------------

def _crop(name: str, px: np.ndarray, x0: int, y0: int, x1: int, y1: int, *,
          clear0: bool = False, keyed: bool = False, hot=(0, 0)) -> MPSprite:
    """Cutout [x0, x1) x [y0, y1) of an Amiga screen (indices 0..31) as a sprite in slot 0 of the "on the fly" palette.

    Width padded on the right to a multiple of 8 (with 0 pixels). `clear0`: Amiga index 0
    (background) = transparent 0, otherwise black color 0 of the Amiga palette (DYN_BASE)."""
    x1 = x0 + -(-(x1 - x0) // 8) * 8
    reg = np.zeros((y1 - y0, x1 - x0), np.uint8)
    src = px[y0:y1, x0:min(x1, px.shape[1])]
    reg[:, :src.shape[1]] = src
    out = reg.astype(np.uint16) + DYN_BASE
    if clear0:
        out[reg == 0] = 0
    if src.shape[1] < reg.shape[1] and not clear0:
        out[:, src.shape[1]:] = DYN_BASE
    return MPSprite(name, out.astype(np.uint8), hot[0], hot[1], x0, y0, keyed=keyed)


def blank(name: str, px: np.ndarray, x: int = 0) -> MPSprite:
    """8x1 sprite of zeros in a fully black screen row (x stays)."""
    rows = np.nonzero(~px.any(axis=1))[0]
    return MPSprite(name, np.zeros((1, 8), np.uint8), 0, 0, x, int(rows[0]) if len(rows) else 0)


def _components(px: np.ndarray, grow: int = 3) -> list[tuple[int, int, int, int]]:
    """Rectangles (x0, y0, x1, y1) of groups of nonzero pixels (merged within radius `grow`)."""
    m = px != 0
    for _ in range(grow):                           # dilation with a cross
        d = m.copy()
        d[1:] |= m[:-1]; d[:-1] |= m[1:]; d[:, 1:] |= m[:, :-1]; d[:, :-1] |= m[:, 1:]
        m = d
    h, w = m.shape
    seen = np.zeros_like(m)
    out = []
    for y0, x0 in zip(*np.nonzero(m)):
        if seen[y0, x0]:
            continue
        stack, pts = [(y0, x0)], []
        seen[y0, x0] = True
        while stack:
            y, x = stack.pop()
            pts.append((y, x))
            for yy, xx in ((y + 1, x), (y - 1, x), (y, x + 1), (y, x - 1)):
                if 0 <= yy < h and 0 <= xx < w and m[yy, xx] and not seen[yy, xx]:
                    seen[yy, xx] = True
                    stack.append((yy, xx))
        ys, xs = np.array(pts).T
        sub = px[ys.min():ys.max() + 1, xs.min():xs.max() + 1] != 0
        if not sub.any():
            continue
        sy, sx = np.nonzero(sub)
        out.append((int(xs.min() + sx.min()), int(ys.min() + sy.min()),
                    int(xs.min() + sx.max() + 1), int(ys.min() + sy.max() + 1)))
    return sorted(out, key=lambda b: (b[1], b[0]))


def _pal(pal: Sequence[tuple[int, int, int]]) -> Palette:
    return Palette(0, list(pal)[:DYN_SIZE])


def _quantize(rgb: np.ndarray, pal: Sequence[tuple[int, int, int]]) -> np.ndarray:
    """Nearest palette color for each RGB pixel (h x w x 3) -> indices."""
    p = np.array(pal, np.int32)
    d = ((rgb[:, :, None, :].astype(np.int32) - p[None, None]) ** 2).sum(-1)
    return d.argmin(-1).astype(np.uint8)


def free_colours(counts: np.ndarray, pal: Sequence[tuple[int, int, int]], n: int) -> tuple[np.ndarray, list[int]]:
    """Frees `n` indices of a full palette: one by one, the one whose replacement by the nearest remaining gives
    the smallest total error (`counts` - number of pixels of each index that stay). Index 0 stays.
    Returns (lut: index -> index after merging, freed indices)."""
    P = np.array(pal, np.int64)
    keep, freed = set(range(len(pal))), []
    while len(freed) < n:
        def cost(i):
            rest = [k for k in keep if k != i]
            return counts[i] * ((P[rest] - P[i]) ** 2).sum(1).min() if counts[i] else 0
        i = min((k for k in keep if k != 0), key=cost)
        keep.discard(i)
        freed.append(i)
    rest = sorted(keep)
    lut = np.arange(len(pal))
    for i in freed:
        lut[i] = rest[int(((P[rest] - P[i]) ** 2).sum(1).argmin())]
    return lut, freed


def _pc(pc_arc: Archive, name: str) -> Sprite:
    return Sprite.from_resource(name, pc_arc.get(name), "ega")


# -- screens ----------------------------------------------------------------------------------------

# Layout as in TD2EGA (user's decision: PC layout, Amiga graphics). Logo `acc_` = Amiga logo pixels
# (`pics/title2`) aligned to the PC one (fewest differences), with the PC shape where the game needs it:
# in the bullet rows (`ACC_SLIT`: "A" crossbars and the middle stroke of "E" from PC - the slit eats them, red
# goes behind "E"; the lower Amiga "A" crossbar is dropped) and in the TM mark (PC has it on top, Amiga at the bottom).
# In the bullet rows (16-18, then a black slit) the A and E crossbars in PC shape, with edges in the colors
# of the Amiga edges, and vertical letter strokes from the Amiga; in row 19 the Amiga without its lower crossbar
# (only pixels the PC has too); the bottom PC row (the Amiga has one fewer) stays empty. PRESENTS and copyright
# from the Amiga at the `pres`, `copy` positions; bullet from PC in Amiga red.
BULL_RED = 18                   # Amiga color (E0 40 10, like PRESENTS) instead of EGA red (12)
ACC_PARTS = ("acc_", "pres", "copy")
ACC_SLIT = (16, 20)             # `acc_` rows: bullet 34-36 (16-18, PC shape) + 19 (lower Amiga crossbar)
ACC_TM_X = 256                  # from this column on (past "E") the TM mark: Amiga's, moved to the top as on PC


def _row_colours(px: np.ndarray) -> list[int]:
    """For each row of the Amiga logo the most common color of run interiors (without the end pixels)."""
    out = []
    for row in px:
        fill = Counter()
        x = 0
        while x < len(row):
            if not row[x]:
                x += 1
                continue
            e = x
            while e < len(row) and row[e]:
                e += 1
            seg = row[x:e]
            fill.update(seg[1:-1].tolist() if len(seg) > 2 else seg.tolist())
            x = e
        out.append(fill.most_common(1)[0][0] if fill else 0)
    return out


def _align(a: np.ndarray, pc: np.ndarray, reach: int = 4) -> tuple[int, int]:
    """Offset (dx, dy) of image `a` in `pc` coordinates with the fewest mask differences."""
    h, w = pc.shape
    best = None
    for dy in range(-reach, reach + 1):
        for dx in range(-reach, reach + 1):
            m = np.zeros((h, w), bool)
            ys, xs = np.nonzero(a)
            ok = (ys + dy >= 0) & (ys + dy < h) & (xs + dx >= 0) & (xs + dx < w)
            m[ys[ok] + dy, xs[ok] + dx] = True
            cost = int((m ^ (pc != 0)).sum())
            if best is None or cost < best[0]:
                best = (cost, dx, dy)
    return best[1], best[2]


def _logo_in_pc(px: np.ndarray, logo_box, e: np.ndarray) -> np.ndarray:
    """Amiga logo (`logo_box` in `pics/title2`) shifted onto the PC logo `e` (Amiga palette indices)."""
    x0, y0, x1, y1 = logo_box
    a = px[y0:y1, x0:x1]
    h, w = e.shape
    dx, dy = _align(a, e)
    am = np.zeros((h, w), np.uint8)
    ys, xs = np.nonzero(a)
    ok = (ys + dy >= 0) & (ys + dy < h) & (xs + dx >= 0) & (xs + dx < w)
    am[ys[ok] + dy, xs[ok] + dx] = a[ys[ok], xs[ok]]
    return am


def accolade_amiga(disks: AmigaDisks, e: np.ndarray) -> np.ndarray:
    """Amiga logo in the rectangle of the PC logo `e` (for tests and comparisons)."""
    px, _pal = ilbm(disks.get("pics/title2"))
    return _logo_in_pc(px, _components(px, grow=6)[0], e)


def accolade_logo(px: np.ndarray, logo_box, pc: Sprite, fixes=None) -> MPSprite:
    """`acc_`: Amiga logo (`logo_box` in `pics/title2`) in the PC rectangle, PC crossbars in the bullet rows,
    Amiga TM at the PC position; finally manual pixel fixes (`logofix`, `fixes=None` - from the file)."""
    e = np.asarray(pc.pixels).reshape(pc.height, -1)
    am = _logo_in_pc(px, logo_box, e)
    rows = _row_colours(am)
    out = am.copy()
    y0, y1 = ACC_SLIT
    for r in range(y0, y1 - 1):                         # bullet rows: PC shape (A and E crossbars)
        out[r] = _pc_runs(am[r], e[r], rows[r], am[r + 1:r + 4])
    r = y1 - 1                                          # row below the bullet: Amiga without its crossbar,
    out[r] = _edges_from(np.where(e[r] != 0, am[r], 0), am[r], am[r + 1])   # run ends in edge colors
    tm = am[:, ACC_TM_X:].copy()                        # Amiga TM (at the bottom there) - on top, as on PC
    out[:, ACC_TM_X:] = 0
    ty = np.nonzero(tm.any(1))[0]
    ey = np.nonzero((e[:, ACC_TM_X:] != 0).any(1))[0]
    if ty.size and ey.size:
        out[ey[0]:ey[0] + ty[-1] + 1 - ty[0], ACC_TM_X:] = tm[ty[0]:ty[-1] + 1]
    from td2edit.vga import logofix
    out = logofix.apply(out, fixes)
    pix = (out.astype(np.uint16) + DYN_BASE).astype(np.uint8)   # black background as on PC (drawn opaque)
    return MPSprite("acc_", pix, pc.hot_x, pc.hot_y, pc.x, pc.y)


ACC_STROKE = 10                 # PC run at most this wide with no Amiga run under it = a piece of a PC stroke


def _runs(m: np.ndarray) -> list[tuple[int, int]]:
    """Contiguous runs of True in a row: [(x0, x1)]."""
    d = np.diff(np.concatenate([[0], np.asarray(m, np.int8), [0]]))
    return list(zip(np.nonzero(d == 1)[0].tolist(), np.nonzero(d == -1)[0].tolist()))


def _pc_runs(a: np.ndarray, e: np.ndarray, fill: int, below: np.ndarray) -> np.ndarray:
    """Bullet row: PC shape (`e`) only where the PC has a crossbar - the rest as on the Amiga:

    * PC run at most 2 px wider than the only Amiga run under it (vertical stroke) - the Amiga run;
    * narrow PC run with no Amiga underneath (the leg of "A" in "LADE" starts higher on PC) - skipped;
    * crossbar: ends lying +/-2 px from the ends of Amiga strokes snapped to them (no 1 px bumps),
      edges in the edge color of the Amiga stroke (an end without an Amiga stroke - color of the first Amiga pixel
      below it in `below`, e.g. the dark slant of the left leg of "A"), middle - Amiga pixel underneath or row fill."""
    ar = _runs(a != 0)
    out = np.zeros_like(a)
    for x0, x1 in _runs(e != 0):
        over = [(s, t) for s, t in ar if s < x1 and t > x0]
        if not over:
            if x1 - x0 > ACC_STROKE:
                out[x0:x1] = fill
            continue
        if len(over) == 1 and x1 - x0 <= over[0][1] - over[0][0] + 2:
            s, t = over[0]                              # vertical stroke: Amiga run unchanged
            out[s:t] = a[s:t]
            continue
        snap0, snap1 = abs(over[0][0] - x0) <= 2, abs(over[-1][1] - x1) <= 2
        if snap0:
            x0 = over[0][0]
        if snap1:
            x1 = over[-1][1]
        for x in range(x0, x1):
            inner = [(s, t) for s, t in over if s < x < t - 1]
            out[x] = a[x] if inner else fill
        out[x0] = a[over[0][0]] if snap0 else _first_below(below, x0, a[over[0][0]])
        out[x1 - 1] = a[over[-1][1] - 1] if snap1 else _first_below(below, x1 - 1, a[over[-1][1] - 1])
    return out


def _first_below(below: np.ndarray, x: int, default: int) -> int:
    col = below[:, x]
    nz = col[col != 0]
    return int(nz[0]) if nz.size else int(default)


def _edges_from(row: np.ndarray, am: np.ndarray, below: np.ndarray) -> np.ndarray:
    """Ends of `row` runs (>= 3 px) cut from the middle of an Amiga crossbar (`am` lit next to the end) -
    in the colors of the run ends of the row below (+/-2 px): otherwise they have the middle color while the legs
    below them have edges."""
    out = row.copy()
    br = _runs(below != 0)
    n = len(row)
    for x0, x1 in _runs(row != 0):
        if x1 - x0 < 3:
            continue
        for s, t in br:
            if x0 > 0 and am[x0 - 1] and abs(s - x0) <= 2:
                out[x0] = below[s]
            if x1 < n and am[x1] and abs(t - x1) <= 2:
                out[x1 - 1] = below[t - 1]
    return out


def accolade(disks: AmigaDisks, pc_arc: Archive) -> Archive:
    """ACCOLADE: `acc_` PC shape in Amiga colors, `pres` PRESENTS and `copy` copyright from the Amiga
    at the PC positions, `bull` from PC."""
    px, pal = ilbm(disks.get("pics/title2"))
    comps = _components(px, grow=6)
    if len(comps) != len(ACC_PARTS):
        raise ValueError("title2: %d elementów zamiast 3" % len(comps))
    items = []
    for name, _d in pc_arc.entries:
        if name == "acc_":
            items.append((name, accolade_logo(px, comps[0], _pc(pc_arc, name))))
        elif name in ACC_PARTS:
            ax0, ay0, ax1, ay1 = comps[ACC_PARTS.index(name)]
            p = _pc(pc_arc, name)
            ys, xs = np.nonzero(np.asarray(p.pixels).reshape(p.height, -1))
            dx = (p.x + int(xs.min()) + p.x + int(xs.max()) + 1 - ax0 - ax1) // 2
            dy = min(p.y + int(ys.min()) - ay0, px.shape[0] - ay1)    # Amiga copyright 7 rows, PC 5
            canvas = np.zeros_like(px)
            canvas[ay0 + dy:ay1 + dy, ax0 + dx:ax1 + dx] = px[ay0:ay1, ax0:ax1]
            nx0 = (ax0 + dx) & ~7
            items.append((name, _crop(name, canvas, nx0, ay0 + dy, ax1 + dx, ay1 + dy)))
        elif name == "bull":
            items.append((name, bull(_pc(pc_arc, "bull"))))
        else:
            items.append((name, blank(name, px)))
    from td2edit.vga import sound
    return sound.add(build_archive(items, _pal(pal)), sound.ACCOLADE, sound.accolade(disks))


def bull(pc: Sprite) -> MPSprite:
    """Bullet from PC in Amiga colors: black -> color 0 of the Amiga palette, EGA red -> BULL_RED."""
    p = np.asarray(pc.pixels).reshape(pc.height, -1)
    if set(np.unique(p).tolist()) - {0, 12}:
        raise ValueError("bull: oczekiwane kolory EGA 0 i 12")
    pix = np.where(p == 12, DYN_BASE + BULL_RED, DYN_BASE).astype(np.uint8)
    return MPSprite("bull", pix, pc.hot_x, pc.hot_y, pc.x, pc.y)


def _bbox(px: np.ndarray) -> tuple[int, int, int, int]:
    ys, xs = np.nonzero(px)
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


GAMEOPT_RED = {12: 15, 4: 12}   # EGA light / dark red -> reds of the Amiga "RACE AGAINST:" text
FRAME_YELLOW = (255, 255, 85)   # field frames as in EGA (color 14); Amiga: red / blue
LABEL_LIME = (85, 255, 85)      # texts above the bottom fields as in EGA (color 10); Amiga: blue
LABEL_SHADE = (0, 170, 0)       # their right shadow (Amiga: brown)
FRAME_IN = 2                    # field frame in the sprite from x + 2 to x + w - 3, from y to y + h - 1: there the game
                                # draws the inner line of the white selection frame (second line 1 px outside)


def _box(px: np.ndarray, rect, ring: int, w: int) -> np.ndarray:
    """Amiga field (`rect` with a frame on the border) widened to `w` - 2*FRAME_IN: interior extended
    by repeating the edge columns, frame in color `ring`; returns a sprite of width `w`."""
    x0, y0, x1, y1 = rect
    inner = px[y0 + 1:y1 - 1, x0 + 1:x1 - 1]
    extra = w - 2 * FRAME_IN - (x1 - x0)
    if extra < 0:
        raise ValueError("pole szersze niż sprite")
    left = extra // 2
    inner = np.concatenate([np.repeat(inner[:, :1], left, 1), inner,
                            np.repeat(inner[:, -1:], extra - left, 1)], axis=1)
    box = np.full((y1 - y0, inner.shape[1] + 2), ring, np.uint8)
    box[1:-1, 1:-1] = inner
    out = np.zeros((y1 - y0, w), np.uint8)
    out[:, FRAME_IN:FRAME_IN + box.shape[1]] = box
    return out


def _pc_red(p: Sprite) -> np.ndarray:
    """PC text (EGA reds 12 and 4) in Amiga reds."""
    e = np.asarray(p.pixels).reshape(p.height, -1)
    if set(np.unique(e).tolist()) - {0} - set(GAMEOPT_RED):
        raise ValueError("%s: kolory EGA spoza czerwieni" % p.name)
    pix = np.zeros(e.shape, np.uint8)
    for k, v in GAMEOPT_RED.items():
        pix[e == k] = DYN_BASE + v
    return pix


def gameopt(disks: AmigaDisks, pc_arc: Archive) -> Archive:
    """GAMEOPT (menu) in PC layout: Amiga `pics/gameoptionscreen` fields at the centers of the PC fields, with
    the frame where the game puts the white selection frame (`FRAME_IN`); texts "RACE AGAINST:" (`txt0`),
    "SELECT:" (`txt1`) and the cross (`arrw`) from PC in Amiga reds (the Amiga title is twice as tall).
    The Amiga hint "USE JOYSTICK TO SELECT" is dropped (PC does not have it).

    The game draws the fields with OR over the car logos and the track icon (keyed flag, transparent background)."""
    px, pal = ilbm(disks.get("pics/gameoptionscreen"))
    comps = _components(px)
    top = []                                # CLOCK, COMPUTER up to the first empty row (without hint icons)
    for x0, y0, x1, y1 in (b for b in comps if 26 < b[1] < 60 and b[2] - b[0] > 80):
        end = y0 + int(np.argmin(px[y0:y1, x0:x1].any(axis=1)))
        bx0, by0, bx1, by1 = _bbox(px[y0:end, x0:x1])
        top.append((x0 + bx0, y0 + by0, x0 + bx1, y0 + by1))
    boxes = _frames(px, 165, 137, 196)                             # 4 frames of the bottom row
    if len(top) != 2 or len(boxes) != 4:
        raise ValueError("gameoptionscreen: nie ten układ (%d, %d)" % (len(top), len(boxes)))
    rects = {"cloc": top[0], "comp": top[1], "ycar": boxes[0], "ocar": boxes[1],
             "scen": boxes[2], "inst": boxes[3]}
    px, pal, ring = _pc_colours(px, pal, top, boxes)
    items = []
    for name, _d in pc_arc.entries:
        if name in rects:
            p = _pc(pc_arc, name)
            ax0, ay0, ax1, ay1 = rects[name]
            w = -(-(ax1 - ax0 + 2 * FRAME_IN) // 8) * 8                # width in bytes
            h = ay1 - ay0
            x = min(max(0, (2 * p.x + p.width - w) // 2), 320 - w)     # center of the PC field, within the screen
            y = min(max(0, (2 * p.y + p.height - h) // 2), 199 - h)   # the white frame reaches y + h
            b = _box(px, rects[name], ring, w)
            pix = np.where(b == 0, 0, b.astype(np.uint16) + DYN_BASE).astype(np.uint8)   # Amiga 0 transparent
            items.append((name, MPSprite(name, pix, p.hot_x, p.hot_y, x, y, keyed=True)))
        elif name in ("txt0", "txt1", "arrw"):
            p = _pc(pc_arc, name)
            items.append((name, MPSprite(name, _pc_red(p), p.hot_x, p.hot_y, p.x, p.y, keyed=True)))
        else:
            items.append((name, blank(name, px)))
    from td2edit.vga import sound
    return sound.add(build_archive(items, _pal(pal)), sound.ACCOLADE, sound.accolade(disks))


def _pc_colours(px: np.ndarray, pal, top, boxes):
    """Colors as in EGA: yellow frames of all fields, bottom field texts lime (with a green shadow).
    Returns (pixels, palette, index of the frame yellow)."""
    ring = np.zeros(px.shape, bool)
    for x0, y0, x1, y1 in list(top) + list(boxes):
        ring[y0:y1, x0:x1] = True
        ring[y0 + 1:y1 - 1, x0 + 1:x1 - 1] = False
    label, shade = np.zeros(px.shape, bool), np.zeros(px.shape, bool)
    for x0, y0, x1, y1 in boxes:                    # text: top band of the field, pixels 29 (face) and 16 (shadow)
        band = (slice(y0 + 1, y0 + 15), slice(x0 + 1, x1 - 1))
        label[band] = px[band] == 29
        shade[band] = px[band] == 16
    if not label.any() or not shade.any():
        raise ValueError("gameoptionscreen: nie ma napisów pól w kolorach 29/16")
    lut, (fy, fl, fs) = free_colours(np.bincount(px[~(ring | label | shade)], minlength=len(pal)), pal, 3)
    out = lut[px].astype(np.uint8)
    out[ring], out[label], out[shade] = fy, fl, fs
    new = list(pal)
    new[fy], new[fl], new[fs] = FRAME_YELLOW, LABEL_LIME, LABEL_SHADE
    return out, new, fy


def _frames(px: np.ndarray, row: int, y0: int, y1: int) -> list[tuple[int, int, int, int]]:
    """Frames in row `row`: pairs of vertical edges of the same color as the first one."""
    r = px[row]
    edge = r[np.nonzero(r)[0][0]]
    xs = [x for x in range(len(r)) if r[x] == edge]
    return [(xs[i], y0, xs[i + 1] + 1, y1) for i in range(0, len(xs) - 1, 2)]


def _car_rgb(disks: AmigaDisks, car: str):
    """Screen `<car>.rear` and the car rectangle: rows up to the first empty one below the car (without the text
    "PLEASE ENTER YOUR NAME" - for the Dodge and Mustang it merged with the car into one element)."""
    px, pal = ilbm(disks.get("cars/%s.rear" % car))
    y = int(np.nonzero(px.any(axis=1))[0][0])
    while y < px.shape[0] and px[y].any():
        y += 1
    return px, pal, _bbox(px[:y])


LOGS_SEED = 1                   # k-means of the thumbnail palette: fixed seed, same result on every build


def logs_palette(disks: AmigaDisks, cars: Sequence[str] = tuple(CAR_NAMES), size=(64, 24)) -> Palette:
    """Shared palette of the small logos of all cars: k-means (31 colors + black) over car pixels
    scaled down to the PC size, each car with the same weight (no background). Median cut over the whole strip
    gave most colors to red cars and black - Ruf, GTO and Dodge came out washed out."""
    xs, ws = [], []
    for car in cars:
        rgb, mask = _logs_rgb(disks, car, size, with_mask=True)
        v = rgb[mask].astype(float)
        xs.append(v)
        ws.append(np.full(len(v), 1.0 / len(v)))
    x, wt = np.concatenate(xs), np.concatenate(ws)
    k = DYN_SIZE - 1
    rng = np.random.default_rng(LOGS_SEED)
    cen = [x[rng.choice(len(x), p=wt / wt.sum())]]
    for _ in range(k - 1):                                          # k-means++
        d2 = np.min(((x[:, None] - np.array(cen)[None]) ** 2).sum(2), axis=1)
        p = wt * d2
        cen.append(x[rng.choice(len(x), p=p / p.sum())])
    cen = np.array(cen)
    for _ in range(60):
        lab = np.argmin(((x[:, None] - cen[None]) ** 2).sum(2), axis=1)
        for c in range(k):
            sel = lab == c
            if sel.any():
                cen[c] = (x[sel] * wt[sel, None]).sum(0) / wt[sel].sum()
    cols = sorted(tuple(int(round(v)) for v in c) for c in cen)
    return Palette(0, [(0, 0, 0)] + sorted(cols, key=sum))


def _logs_rgb(disks: AmigaDisks, car: str, size, with_mask: bool = False):
    px, pal, (x0, y0, x1, y1) = _car_rgb(disks, car)
    P = np.array(list(pal) + [(0, 0, 0)] * (256 - len(pal)), np.uint8)
    w, h = size
    src = Image.fromarray(P[px[y0:y1, x0:x1]])
    scale = min(w / (x1 - x0), h / (y1 - y0))
    sw, sh = max(1, round((x1 - x0) * scale)), max(1, round((y1 - y0) * scale))
    img = np.zeros((h, w, 3), np.uint8)
    at = (slice(h - sh, h), slice((w - sw) // 2, (w - sw) // 2 + sw))
    img[at] = np.array(src.resize((sw, sh), Image.Resampling.BOX))
    if not with_mask:
        return img
    mask = np.zeros((h, w), bool)
    cover = Image.fromarray((px[y0:y1, x0:x1] != 0).astype(np.uint8) * 255).resize((sw, sh), Image.Resampling.BOX)
    mask[at] = np.array(cover) > 64
    return img, mask


def rear(disks: AmigaDisks, car: str, pc_arc: Archive, logs_pal: Palette) -> Archive:
    """`<AUTO>REAR`: `logL` = the car from the `<car>.rear` screen (Amiga position, without the text below),
    `logS` = the same car scaled down to the PC size, in the shared palette `VPLS`."""
    px, pal, (x0, y0, x1, y1) = _car_rgb(disks, car)
    items = []
    for name, _d in pc_arc.entries:
        if name == "logL":
            items.append((name, _crop(name, px, x0 & ~7, y0, x1, y1)))
        elif name == "logS":
            pc = _pc(pc_arc, name)
            h, w = pc.pixels.shape
            idx = _quantize(_logs_rgb(disks, car, (w, h)), logs_pal.colors)
            idx[idx == 0] = 0
            s = MPSprite(name, np.where(idx == 0, 0, idx.astype(np.uint16) + DYN_BASE).astype(np.uint8),
                         pc.hot_x, pc.hot_y, pc.x, pc.y)
            s.pal = LOGS_PALETTE
            items.append((name, s))
        else:
            items.append((name, _row_major(name, pc_arc.get(name))))
    return build_archive(items, _pal(pal), extra={LOGS_PALETTE: logs_pal})


def icon(disks: AmigaDisks, scn: str, pc_arc: Archive) -> Archive:
    """`<TRACK>ICON`: `picl` = the `<scn>_icon` screen without the joystick hint (the game writes its own),
    `pics` = the first screenshot from that screen scaled down to the PC size (without screenshots - the PC
    thumbnail in the screen palette)."""
    px, pal = ilbm(disks.get("scen/%s_icon" % scn))
    keep = px.copy()
    comps = _components(px)
    hint = [b for b in comps if b[1] > 140 and b[0] > 160]          # USE JOYSTICK TO SELECT
    for x0, y0, x1, y1 in hint:
        keep[y0:y1, x0:x1] = 0
    keep[:8] = 0
    keep[188:] = 0
    x0, y0, x1, y1 = _bbox(keep)
    # column of screenshots at the left edge (euro_icon is one full-screen picture - no screenshots)
    shots = [b for b in comps if b[0] < 20 and 100 < b[2] - b[0] and b[2] <= 200]
    items = []
    for name, _d in pc_arc.entries:
        if name == "picl":
            items.append((name, _crop(name, keep, x0 & ~7, y0, x1, y1)))
        elif name == "pics" and shots:
            pc = _pc(pc_arc, name)
            h, w = pc.pixels.shape
            sx0, sy0, sx1, sy1 = _first_shot(px, shots[0])
            P = np.array(list(pal) + [(0, 0, 0)] * (256 - len(pal)), np.uint8)
            rgb = np.array(Image.fromarray(P[px[sy0:sy1, sx0:sx1]]).resize((w, h), Image.Resampling.BOX))
            idx = _quantize(rgb, pal[:DYN_SIZE])
            items.append((name, MPSprite(name, (idx.astype(np.uint16) + DYN_BASE).astype(np.uint8),
                                         pc.hot_x, pc.hot_y, pc.x, pc.y)))
        elif name == "pics":
            # no screenshots on the Amiga screen (European Challenge: just flags, as on PC) - PC thumbnail
            # in the screen palette (the Amiga palette is the EGA colors); the 16-color PC sprite was drawn wrong
            pc = _pc(pc_arc, name)
            rgb = np.array(EGA_RGB, np.uint8)[np.asarray(pc.pixels) & 15]
            idx = _quantize(rgb, pal[:DYN_SIZE])
            items.append((name, MPSprite(name, (idx.astype(np.uint16) + DYN_BASE).astype(np.uint8),
                                         pc.hot_x, pc.hot_y, pc.x, pc.y)))
        else:
            items.append((name, _row_major(name, pc_arc.get(name))))
    return build_archive(items, _pal(pal))


def _first_shot(px: np.ndarray, box) -> tuple[int, int, int, int]:
    """First (top) screenshot from the screenshot column: up to the first fully black row."""
    x0, y0, x1, y1 = box
    for y in range(y0 + 10, y1):
        if not px[y, x0:x1].any():
            return x0, y0, x1, y
    return x0, y0, x1, y0 + (y1 - y0) // 3


# station signs: PC name -> Amiga name with the same content (the rest stay from PC)
GAS_SIGNS = {"kevn": "bruc", "blah": "brad", "tony": "john", "lavn": "rand", "donm": "tres"}


# station palette fixed in DAC 64-95 (rival / showroom table range): from the station after a race Esc goes
# back to the menu, which draws three "on the fly" palettes in the buffer (GAMEOPT, VPLS, icon) - together with
# the station (GASSTUFF + `<auto>ST`) that is five palettes for four slots, and during the crossfade the station
# got the menu colors. Range 64-95 is free on the end-of-race screen (dashboard 16-63, stage 96-127) and the
# station; the showroom table VPSB (64-67) is never on screen together with the station.
GAS_FIRST = ROLES["rival"][0]


def gasstuff(disks: AmigaDisks, pc_arc: Archive, scn: str = "rock") -> Archive:
    """GASSTUFF: `gast` = Amiga station `<scn>_gasstation` (with the "Joe's" sign under the stage signs),
    Amiga signs with the same content as on PC at the PC sign position (bottom aligned). Fixed palette
    from `GAS_FIRST` (not "on the fly")."""
    px, pal = ilbm(disks.get("scen/%s_gasstation" % scn))
    from td2edit.vga.amiga import ppkc, read_sprite
    signs = {n: read_sprite(n, d) for n, d in ppkc(disks.get("scen/%s_gasstation.shp" % scn)).items()}
    x0, y0, x1, y1 = _bbox(px)
    items = []
    for name, data in pc_arc.entries:
        if name == "gast":
            items.append((name, _crop(name, px, 0, y0, 320, y1)))
        elif GAS_SIGNS.get(name) in signs:
            pc, a = _pc(pc_arc, name), signs[GAS_SIGNS[name]]
            h = a.pixels.shape[0]
            v = np.where(a.pixels == 0, 0, a.pixels.astype(np.uint16) + DYN_BASE).astype(np.uint8)
            items.append((name, MPSprite(name, v, pc.hot_x, pc.hot_y, pc.x,
                                         pc.y + pc.pixels.shape[0] - h)))
        else:
            items.append((name, _row_major(name, data)))    # .VSH without UNFLIP: PC sprite row by row
    for _name, it in items:
        if isinstance(it, MPSprite):
            it.pixels = np.where(it.pixels >= DYN_BASE, it.pixels - DYN_BASE + GAS_FIRST, it.pixels).astype(np.uint8)
    return build_archive(items, Palette(GAS_FIRST, list(pal)[:DYN_SIZE]))


def build_all(disks: AmigaDisks, pc_dir, out_dir) -> list[str]:
    """All screens for which PC and Amiga files exist; returns the names of written files."""
    from pathlib import Path
    pc_dir, out_dir = Path(pc_dir), Path(out_dir)
    done = []

    def put(stem: str, arc: Archive):
        (out_dir / (stem + ".VSH")).write_bytes(arc.to_bytes())
        done.append(stem + ".VSH")

    def pc(stem: str) -> Archive | None:
        p = pc_dir / (stem + ".PES")
        return Archive.read_file(p) if p.exists() else None

    if (a := pc("ACCOLADE")):
        put("ACCOLADE", accolade(disks, a))
    if (a := pc("GAMEOPT")):
        put("GAMEOPT", gameopt(disks, a))
    if (a := pc("GASSTUFF")):
        put("GASSTUFF", gasstuff(disks, a))
    lp = logs_palette(disks)
    for car, stem in CAR_NAMES.items():
        if (a := pc(stem + "REAR")):
            put(stem + "REAR", rear(disks, car, a, lp))
    for stem, scn in SCENERY.items():
        if (a := pc(stem + "ICON")):
            put(stem + "ICON", icon(disks, scn, a))
    return done


def _main(argv: list[str]) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m td2edit.vga.screens",
                                 description="Ekrany TD2 z wersji Amiga jako archiwa .VSH")
    ap.add_argument("pc_dir", help="katalog z plikami gry PC (TD2)")
    ap.add_argument("out_dir", help="katalog na pliki .VSH (np. kopia gry w work/)")
    ap.add_argument("--ports", default="Ports", help="katalog z wersjami Amiga/ST")
    a = ap.parse_args(argv)
    for name in build_all(AmigaDisks(a.ports), a.pc_dir, a.out_dir):
        print(name)
    return 0


if __name__ == "__main__":
    import sys
    raise SystemExit(_main(sys.argv[1:]))
