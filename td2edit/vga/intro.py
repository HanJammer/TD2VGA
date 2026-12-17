# -----------------------------------------------------------------------
# Test Drive 2: The Duel VGA patcher, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""TD2VGA stage 2: intro screens, difficulty selection and ending from the Amiga version as `.VSH` archives.

Screens (notes: docs/notes_intro.md):

* `TESTDRV2` (title) <- `pics/title.shp` (`duel` -> `duel`, `titl` -> `tdri`), 16-color palette
  from the `duel` code (just before the string ``pics/title.shp``). The game first draws the white lines of the
  "TEST DRIVE II" text (`logo_lines_a`), then dissolves them into `tdri` (and back at the start of the DSI screen),
  so `tdri` has the PC shape to the pixel (the lines lie inside the letters), colored with the Amiga letters
  (the same letters, 4 px to the left; TM elsewhere - from PC in Amiga yellow). "The Duel" above it as on the
  Amiga (-60 rows). `blue` (showroom background, `car_select`) from `pics/bluestat` (carscreens.blue),
  with its own palette.
* `DSITITLE` <- `logo` from `pics/dsititle.shp` - the image the Amiga leaves on screen after the animation
  (the square, arrow and DSI fly in as separate sprites `sqar`/`arow`/`text`, the arrow drawing slightly
  different than in `logo`). The game dissolves the DSI logo lines (`logo_lines_b`: 80x65 frame, spiral, letters
  D, S, I) into the image, and the white frame stays (the PC `sqar` is just the frame). Hence `sqar` = white PC frame
  and the Amiga square interior (75x69 with a blue outline) fitted to the 78x63 frame interior: 5 duplicated
  columns in the spiral, rows with no content change removed so that the DSI letters (30 rows on the Amiga) land
  on the PC letter lines (x 63-92, y 160-185) - letter spacing is the same in both versions. `type` = company name
  at the PC position (minus one row in each text line, as on PC 13 + 2 + 13), `arow` and `text`
  empty. 32-color palette from the `duel` code (64 B before the string ``pics/dsititle.shp``) + frame white in a
  free index. The game draws them with OR (keyed).
* `GAMEDIFF` <- `pics/gamedifficulty` (ILBM) + arrow `pics/gamedifficulty.shp`. Screen shifted
  1 row down (the game draws the arrow at y = 54, the Amiga at 53), arrow with a 3 px left margin
  (game x 66 + 15*level, Amiga table 65...234 - deviation up to +/-2 px).
* `ENDGAME` <- `pics/endgame.shp`: `xcop` = driver (`guy0`) and policewoman (`gal0`) together, heads
  `guy0..6` <- `guy1..7`, hand `cop0` = rest (empty), `cop1..5, copA..C` <- `gal1..5, 6, 8, 9`;
  masks from the images (in the common frame rectangle, because the game copies the frame mask opaquely).
  Palette: the Amiga station screen has a copper split (`END_SPLIT`): rows above it show the station ILBM palette
  (heads, hats, shoulders), rows from it on the lower palette `<auto>.gas.p` (the most common value of each index
  across the 12 cars). Every pixel gets the color of its row's palette, and the colors used (25) make one palette -
  with the lower palette alone the heads and the policewoman's shirt came out red (2026-12-15).
