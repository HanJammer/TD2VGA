# -----------------------------------------------------------------------
# Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""Text billboards `<SCN>n.SGN` (not packed).

Layout (ref: `port/spec/scene_render.md` section 5.2, `platform.md` section 5.9, `simulation.md` section 5.5):

    u16 offset[20]          0 = none; index n = object code - 0x1C (ring type (t - 30)/5)
    record (13 x u16 + text):
      +00 width             board width (scaled W/512); simulation: half = collision width
      +02 height            board height
      +04 advance           horizontal char advance (font units)
      +06 line_step         line advance ('\\n')
      +08 text_colour       text stroke color (EGA: low nibble; 0xFFFF in files)
      +0A unknown_0a        not read by the renderer (0xFFFF)
      +0C board_colour      board color/pattern (0x2222)
      +0E unknown_0e        not read (0xAAAA)
      +10 post_colour       post color
      +12 unknown_12        not read (0)
      +14 text_x, +16 text_y  text margin (font units)
      +18 post_height       post height
      +1A text              NUL-terminated, '\\n' = new line, <= 64 B; bytes < 10 or >= 0x80 end the text

In the originals records lie in sequence, aligned to an even offset (padding byte 0 between
records, not after the last). Several table slots may point to the same record (TDS20.SGN).
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field
from pathlib import Path

from ..i18n import tr

__all__ = ["Sign", "SignFile", "N_SIGNS", "HEADER_FIELDS"]

N_SIGNS = 20
TABLE_SIZE = 2 * N_SIGNS
HEADER_FIELDS = ("width", "height", "advance", "line_step", "text_colour", "unknown_0a", "board_colour",
                 "unknown_0e", "post_colour", "unknown_12", "text_x", "text_y", "post_height")
MAX_TEXT = 63               # the renderer copies 45 words: 26 B header + 64 B text (with NUL)


@dataclass
class Sign:
    width: int = 470
    height: int = 75
    advance: int = 43
    line_step: int = 55
    text_colour: int = 0xFFFF
    unknown_0a: int = 0xFFFF
    board_colour: int = 0x2222
    unknown_0e: int = 0xAAAA
    post_colour: int = 0
    unknown_12: int = 0
    text_x: int = 20
    text_y: int = 20
    post_height: int = 65
    text: str = ""
    pad: bytes | None = None    # bytes after NUL up to the next record; None = automatic alignment

    @property
    def lines(self) -> list[str]:
        return self.text.split("\n")

    def header(self) -> tuple[int, ...]:
        return tuple(getattr(self, f) for f in HEADER_FIELDS)

    def to_bytes(self) -> bytes:
        return struct.pack("<13H", *(v & 0xFFFF for v in self.header())) + self.text.encode("latin-1") + b"\0"

    def to_json(self) -> dict:
        d = {f: getattr(self, f) for f in HEADER_FIELDS}
        d["text"] = self.text
        return d

    @classmethod
    def from_json(cls, d: dict) -> "Sign":
        return cls(**{f: int(d[f]) for f in HEADER_FIELDS if f in d}, text=d.get("text", ""))

    def validate(self, font=None) -> list[str]:
        """Problems prefixed "BLAD: " (error) or "UWAGA: " (warning), as in Stage.validate."""
        p = []
        raw = self.text.encode("latin-1", "replace")
        if len(raw) > MAX_TEXT:
            p.append("BŁĄD: " + tr("tekst ma %d B > %d B", "text has %d B > %d B") % (len(raw), MAX_TEXT))
        for ch in self.text:
            if ch == "\n":
                continue
            o = ord(ch)
            if not 0x20 <= o < 0x60:
                p.append("BŁĄD: " + tr("znak %r poza zakresem czcionki (0x20..0x5F, tylko wielkie litery)",
                                        "character %r outside the font range (0x20..0x5F, uppercase only)") % ch)
            elif font is not None and ch != " " and not font.has_glyph(ch):
                p.append("UWAGA: " + tr("czcionka nie ma znaku %r (gra zostawi puste miejsce)",
                                         "the font has no character %r (the game leaves a blank)") % ch)
        return p


