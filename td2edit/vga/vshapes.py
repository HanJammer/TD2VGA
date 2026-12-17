# -----------------------------------------------------------------------
# Test Drive 2: The Duel VGA patcher, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""TD2VGA graphics (stage 2): multiplane sprites, palette resource and `.VSH` archives.

A `.VSH` archive has the layout of a regular resource archive (`td2edit.fmt.archive`), but is stored on disk
**unpacked** - the patched TD2VGA looks for `<name>.VSH` first, then `<name>.PES`, and loads `.VSH`
directly (the `.ESH` path of loader 1748:000e, without UNFLIP). One archive may hold plain
EGA planar sprites (e.g. `*M` masks) and VGA multiplane sprites.

Multiplane sprite (blitter code: `mp_src` in td2vga.asm)::

    +00h  u16 w (bytes = 8 px), u16 h, s16 hot_x, s16 hot_y, s16 x, s16 y   (as in the game)
    +0Ch  u8  number of blocks (0..8)
    +0Dh  u8  constant planes (set in every pixel)
    +0Eh  u8  flags: bit 0 = overlay (OR/XOR write LUT[v] where != 0),
              bits 4-7 = "on the fly" palette slot + 1 the LUT is computed for (0 = constant palette)
    +0Fh  u8  D8h - marker (high nibble != 0: loader skips UNFLIP)
    +10h  u8  plane mask of each block [8]
    +18h  u16 LUT length (1..256)
    +1Ah  s32 distance from the sprite start to the palette resource data (0 = none)
    +1Eh  LUT[length], padded to even
    ...   blocks: w*h bytes each, by rows, MSB = left pixel

Pixel value v = constant planes | masks of blocks with the bit set; the blitter writes
``OP(dest, LUT[v])`` (COPY/OR/AND/XOR). Value 0 always maps to LUT[0] = 0 (padding background).
An "overlay" sprite (`keyed`) with OR and XOR replaces the destination where LUT[v] != 0 - for graphics that
the game draws with XOR without a mask (brake lights `brk*`) and whose values cannot be XORed with VGA indices.

Palette resource (name `PALETTE_NAME`)::

    u8 first DAC index, u8 number of colors (0 = 256), u16 id (!= 0), count x RGB of 6 bits

Constant palette (first index >= 16, `ROLES`): the blitter programs the DAC on the first draw of the
sprite if a different id was set in the 32-color range where the palette starts.
Archives drawn together must therefore have constant palettes in disjoint ranges.

