# -----------------------------------------------------------------------
# Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""SONGS.BIN, VOICES.BIN and music data from the EXE (note divisor table, default instrument).

Format per ``ref/test-drive-2-sdl3/port/spec/platform.md`` section 4.16, section 5.5-5.7:

* SONGS.BIN (loaded at seg:0000, offsets = file offsets): song table
  ``u16 list_off, u16 unused`` (N = first list_off / 4); list ``u16 pattern_off, u8 transposition``
  (pattern_off 0 terminates); pattern = ``op, arg`` pairs.
* VOICES.BIN: instrument records of 32 bytes, the player copies 28. In game memory, right after VOICES.BIN
  (rounded up to 16 bytes) lies SONGS.BIN - so an instrument outside the file reads bytes of SONGS.BIN.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field
from pathlib import Path

from td2edit.fmt.exe import load_image

PIT_HZ = 1193182
TICK_HZ = PIT_HZ / 0x2E9C                 # 99.9985 Hz - game timer
VOICE_SIZE = 32
VOICE_COPY = 28

NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "H"]

# From TD2EGA/CGA/TDY.EXE (DS:663B, 85 entries) - when there is no EXE or the table cannot be found in it.
DEFAULT_DIVS = [int(x, 16) for x in """
0000 ef1e e1a7 d509 c90f bdcf b321 a909 9f93 96a1 8e27 8631 7ea9 7787 70d3 6a7e 6487 5ee3 598c 5484
4fc6 4b4d 4714 4319 3f55 3bc4 386a 353f 3244 2f71 2cc6 2a42 27e3 25a7 238a 218c 1faa 1de2 1c35 1aa0
1922 17b9 1663 1521 13f2 12d3 11d6 10c6 0fd5 0ef1 0e1a 0d50 0c91 0bdc 0b32 0a91 09f9 096a 08e2 0863
07eb 0779 070d 06a8 0648 05ee 0599 0548 04fc 04b4 0471 0432 03f5 03bd 0387 0354 0324 02f7 02cc 02a4
027e 025b 0238 0238 0238""".split()]
DEFAULT_VOICE = bytes.fromhex("03000000010003000004070c000000000000010000006400 9cff6400".replace(" ", ""))

_DS_MUSIC_ON = 0x6016                     # "MUSIC ON\0" in DGROUP
_DS_SFX_DIVS = 0x5F2E
_DS_MUS_DIVS = 0x663B
_DS_VOICE = 0x6609


