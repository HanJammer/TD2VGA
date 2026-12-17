# -----------------------------------------------------------------------
# Test Drive 2: The Duel VGA patcher, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""TD2VGA: car screens from the Amiga version - showroom (`<AUTO>ST`) and dashboard (`<AUTO>DASH`) as `.VSH`.

Technical notes: docs/notes_carscreens.md. CLI::

    python -m td2edit.vga.carscreens PC_DIR OUTPUT_DIR [--ports Ports]

**Showroom / car selection** (`car_select`, `showroom_drive` in game_flow.md 4.6, 4.8). The game draws
`carM` (AND) + `carS` (OR) at point (160, 80) on the `blue` background from TESTDRV2, `logo` with OR at its
own place and `stat` (specifications) at its own place. In the showroom `carS`, window frames from `.SS` and
wheels `frm*`/`rrm*` - as a copy at a point (x, y) moving left. From the Amiga (`cars/<auto>.sideview.shp`,
`.anim.shp`, palette `.st.p`) we take `gcar`, `logo`, window frames and wheels; their Amiga x/y are
consistent with each other, so the whole set gets one offset that puts the bottom and center of `gcar`
on the PC `carS`. Window frame names are dictated by the PC `<AUTO>.SS` (`res_find_list`), so the archive
has PC names but Amiga images (`_window_map`). `stat` stays from PC (on the Amiga it is a 640x200
hi-res image, the text would not fit in 320 px) - recolored to the 4 colors of the Amiga `.sb`.
Background `blue` (TESTDRV2) <- `pics/bluestat` from the Amiga.

**Dashboard** - see `dash_archive`.
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

import numpy as np

from td2edit.fmt.archive import Archive
from td2edit.fmt.sprite import Sprite
from td2edit.vga.amiga import CAR_NAMES, AmigaDisks, AmigaSprite, _mask_for, _row_major, cmap, ilbm, ppkc, read_sprite
from td2edit.vga.raceshapes import DIGIT_VALUE
from td2edit.vga.vshapes import DYN_BASE, DYN_SIZE, ROLES, MPSprite, Palette, build_archive
from td2edit.vga import sound

__all__ = ["shp", "read_ss", "window_map", "st_archive", "blue", "dash_archive", "build_all",
           "STAT_PALETTE", "SB_OF_EGA"]

STAT_PALETTE = "VPSB"           # second palette of the ST archive: 4 colors of the Amiga `.sb` (spec table)
STAT_FIRST = ROLES["rival"][0]  # fixed in DAC 64-67: the table stays on screen after leaving the showroom,
                                # and the "on the fly" slots are already taken by the menu (rival range lives
                                # only during the race)
SHOW_X, SHOW_Y = 160, 80        # point where car_select draws the car (blit_*_hot)
# EGA colors of the PC spec table -> Amiga `.sb` colors (0 black, 1 background, 2 grid, 3 curve)
SB_OF_EGA = {15: 1, 8: 0, 0: 0, 7: 2, 9: 3}


# -- Amiga files ---------------------------------------------------------------------------------

def shp(disks: AmigaDisks, path: str) -> dict[str, AmigaSprite]:
    """Amiga sprite archive. Some files (`f40.anim.shp`, `p959.anim.shp`, `p959dash.shp`)
    have the length of the rest of the file (u32 BE) instead of "PPkc" - layout otherwise the same."""
    data = disks.get(path)
    if data[:4] != b"PPkc":
        if struct.unpack_from(">I", data, 0)[0] != len(data) - 4:
            raise ValueError("%s: ani PPkc, ani długość" % path)
        data = b"PPkc" + data[4:]
    return {n: read_sprite(n, d) for n, d in ppkc(data).items()}


def read_ss(data: bytes) -> tuple[int, int, int, list[str]]:
    """PC `<AUTO>.SS`: ``frames, in_place, ticks, names`` (names glued together, 4 chars each)."""
    parts = data.split(b"\x1a")[0].split()
    n, count, ticks = (int(v) for v in parts[:3])
    names = b"".join(parts[3:]).decode("latin-1")
    return n, count, ticks, [names[i:i + 4] for i in range(0, len(names), 4)]


def _amiga_ss(data: bytes) -> list[str]:
    """Amiga `.ss`: u8 name count, u8 (?), names separated by whitespace."""
    return data[2:].decode("latin-1").split()[:data[0]]


def _unique(seq):
    out = []
    for v in seq:
        if v not in out:
            out.append(v)
    return out


def window_map(pc_names: list[str], am_seq: list[str], am_names) -> dict[str, str]:
    """PC window frame name -> Amiga frame name.

    The same name if the Amiga has it (F40, Lotus); with the same number of distinct frames - in
    order (Countach: wndA-H = dor0-7); otherwise resampling by order: the k-th distinct PC frame
    gets the Amiga frame from the same point of the animation (window going down, then the driver)."""
    pcu, amu = _unique(pc_names), _unique(am_seq)
    if all(n in am_names for n in pcu):
        return {n: n for n in pcu}
    if len(pcu) == len(amu):
        return dict(zip(pcu, amu))
    if len(pcu) == 1:
        return {pcu[0]: amu[0]}
    return {n: amu[round(k * (len(amu) - 1) / (len(pcu) - 1))] for k, n in enumerate(pcu)}


# -- helpers -----------------------------------------------------------------------------------

