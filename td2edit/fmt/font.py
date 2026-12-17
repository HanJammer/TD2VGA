# -----------------------------------------------------------------------
# Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""Scenery vector font `<SCN>.FNT` (not packed) - text of `.SGN` billboards.

Layout (ref: `port/spec/platform.md` section 5.8, `scene_render.md` section 4.10):

    u16 glyph_offset[64]    glyph offset from file start for char 0x20 + i; 0 = no glyph
    glyph: segments {u8 x0, u8 y0, u8 x1, u8 y1} ..., terminated by byte 0xFF (files have `FF FF`)

Coordinates in font units, origin at the cell's top-left corner, y down (glyphs 0..33).
Each segment is a separate stroke. The game renderer checks only the record's first byte (0xFF = end).
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw

from ..i18n import tr

__all__ = ["Glyph", "Font", "N_GLYPHS", "FIRST_CHAR"]

N_GLYPHS = 64
FIRST_CHAR = 0x20
TABLE_SIZE = 2 * N_GLYPHS
Segment = tuple[int, int, int, int]


@dataclass
class Glyph:
    segments: list[Segment] = field(default_factory=list)
    end: bytes = b"\xff\xff"        # terminator (preserved; originals: FF FF)
    pad: bytes = b""                # bytes after the terminator up to the next glyph

    def to_bytes(self) -> bytes:
        return b"".join(bytes(s) for s in self.segments) + self.end + self.pad