"""
from __future__ import annotations

import struct
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

import numpy as np

from td2edit.fmt.archive import Archive
from td2edit.fmt.sprite import Sprite
from td2edit.vga.amiga import CAR_NAMES, AmigaDisks, AmigaSprite, _mask_for, _row_major, cmap, ilbm, ppkc, read_sprite
from td2edit.vga.screens import _components, _crop, _pal, free_colours
from td2edit.vga.vshapes import DYN_BASE, MPSprite, Palette, build_archive

__all__ = ["code_palette", "title_palette", "dsi_palette", "endgame_palette", "endgame_colours", "testdrv2", "dsititle",
           "gamediff", "endgame", "build_all", "TITLE_DY", "TITLE_DX", "DSI_BOX", "DSI_LETTERS",
           "DSI_FRAME", "DIFF_DY", "ARROW_PAD",
           "DIFF_ARROW_X", "COP_FRAMES", "GUY_FRAMES", "END_AT", "END_SPLIT"]

RGB = tuple[int, int, int]

TITLE_DY = -35          # title: titl from y = 129 (Amiga) to y = 94 (PC logo lines)
TITLE_DX = 4            # Amiga `titl` letters lie 4 px to the left of the PC ones (`tdri` and logo lines)
TITLE_FILL = 8          # FD0 - Amiga yellow where `titl` has no pixel (TM at the PC position)
DSI_BOX = (16, 124, 96, 189)        # PC frame (x0, y0, x1, y1 exclusive) = DSI logo lines 0-3 = PC `sqar`
DSI_LETTERS = (63, 160, 93, 186)    # DSI letters on PC (`text`, DSI logo lines 4-20)
DSI_FRAME = 20          # DSI palette index with the frame white (Amiga: 20-29 unused), = line color (EGA 15)
DSI_DROP = (152, 174, 176, 190, 192)    # Amiga rows (y) removed from the square: 1 in the spiral, 4 in the letters
DSI_TYPE_AT = (101, 187)            # company name: left column and bottom row as on PC (`type`)
DIFF_DY = 1             # GAMEDIFF: Amiga arrow y = 53, the game draws at y = 54
ARROW_PAD = 3           # left margin of the arrow in the sprite (see `arrow_error`)
DIFF_ARROW_X = (66, 15)     # game: blit2_*_at(arrw, 66 + 15*level, 54)
DIFF_BAR = (67, 66, 250, 90)    # scale bar in `pics/gamedifficulty` (x0, y0, x1, y1), 12 cells
DIFF_CELLS = 12
EGA_RGB = [(0, 0, 0), (0, 0, 170), (0, 170, 0), (0, 170, 170), (170, 0, 0), (170, 0, 170), (170, 85, 0),
           (170, 170, 170), (85, 85, 85), (85, 85, 255), (85, 255, 85), (85, 255, 255), (255, 85, 85),
           (255, 85, 255), (255, 255, 85), (255, 255, 255)]
END_SPLIT = 103          # ending: first screen row in the lower (car) palette of the Amiga station screen
END_AT = (0xB0, 0xAF)   # ending: the game draws everything with blit2_*_hot(..., 176, 175)
GUY_FRAMES = {"guy%d" % k: "guy%d" % (k + 1) for k in range(7)}          # PC -> Amiga (heads)
COP_FRAMES = {"cop0": None, "cop1": "gal1", "cop2": "gal2", "cop3": "gal3", "cop4": "gal4",
              "cop5": "gal5", "copA": "gal6", "copB": "gal8", "copC": "gal9"}   # policewoman's hand


# -- palettes from the `duel` code -------------------------------------------------------------------------

def _word_rgb(w: int) -> RGB:
    return (((w >> 8) & 15) * 17, ((w >> 4) & 15) * 17, (w & 15) * 17)


def code_palette(disks: AmigaDisks, anchor: bytes, n: int) -> list[RGB]:
    """n 0x0RGB words lying in `duel` just before the string `anchor` (program data: a color table,
    followed by the name of the file the same routine loads). Color 0 must be black."""
    b = disks.get("duel")
    i = b.find(anchor + b"\0")
    if i < 2 * n:
        raise ValueError("duel: brak %r" % anchor)
    words = struct.unpack_from(">%dH" % n, b, i - 2 * n)
    if words[0] != 0 or any(w > 0x0FFF for w in words):
        raise ValueError("duel: przed %r nie ma palety" % anchor)
    return [_word_rgb(w) for w in words]


def title_palette(disks: AmigaDisks) -> list[RGB]:
    """Title screen palette (16 colors, `duel` 0x146C8: 000, EEF...445, FB0, FD0, ...)."""
    return code_palette(disks, b"pics/title.shp", 16)


def dsi_palette(disks: AmigaDisks) -> list[RGB]:
    """DSI screen palette (32 colors, `duel` 0x14508: 000, gradient 00F...004, 0CE, 0FF, 09B...035)."""
    return code_palette(disks, b"pics/dsititle.shp", 32)


def endgame_palette(disks: AmigaDisks, cars: Sequence[str] = tuple(CAR_NAMES)) -> list[RGB]:
    """Lower palette of the gas station (`cars/<auto>.gas.p`) - the most common color at each index."""
    pals = [cmap(disks.get("cars/%s.gas.p" % c)) for c in cars]
    return [Counter(p[i] for p in pals).most_common(1)[0][0] for i in range(32)]


def endgame_colours(disks: AmigaDisks, layers: Sequence[np.ndarray], scn: str = "rock"):
    """(palette, remap): the colors of the ending figures on 320x200 Amiga screens `layers` - above `END_SPLIT`
    from the station ILBM palette, below from `endgame_palette`; `remap(screen)` -> indices into the palette
    (0 = transparent)."""
    upper = ilbm(disks.get("scen/%s_gasstation" % scn))[1]
    lower = endgame_palette(disks)
    rows = (np.arange(200) >= END_SPLIT)[:, None]
    pal: list[RGB] = [(0, 0, 0)]
    key_to: dict[int, int] = {}
    for scr in layers:
        for k in np.unique((scr.astype(np.int32) + 32 * rows)[scr != 0]).tolist():
            if k not in key_to:
                rgb = tuple((lower if k >= 32 else upper)[k % 32])
                if rgb not in pal:
                    pal.append(rgb)
                key_to[k] = pal.index(rgb)
    if len(pal) > 32:
        raise ValueError("endgame: %d kolorów postaci, mieści się 32" % len(pal))
    table = np.zeros(64, np.uint8)
    for k, v in key_to.items():
        table[k] = v

    def remap(scr: np.ndarray) -> np.ndarray:
        return np.where(scr != 0, table[scr.astype(np.int32) + 32 * rows], 0).astype(np.uint8)
    return pal, remap


# -- helpers ------------------------------------------------------------------------------------

def _shp(disks: AmigaDisks, path: str) -> dict[str, AmigaSprite]:
    return {n: read_sprite(n, d) for n, d in ppkc(disks.get(path)).items()}


def _mp(name: str, pix: np.ndarray, x: int, y: int, hot=(0, 0), keyed: bool = False) -> MPSprite:
    """Amiga indices (0 = transparent / black background) as a sprite in slot 0 of the "on the fly" palette;
    width zero-padded to a multiple of 8."""
    h, w = pix.shape
    w8 = -(-w // 8) * 8
    out = np.zeros((h, w8), np.uint8)
    out[:, :w] = np.where(pix == 0, 0, pix.astype(np.uint16) + DYN_BASE)
    return MPSprite(name, out, hot[0], hot[1], x, y, keyed=keyed)


def _bbox(px: np.ndarray) -> tuple[int, int, int, int]:
    ys, xs = np.nonzero(px)
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def _items(pc_arc: Archive, made: dict) -> list:
    """Resources in PC archive order: made from the Amiga, or the PC sprite written row by row."""
    return [(n, made[n] if n in made else _row_major(n, d)) for n, d in pc_arc.entries]


def _paste(scr: np.ndarray, s: AmigaSprite, x: int | None = None, y: int | None = None) -> None:
    """Amiga sprite onto the screen (color 0 transparent), at its position or at (x, y)."""
    x = s.x if x is None else x
    y = s.y if y is None else y
    h, w = s.pixels.shape
    reg = scr[y:y + h, x:x + w]
    src = s.pixels[:reg.shape[0], :reg.shape[1]]
    reg[src != 0] = src[src != 0]


# -- screens ----------------------------------------------------------------------------------------

def testdrv2(disks: AmigaDisks, pc_arc: Archive) -> Archive:
    """TESTDRV2: `duel` and `tdri` from `pics/title.shp` (drawn opaque on a black page)
    and `blue` (car selection background, carscreens.blue) with its own palette."""
    from td2edit.vga import carscreens
    sp = _shp(disks, "pics/title.shp")
    a, pd = sp["duel"], Sprite.from_resource("duel", pc_arc.get("duel"), "ega")
    ax0, ay0, _, _ = _bbox(a.pixels)                # the Amiga "The Duel" has the PC size: outline on the PC outline
    px0, py0, _, _ = _bbox(np.asarray(pd.pixels).reshape(pd.height, -1))   # (bottom does not enter the text band)
    made = {"duel": _mp("duel", a.pixels, pd.x + px0 - ax0, pd.y + py0 - ay0),
            "tdri": title_text(sp["titl"], Sprite.from_resource("tdri", pc_arc.get("tdri"), "ega"))}
    made["blue"], blue_pal = carscreens.blue(disks, pc_arc)
    from td2edit.vga import sound
    return sound.add(build_archive(_items(pc_arc, made), _pal(title_palette(disks)),
                                   extra={carscreens.BLUE_PALETTE: blue_pal}), sound.TITLE, sound.title(disks))


def title_text(titl: AmigaSprite, pc: Sprite) -> MPSprite:
    """`tdri`: shape and position from PC (the game dissolves into it the white text lines, which lie in the left
    columns of the `tdri` letters), colors from the Amiga `titl` shifted by `TITLE_DX`; PC pixels without
    an Amiga counterpart (TM) - `TITLE_FILL`. Drawn opaque as on PC."""
    e = np.asarray(pc.pixels).reshape(pc.height, -1)
    h, w = titl.pixels.shape
    am = np.zeros(e.shape, np.uint8)
    ox, oy = titl.x + TITLE_DX - pc.x, titl.y + TITLE_DY - pc.y      # titl in PC sprite coordinates
    ys, xs = np.mgrid[0:e.shape[0], 0:e.shape[1]]
    ay, ax = ys - oy, xs - ox
    ok = (ay >= 0) & (ay < h) & (ax >= 0) & (ax < w)
    am[ok] = titl.pixels[ay[ok], ax[ok]]
    if ((am != 0) & (e == 0)).sum() > 64:                   # outside the letters only the Amiga TM (elsewhere)
        raise ValueError("titl: litery Amigi nie pokrywają się z tdri PC")
    out = np.where(e == 0, 0, np.where(am != 0, am, TITLE_FILL)).astype(np.uint8)
    return _mp("tdri", out, pc.x, pc.y, (pc.hot_x, pc.hot_y))


def _dsi_maps(lg: AmigaSprite) -> tuple[list[int], list[int]]:
    """Rows and columns of the Amiga `logo` filling the PC frame interior (first row / column = y0+1 /
    x0+1 of the frame). Amiga square: outline in color 1 (a row at the top, columns on the sides, 2 rows at the
    bottom); interior without the top outline row, `DSI_DROP` rows removed, the bottom outline as the last 2
    rows (below the letters it is color 1 anyway). Columns: 5 duplicates in the spiral (one in each
    fifth, where the column differs least from the previous one)."""
    x0, y0, x1, y1 = DSI_BOX
    p = lg.pixels
    full_c = [c for c in range(p.shape[1]) if (p[:, c][p[:, c] != 0] == 1).all() and (p[:, c] == 1).sum() > 60]
    left, right = full_c[0], full_c[1]                       # side columns of the outline
    rows_nz = np.nonzero(p[:, left:right + 1].any(axis=1))[0]
    top, bottom = int(rows_nz.min()), int(rows_nz.max())
    letters = p[:, left:right + 1] >= 13
    lr = np.nonzero(letters.any(axis=1))[0]
    lc = np.nonzero(letters.any(axis=0))[0] + left
    drop = [y - lg.y for y in DSI_DROP]
    for r in drop:
        if lr.min() < r <= lr.max() and not (letters[r] == letters[r - 1]).all():
            raise ValueError("dsititle: usuwany wiersz %d nie powtarza liter" % (r + lg.y))
    rows = [r for r in range(top + 1, int(lr.max()) + 1) if r not in drop] + list(range(int(lr.max()) + 1, bottom + 1))
    lx0, ly0, lx1, ly1 = DSI_LETTERS
    n_dup = (x1 - x0 - 2) - (right - left - 1)
    spiral = list(range(left + 1, int(lc.min())))           # columns before the letters
    diff = [int((p[top:bottom, c] != p[top:bottom, c - 1]).sum()) for c in spiral]
    k = len(spiral) / n_dup
    dups = {spiral[a + int(np.argmin(diff[a:b]))] for a, b in
            ((int(i * k), int((i + 1) * k)) for i in range(n_dup))}
    cols = [c for c in range(left + 1, right) for _ in range(2 if c in dups else 1)]
    if (len(rows), len(cols)) != (y1 - y0 - 2, x1 - x0 - 2):
        raise ValueError("dsititle: wnętrze %dx%d zamiast %dx%d" % (len(cols), len(rows), x1 - x0 - 2, y1 - y0 - 2))
    if (x0 + 1 + cols.index(int(lc.min())), y0 + 1 + rows.index(int(lr.min()))) != (lx0, ly0) or \
            y0 + 1 + rows.index(int(lr.max())) != ly1 - 1:
        raise ValueError("dsititle: litery DSI nie w miejscu pecetowych")
    return rows, cols


def _type_rows(txt: np.ndarray) -> list[int]:
    """Company name rows minus one in each text line (Amiga 14 + 2 + 14, PC 13 + 2 + 13 - like the
    DSI letters, which lost 4 rows): the one differing least from the previous is removed."""
    filled = txt.any(axis=1)
    drop = []
    r = 0
    while r < len(filled):
        if not filled[r]:
            r += 1
            continue
        e = r
        while e < len(filled) and filled[e]:
            e += 1
        diff = [int((txt[k] != txt[k - 1]).sum()) for k in range(r + 1, e)]
        drop.append(r + 1 + int(np.argmin(diff)))
        r = e
    return [k for k in range(len(filled)) if k not in drop]


def dsi_parts(disks: AmigaDisks) -> dict[str, tuple[np.ndarray, int, int]]:
    """Amiga DSI logo as PC sprites: {name: (DSI palette indices, x, y)} on screen.
    `sqar` = PC frame (`DSI_FRAME`) with the Amiga square interior (`_dsi_maps`), `type` = company name
    from `logo` (everything right of the square, `_type_rows`) at the PC position, `arow` and `text` empty
    (8x1 zeros: drawn with OR they change nothing)."""
    lg = _shp(disks, "pics/dsititle.shp")["logo"]
    rows, cols = _dsi_maps(lg)
    x0, y0, x1, y1 = DSI_BOX
    sq = np.full((y1 - y0, x1 - x0), DSI_FRAME, np.uint8)
    sq[1:-1, 1:-1] = lg.pixels[np.ix_(rows, cols)]
    right = max(cols) + 1                                    # right column of the Amiga outline
    rest = lg.pixels[:, right + 1:]
    ys, xs = np.nonzero(rest)
    txt = rest[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    txt = txt[_type_rows(txt)]
    tx, ty1 = DSI_TYPE_AT
    empty = (np.zeros((1, 8), np.uint8), x0, y0)
    return {"sqar": (sq, x0, y0), "arow": empty, "text": empty, "type": (txt, tx, ty1 - txt.shape[0] + 1)}


def dsititle(disks: AmigaDisks, pc_arc: Archive) -> Archive:
    """DSITITLE: Amiga DSI logo in the PC frame and the company name (with OR, hence keyed)."""
    made = {}
    for n, (px, x, y) in dsi_parts(disks).items():
        pad = x & 7                                          # sprite x in 8 px units
        px = np.pad(px, ((0, 0), (pad, 0)))
        made[n] = _mp(n, px, x - pad, y, keyed=True)
    pal = dsi_palette(disks)
    if pal[DSI_FRAME] != (0, 0, 0):
        raise ValueError("dsititle: indeks %d palety zajęty" % DSI_FRAME)
    pal[DSI_FRAME] = EGA_RGB[15]
    return build_archive(_items(pc_arc, made), _pal(pal))


def arrow_x(disks: AmigaDisks) -> list[int]:
    """x of the left edge of the arrow sprite on the Amiga for levels 0..11 (table of centers in `duel`
    just before the string ``select.dat`` minus hot_x)."""
    b = disks.get("duel")
    i = b.find(b"select.dat\0pics/gamedifficulty\0")
    xs = struct.unpack_from(">12h", b, i - 24)
    hot = _shp(disks, "pics/gamedifficulty.shp")["arow"].hot_x
    return [x - hot for x in xs]


def arrow_error(disks: AmigaDisks) -> list[int]:
    """Deviation (px) of the arrow's left edge in the game relative to the Amiga for each level."""
    a = _shp(disks, "pics/gamedifficulty.shp")["arow"]
    vis0 = _bbox(a.pixels)[0]
    x0, step = DIFF_ARROW_X
    return [(x0 + step * d + ARROW_PAD) - (ax + vis0) for d, ax in enumerate(arrow_x(disks))]


