# -----------------------------------------------------------------------
# Test Drive 2: The Duel VGA patcher, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""TD2VGA race sprites from the Amiga version in the stage palette (DAC `race.BASE`..+31, no palette resource).

On the Amiga road objects, the police car, scenery and traffic use the same 32 colors as the stage sky
and ground (`scen/<track>_roaddata<n>`, `race.py`), so index k of an Amiga image goes straight to
DAC `race.BASE + k`, and the palette is loaded by the patch at stage start. Amiga color 0 is transparent
(BOB mask from the union of planes) - PC masks are made from the new images.

Archives:

* `ROAD`, `COP` <- `pics/road.shp` (police car: fcr->cop, rcr->cpr, brk->cpb, CLR->clr),
* `<SCN>CAR1-3` <- `scen/<track>_<car>.shp` (the car with the closest sizes),
* stage scenery: the Amiga names the archive in `roaddata` (e.g. `fdesertmountain.shp`) and it may differ from
  the PC one (TDS2 stage 1: PC tunnel `TDS2TUNN`, Amiga `desertmountain`). Each stage gets its own
  archive `<SCN>V<n>` (contents and order as the PC stage archive, images from that stage's Amiga
  archive), and the generated `.DAT` points to it (`race.stage_dat`). Next to the `.VSH` lies a copy of the
  PC `.PES` under that name - for the original `TD2EGA.EXE` in the same game copy.

Matching (`convert`) goes by whole families (name without the last char = successive scales of an object,
e.g. LG00-LG04), so an object does not change its look with distance. A PC family gets the Amiga family
with the smallest mean |ln(height ratio)| (`MAX_COST`); the same name (or `ALIASES`) has
priority, but the Amiga may be shifted (TDS2 scenery: PC SM <-> Amiga SM1x, PC MD <-> Amiga SM).
Each Amiga family is used at most once. The rest stays from PC (EGA colors 0-15). Anchor point:
horizontal center and bottom of the image frame as on PC (the Amiga has another convention, often the image center).
Images without a mask are drawn by the game with OR - they get the `keyed` flag (overwrite where color != 0).

Fixes after viewing in the game (2026-12-13):

* families that are not scales of one object (clouds `clo1-3`, mountains `mtn0-2`: separate images)
  are matched by size, not by order - the Amiga has e.g. 4 clouds `cld0 cld1 cldA cldB` for
  3 PC ones, previously the PC clouds stayed;
* in a scale family an Amiga image taller than the PC one by more than `MAX_STRETCH` is shrunk to the PC height
  (`pol` posts: Amiga 61 rows vs 28 on PC - the game positions the post top, so it grew upwards);
* mountains and clouds are drawn by the game with COPY (`copy_ch`) - background 0 of the Amiga image gets the
  sky color (`SKY`), otherwise it would be a black rectangle;
* the police car light bar (`CLR`) and its brake lights are drawn by the game with XOR; on the Amiga they are XOR
  arguments with the rear car colors (`cpr`: 16^13 = 29, 15^4 = 11), not colors. So the "overlay" sprite gets
  the XOR result on the car image (`XOR_OVER`), at the same position relative to the car as on the Amiga;
* PC sprites without an Amiga counterpart (cliff edges `lcf`/`rcf`, rocks, part of the scenery)
  get the nearest Amiga palette colors (`nearest_ega_map`; in archives shared between stages only
  from the invariant indices). Exception: cliff edges (`WALL_FAMS`) use the stage fill map
  (`stage_ega_map` = `race.stage_map`), because the game fills the cliff wall with EGA 6 through that map -
  the edge has the wall color. The fill map cannot be used for everything: EGA 6 in it is sometimes a distant
  ground band (CCC2: navy blue), and the sequoia trunk on PC is EGA 6.
* (2026-12-15) an image is only masked when `find_mask_pairs` pairs it: the EC_0 windmill `HG92` was not
  paired with `hg92` (the PC mask misses 11 % of the image), so the Amiga windmill kept the PC mask and
  a black background. Pairs from the game's naming rules now get the looser check.