"On the fly" palette (first index 0, up to 32 colors): the blitter gives it one of four slots
DAC 128 + 32k - the one already holding a palette with the same id, a free one or the least recently used - and
shifts the sprite's LUT (entries from 1) to that slot. The importer writes the LUT for slot 0 (colors
128-159). This way up to four such palettes fit on one screen without assigning roles in advance
(e.g. menu: logos of two cars, track icon and the menu itself).
"""
from __future__ import annotations

import struct
import zlib
from collections.abc import Sequence

import numpy as np

from td2edit.fmt.archive import Archive

__all__ = ["MP_MARK", "PALETTE_NAME", "ROLES", "DYN_BASE", "DYN_SIZE", "DYN_SLOTS", "MPSprite", "Palette", "is_mp", "build_archive"]

MP_MARK = 0xD8
PALETTE_NAME = "VPAL"
HDR = 0x1E
MAX_W = 400                     # blitter row buffer (rowbuf) is 400 B (PC mountains reach 392 px)

# DAC ranges of constant palettes (0-15 stays the game's EGA palette); first index in a separate 32-range
ROLES: dict[str, tuple[int, int]] = {
    "car": (16, 48),            # player car: dashboard (XOR sprites - constant indices)
    "rival": (64, 32),          # showroom table (VPSB 64-67) and station (GASSTUFF 64-95); rival on the road -
                                # stage palette (DAC 96-127). Range must not be on the race screen: constant palettes
                                # go to the DAC at once when the station is drawn in the buffer behind the driving view
    "scenery": (96, 32),        # stage scenery
}
DYN_BASE, DYN_SIZE, DYN_SLOTS = 128, 32, 4      # "on the fly" palettes: DAC 128-255


def is_mp(data: bytes) -> bool:
    return len(data) >= HDR and data[0x0F] == MP_MARK


class Palette:
    """DAC palette fragment: `first` + list of RGB colors 0..255 (stored as 6-bit)."""

    def __init__(self, first: int, colors: Sequence[tuple[int, int, int]]):
        if not 0 <= first <= 255 or not 1 <= len(colors) <= 256 - first:
            raise ValueError("paleta poza zakresem DAC: %d + %d" % (first, len(colors)))
        self.first = first
        self.colors = [tuple(int(c) for c in rgb) for rgb in colors]

    def to_resource(self) -> bytes:
        body = bytes(v >> 2 for rgb in self.colors for v in rgb)
        n = len(self.colors) & 0xFF
        pid = (zlib.crc32(bytes((self.first, n)) + body) & 0xFFFF) or 1
        return struct.pack("<BBH", self.first, n, pid) + body

    @classmethod
    def from_resource(cls, data: bytes) -> "Palette":
        first, n, _pid = struct.unpack_from("<BBH", data, 0)
        n = n or 256
        body = data[4:4 + 3 * n]
        return cls(first, [tuple((body[3 * i + k] << 2) | (body[3 * i + k] >> 4) for k in range(3))
                           for i in range(n)])

    @staticmethod
    def resource_id(data: bytes) -> int:
        return struct.unpack_from("<H", data, 2)[0]


class MPSprite:
    """Multiplane sprite: `pixels` (h x 8*w, DAC indices 0..255), position as in the game."""

    def __init__(self, name: str, pixels: np.ndarray, hot_x: int = 0, hot_y: int = 0,
                 x: int = 0, y: int = 0, keyed: bool = False, slot: int = 0):
        px = np.asarray(pixels, dtype=np.uint8)
        if px.ndim != 2 or px.shape[1] % 8 or not 0 < px.shape[1] <= MAX_W or px.shape[0] < 1:
            raise ValueError("%s: piksele muszą mieć szerokość 8..%d (wielokrotność 8)" % (name, MAX_W))
        self.name, self.pixels = name, px
        self.hot_x, self.hot_y, self.x, self.y = hot_x, hot_y, x, y
        self.keyed = keyed
        self.slot = slot                # "on the fly" palette slot code (flag bits 4-7), 0 = constant
        self.pal = PALETTE_NAME         # this sprite's palette resource in the archive

    @property
    def width(self) -> int:
        return self.pixels.shape[1]

    @property
    def height(self) -> int:
        return self.pixels.shape[0]

    def to_resource(self, pal_delta: int = 0) -> bytes:
        """Encoding: LUT = 0 + used values, one block per plane, full planes as constant."""
        vals = sorted(set(np.unique(self.pixels).tolist()) | {0})
        lut = bytes(vals)
        idx = np.searchsorted(np.array(vals), self.pixels).astype(np.uint8)
        nplanes = max(1, (len(vals) - 1).bit_length())
        masks, blocks, const = [], [], 0
        for k in range(nplanes):
            bits = (idx >> k) & 1
            if not bits.any():
                continue
            if bits.all():
                const |= 1 << k
                continue
            masks.append(1 << k)
            blocks.append(np.packbits(bits, axis=1).tobytes())
        wb, h = self.width // 8, self.height
        hdr = struct.pack("<HHhhhhBBBB", wb, h, self.hot_x, self.hot_y, self.x, self.y,
                          len(blocks), const, int(self.keyed) | (self.slot << 4), MP_MARK)
        hdr += bytes(masks + [0] * (8 - len(masks)))
        hdr += struct.pack("<Hi", len(lut), pal_delta)
        body = lut + (b"\0" if len(lut) & 1 else b"")
        return hdr + body + b"".join(blocks)

    @classmethod
    def from_resource(cls, name: str, data: bytes) -> "MPSprite":
        if not is_mp(data):
            raise ValueError("%s: to nie sprite wieloplanowy VGA" % name)
        wb, h, hx, hy, x, y, nblk, const, flags = struct.unpack_from("<HHhhhhBBB", data, 0)
        masks = data[0x10:0x10 + nblk]
        lutlen = struct.unpack_from("<H", data, 0x18)[0]
        lut = np.frombuffer(data[HDR:HDR + lutlen], np.uint8)
        p = HDR + lutlen + (lutlen & 1)
        v = np.full((h, wb * 8), const, np.uint8)
        for m in masks:
            blk = np.frombuffer(data[p:p + wb * h], np.uint8).reshape(h, wb)
            p += wb * h
            v |= np.unpackbits(blk, axis=1) * np.uint8(m)
        return cls(name, lut[v], hx, hy, x, y, bool(flags & 1), flags >> 4)

    @staticmethod
    def pal_delta(data: bytes) -> int:
        return struct.unpack_from("<i", data, 0x1A)[0]


def build_archive(items: Sequence[tuple[str, bytes | MPSprite]], palette: Palette | None = None,
                  extra: dict[str, Palette] | None = None) -> Archive:
    """`.VSH` archive: palettes first (`VPAL` = `palette`, then `extra` under their own names),
    then the resources in the given order (ready bytes or `MPSprite`).

    A multiplane sprite gets the distance to its palette resource (`MPSprite.pal`, default
    `VPAL`; 0 when the archive has no palettes). With an "on the fly" palette (`first` = 0) its pixels
    must lie in slot 0 (DYN_BASE..) and it gets slot code 1.
    """
    pals: dict[str, Palette] = {}
    if palette is not None:
        pals[PALETTE_NAME] = palette
    pals.update(extra or {})
    for name, it in items:
        if not isinstance(it, MPSprite) or not pals:
            continue
        pal = pals.get(it.pal)
        if pal is None:
            raise ValueError("%s: brak palety %s" % (name, it.pal))
        if pal.first == 0:
            if len(pal.colors) > DYN_SIZE:
                raise ValueError("paleta 'w locie' ma najwyżej %d kolorów" % DYN_SIZE)
            nz = it.pixels[it.pixels != 0]
            if nz.size and (nz.min() < DYN_BASE or nz.max() >= DYN_BASE + len(pal.colors)):
                raise ValueError("%s: piksele poza slotem 0 palety 'w locie'" % name)
            it.slot = 1

    def entries(deltas: dict[str, int]) -> list[tuple[str, bytes]]:
        out = [(n, p.to_resource()) for n, p in pals.items()]
        for name, it in items:
            out.append((name, it.to_resource(deltas.get(name, 0)) if isinstance(it, MPSprite) else bytes(it)))
        return out

    arc = Archive(entries({}))
    if pals:
        offs = arc.offsets()
        arc = Archive(entries({name: offs[it.pal] - offs[name] for name, it in items
                               if isinstance(it, MPSprite)}))
    return arc