def gamediff(disks: AmigaDisks, pc_arc: Archive) -> Archive:
    """GAMEDIFF: title (`tex0`), hint (`tex1`), scale with characters (`scal`), scale area for
    erasing the arrow (`sca2`) and the arrow (`arrw` + mask `ARRW`)."""
    px, pal = ilbm(disks.get("pics/gamedifficulty"))
    if px[-DIFF_DY:].any():
        raise ValueError("gamedifficulty: dolne wiersze nie są puste")
    px, pal, arrow_px = pc_scale(px, pal, pc_arc, _shp(disks, "pics/gamedifficulty.shp")["arow"].pixels)
    scr = np.zeros_like(px)
    scr[DIFF_DY:] = px[:px.shape[0] - DIFF_DY]
    comps = _components(scr)
    union = lambda bs: (min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs))
    title = union([b for b in comps if b[3] <= 30])
    hint = union([b for b in comps if b[1] >= 160])
    scale = union([b for b in comps if 30 < b[1] < 160])
    made = {}
    for name, (x0, y0, x1, y1) in (("tex0", title), ("tex1", hint), ("scal", scale)):
        made[name] = _crop(name, scr, x0 & ~7, y0, x1, y1)
    pc2 = Sprite.from_resource("sca2", pc_arc.get("sca2"), "ega")
    y_at = 0x36
    vx0, _vy0, vx1, _vy1 = _bbox(arrow_px)
    arrow = np.zeros((arrow_px.shape[0], ARROW_PAD + vx1 - vx0), np.uint8)
    arrow[:, ARROW_PAD:] = arrow_px[:, vx0:vx1]
    aw = -(-arrow.shape[1] // 8) * 8
    x0, step = DIFF_ARROW_X
    # sca2: the whole strip the arrow moves along (the game draws it before every arrow)
    sx0, sx1 = min(pc2.x, x0), max(pc2.x + pc2.pixels.shape[1], x0 + 11 * step + aw)
    made["sca2"] = _crop("sca2", scr, sx0 & ~7, y_at, sx1, y_at + arrow.shape[0])
    pc_a = Sprite.from_resource("arrw", pc_arc.get("arrw"), "ega")
    made["arrw"] = _mp("arrw", arrow, pc_a.x, pc_a.y, (pc_a.hot_x, pc_a.hot_y), keyed=True)
    full = np.zeros((arrow.shape[0], aw), np.uint8)
    full[:, :arrow.shape[1]] = arrow
    made["ARRW"] = _mask_for("ARRW", full, pc_a.hot_x, pc_a.hot_y, pc_a.x, pc_a.y)
    return build_archive(_items(pc_arc, made), _pal(pal))


def pc_cells(pc_arc: Archive, starts: Sequence[int]) -> list[RGB]:
    """Colors of the 12 PC scale cells (`sca2`): average of the EGA dithering in each cell. `starts` - x of the
    cell starts on screen (Amiga, matching PC to the pixel); cell edges skipped."""
    s = Sprite.from_resource("sca2", pc_arc.get("sca2"), "ega")
    p = np.asarray(s.pixels).reshape(s.height, -1)
    inner = np.nonzero((p == 1).sum(axis=1) == 2)[0]           # rows with the left and right frame (color 1)
    rows = p[inner[0]:inner[-1] + 1]
    cols = np.nonzero(rows[0] == 1)[0]
    x0, x1 = int(cols[0]) + 1, int(cols[1])
    rgb = np.array(EGA_RGB)[rows]
    edges = [max(x0, a - s.x) for a in starts] + [x1]
    return [tuple(int(round(v)) for v in rgb[:, edges[k] + 1:edges[k + 1] - 1].reshape(-1, 3).mean(0))
            for k in range(DIFF_CELLS)]


def pc_scale(px: np.ndarray, pal: Sequence[RGB], pc_arc: Archive, arrow: np.ndarray):
    """Difficulty scale as on PC (green -> yellow -> white, 12 cells) without dithering, on the Amiga screen.

    The Amiga palette has 32 colors in use, so the 12 least needed outside the bar (smallest total
    error) are replaced by the nearest remaining one; the freed indices get the cell colors. Returns (pixels,
    palette, arrow) - the arrow is in the same palette, so it is remapped too."""
    x0, y0, x1, y1 = DIFF_BAR
    bar = np.zeros(px.shape, bool)
    if np.isin(px[y0:y1, x0:x1], list(range(12, 24))).mean() < 0.95:      # ramp 12-23
        raise ValueError("gamedifficulty: pasek skali nie w tym miejscu")
    bar[y0:y1, x0:x1] = True
    mid = px[(y0 + y1) // 2, x0:x1 - 1]                 # last column: edge highlight
    starts = [x0 + i for i in range(1, len(mid)) if mid[i] != mid[i - 1]]
    if len(starts) != DIFF_CELLS:
        raise ValueError("gamedifficulty: %d pól skali" % (len(starts)))
    cell = np.searchsorted(starts, np.arange(px.shape[1]), side="right") - 1
    cell = np.clip(cell, 0, DIFF_CELLS - 1)
    counts = np.bincount(px[~bar], minlength=len(pal)) + np.bincount(arrow.ravel(), minlength=len(pal))
    lut, freed = free_colours(counts, pal, DIFF_CELLS)
    out = lut[px].astype(np.uint8)
    yy, xx = np.nonzero(bar)
    out[yy, xx] = np.array(freed)[cell[xx]]
    new = list(pal)
    for k, c in enumerate(pc_cells(pc_arc, [x0] + starts[1:])):
        new[freed[k]] = c
    return out, new, lut[arrow].astype(np.uint8)


def _union_rect(sprites: Sequence[AmigaSprite]) -> tuple[int, int, int, int]:
    x0 = min(s.x for s in sprites)
    y0 = min(s.y for s in sprites)
    x1 = max(s.x + s.pixels.shape[1] for s in sprites)
    y1 = max(s.y + s.pixels.shape[0] for s in sprites)
    return x0, y0, x0 + -(-(x1 - x0) // 8) * 8, y1


def endgame_layers(disks: AmigaDisks):
    """(characters together on a 320x200 screen, heads rectangle, hand rectangle, Amiga sprites)."""
    sp = _shp(disks, "pics/endgame.shp")
    base = np.zeros((200, 320), np.uint8)
    _paste(base, sp["guy0"])
    _paste(base, sp["gal0"])
    rg = _union_rect([sp[a] for a in GUY_FRAMES.values()])
    rc = _union_rect([sp[a] for a in COP_FRAMES.values() if a])
    if not (rg[2] <= rc[0] or rc[2] <= rg[0] or rg[3] <= rc[1] or rc[3] <= rg[1]):
        raise ValueError("endgame: prostokąty głów i ręki nachodzą na siebie")
    return base, rg, rc, sp


def endgame(disks: AmigaDisks, pc_arc: Archive) -> Archive:
    """ENDGAME: Amiga characters at the Amiga positions (hot spot = (176, 175) - position)."""
    base, rg, rc, sp = endgame_layers(disks)
    screens = {}
    for name, a in sp.items():
        scr = np.zeros((200, 320), np.uint8)
        _paste(scr, a)
        screens[name] = scr
    pal, remap = endgame_colours(disks, [base] + list(screens.values()))
    base = remap(base)
    ax, ay = END_AT
    made = {}

    def put(img_name: str, mask_name: str, pix: np.ndarray, hole: np.ndarray, x: int, y: int):
        hot = (ax - x, ay - y)
        made[img_name] = _mp(img_name, pix, x, y, hot, keyed=True)
        made[mask_name] = _mask_for(mask_name, hole, hot[0], hot[1], x, y)

    bx0, by0, bx1, by1 = _bbox(base)
    bx0 &= ~7
    bx1 = bx0 + -(-(bx1 - bx0) // 8) * 8
    b = base[by0:by1, bx0:bx1]
    put("xcop", "copM", b, b, bx0, by0)
    for frames, (x0, y0, x1, y1), mname in ((GUY_FRAMES, rg, lambda n: "gu%sM" % n[3]),
                                             (COP_FRAMES, rc, lambda n: "co%sM" % n[3])):
        for pc_name, am in frames.items():
            fr = remap(screens[am]) if am else np.zeros((200, 320), np.uint8)
            pix = fr[y0:y1, x0:x1]
            hole = (pix != 0) | (base[y0:y1, x0:x1] != 0)          # the frame mask replaces the `xcop` mask
            put(pc_name, mname(pc_name), pix, hole, x0, y0)
    return build_archive(_items(pc_arc, made), _pal(pal))


SCREENS = {"TESTDRV2": testdrv2, "DSITITLE": dsititle, "GAMEDIFF": gamediff, "ENDGAME": endgame}


def build_all(disks: AmigaDisks, pc_dir, out_dir) -> list[str]:
    """`<NAME>.VSH` archives for screens whose `.PES` is in `pc_dir`; returns the file names."""
    pc_dir, out_dir = Path(pc_dir), Path(out_dir)
    done = []
    for stem, fn in SCREENS.items():
        p = pc_dir / (stem + ".PES")
        if p.exists():
            (out_dir / (stem + ".VSH")).write_bytes(fn(disks, Archive.read_file(p)).to_bytes())
            done.append(stem + ".VSH")
    return done


def _main(argv: list[str]) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m td2edit.vga.intro",
                                 description="Intro, wybór trudności i zakończenie TD2 z wersji Amiga (.VSH)")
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