def note_name(n: int) -> str:
    """Note name: index n ~ MIDI n + 14 (n = 55 -> A4)."""
    m = n + 14
    return "%s%d" % (NOTE_NAMES[m % 12], m // 12 - 1)


def div_hz(d: int) -> float:
    return PIT_HZ / (d or 0x10000)


@dataclass
class Voice:
    """Instrument (28 bytes copied by the player)."""
    shift: int = 0
    arp_init: int = 0
    arp_reload: int = 0
    arp_mask: int = 0
    arp_table: bytes = bytes(8)
    vib_delay: int = 0
    vib_period: int = 0
    vib_dir: int = 0
    vib_step: int = 0
    vib_min: int = 0
    vib_max: int = 0
    raw: bytes = bytes(VOICE_COPY)

    @classmethod
    def from_bytes(cls, b: bytes) -> "Voice":
        b = bytes(b[:VOICE_COPY]).ljust(VOICE_COPY, b"\0")
        shift, _u, ai, ar, am = struct.unpack_from("<BBHHH", b, 0)
        vd, vp, vdir, _u2, vs, vmin, vmax = struct.unpack_from("<HHbBHhh", b, 16)
        return cls(shift, ai, ar, am, b[8:16], vd, vp, vdir, vs, vmin, vmax, b)

    def describe(self) -> str:
        parts = ["skrócenie >>%d" % self.shift if self.shift else "legato"]
        if self.arp_init:
            parts.append("arpeggio %s co %d tik." % (list(self.arp_table[: self.arp_mask + 1]), self.arp_reload))
        if self.vib_step:
            kind = "trójkąt" if self.vib_dir == 0 else "piła"
            parts.append("vibrato %s (dzielnik %+d..%+d), start po %d tik., krok %d co %d tik." % (
                kind, self.vib_min, self.vib_max, self.vib_delay, self.vib_step, self.vib_period))
        return ", ".join(parts)


@dataclass
class Event:
    off: int            # offset in SONGS.BIN
    op: int
    arg: int

    @property
    def kind(self) -> str:
        if self.op == 0:
            return "pauza"
        if self.op < 0x80:
            return "nuta"
        return {0xFF: "pętla", 0xFE: "tempo", 0xFD: "instrument", 0xFC: "koniec wzorca",
                0xFB: "stop"}.get(self.op, "stop")


@dataclass
class ListEntry:
    off: int
    pattern: int
    transpose: int


@dataclass
class Song:
    index: int
    list_off: int
    entries: list[ListEntry] = field(default_factory=list)


class Songs:
    """SONGS.BIN - raw data (saving = bytes unchanged, edits via set_event)."""

    def __init__(self, data: bytes):
        self.data = bytearray(data)
        if len(self.data) < 4:
            raise ValueError("SONGS.BIN za krótki")
        # the table ends where the first list starts (first non-zero list_off)
        n = 0
        for i in range(len(self.data) // 4):
            o = self.u16(i * 4)
            if o:
                n = min(o, len(self.data)) // 4
                break
        self.songs = [Song(i, self.u16(i * 4)) for i in range(n)]
        for s in self.songs:
            if not s.list_off:
                continue
            p = s.list_off
            while p + 3 <= len(self.data):
                pat = self.u16(p)
                s.entries.append(ListEntry(p, pat, self.data[p + 2]))
                if pat == 0 or self._is_loop(pat):
                    break
                p += 3

    @classmethod
    def read_file(cls, path) -> "Songs":
        return cls(Path(path).read_bytes())

    def to_bytes(self) -> bytes:
        return bytes(self.data)

    def u16(self, off: int) -> int:
        return struct.unpack_from("<H", self.data, off)[0] if off + 2 <= len(self.data) else 0

    def _is_loop(self, pat: int) -> bool:
        return pat < len(self.data) and self.data[pat] == 0xFF

    def pattern(self, off: int, limit: int = 4096) -> list[Event]:
        """Pattern events up to FC/FB/FF/80-FA inclusive (or end of file)."""
        out = []
        p = off
        while p + 2 <= len(self.data) and len(out) < limit:
            e = Event(p, self.data[p], self.data[p + 1])
            out.append(e)
            if e.op >= 0x80 and e.op not in (0xFE, 0xFD):
                break
            p += 2
        return out

    def set_event(self, off: int, op: int, arg: int) -> None:
        if not (0 <= off and off + 2 <= len(self.data)):
            raise ValueError("przesunięcie %d poza SONGS.BIN" % off)
        self.data[off] = op & 0xFF
        self.data[off + 1] = arg & 0xFF

    @property
    def playable(self) -> list[int]:
        return [s.index for s in self.songs if s.list_off]


@dataclass
class ExeMusic:
    """Note divisor table and default instrument from the EXE (or built-in ones when there is no EXE)."""
    divs: list[int]
    voice: bytes
    source: str = "wbudowane (TD2EGA.EXE 1989)"

    @classmethod
    def default(cls) -> "ExeMusic":
        return cls(list(DEFAULT_DIVS), DEFAULT_VOICE)

    @classmethod
    def from_exe(cls, path) -> "ExeMusic":
        im = load_image(path)
        ds = _find_ds(im)
        if ds is None:
            raise ValueError("%s: nie znaleziono danych muzyki" % Path(path).name)
        divs = list(struct.unpack_from("<85H", im, ds + _DS_MUS_DIVS))
        voice = im[ds + _DS_VOICE: ds + _DS_VOICE + VOICE_COPY]
        return cls(divs, voice, Path(path).name)


def _find_ds(im: bytes) -> int | None:
    """Start of DGROUP: after the string "MUSIC ON", verified by the presence of both divisor tables."""
    start = 0
    while True:
        i = im.find(b"MUSIC ON\0", start)
        if i < 0:
            break
        ds = i - _DS_MUSIC_ON
        if ds >= 0 and im[ds + _DS_MUS_DIVS: ds + _DS_MUS_DIVS + 4] == b"\0\0\x1e\xef":
            return ds
        start = i + 1
    # another release with shifted data: two copies of the table 0x70D apart
    sig = bytes.fromhex("00001eefa7e1")
    a = im.find(sig)
    if a >= 0 and im.find(sig, a + 1) == a + (_DS_MUS_DIVS - _DS_SFX_DIVS):
        return a - _DS_SFX_DIVS
    return None


class VoiceMemory:
    """Memory the player reads instruments from: VOICES.BIN (padded to full 16 bytes), right after it
    SONGS.BIN - just as the game lays out the blocks (``reservememory``). ``mode="exe"`` - instruments outside
    the file are replaced by the default one from the EXE (as the authors probably intended)."""

    def __init__(self, voices: bytes, songs: bytes, mode: str = "heap", exe_voice: bytes = DEFAULT_VOICE):
        if mode not in ("heap", "exe"):
            raise ValueError("tryb instrumentów: heap albo exe")
        self.voices = bytes(voices)
        self.mode = mode
        self.exe_voice = exe_voice
        pad = (-len(self.voices)) % 16
        self.mem = self.voices + bytes(pad) + bytes(songs) + bytes(4096)

    def count(self) -> int:
        return len(self.voices) // VOICE_SIZE

    def get(self, v: int) -> bytes:
        o = v * VOICE_SIZE
        if self.mode == "exe" and o + VOICE_COPY > len(self.voices):
            return self.exe_voice
        return self.mem[o:o + VOICE_COPY]

    def in_file(self, v: int) -> bool:
        return v * VOICE_SIZE + VOICE_COPY <= len(self.voices)
