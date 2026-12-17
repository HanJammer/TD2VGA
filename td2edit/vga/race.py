# -----------------------------------------------------------------------
# Test Drive 2: The Duel VGA patcher, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""TD2VGA race colors from the Amiga version: stage palette and view color map.

On the Amiga each stage (`scen/<track>_roaddata<n>`) has 32 colors (0x0RGB words from offset `AM_PAL`),
shared by sky, ground, road, scenery and traffic; between stages only the ground shades differ.
The header (words 7-15) points to indices of this palette in the same order as the PC color words
DAT+0x322: left ground, shoulders (`c d c d`), right ground, sky, far strip; then road surface shades
(the most frequent one, 18h = 778, serves as the road surface).

TD2VGA reads it from the generated `<SCN>n.DAT` (game copy, e.g. `work/vga/game`): the original stage,
padded with zeros, and from offset `TAIL` the tail::

    "VGA2", u8 map[16] (EGA color 0-15 -> DAC index), 32 x RGB (6 bits) for DAC `BASE`..`BASE+31`,
    u8 road[2], u8 shoulder[2] (DAC indices for stripe 0 and 1)

Road stripes: on the Amiga the road surface and shoulders have transverse stripes, alternately lighter and darker,
moving while driving. The header has color pairs: shoulders `c d` (words 8 and 9), road surface
words 16 and 17 (778 / 889). The patch computes each row's stripe from the road unit number (`h_ground`).