@dataclass
class SignFile:
    """.SGN file: 20 table slots, each None or an index into `signs` (records may be shared)."""
    signs: list[Sign] = field(default_factory=list)
    slots: list[int | None] = field(default_factory=lambda: [None] * N_SIGNS)

    def sign(self, slot: int) -> Sign | None:
        i = self.slots[slot]
        return None if i is None else self.signs[i]

    def set_sign(self, slot: int, sign: Sign | None) -> None:
        """Sets the billboard in slot `slot` (0..19); None removes it."""
        if sign is None:
            self.slots[slot] = None
        else:
            self.signs.append(sign)
            self.slots[slot] = len(self.signs) - 1
        self._compact()

    def _compact(self) -> None:
        used = sorted({i for i in self.slots if i is not None})
        remap = {old: new for new, old in enumerate(used)}
        self.signs = [self.signs[i] for i in used]
        self.slots = [None if i is None else remap[i] for i in self.slots]

    @classmethod
    def from_bytes(cls, data: bytes) -> "SignFile":
        b = bytes(data)
        if len(b) < TABLE_SIZE:
            raise ValueError(tr("plik SGN za krótki", "SGN file too short"))
        offs = struct.unpack_from("<20H", b, 0)
        uniq = sorted({o for o in offs if o})
        sf = cls()
        for k, o in enumerate(uniq):
            if o + 26 > len(b):
                raise ValueError(tr("offset rekordu SGN %d poza plikiem", "SGN record offset %d outside the file") % o)
            hdr = struct.unpack_from("<13H", b, o)
            end = b.find(b"\0", o + 26)
            if end < 0:
                end = len(b)
            nxt = uniq[k + 1] if k + 1 < len(uniq) else len(b)
            pad = b[end + 1:nxt] if end + 1 <= nxt else b""
            sf.signs.append(Sign(*hdr, text=b[o + 26:end].decode("latin-1"), pad=pad))
        index = {o: i for i, o in enumerate(uniq)}
        sf.slots = [index[o] if o else None for o in offs]
        return sf

    def to_bytes(self) -> bytes:
        out = bytearray(TABLE_SIZE)
        offs = []
        last = len(self.signs) - 1
        for i, s in enumerate(self.signs):
            offs.append(len(out))
            out += s.to_bytes()
            if s.pad is not None:
                out += s.pad
            elif i < last and len(out) & 1:     # align to an even offset (as in the originals)
                out += b"\0"
        struct.pack_into("<20H", out, 0, *(0 if i is None else offs[i] for i in self.slots))
        return bytes(out)

    @classmethod
    def read_file(cls, path) -> "SignFile":
        return cls.from_bytes(Path(path).read_bytes())

    def write_file(self, path) -> None:
        Path(path).write_bytes(self.to_bytes())

    def to_json(self) -> dict:
        return {"format": "td2-sgn", "version": 1,
                "slots": [None if i is None else self.signs[i].to_json() for i in self.slots]}

    @classmethod
    def from_json(cls, d) -> "SignFile":
        import json
        if isinstance(d, (str, bytes)):
            d = json.loads(d)
        sf = cls()
        seen: dict[str, int] = {}
        for k, s in enumerate(d["slots"][:N_SIGNS]):
            if s is None:
                continue
            key = repr(sorted(s.items()))
            if key not in seen:                 # identical records share an offset (like TDS20.SGN)
                seen[key] = len(sf.signs)
                sf.signs.append(Sign.from_json(s))
            sf.slots[k] = seen[key]
        return sf

    def validate(self, font=None) -> list[str]:
        p = []
        for k in range(N_SIGNS):
            s = self.sign(k)
            if s is not None:
                for m in s.validate(font):
                    lvl, _, msg = m.partition(": ")
                    p.append("%s: billboard %d: %s" % (lvl, k, msg))
        if len(self.to_bytes()) > 0xFFFF:
            p.append("BŁĄD: " + tr("plik SGN większy niż 64 KB", "SGN file larger than 64 KB"))
        return p