def _pad8(px: np.ndarray, fill: int = 0) -> np.ndarray:
    w = -(-px.shape[1] // 8) * 8
    if w == px.shape[1]:
        return px
    out = np.full((px.shape[0], w), fill, px.dtype)
    out[:, :px.shape[1]] = px
    return out


def _fill_holes(m: np.ndarray) -> np.ndarray:
    """Shape without holes: background = pixels outside `m` reachable from the border."""
    h, w = m.shape
    out = np.ones_like(m, bool)
    stack = [(y, x) for y in range(h) for x in (0, w - 1)] + [(y, x) for x in range(w) for y in (0, h - 1)]
    seen = np.zeros_like(m, bool)
    while stack:
        y, x = stack.pop()
        if not (0 <= y < h and 0 <= x < w) or seen[y, x] or m[y, x]:
            continue
        seen[y, x] = True
        out[y, x] = False
        stack += [(y + 1, x), (y - 1, x), (y, x + 1), (y, x - 1)]
    return out


BG_COLORS = (29, 30, 31)        # `bluestat` background gradient (same indices in every car's `.st.p`)


def _grow(seed: np.ndarray, allowed: np.ndarray) -> np.ndarray:
    """Grow `seed` (8-neighborhood) over `allowed` pixels - without scipy."""
    out = seed & allowed
    while True:
        p = np.pad(out, 1)
        n = np.zeros_like(out)
        for dy in (0, 1, 2):
            for dx in (0, 1, 2):
                n |= p[dy:dy + out.shape[0], dx:dx + out.shape[1]]
        n &= allowed
        if (n == out).all():
            return out
        out = n


def _bg_halo(px: np.ndarray, border: bool = True) -> np.ndarray:
    """Pixels in background colors (29-31) connected to transparency (0) or - with `border` -
    to the sprite edge: `bluestat` background cut out together with the Amiga graphics (shadow
    outline of the Lotus and Ruf, background under the logo text). Background colors inside the
    graphics (Vette) stay."""
    bg = np.isin(px, BG_COLORS)
    z = np.pad(px == 0, 1, constant_values=border)
    near0 = np.zeros_like(bg)
    for dy in (0, 1, 2):
        for dx in (0, 1, 2):
            near0 |= z[dy:dy + px.shape[0], dx:dx + px.shape[1]]
    return _grow(bg & near0, bg)


def _clean_over(a: AmigaSprite, car: np.ndarray, cx: int, cy: int) -> np.ndarray:
    """Window frame / wheel without background: pixels 29-31 get the pixel of the cleaned car (`car` at x/y
    `cx`, `cy`) underneath - 0 outside the car. In the showroom the game copies them onto a black background."""
    v = a.pixels.copy()
    under = _under(car, cx, cy, a.x, a.y, v.shape[1], v.shape[0])
    bg = np.isin(v, BG_COLORS)
    v[bg] = under[bg]
    return v


def _bbox(m: np.ndarray):
    ys, xs = np.nonzero(m)
    if not len(xs):
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def _pc(arc: Archive, name: str) -> Sprite:
    return Sprite.from_resource(name, arc.get(name), "ega")


# -- showroom ----------------------------------------------------------------------------------------

def st_offset(gcar: AmigaSprite, pc_cars: Sprite, px: np.ndarray | None = None) -> tuple[int, int]:
    """Offset (dx, dy) of Amiga x/y that puts the horizontal center and bottom of `gcar` on the PC `carS`
    drawn at (160, 80). `px` - car pixels after background removal (default: from the Amiga)."""
    a = _bbox((gcar.pixels if px is None else px) != 0)
    p = _bbox(pc_cars.pixels != 0)
    ax0, ax1, ay1 = gcar.x + a[0], gcar.x + a[2], gcar.y + a[3]
    px0 = SHOW_X - pc_cars.hot_x + p[0]
    px1 = SHOW_X - pc_cars.hot_x + p[2]
    py1 = SHOW_Y - pc_cars.hot_y + p[3]
    return round(((px0 + px1) - (ax0 + ax1)) / 2), py1 - ay1


def _st_sprite(name: str, a: AmigaSprite, px: np.ndarray, off, x0: int = 0, y0: int = 0,
               keyed: bool = False) -> MPSprite:
    """Showroom sprite: Amiga pixels (values 0..31) in slot 0, hot set so that at (160, 80) it lands
    at the Amiga position + offset; (x0, y0) - offset of the cutout relative to the Amiga sprite."""
    sx, sy = a.x + x0 + off[0], a.y + y0 + off[1]
    v = _pad8(px)
    out = np.where(v == 0, 0, v.astype(np.uint16) + DYN_BASE).astype(np.uint8)
    return MPSprite(name, out, SHOW_X - sx, SHOW_Y - sy, sx, sy, keyed=keyed)


def _under(car: np.ndarray, cx: int, cy: int, x: int, y: int, w: int, h: int) -> np.ndarray:
    """Car pixels (`car` at x/y `cx`, `cy`) in rectangle (x, y, w, h) of Amiga coordinates - 0 outside the car."""
    out = np.zeros((h, w), np.uint8)
    gx, gy = x - cx, y - cy
    ys0, xs0 = max(0, -gy), max(0, -gx)
    ys1, xs1 = min(h, car.shape[0] - gy), min(w, car.shape[1] - gx)
    if ys1 > ys0 and xs1 > xs0:
        out[ys0:ys1, xs0:xs1] = car[gy + ys0:gy + ys1, gx + xs0:gx + xs1]
    return out


def _window_rect(frames: list[AmigaSprite], gcar: AmigaSprite, car_px: np.ndarray,
                 frame_px: list[np.ndarray]) -> tuple[int, int, int, int]:
    """Common rectangle of the window frames (x0, y0, x1, y1) in Amiga coordinates: frame pixels differing
    from the car underneath, width in whole bytes. Frames are drawn as a copy one over another (without
    redrawing `carS`), so a common rectangle is lossless. Frames can differ in size (Testarossa `wnd2`
    one row higher, 959 `fac3-6` one row lower) - the union of their changes counts."""
    union = None
    for f, fpx in zip(frames, frame_px):
        h, w = fpx.shape
        b = _bbox(fpx != _under(car_px, gcar.x, gcar.y, f.x, f.y, w, h))
        if b is None:
            continue
        b = (f.x + b[0], f.y + b[1], f.x + b[2], f.y + b[3])
        union = b if union is None else (min(union[0], b[0]), min(union[1], b[1]),
                                         max(union[2], b[2]), max(union[3], b[3]))
    if union is None:
        f = frames[0]
        return f.x, f.y, f.x + 8, f.y + 1
    # whole bytes from car/frame pixels: zero padding (`_pad8`) gave black columns on the right edge
    # of the cutout when copied - a vertical stripe at the B-pillar (Ruf, Camaro, Lotus, Dodge...)
    x1 = union[0] + -(-(union[2] - union[0]) // 8) * 8
    return union[0], union[1], x1, union[3]


def _window_cut(a: AmigaSprite, frame_px: np.ndarray, gcar: AmigaSprite, car_px: np.ndarray,
                rect: tuple[int, int, int, int]) -> np.ndarray:
    """Frame in rectangle `rect` (Amiga coordinates): the car underneath, the whole frame on top."""
    x0, y0, x1, y1 = rect
    out = _under(car_px, gcar.x, gcar.y, x0, y0, x1 - x0, y1 - y0)
    h, w = frame_px.shape
    gx, gy = a.x - x0, a.y - y0
    ys0, xs0 = max(0, -gy), max(0, -gx)
    ys1, xs1 = min(h, out.shape[0] - gy), min(w, out.shape[1] - gx)
    if ys1 > ys0 and xs1 > xs0:
        out[gy + ys0:gy + ys1, gx + xs0:gx + xs1] = frame_px[ys0:ys1, xs0:xs1]
    return out


def stat_palette(disks: AmigaDisks, car: str = "coun") -> Palette:
    """4 colors of the spec table from the Amiga `.sb` (all cars have the same ones - shared id), fixed
    palette at DAC `STAT_FIRST`."""
    _px, pal = ilbm(disks.get("cars/%s.sb" % car))
    return Palette(STAT_FIRST, pal[:4])


def _stat(pc: Sprite, pal: Palette) -> MPSprite:
    """`stat` from PC (320 px text) in `.sb` colors: background, black text, grid, blue curve."""
    ega = Sprite(pc.name, pc.pixels, "ega").palette()
    lut = np.zeros(16, np.uint8)
    for e in range(16):
        k = SB_OF_EGA.get(e)
        if k is None:
            k = int(np.argmin([sum((a - b) ** 2 for a, b in zip(ega[e], c)) for c in pal.colors]))
        lut[e] = pal.first + k
    return MPSprite(pc.name, lut[pc.pixels], pc.hot_x, pc.hot_y, pc.x, pc.y)


def st_archive(disks: AmigaDisks, car: str, pc_arc: Archive, pc_ss: bytes, sb_pal: Palette) -> Archive:
    """`<AUTO>ST.VSH` from Amiga graphics (described in the module docstring)."""
    side = shp(disks, "cars/%s.sideview.shp" % car)
    anim = shp(disks, "cars/%s.anim.shp" % car)
    pal = cmap(disks.get("cars/%s.st.p" % car))
    gcar = side["gcar"]
    # `bluestat` background cut out together with the car (shadow outline) - in the showroom the game
    # copies the car onto black
    halo = _bg_halo(gcar.pixels)
    car_px = np.where(halo, 0, gcar.pixels).astype(np.uint8)
    off = st_offset(gcar, _pc(pc_arc, "carS"), car_px)
    _n, _count, _ticks, pc_names = read_ss(pc_ss)
    am_seq = _amiga_ss(disks.get("cars/%s.ss" % car))
    wmap = window_map(pc_names, am_seq, anim)
    clean = {n: _clean_over(a, car_px, gcar.x, gcar.y) for n, a in anim.items()}
    wins = _unique(wmap.values())
    rect = _window_rect([anim[n] for n in wins], gcar, car_px, [clean[n] for n in wins])
    items: list[tuple[str, bytes | MPSprite]] = []
    for name, data in pc_arc.entries:
        if name == "carS":
            items.append((name, _st_sprite(name, gcar, car_px, off)))
        elif name == "carM":
            # shape with the shadow (inside of the outline - black shadow), without the outline itself:
            # the `blue` background is there
            shape = _pad8((_fill_holes(gcar.pixels != 0) & ~halo).astype(np.uint8))
            sx, sy = gcar.x + off[0], gcar.y + off[1]
            items.append((name, _mask_for(name, shape, SHOW_X - sx, SHOW_Y - sy, sx, sy)))
        elif name == "logo":
            # logo at the Amiga position relative to the background (Amiga x/y = screen, like `bluestat`),
            # without the car offset; logo background (29-31 from the edge) transparent - the same `blue`
            # background is underneath
            a = side["logo"]
            items.append((name, _st_sprite(name, a, np.where(_bg_halo(a.pixels), 0, a.pixels), (0, 0),
                                           keyed=True)))
        elif name in wmap:
            a = anim[wmap[name]]
            px = _window_cut(a, clean[wmap[name]], gcar, car_px, rect)
            items.append((name, _st_sprite(name, gcar, px, off, rect[0] - gcar.x, rect[1] - gcar.y)))
        elif name[:3] in ("frm", "rrm") and name in anim:
            items.append((name, _st_sprite(name, anim[name], clean[name], off)))
        elif name == "stat":
            s = _stat(_pc(pc_arc, name), sb_pal)
            s.pal = STAT_PALETTE
            items.append((name, s))
        else:
            items.append((name, _row_major(name, data)))
    return build_archive(items, Palette(0, pal[:DYN_SIZE]), extra={STAT_PALETTE: sb_pal})


BLUE_PALETTE = "VPLB"           # `blue` palette in TESTDRV2 (VPAL = title palette, intro.testdrv2)


def blue(disks: AmigaDisks, pc_arc: Archive) -> tuple[MPSprite, Palette]:
    """`blue` (car selection background, TESTDRV2) <- top part of `pics/bluestat`, with its own "on the fly"
    palette. The TESTDRV2 archive is assembled by intro.testdrv2 (the title texts are there too)."""
    px, pal = ilbm(disks.get("pics/bluestat"))
    pc = _pc(pc_arc, "blue")
    h, w = pc.pixels.shape
    v = px[pc.y:pc.y + h, pc.x:pc.x + w]
    s = MPSprite("blue", (v.astype(np.uint16) + DYN_BASE).astype(np.uint8), pc.hot_x, pc.hot_y, pc.x, pc.y)
    s.pal = BLUE_PALETTE
    return s, Palette(0, pal[:DYN_SIZE])


# -- dashboard ----------------------------------------------------------------------------------------

DASH_FIRST, DASH_COUNT = ROLES["car"]          # fixed dashboard palette: DAC 16-63
NEEDLE = (DASH_FIRST | 15, (DASH_FIRST + 16) | 15, (DASH_FIRST + 32) | 15)   # 31, 47, 63 = white
TIME_BG = 48                    # miles/time counter background: ROAD digits OR-ed give TIME_BG | DIGIT_VALUE
TIME_DIGIT = TIME_BG | DIGIT_VALUE   # 52 = digit color: EGA blue 9 as in TD2EGA (user's decision)
RESERVED = set(NEEDLE) | {TIME_BG, TIME_DIGIT}
VIEW_STAGE = "scen/sc1_roaddata0"       # Amiga view palette (roof, hood, radar) - fixed indices
YELLOW = 5                      # view palette index: texts on the roof (EE2)
WHEELS = {"whl1": ("whl0", "inl1"), "whl3": ("whl1", "inl3")}  # PC (pose right / left) <- Amiga
VIEW_Y = 19                     # screen row where the view buffer starts (hdcr/hdcM in its coordinates)
AMIGA_VIEW_END = 117            # first row of the Amiga dashboard: above it the Amiga shows the road (and hood)
# The last row of the Amiga hood just above the dashboard has, in two cars, indices the hood uses nowhere
# higher up: GTO 9 (view green) across the whole width above the blue dashboard, F40 4 (light blue) in the
# red slant - on the Amiga this row lies on the boundary of the view and dashboard palettes. Replaced with
# the hood color (dark blue, slant red as in the rows above).
HOOD_LAST_ROW = {"gto": {9: 15}, "f40": {4: 30}}
HOOD_OVERLAY = "hdov"           # hood overlay and road extension (patch, present_main_view)
HOOD_HDR = 0x20                 # header of the `hdov` resource (empty multiplane sprite)
BUF_PIX = 0x10                  # 8bpp buffer pixels from seg:0010, rows of 320 B (td2vga.asm)


# gauge buffer `inst` shifted (dx, dy) to the Amiga dial centers: the GT500 dials lie 6 px below the PC
# needle axes (every other car matches)
INST_SHIFT = {"gt500": (0, 6)}
KNOB_TO_AMIGA_GATE = ("camo", "dodge", "gt500", "gto")    # Amiga gate 8-15 px from the PC gate


def _knob_positions(pc_bin: bytes) -> list[tuple[int, int]]:
    """Used knob positions from .BIN (+20h): neutral, gears 1..n, gate slots (+60h) - relative to the buffer corner."""
    gears = max(pc_bin[0x69:0x72])
    used = {0} | set(range(1, gears + 1)) | {7 + k for k in pc_bin[0x60:0x69] if k}
    return [struct.unpack_from("<hh", pc_bin, 0x20 + 4 * k) for k in sorted(used)]


class _DashPal:
    """Allocation of RGB colors to the fixed dashboard palette (16-63, excluding reserved). Black = DAC 0."""

    def __init__(self):
        self.free = [i for i in range(DASH_FIRST, DASH_FIRST + DASH_COUNT) if i not in RESERVED]
        self.rgb: dict[int, tuple[int, int, int]] = {i: (255, 255, 255) for i in NEEDLE}
        self.of: dict[tuple[int, int, int], int] = {(0, 0, 0): 0}

    def fix(self, idx: int, rgb) -> None:
        self.rgb[idx] = tuple(int(v) for v in rgb)

    def index(self, img: np.ndarray) -> np.ndarray:
        """RGB image (h x w x 3) -> DAC indices; new colors get free entries."""
        flat = img.reshape(-1, 3)
        cols, inv = np.unique(flat, axis=0, return_inverse=True)
        out = np.empty(len(cols), np.uint8)
        for k, c in enumerate(map(tuple, cols.tolist())):
            if c not in self.of:
                if not self.free:
                    raise ValueError("deska: więcej niż %d kolorów" % DASH_COUNT)
                i = self.free.pop(0)
                self.of[c] = i
                self.rgb[i] = c
            out[k] = self.of[c]
        return out[inv.reshape(-1)].reshape(img.shape[:2])

    def palette(self) -> Palette:
        return Palette(DASH_FIRST, [self.rgb.get(i, (0, 0, 0)) for i in range(DASH_FIRST, DASH_FIRST + DASH_COUNT)])


def _rgb(pal, px: np.ndarray) -> np.ndarray:
    P = np.array(list(pal) + [(0, 0, 0)] * (256 - len(pal)), np.uint8)
    return P[px]


def _place(dst: np.ndarray, a: AmigaSprite, px: np.ndarray | None = None, op: str = "copy") -> None:
    """Amiga sprite onto a 320x200 index screen at its x/y (clipped)."""
    px = a.pixels if px is None else px
    h, w = px.shape
    y0, x0 = max(0, a.y), max(0, a.x)
    y1, x1 = min(dst.shape[0], a.y + h), min(dst.shape[1], a.x + w)
    src = px[y0 - a.y:y1 - a.y, x0 - a.x:x1 - a.x]
    if op == "xor":
        dst[y0:y1, x0:x1] ^= src
    else:
        dst[y0:y1, x0:x1] = src


def _rect(s: Sprite) -> tuple[int, int, int, int]:
    return s.x, s.y, s.x + s.pixels.shape[1], s.y + s.pixels.shape[0]


def _mp_crop(name: str, idx: np.ndarray, x0: int, y0: int, x1: int, y1: int, hot=(0, 0),
             at: tuple[int, int] | None = None) -> MPSprite:
    """Cutout of a DAC index screen as a sprite (width zero-padded to 8)."""
    v = _pad8(idx[y0:y1, x0:x1])
    x, y = at if at is not None else (x0, y0)
    return MPSprite(name, v, hot[0], hot[1], x, y)


def _xor_sprite(name: str, diff: np.ndarray, origin=(0, 0)) -> MPSprite:
    """XOR difference (index screen) cropped to nonzero pixels; x/y relative to `origin`."""
    b = _bbox(diff != 0)
    if b is None:
        return MPSprite(name, np.zeros((1, 8), np.uint8), 0, 0, 0, 0)
    x0 = b[0] & ~7
    return _mp_crop(name, diff, x0, b[1], b[2], b[3], at=(x0 - origin[0], b[1] - origin[1]))


def _center(m: np.ndarray) -> tuple[float, float]:
    ys, xs = np.nonzero(m)
    return (xs.min() + xs.max()) / 2, (ys.min() + ys.max()) / 2


VIEW_CAR = (8, 16, 29, 30, 31)  # view palette (roaddata) reds that are sometimes grays on the roof
EGA_GRAYS = (0, 7, 8, 15)
VIEW_GRAYS = (0,) + tuple(range(19, 29))


def _roof_palette(vpal, roof: AmigaSprite, pc: Sprite) -> list:
    """View palette for the roof. The Amiga most likely replaces the `VIEW_CAR` reds from roaddata per
    car (they are not in the files): F40 draws its gray roof with them, which is gray on PC. When the PC
    roof has an EGA gray in these pixels, we take the stage gray closest to it; otherwise red stays."""
    from td2edit.fmt import palette as _pal
    ega = _pal.palette_for("ega")
    out = list(vpal)
    h = min(roof.pixels.shape[0], pc.pixels.shape[0])
    w = min(roof.pixels.shape[1], pc.pixels.shape[1])
    r, p = roof.pixels[:h, :w], pc.pixels[:h, :w]
    for k in VIEW_CAR:
        m = r == k
        if m.any():
            pe = int(np.bincount(p[m], minlength=16).argmax())
            if pe not in EGA_GRAYS:
                continue
            e = ega[pe]
            g = min(VIEW_GRAYS, key=lambda i: sum((a - b) ** 2 for a, b in zip(vpal[i], e)))
            out[k] = vpal[g]
    return out


ROOF_TEXT = (YELLOW, 10)        # counter texts on the Amiga roof (". MILES :", dot) - in Amiga coordinates


def _roof_pixels(roof: AmigaSprite) -> np.ndarray:
    """Amiga roof without its counter texts (x >= 200): the PC digit layout from .BIN differs, so the texts
    are drawn by `time` at PC positions. A text pixel gets the most common neighbor color (window background)."""
    v = roof.pixels.copy()
    text = np.isin(v, ROOF_TEXT)
    text[:, :200] = False
    for y, x in zip(*np.nonzero(text)):
        win = v[max(0, y - 1):y + 2, max(0, x - 3):x + 4]
        ok = win[~np.isin(win, ROOF_TEXT)]
        if ok.size:
            v[y, x] = np.bincount(ok).argmax()
    return v


TIME_DIGIT_EGA = 9              # counter digits in TD2EGA: color 9 (blue 55F) OR-ed on a black background


def _ega_rgb(c: int) -> tuple[int, int, int]:
    from td2edit.fmt import palette as _pal
    return tuple(_pal.palette_for("ega")[c])


def _time_text_ega(pc: Sprite) -> int:
    """EGA color of the PC counter texts (".", "MILES", ":"): the most common color != 0 of the `time`
    sprite (usually 10 - lime; Dodge 14 - yellow)."""
    nz = pc.pixels[pc.pixels != 0]
    return int(np.bincount(nz).argmax()) if nz.size else 10


def _time_sprite(pc: Sprite) -> np.ndarray:
    """`time` in PC layout (dot, MILES, colon - where the game writes the digits from .BIN) on a
    TIME_BG background; texts (most common color != 0) in the PC color (`_time_text_ega`), the PC frame
    disappears into the background. Counter in TD2EGA colors - user's decision (2026-12-14), not Amiga yellow."""
    v = np.full(pc.pixels.shape, TIME_BG, np.uint8)
    nz = pc.pixels[pc.pixels != 0]
    if nz.size:
        v[pc.pixels == np.bincount(nz).argmax()] = 1    # marker, replaced with the text color index
    return v


def dash_archive(disks: AmigaDisks, car: str, pc_arc: Archive, pc_bin: bytes) -> Archive:
    """`<AUTO>DASH.VSH`: Amiga dashboard in PC geometry (needle axes and tips, steering wheel dot,
    gear knob and digits from `<AUTO>.BIN` stay). Details and exceptions: docs/notes_carscreens.md.

    The Amiga dashboard (`cars/<auto>dash`) sits on screen as on PC (gauge centers match
    the needle axes from .BIN), but starts at row ~117; rows 111-116 are filled by the bottom of
    the `hood`, which on the Amiga lies over the view. Roof, hood, radar and crashed hood use the
    Amiga view palette (`roaddata`, fixed indices), the rest the dashboard palette - together the fixed palette 16-63.
    Drawn with XOR (`whl1`/`whl3` on screen, `inl1`/`inl3` in the gauge buffer) - XOR differences
    of DAC indices: Amiga steering wheel poses are `dash ^ whl0/whl1` (the Amiga XORs too). The game draws
    needles in color 15 and then ORs the dial: DAC 31/47/63 are white, so p | 15 = white for every
    dashboard color. ROAD digits (value DIGIT_VALUE) OR-ed onto `time` give TIME_DIGIT = digit color.
    """
    am = shp(disks, "cars/%sdash.shp" % car)
    px, dpal = ilbm(disks.get("cars/%sdash" % car))
    from td2edit.vga.race import stage_palette
    vpal = stage_palette(disks.get(VIEW_STAGE))
    pcs = {n: _pc(pc_arc, n) for n in pc_arc.names() if n not in ("dot\0", "dot ")}
    P = _DashPal()
    P.fix(TIME_DIGIT, _ega_rgb(TIME_DIGIT_EGA))       # counter in PC colors (user's decision)

    # base screen (RGB): Amiga dashboard + bottom of the hood in the rows above the dashboard
    base = _rgb(dpal, px)
    hv = hood_pixels(am["hood"], car)
    fill = (px == 0) & (hv != 0)
    fill[:pcs["dash"].y] = False
    base[fill] = _rgb(vpal, hv)[fill]
    idx = P.index(base)
    # view overlay (`HOOD_OVERLAY`): top part of the hood over the view and spots where neither
    # the Amiga dashboard nor hood covers rows 111-116 (there the Amiga still shows the road)
    hood_px = P.index(_rgb(vpal, hv))
    uncovered = (px == 0) & (hv == 0)
    uncovered[:pcs["dash"].y] = False
    uncovered[AMIGA_VIEW_END:] = False

    # steering wheel poses and open gear gate (Amiga: XOR in its palette indices)
    def pose(spr: AmigaSprite) -> np.ndarray:
        p = px.copy()
        _place(p, spr, op="xor")
        q = _rgb(dpal, p)
        q[fill] = base[fill]
        return P.index(q)

    inst = pcs["inst"]
    ix0, iy0, ix1, iy1 = _rect(inst)
    # the game draws the needles in the gauge buffer from its corner (axes in .BIN), so moving the buffer
    # moves the needles: there the Amiga dial centers lie away from the PC needle axes
    sx, sy = INST_SHIFT.get(car, (0, 0))
    ix0, iy0, ix1, iy1 = ix0 + sx, iy0 + sy, ix1 + sx, iy1 + sy
    # gate rectangle: union of the PC rectangle and the Amiga gate (with its 1 px frame). Knob x/y from .BIN
    # count from the buffer corner, so the corner shift left/up (gdx, gdy) is subtracted from the hot of
    # `gnob`/`gnab` - the knob stays on screen where it was.
    # In cars from `KNOB_TO_AMIGA_GATE` the Amiga gate lies 8-15 px from the PC one: the knob is shifted by the
    # difference of gate centers (ksx, ksy) so it moves along the Amiga slots, and the rectangle covers its path.
    pgx0, pgy0, gx1, gy1 = _rect(pcs["gbox"])
    gx0, gy0 = pgx0, pgy0
    gopen = pose(am["gbox"])
    gb = _bbox(gopen != idx)
    pn, an = pcs["gnob"], am["gnob"]
    pcx, pcy = _center(pn.pixels != 0)
    acx, acy = _center(an.pixels != 0)
    knob_hot = (round(acx - pcx + pn.hot_x), round(acy - pcy + pn.hot_y))
    ksx = ksy = 0
    if gb is not None:
        if car in KNOB_TO_AMIGA_GATE:
            ksx = round((gb[0] + gb[2]) / 2 - (pgx0 + gx1) / 2)
            ksy = round((gb[1] + gb[3]) / 2 - (pgy0 + gy1) / 2)
        nb = _bbox(an.pixels != 0)
        for kx, ky in _knob_positions(pc_bin):          # knob path on screen
            x0 = pgx0 + kx - knob_hot[0] + ksx
            y0 = pgy0 + ky - knob_hot[1] + ksy
            gb = (min(gb[0], x0 + nb[0]), min(gb[1], y0 + nb[1]), max(gb[2], x0 + nb[2]), max(gb[3], y0 + nb[3]))
        gx0, gy0 = max(0, min(gx0, gb[0])) & ~7, max(0, min(gy0, gb[1]))
        gx1, gy1 = min(320, max(gx1, gb[2])), min(200, max(gy1, gb[3]))
    gx1 = min(320, gx0 + -(-(gx1 - gx0) // 8) * 8)
    gdx, gdy = pgx0 - gx0 + ksx, pgy0 - gy0 + ksy

    items: list[tuple[str, bytes | MPSprite]] = []
    roof = am["roof"]
    roof_px = _roof_pixels(roof)
    for name, data in pc_arc.entries:
        pc = pcs.get(name)
        if name == "dash":
            x0, y0, x1, y1 = _rect(pc)
            items.append((name, _mp_crop(name, idx, x0, y0, x1, y1, (pc.hot_x, pc.hot_y))))
        elif name == "inst":
            # digital dashboard digits (Corvette, `dgt*` from PC in color 15) are drawn by the game before
            # the dial, so as with needles: dial index | 15 = white
            items.append((name, _mp_crop(name, idx, ix0, iy0, ix1, iy1, (inst.hot_x, inst.hot_y))))
        elif name in WHEELS:
            a_name, _inl = WHEELS[name]
            diff = idx ^ pose(am[a_name])
            diff[uncovered] = 0             # there the patch writes the road every frame
            items.append((name, _xor_sprite(name, diff)))
        elif name in ("inl1", "inl3"):
            whl = {v[1]: v[0] for v in WHEELS.values()}[name]
            diff = idx ^ pose(am[whl])
            sub = np.zeros_like(diff)
            sub[iy0:iy1, ix0:ix1] = diff[iy0:iy1, ix0:ix1]
            items.append((name, _xor_sprite(name, sub, (ix0, iy0))))
        elif name == "gbo0":
            items.append((name, _mp_crop(name, idx, gx0, gy0, gx1, gy1, (pc.hot_x, pc.hot_y))))
        elif name == "gbox":
            items.append((name, _mp_crop(name, gopen, gx0, gy0, gx1, gy1, (pc.hot_x, pc.hot_y))))
        elif name in ("gnob", "gnab"):
            hot = (knob_hot[0] - gdx, knob_hot[1] - gdy)
            v = _pad8(an.pixels)
            if name == "gnob":
                items.append((name, MPSprite(name, P.index(_rgb(dpal, v)) * (v != 0), *hot, pn.x, pn.y)))
            else:
                items.append((name, _mask_for(name, v, *hot, pn.x, pn.y)))
        elif name == "roof":
            h = pc.pixels.shape[0]
            v = P.index(_rgb(_roof_palette(vpal, roof, pc), roof_px))[:h]
            if v.shape[0] < h:                      # Amiga roof is sometimes lower - bottom row repeated
                v = np.concatenate([v, np.repeat(v[-1:], h - v.shape[0], 0)])
            items.append((name, MPSprite(name, _pad8(v), pc.hot_x, pc.hot_y, pc.x, pc.y)))
        elif name == "time":
            v = _time_sprite(pc)
            text = P.index(np.array([[_ega_rgb(_time_text_ega(pc))]], np.uint8))[0, 0]
            v[v == 1] = text
            P.fix(TIME_BG, vpal[int(np.bincount(roof_px[pc.y:pc.y + 5, pc.x:pc.x + 72].ravel()).argmax())])
            items.append((name, MPSprite(name, v, pc.hot_x, pc.hot_y, pc.x, pc.y)))
        elif name == "radb" or (name[:3] == "rad" and name[3:] in "012345" and name in am):
            # radar: on the Amiga `rad0-5` are XOR arguments on the roof (power LED 10 ^ 3 = 9 green,
            # levels 19 ^ 3 = 16 red), not color 3. The PC game draws them with COPY, so each `radk`
            # is the roof with lit LEDs in the same rectangle as `radb` (without black zeros
            # and without traces of a wider level). LEDs directly in the view palette - `_roof_palette`
            # turns red 16 into roof gray.
            rads = [am[n] for n in am if n[:3] == "rad"]
            x0 = min(a.x for a in rads) & ~7
            y0 = min(a.y for a in rads)
            x1 = max(a.x + a.pixels.shape[1] for a in rads)
            y1 = max(a.y + a.pixels.shape[0] for a in rads)
            rv = np.zeros((200, 320), np.uint8)
            _place(rv, roof, roof_px)
            rgb = _rgb(_roof_palette(vpal, roof, pcs["roof"]), rv)
            if name != "radb":
                led = np.zeros((200, 320), np.uint8)
                _place(led, am[name])
                lit = led != 0
                rgb[lit] = _rgb(vpal, rv ^ led)[lit]
            items.append((name, _mp_crop(name, P.index(rgb), x0, y0, x1, y1, (pc.hot_x, pc.hot_y))))
        elif name in ("hdcr", "hdcM"):
            a = am["hdcr"]
            v = _pad8(a.pixels)
            if name == "hdcr":
                items.append((name, MPSprite(name, P.index(_rgb(vpal, v)) * (v != 0), pc.hot_x, pc.hot_y,
                                             a.x, a.y - VIEW_Y)))
            else:
                items.append((name, _mask_for(name, v, pc.hot_x, pc.hot_y, a.x, a.y - VIEW_Y)))
        elif name[:3] == "dgt" and "dgt0" in am and pc_bin[0x14D] & 3:
            # digital speedometer digits (Corvette ZR1): PC shape (color 15, OR before the dial),
            # but in the Amiga display row - the game draws them with `or_clip_raw` at (x, y) from .BIN
            # (no hot), so the row difference comes from empty rows above the digit
            dy = am["dgt0"].y - (inst.y + struct.unpack_from("<h", pc_bin, 0x163)[0])
            v = _pad8(pc.pixels)
            if dy > 0:
                v = np.concatenate([np.zeros((dy, v.shape[1]), np.uint8), v])
            items.append((name, MPSprite(name, v, pc.hot_x, pc.hot_y, pc.x, pc.y)))
        else:                       # dot/dota, mirr, inl2: from PC
            items.append((name, _row_major(name, data)))
    items.append((HOOD_OVERLAY, hood_overlay(hv, hood_px, uncovered, pcs["dash"].y)))
    return build_archive(items, P.palette())


def hood_pixels(hood: AmigaSprite, car: str) -> np.ndarray:
    """Amiga hood on a 320x200 screen (view palette indices) with the last row fix (HOOD_LAST_ROW)."""
    hv = np.zeros((200, 320), np.uint8)
    _place(hv, hood)
    fix = HOOD_LAST_ROW.get(car)
    if fix:
        last = int(np.nonzero(hv.any(1))[0][-1])
        row = hv[last]
        for a, b in fix.items():
            row[row == a] = b
    return hv


def hood_overlay(hv: np.ndarray, hood_px: np.ndarray, uncovered: np.ndarray, dash_y: int) -> bytes:
    """`HOOD_OVERLAY` resource for the patch (td2vga.asm, `present_main_view` 0094), every frame before
    copying the view to the screen:

    * rows 111-116 (`uncovered`): pixels covered by neither the Amiga dashboard nor hood -
      road from the last view row (main buffer, row 91 = screen 110), stretched by the patch
      in perspective (road edges on the renderer's straight lines extended to row 116; when
      falling off the road a plain copy). The PC view ends at row 110, the Amiga one is taller;
    * rows 105-110: top part of the Amiga hood (`hood`) written into the view buffer - on the Amiga the hood
      lies over the view (without this the ZR1 dashboard has a straight top edge). The patch skips it after
      a crash (DS:5490 = 2 - then the buffer holds the crashed hood `hdcr`).

    Layout: header of an empty multiplane sprite (20h B, marker D8h - the loader leaves the data
    alone, tools read it as an 8x1 sprite), then u16 records:
    ``len, src, dst`` (road: buffer row seg:src, from x0 = src - row 91, -> screen A000:dst) up to
    ``len = 0``, then
    ``len, dst`` + `len` bytes (hood: -> buffer seg:dst) up to ``len = 0``."""
    out = bytearray(MPSprite(HOOD_OVERLAY, np.zeros((1, 8), np.uint8)).to_resource())
    assert len(out) == HOOD_HDR
    for y in range(dash_y, AMIGA_VIEW_END):
        for x0, x1 in _runs(uncovered[y]):
            out += struct.pack("<HHH", x1 - x0, BUF_PIX + (dash_y - 1 - VIEW_Y) * 320 + x0, y * 320 + x0)
    out += b"\0\0"
    for y in range(VIEW_Y, dash_y):
        for x0, x1 in _runs(hv[y] != 0):
            out += struct.pack("<HH", x1 - x0, BUF_PIX + (y - VIEW_Y) * 320 + x0) + hood_px[y, x0:x1].tobytes()
    out += b"\0\0"
    return bytes(out)


def _runs(m: np.ndarray) -> list[tuple[int, int]]:
    """Contiguous runs of True in a row: [(x0, x1)]."""
    d = np.diff(np.concatenate([[0], m.astype(np.int8), [0]]))
    return list(zip(np.nonzero(d == 1)[0].tolist(), np.nonzero(d == -1)[0].tolist()))


# -- everything ---------------------------------------------------------------------------------------

def build_all(disks: AmigaDisks, pc_dir, out_dir, dash: bool = True) -> list[str]:
    """ST (and DASH) archives of all 12 cars; returns the names of written files (TESTDRV2 with `blue` - intro)."""
    pc_dir, out_dir = Path(pc_dir), Path(out_dir)
    done: list[str] = []

    def put(stem: str, arc: Archive):
        (out_dir / (stem + ".VSH")).write_bytes(arc.to_bytes())
        done.append(stem + ".VSH")

    def pc(stem: str) -> Archive | None:
        p = pc_dir / (stem + ".PES")
        return Archive.read_file(p) if p.exists() else None

    sb = stat_palette(disks)
    start = sound.starter(disks)
    for car, stem in CAR_NAMES.items():
        if (a := pc(stem + "ST")) and (pc_dir / (stem + ".SS")).exists():
            st = st_archive(disks, car, a, (pc_dir / (stem + ".SS")).read_bytes(), sb)
            put(stem + "ST", sound.add(st, sound.STARTER, start))       # starter motor (patch s_snd)
        if dash and (a := pc(stem + "DASH")):
            dash = dash_archive(disks, car, a, (pc_dir / (stem + ".BIN")).read_bytes())
            put(stem + "DASH", sound.add(dash, sound.ENGINE, sound.engine(disks, car)))  # engine (s_race)
    return done


def _main(argv: list[str]) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m td2edit.vga.carscreens",
                                 description="Salon i deska aut z wersji Amiga jako archiwa .VSH")
    ap.add_argument("pc_dir", help="katalog z plikami gry PC (TD2)")
    ap.add_argument("out_dir", help="katalog na pliki .VSH (np. kopia gry w work/)")
    ap.add_argument("--ports", default="Ports", help="katalog z wersjami Amiga/ST")
    ap.add_argument("--bez-deski", action="store_true", help="tylko salon (bez <AUTO>DASH)")
    a = ap.parse_args(argv)
    for name in build_all(AmigaDisks(a.ports), a.pc_dir, a.out_dir, dash=not a.bez_deski):
        print(name)
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