* (2026-12-15) the front mountains form a 1024 px panorama from pieces at fixed offsets (`PANORAMA`). Only in EC_4
  (the sea) the PC pieces join without a gap (320 + 392 + 320 px); the Amiga ones are narrower (272/256/272),
  so centered they left holes in the sea. In a seamless panorama the Amiga piece is repeated sideways to the PC
  width (`_wrap_to`) and takes the PC hot spot; the patch row buffer grew to 400 B for the 392 px piece.
"""
from __future__ import annotations

import itertools
import math
import re
import shutil
import struct
from collections.abc import Sequence
from pathlib import Path

import numpy as np

from td2edit.fmt.archive import Archive
from td2edit.fmt.sprite import Sprite, find_mask_pairs
from td2edit.vga import race
from td2edit.vga import sound
from td2edit.vga.amiga import AmigaDisks, AmigaSprite, _ends, _mask_for, _row_major, load, ppkc, read_sprite
from td2edit.vga.vshapes import MPSprite, build_archive

__all__ = ["amiga_archive", "convert", "stage_scenery", "stage_archive_name", "build_all", "ALIASES",
           "nearest_ega_map", "stage_ega_map"]

# PC family (lowercase, without the last char) -> Amiga family, per archive
ALIASES = {
    "COP": {"fcr": "cop", "rcr": "cpr", "brk": "cpb"},
    "ROAD": {"gov": "gam"},
    "SCEN": {"clo": "cld", "lcf": "clf"},
}
TRAFFIC = ("mercedes", "thunderbird", "truck", "van")


def amiga_archive(disks: AmigaDisks, path: str) -> dict[str, AmigaSprite]:
    """Amiga sprite archive: `PPkc` or an unpacked container (u32 size, u16 n, names[4n],
    u32 offsets[n], data from 6 + 8n)."""
    raw = disks.get(path)
    if raw[:4] == b"PPkc":
        items = ppkc(raw)
    else:
        n = struct.unpack_from(">H", raw, 4)[0]
        names = [raw[6 + 4 * i:10 + 4 * i].decode("latin-1") for i in range(n)]
        offs = struct.unpack_from(">%dI" % n, raw, 6 + 4 * n)
        base = 6 + 8 * n
        items = {names[i]: load(raw[base + offs[i]:base + e])
                 for i, e in enumerate(_ends(offs, len(raw) - base))}
    return {n: read_sprite(n, d) for n, d in items.items() if len(d) >= 12}   # empty entries occur


NAME_BONUS = 0.2     # an Amiga family with the same name (or from ALIASES) has priority
MAX_COST = 0.45      # mean |ln(Amiga height / PC height)| per scale (~ 1.57x)
MAX_STRETCH = 1.3    # Amiga scale image taller than PC by more than this (and by >= SHRINK_MIN rows) - shrunk
SHRINK_MIN = 4
SKY = 4              # sky index in the Amiga stage palette (word 13 of the `roaddata` header, always 4)
COPY_FAMS = ("mtn", "rmt", "clo")              # PC families drawn by the game with COPY (mountains, clouds)
# front view mountains (draw_sky_front 0919): pieces at fixed x offsets in a 1024 px panorama
PANORAMA = (("mtn0", -1024), ("mtn2", -500), ("mtn1", -300), ("mtn0", 0))
PANORAMA_W = 1024
XOR_OVER = {"clr": "cpr", "cpb": "cpr"}        # Amiga: XOR arguments -> family of the car under them
VARYING = (1, 3, 6, 7)                         # stage palette indices that differ between stages (ground)
WALL_FAMS = ("lcf", "rcf")                     # cliff edges: wall color from the fill map
# Digits `dgt0-9` (ROAD): shape from the Amiga (an XOR argument of 22 there), in VGA the bare value DIGIT_VALUE
# (no `race.BASE`, no keyed flag) - previously keyed 96 + 22 gave gray counter digits. The PC game ORs them
# onto the dashboard `time` (TIME_BG | DIGIT_VALUE = carscreens.TIME_DIGIT, blue as in TD2EGA) and XORs them on
# the ticket (`tick`, view buffer): 96 + k ^ v = 96 + (k ^ v) - stays in the stage palette. v = 20: ticket
# paper (index 7) ^ 20 = 19, dark gray 222233 (with the Amiga's 22: 17, yellow on salmon paper).
RAW_FAMS = ("dgt",)
DIGIT_VALUE = 20


def _family(name: str) -> str:
    return name[:-1].lower()


def _box(nz: np.ndarray):
    ys, xs = np.nonzero(nz)
    if not len(xs):
        return None
    return xs.min(), xs.max(), ys.min(), ys.max()


def _hot(a: AmigaSprite, pc: Sprite, pc_shape: np.ndarray) -> tuple[int, int]:
    """Hot spot of an Amiga image such that the horizontal center and frame bottom match the PC."""
    ba, bp = _box(a.pixels != 0), _box(pc_shape)
    if ba is None or bp is None:
        return a.hot_x, a.hot_y
    # image pixel x lies on screen at x - hot_x (+ position); we align centers and bottom edges
    cx_pc = (bp[0] + bp[1]) / 2 - pc.hot_x
    hot_x = round((ba[0] + ba[1]) / 2 - cx_pc)
    hot_y = ba[3] - (bp[3] - pc.hot_y)
    return int(hot_x), int(hot_y)


def _seamless_panorama(pcs: dict[str, Sprite]) -> bool:
    """Whether the PC mountain pieces join into an unbroken 1024 px band (EC_4: the sea). Elsewhere there is
    sky between mountain ranges, so narrower Amiga pieces may keep their width there."""
    if not all(n in pcs for n, _ in PANORAMA):
        return False
    cover = np.zeros(PANORAMA_W, bool)
    for n, off in PANORAMA:
        s = pcs[n]
        cols = np.nonzero((s.pixels != 0).any(0))[0]
        cover[(off - s.hot_x + cols) % PANORAMA_W] = True
    return bool(cover.all())


def _wrap_to(a: AmigaSprite, width: int) -> AmigaSprite:
    """Amiga band widened to `width` by repeating it sideways (the original stays in the middle) - a narrower
    piece in a seamless PC panorama would leave holes; stretching would widen the boats on the sea."""
    w = a.pixels.shape[1]
    if w >= width:
        return a
    left = (width - w) // 2
    cols = (np.arange(width) - left) % w
    return AmigaSprite(a.name, a.pixels[:, cols], a.hot_x + left, a.hot_y, a.x, a.y)


def _nearest(pal, rgb, allowed) -> int:
    return min(allowed, key=lambda i: sum((pal[i][c] - rgb[c]) ** 2 for c in range(3)))


def nearest_ega_map(pal, shared: bool = False, base: int = race.BASE) -> list[int]:
    """Map EGA 0-15 -> DAC: nearest stage palette color (`shared` - only from indices that are the
    same in all stages, for ROAD, COP and traffic). 0 stays 0."""
    allowed = [i for i in range(1, 32) if not (shared and i in VARYING)]
    return [0] + [base + _nearest(pal, race.EGA_RGB[e], allowed) for e in range(1, 16)]


def stage_ega_map(pc_dat: bytes, roaddata: bytes) -> list[int]:
    """Map EGA -> DAC for a stage scenery archive: the same as for view fills (`race.stage_map`),
    with 0 -> 0 (transparency of "overlay" sprites, black)."""
    return [0] + race.stage_map(pc_dat, roaddata)[1:]


def _shrink(a: AmigaSprite, h: int) -> AmigaSprite:
    """Amiga image shrunk (nearest neighbor, same aspect ratio) to `h` frame rows."""
    nz = a.pixels != 0
    ys, xs = np.nonzero(nz)
    crop = a.pixels[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    f = h / crop.shape[0]
    w = max(1, round(crop.shape[1] * f))
    ri = np.minimum((np.arange(h) / f).astype(int), crop.shape[0] - 1)
    ci = np.minimum(((np.arange(w) + 0.5) / f).astype(int), crop.shape[1] - 1)
    px = np.zeros((h, -(-w // 16) * 16), np.uint8)
    px[:, :w] = crop[ri][:, ci]
    return AmigaSprite(a.name, px, a.hot_x, a.hot_y, a.x, a.y)


def _xor_overlay(op: AmigaSprite, car: AmigaSprite) -> np.ndarray:
    """Result of XOR of the `op` arguments with the car image `car` (position relative to the common point as on
    the Amiga); 0 where the argument or the car is empty."""
    out = np.zeros_like(op.pixels)
    for y, x in zip(*np.nonzero(op.pixels)):
        cy, cx = y - op.hot_y + car.hot_y, x - op.hot_x + car.hot_x
        if 0 <= cy < car.pixels.shape[0] and 0 <= cx < car.pixels.shape[1] and car.pixels[cy, cx]:
            out[y, x] = car.pixels[cy, cx] ^ op.pixels[y, x]
    return out


def convert(pc_arc: Archive, am: dict[str, AmigaSprite], aliases: dict[str, str] | None = None,
            base: int = race.BASE, rename: bool = False, ega_map: Sequence[int] | None = None,
            wall_map: Sequence[int] | None = None) -> tuple[Archive, list[str]]:
    """`.VSH` archive in PC order with images from the Amiga (indices `base + k`); also returns the list of
    replaced images. `rename` - a PC family may get an Amiga family with a different name (scenery);
    without it only the same name or an alias (road objects, police car, traffic). `ega_map` (EGA 0-15 ->
    DAC) - PC images without a counterpart get colors from the Amiga palette (without it they stay EGA);
    `wall_map` - the same for cliff edges (`WALL_FAMS`)."""
    aliases = aliases or {}
    pcs = {n: Sprite.from_resource(n, d, "ega") for n, d in pc_arc.entries}
    pairs = find_mask_pairs(pcs)                       # image -> mask
    mask_names = set(pairs.values())
    by_low: dict[str, list[str]] = {}
    for n in am:
        by_low.setdefault(n.lower(), []).append(n)
    fam_am: dict[str, list[str]] = {}
    for n in am:
        fam_am.setdefault(_family(n), []).append(n)

    def shape(n: str) -> np.ndarray:
        m = pairs.get(n)
        return pcs[m].pixels != 15 if m else pcs[n].pixels != 0

    def h_pc(n: str) -> int:
        return int(shape(n).any(1).sum()) or pcs[n].height

    def h_am(c: str) -> int:
        return int((am[c].pixels != 0).any(1).sum()) or 1

    def w_pc(n: str) -> int:
        return int(shape(n).any(0).sum()) or pcs[n].width

    def w_am(c: str) -> int:
        return int((am[c].pixels != 0).any(0).sum()) or 1

    def is_scale(pm: list[str]) -> bool:
        """Family = successive scales of one object (heights grow), not separate images (clouds)."""
        hs = [h_pc(n) for n in pm]
        return len(hs) >= 3 and all(a <= b for a, b in zip(hs, hs[1:])) and hs[-1] >= 1.5 * hs[0]

    def size_cost(n: str, c: str) -> float:
        return abs(np.log(h_am(c) / h_pc(n))) + abs(np.log(w_am(c) / w_pc(n)))

    def by_size(pm: list[str], cand: list[str]) -> dict[str, str]:
        """Separate images (clouds, mountains): to each PC image the Amiga image of the closest size,
        distinct when the Amiga has enough of them."""
        if len(cand) < len(pm) or math.perm(len(cand), len(pm)) > 5000:
            return {n: min(cand, key=lambda c: size_cost(n, c)) for n in pm}
        best = min(itertools.permutations(cand, len(pm)),
                   key=lambda p: sum(size_cost(n, c) for n, c in zip(pm, p)))
        return dict(zip(pm, best))

    def members_map(pm: list[str], amf: str, named: bool) -> dict[str, str] | None:
        """PC family -> sprites of the Amiga family: by last char; separate images from a family with the
        same name (or alias) - by size; with the same count - by order."""
        cand = sorted(fam_am[amf])
        last = {c[-1].lower(): c for c in cand}
        if all(n[-1].lower() in last for n in pm):
            return {n: last[n[-1].lower()] for n in pm}
        if named and not is_scale(pm):
            return by_size(pm, cand)
        if len(cand) == len(pm):
            return dict(zip(pm, cand))
        return None

    def cost(m: dict[str, str]) -> float:
        return sum(abs(np.log(h_am(c) / h_pc(n))) for n, c in m.items()) / len(m)

    imgs = [n for n in pcs if n not in mask_names]
    fams: dict[str, list[str]] = {}
    for n in imgs:
        fams.setdefault(_family(n), []).append(n)
    opts = []
    for fam, members in fams.items():
        pm = sorted(members)
        named = aliases.get(fam, fam)
        for amf in (fam_am if rename else [f for f in (named, fam) if f in fam_am]):
            m = members_map(pm, amf, amf in (named, fam))
            if m is None:
                continue
            c = cost(m) - (NAME_BONUS if amf == named else 0.0)
            if c < MAX_COST:
                opts.append((c, fam, amf, m))
    chosen: dict[str, str] = {}
    taken_pc: set[str] = set()
    taken_am: set[str] = set()
    for c, fam, amf, m in sorted(opts, key=lambda o: o[0]):
        if fam in taken_pc or amf in taken_am:
            continue
        taken_pc.add(fam)
        taken_am.add(amf)
        chosen.update(m)

    lut = np.array([0] + [base + i for i in range(1, 32)], np.uint8)
    img_of_mask = {m: i for i, m in pairs.items()}
    scale_fams = {f for f, members in fams.items() if is_scale(sorted(members))}
    src: dict[str, AmigaSprite] = {}
    for n, c in chosen.items():
        a = am[c]
        if _family(n) in scale_fams and h_am(c) > MAX_STRETCH * h_pc(n) and h_am(c) - h_pc(n) >= SHRINK_MIN:
            a = _shrink(a, h_pc(n))
        if _family(n) in COPY_FAMS:
            a = AmigaSprite(a.name, np.where(a.pixels == 0, SKY, a.pixels).astype(np.uint8),
                            a.hot_x, a.hot_y, a.x, a.y)
        src[n] = a
    hots = {n: _hot(a, pcs[n], shape(n)) for n, a in src.items()}
    if _seamless_panorama(pcs):
        for n in {m for m, _ in PANORAMA} & set(src):
            pc = pcs[n]
            src[n] = _wrap_to(src[n], pc.width)
            hots[n] = (pc.hot_x, hots[n][1])            # same frame as the PC piece: the pieces join again
    pc_of = {c: n for n, c in chosen.items()}
    for n, c in chosen.items():
        car = XOR_OVER.get(_family(c)) and am.get(XOR_OVER[_family(c)] + c[-1])
        if car is None:
            continue
        op = am[c]
        src[n] = AmigaSprite(c, _xor_overlay(op, car), op.hot_x, op.hot_y, op.x, op.y)
        cn = pc_of.get(car.name)
        if cn in hots:          # the same offset relative to the car as on the Amiga
            hots[n] = (op.hot_x + hots[cn][0] - car.hot_x, op.hot_y + hots[cn][1] - car.hot_y)
    ega_lut = None if ega_map is None else np.array(list(ega_map), np.uint8)
    wall_lut = ega_lut if wall_map is None else np.array(list(wall_map), np.uint8)
    items: list[tuple[str, bytes | MPSprite]] = []
    for name, data in pc_arc.entries:
        if name in chosen and _family(name) in RAW_FAMS:
            a, pc = src[name], pcs[name]
            items.append((name, MPSprite(name, (a.pixels != 0) * np.uint8(DIGIT_VALUE), *hots[name], pc.x, pc.y)))
        elif name in chosen:
            a, pc = src[name], pcs[name]
            items.append((name, MPSprite(name, lut[a.pixels & 31], *hots[name], pc.x, pc.y,
                                         keyed=name not in pairs)))
        elif name in img_of_mask and img_of_mask[name] in chosen:
            img = img_of_mask[name]
            pc = pcs[img]
            items.append((name, _mask_for(name, src[img].pixels, *hots[img], pc.x, pc.y)))
        elif (ega_lut is not None and name in pcs and name not in mask_names and not name.startswith("!")
              and set(np.unique(pcs[name].pixels).tolist()) - {0, 15}):
            # PC image without a counterpart: shape from PC, colors from the Amiga palette (PC mask unchanged)
            pc = pcs[name]
            m = wall_lut if _family(name) in WALL_FAMS else ega_lut
            items.append((name, MPSprite(name, m[pc.pixels], pc.hot_x, pc.hot_y, pc.x, pc.y,
                                         keyed=name not in pairs)))
        else:
            items.append((name, _row_major(name, data)))
    return build_archive(items), sorted(chosen)


def stage_scenery(roaddata: bytes) -> str:
    """Name of the Amiga stage scenery archive from `roaddata` (e.g. "desertmountain")."""
    m = re.search(rb"f([a-z0-9_]+)\.shp", roaddata)
    if not m:
        raise ValueError("roaddata bez nazwy archiwum scenerii")
    return m.group(1).decode()


def stage_archive_name(scn: str, n: int) -> str:
    """Name of the stage scenery archive in the game copy (8 DOS chars)."""
    return "%sV%d" % (scn, n)


def _traffic_fit(pc: Archive, am: dict[str, AmigaSprite]) -> int:
    pcs = {n: Sprite.from_resource(n, d, "ega") for n, d in pc.entries}
    cost = 0
    for n, s in pcs.items():
        if n.startswith(("fcr", "rcr")):
            a = am.get(n)
            cost += abs(a.pixels.shape[0] - s.height) if a is not None else 100
    return cost


def build_all(disks: AmigaDisks, pc_dir, out_dir, log=lambda *_: None) -> list[str]:
    """ROAD, COP, traffic and scenery of each stage; returns the names of written files."""
    pc_dir, out_dir = Path(pc_dir), Path(out_dir)
    done = []

    def put(stem: str, arc: Archive, got: list[str]):
        (out_dir / (stem + ".VSH")).write_bytes(arc.to_bytes())
        done.append(stem + ".VSH")
        log("%s.VSH: %d obrazów z Amigi" % (stem, len(got)))

    road = amiga_archive(disks, "pics/road.shp")
    shared = nearest_ega_map(race.stage_palette(disks.get("scen/sc1_roaddata0")), shared=True)
    for stem in ("ROAD", "COP"):
        p = pc_dir / (stem + ".PES")
        if p.exists():
            arc, got = convert(Archive.read_file(p), road, ALIASES[stem], ega_map=shared)
            if stem == "ROAD":                          # race effects (s_race, td2edit/vga/sound.py)
                for name, res in sound.race_effects(disks):
                    arc = sound.add(arc, name, res)
            put(stem, arc, got)
    for scn, am_scn in race.SCENERY.items():
        cars = {}
        for t in TRAFFIC:
            try:
                cars[t] = amiga_archive(disks, "scen/%s_%s.shp" % (am_scn, t))
            except FileNotFoundError:
                pass
        used: set[str] = set()
        for k in (1, 2, 3):
            p = pc_dir / ("%sCAR%d.PES" % (scn, k))
            if not p.exists() or not cars:
                continue
            pc = Archive.read_file(p)
            free = [t for t in cars if t not in used] or list(cars)
            t = min(free, key=lambda t: _traffic_fit(pc, cars[t]))
            used.add(t)
            put("%sCAR%d" % (scn, k), *convert(pc, cars[t], ega_map=shared))
        for n in range(race.STAGES[scn]):
            dat = pc_dir / ("%s%d.DAT" % (scn, n))
            if not dat.exists():
                continue
            from td2edit.fmt import dsi
            raw = dsi.unpack(dat.read_bytes())
            pc_name = raw[:20].split(b"\0")[0].decode("ascii")
            src = pc_dir / (pc_name + ".PES")
            if not src.exists():
                continue
            roaddata = disks.get("scen/%s_roaddata%d" % (am_scn, n))
            am = amiga_archive(disks, "scen/%s_%s.shp" % (am_scn, stage_scenery(roaddata)))
            stem = stage_archive_name(scn, n)
            shutil.copyfile(src, out_dir / (stem + ".PES"))
            put(stem, *convert(Archive.read_file(src), am, ALIASES["SCEN"], rename=True,
                               ega_map=nearest_ega_map(race.stage_palette(roaddata)),
                               wall_map=stage_ega_map(raw, roaddata)))
    return done


def _main(argv: list[str]) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m td2edit.vga.raceshapes",
                                 description="Sprite'y wyścigu z Amigi w palecie etapu dla TD2VGA")
    ap.add_argument("pc_dir")
    ap.add_argument("out_dir")
    ap.add_argument("--ports", default="Ports")
    a = ap.parse_args(argv)
    build_all(AmigaDisks(a.ports), a.pc_dir, a.out_dir, log=print)
    return 0


if __name__ == "__main__":
    import sys
    raise SystemExit(_main(sys.argv[1:]))