@dataclass
class Font:
    """Font: list of glyphs (may be shared) and a 64-slot table -> glyph index or None."""
    glyphs: list[Glyph] = field(default_factory=list)
    slots: list[int | None] = field(default_factory=lambda: [None] * N_GLYPHS)

    # ------------------------------------------------------------------ binary
    @classmethod
    def from_bytes(cls, data: bytes) -> "Font":
        b = bytes(data)
        if len(b) < TABLE_SIZE:
            raise ValueError(tr("plik FNT za krótki", "FNT file too short"))
        offs = struct.unpack_from("<64H", b, 0)
        uniq = sorted({o for o in offs if o})
        f = cls()
        for k, o in enumerate(uniq):
            nxt = uniq[k + 1] if k + 1 < len(uniq) else len(b)
            segs = []
            p = o
            while p < len(b) and b[p] != 0xFF:
                if p + 4 > len(b):
                    raise ValueError(tr("glif urwany na offsecie %d", "glyph cut off at offset %d") % o)
                segs.append(tuple(b[p:p + 4]))
                p += 4
            # terminator: FF, optionally a second FF
            q = p + 1
            if q < len(b) and q < nxt and b[q] == 0xFF:
                q += 1
            end = b[p:q]
            pad = b[q:nxt] if q <= nxt else b""
            f.glyphs.append(Glyph(segs, end, pad))
        index = {o: i for i, o in enumerate(uniq)}
        f.slots = [index[o] if o else None for o in offs]
        return f

    def to_bytes(self) -> bytes:
        out = bytearray(TABLE_SIZE)
        offs = []
        for g in self.glyphs:
            offs.append(len(out))
            out += g.to_bytes()
        if len(out) > 0xFFFF:
            raise ValueError(tr("czcionka większa niż 64 KB", "font larger than 64 KB"))
        struct.pack_into("<64H", out, 0, *(0 if i is None else offs[i] for i in self.slots))
        return bytes(out)

    @classmethod
    def read_file(cls, path) -> "Font":
        return cls.from_bytes(Path(path).read_bytes())

    def write_file(self, path) -> None:
        Path(path).write_bytes(self.to_bytes())

    # ------------------------------------------------------------------ access
    def glyph(self, ch: str) -> Glyph | None:
        k = ord(ch) - FIRST_CHAR
        if not 0 <= k < N_GLYPHS:
            return None
        i = self.slots[k]
        return None if i is None else self.glyphs[i]

    def has_glyph(self, ch: str) -> bool:
        return self.glyph(ch) is not None

    def chars(self) -> str:
        return "".join(chr(FIRST_CHAR + k) for k, i in enumerate(self.slots) if i is not None)

    def set_glyph(self, ch: str, segments: list[Segment] | None) -> None:
        """Sets (or removes, if None) a char's glyph; the new glyph is not shared."""
        k = ord(ch) - FIRST_CHAR
        if not 0 <= k < N_GLYPHS:
            raise ValueError(tr("znak %r poza zakresem 0x20..0x5F", "character %r outside the range 0x20..0x5F") % ch)
        for s in segments or []:
            if len(s) != 4 or any(not 0 <= v <= 254 for v in s) or s[0] == 0xFF:
                raise ValueError(tr("odcinek %r poza zakresem 0..254", "segment %r outside the range 0..254") % (s,))
        if segments is None:
            self.slots[k] = None
        else:
            self.glyphs.append(Glyph([tuple(s) for s in segments]))
            self.slots[k] = len(self.glyphs) - 1
        used = sorted({i for i in self.slots if i is not None})
        remap = {o: n for n, o in enumerate(used)}
        self.glyphs = [self.glyphs[i] for i in used]
        self.slots = [None if i is None else remap[i] for i in self.slots]

    # ------------------------------------------------------------------ JSON
    def to_json(self) -> dict:
        return {"format": "td2-fnt", "version": 1,
                "glyphs": {chr(FIRST_CHAR + k): [list(s) for s in self.glyphs[i].segments]
                           for k, i in enumerate(self.slots) if i is not None}}

    @classmethod
    def from_json(cls, d) -> "Font":
        import json
        if isinstance(d, (str, bytes)):
            d = json.loads(d)
        f = cls()
        for ch in sorted(d["glyphs"], key=ord):     # each char gets its own glyph (as in the originals)
            f.glyphs.append(Glyph([tuple(int(v) for v in s) for s in d["glyphs"][ch]]))
            f.slots[ord(ch) - FIRST_CHAR] = len(f.glyphs) - 1
        return f

    # ------------------------------------------------------------------ render
    def text_segments(self, text: str, advance: int = 43, line_step: int = 55,
                      x0: int = 0, y0: int = 0) -> list[Segment]:
        """Text segments in font units, exactly as the game renderer (06c9:16e1)."""
        out: list[Segment] = []
        cx, cy = x0, y0
        for ch in text:
            c = ord(ch)
            if c < 0x0A or c >= 0x80:
                break
            if c == 0x0A:
                cx = x0
                cy += line_step
                continue
            g = self.glyph(ch)
            if g is not None:
                for a, b, c2, d in g.segments:
                    out.append((a + cx, b + cy, c2 + cx, d + cy))
            cx += advance
        return out

    def render_text(self, text: str, scale: float = 2.0, advance: int = 43, line_step: int = 55,
                    margin: int = 20, fg=(255, 255, 255), bg=(0, 0, 0), width: int = 2) -> Image.Image:
        """Image of text drawn with the font (for GUI preview)."""
        segs = self.text_segments(text, advance, line_step, margin, margin)
        lines = text.split("\n")
        w = margin * 2 + max(1, max(len(l) for l in lines)) * advance
        h = margin * 2 + (len(lines) - 1) * line_step + 34
        img = Image.new("RGB", (max(1, int(w * scale)), max(1, int(h * scale))), bg)
        dr = ImageDraw.Draw(img)
        for a, b, c, d in segs:
            dr.line([(a * scale, b * scale), (c * scale, d * scale)], fill=fg, width=width)
        return img

    def render_sign(self, sign, scale: float = 1.0, palette=None) -> Image.Image:
        """Billboard (td2edit.fmt.sign.Sign) as in the game: board, two posts, text.

        The game scales S(v) = ((v * di) >> 8) >> 1; at di = 0x200 one unit = 1 pixel (scale = 1).
        `palette` - list of 16 RGB colors (default: standard EGA palette)."""
        pal = palette or EGA_RGB
        k = scale
        W, H, P = sign.width * k, sign.height * k, sign.post_height * k
        pw = max(1, int(32 * k))               # post width = di >> 4 = 32 at di = 0x200
        img = Image.new("RGB", (max(1, int(W)), max(1, int(H + P))), (96, 96, 96))
        dr = ImageDraw.Draw(img)
        dr.rectangle([0, 0, W - 1, H - 1], fill=pal[sign.board_colour & 15])
        dr.rectangle([0, H, pw - 1, H + P - 1], fill=pal[sign.post_colour & 15])
        dr.rectangle([W - pw, H, W - 1, H + P - 1], fill=pal[sign.post_colour & 15])
        for a, b, c, d in self.text_segments(sign.text, sign.advance, sign.line_step, sign.text_x, sign.text_y):
            dr.line([(a * k, b * k), (c * k, d * k)], fill=pal[sign.text_colour & 15], width=max(1, int(k)))
        return img


EGA_RGB = [(0, 0, 0), (0, 0, 170), (0, 170, 0), (0, 170, 170), (170, 0, 0), (170, 0, 170), (170, 85, 0),
           (170, 170, 170), (85, 85, 85), (85, 85, 255), (85, 255, 85), (85, 255, 255), (255, 85, 85),
           (255, 85, 255), (255, 255, 85), (255, 255, 255)]