When loading a stage (06c9:1CB1) the patch programs the DAC and enables the map for the view and mirror buffers
(fields, sky, road, lane markers, tunnels). PC sprites stay in EGA colors until
they are replaced by Amiga sprites in the same palette.
"""
from __future__ import annotations

import struct
from pathlib import Path

from td2edit.fmt import dsi
from td2edit.vga.amiga import AmigaDisks

__all__ = ["BASE", "TAIL", "MAGIC", "MAGICS", "stage_palette", "stage_map", "stage_dat", "build_dats",
           "vga_tail", "with_vga_tail"]

BASE = 96                    # DAC: "scenery" range (vshapes.ROLES)
TAIL = 0x1D80                # tail offset in the unpacked DAT (the game copies 0x1E5E bytes)
MAGIC = b"VGA2"              # VGA1: no road stripe colors (the patch reads both)
MAGICS = (b"VGA1", MAGIC)
AM_PAL = 0xA6
SCENERY = {"TDS2": "sc1", "CCC": "rock", "EC_": "euro"}
STAGES = {"TDS2": 6, "CCC": 7, "EC_": 6}
EGA_RGB = [(0, 0, 0), (0, 0, 170), (0, 170, 0), (0, 170, 170), (170, 0, 0), (170, 0, 170), (170, 85, 0),
           (170, 170, 170), (85, 85, 85), (85, 85, 255), (85, 255, 85), (85, 255, 255), (255, 85, 85),
           (255, 85, 255), (255, 255, 85), (255, 255, 255)]
YELLOW, WHITE = 5, 28        # Amiga indices for lane markers (EE2, FFF)


def stage_palette(roaddata: bytes) -> list[tuple[int, int, int]]:
    """32 stage colors (RGB 8 bits, Amiga 4 bits expanded *17)."""
    words = struct.unpack_from(">32H", roaddata, AM_PAL)
    return [(((w >> 8) & 15) * 17, ((w >> 4) & 15) * 17, (w & 15) * 17) for w in words]


def _ega(word: int) -> int:
    return word & 0x0F


def stage_map(pc_dat: bytes, roaddata: bytes) -> list[int]:
    """EGA -> DAC index map for the stage view.

    Colors from DAT (left and right ground, shoulder, sky, far strip) and fixed code colors (road surface 7,
    markers 14 and 15, black 0) get counterparts from the Amiga header; the rest - the nearest color."""
    pal = stage_palette(roaddata)
    hdr = struct.unpack_from(">17H", roaddata, 0)
    left, shoulder, right, sky, far, road = hdr[7], hdr[8], hdr[12], hdr[13], hdr[14], hdr[16]
    pc = struct.unpack_from("<9H", pc_dat, 0x322)
    want = {0: 0, 7: road, 14: YELLOW, 15: WHITE}
    # order = priority for the same EGA color (left ground before right, etc.)
    for word, am in ((pc[6], sky), (pc[0], left), (pc[4], shoulder), (pc[2], right), (pc[8], far)):
        want.setdefault(_ega(word), am)
    out = []
    for e in range(16):
        if e in want:
            out.append(BASE + want[e])
            continue
        r, g, b = EGA_RGB[e]
        k = min(range(32), key=lambda i: (pal[i][0] - r) ** 2 + (pal[i][1] - g) ** 2 + (pal[i][2] - b) ** 2)
        out.append(BASE + k)
    return out


def stage_dat(pc_packed: bytes, roaddata: bytes, archive: str | None = None) -> bytes:
    """Packed stage DAT with a VGA tail. `archive` - new scenery archive name (field DAT+0, e.g.
    the stage archive from `raceshapes`); otherwise stage contents unchanged."""
    raw = dsi.unpack(pc_packed)
    if len(raw) > TAIL:
        raise ValueError("etap dłuższy niż %d B" % TAIL)
    if archive is not None:
        name = archive.encode("ascii")
        if not 0 < len(name) <= 8:
            raise ValueError("nazwa archiwum %r: 1-8 znaków" % archive)
        raw = name + bytes(20 - len(name)) + raw[20:]
    hdr = struct.unpack_from(">18H", roaddata, 0)
    bands = bytes(BASE + hdr[k] for k in (16, 17, 8, 9))
    tail = (MAGIC + bytes(stage_map(raw, roaddata)) + bytes(v >> 2 for rgb in stage_palette(roaddata) for v in rgb)
            + bands)
    return dsi.pack(raw + bytes(TAIL - len(raw)) + tail)


def vga_tail(raw: bytes) -> bytes | None:
    """VGA tail of an unpacked stage DAT (from `TAIL` to the end), None for a plain PC stage."""
    return bytes(raw[TAIL:]) if raw[TAIL:TAIL + 4] in MAGICS else None


def with_vga_tail(raw: bytes, tail: bytes) -> bytes:
    """Unpacked stage (without the VGA tail) + zeros up to `TAIL` + tail - as `stage_dat` lays it out,
    so the editor can save a stage of a TD2VGA copy without moving the tail."""
    if len(raw) > TAIL:
        raise ValueError("stage %d B > %d B (TD2VGA keeps its colors from offset 0x%X)" % (len(raw), TAIL, TAIL))
    return bytes(raw) + bytes(TAIL - len(raw)) + bytes(tail)


def build_dats(disks: AmigaDisks, pc_dir, out_dir) -> list[str]:
    """`<SCN>n.DAT` with a VGA tail for all stages present in both versions. When `out_dir` already
    has the stage scenery archive `<SCN>V<n>.PES` (`raceshapes.build_all`), the DAT points to it."""
    pc_dir, out_dir = Path(pc_dir), Path(out_dir)
    done = []
    for scn, am in SCENERY.items():
        for n in range(STAGES[scn]):
            src = pc_dir / ("%s%d.DAT" % (scn, n))
            if not src.exists():
                continue
            arc = "%sV%d" % (scn, n)        # stage scenery archive from raceshapes, if it was built
            arc = arc if (out_dir / (arc + ".PES")).exists() else None
            (out_dir / src.name).write_bytes(
                stage_dat(src.read_bytes(), disks.get("scen/%s_roaddata%d" % (am, n)), arc))
            done.append(src.name)
    return done


def _main(argv: list[str]) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m td2edit.vga.race",
                                 description="Etapy <SCN>n.DAT z paletą wyścigu z Amigi dla TD2VGA")
    ap.add_argument("pc_dir", help="katalog z plikami gry PC (TD2)")
    ap.add_argument("out_dir", help="katalog kopii gry (np. work/vga/game)")
    ap.add_argument("--ports", default="Ports", help="katalog z wersjami Amiga/ST")
    a = ap.parse_args(argv)
    for name in build_dats(AmigaDisks(a.ports), a.pc_dir, a.out_dir):
        print(name)
    return 0


if __name__ == "__main__":
    import sys
    raise SystemExit(_main(sys.argv[1:]))
