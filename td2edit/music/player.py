# -----------------------------------------------------------------------
# Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""TD2 music player tick by tick - a faithful copy of ``music_tick`` (06c9:75ea, spec section 4.16).

The result is the speaker state on every game timer tick (99.9985 Hz): whether it plays (bits 0 and 1 of port 61h)
and which divisor PIT channel 2 has. The synthesizers (``synth.py``) make sound from that.
"""
from __future__ import annotations

from dataclasses import dataclass

from .songs import TICK_HZ, ExeMusic, Songs, Voice, VoiceMemory

INITIAL_TEMPO = 0x14


@dataclass
class Tick:
    on: bool            # speaker plays (port 61h: gate and data)
    div: int            # PIT channel 2 divisor (0 = 65536)


@dataclass
class NoteEvent:
    """A fetched event (for listings and comparisons)."""
    tick: int
    off: int            # event offset in SONGS.BIN
    pattern: int
    op: int
    arg: int
    note: int | None    # with transposition
    length: int         # tempo * n (ticks to the next event)


class Player:
    def __init__(self, songs: Songs, voices: VoiceMemory, exe: ExeMusic | None = None):
        self.s = songs
        self.vm = voices
        self.exe = exe or ExeMusic.default()
        self.tempo = INITIAL_TEMPO
        self.voice = Voice.from_bytes(self.exe.voice)
        self.transpose_base = 0
        self.port61 = 0
        self.pit = 0
        self.start = self.busy = 0
        self.lst = self.lst_loop = 0
        self.pat = 0
        self.transpose = 0
        self.on_left = self.off_left = 0
        self.note = 0
        self.div = 0
        self.arp_cnt = self.arp_idx = 0
        self.vib_cnt = 0
        self.vib_dir = 1
        self.vib_ofs = 0
        self.ticks = 0
        self.loops = 0          # how many times FF was executed (jump back to the start of the list)
        self.events: list[NoteEvent] = []
        self.voice_changes: list[tuple[int, int]] = []

    # ------------------------------------------------------------------ helpers
    def _b(self, o: int) -> int:
        d = self.s.data
        return d[o] if 0 <= o < len(d) else 0

    def _w(self, o: int) -> int:
        return self._b(o) | self._b(o + 1) << 8

    def _divs(self, i: int) -> int:
        t = self.exe.divs
        return t[i] if 0 <= i < len(t) else 0

    def play(self, n: int) -> None:
        """music_play (758a)."""
        e = n * 4
        self.lst = self.lst_loop = self._w(e)
        self.start = 1
        self.busy = 1

    @property
    def playing(self) -> bool:
        return bool(self.busy or self.start)

    # ------------------------------------------------------------------ one tick
    def tick(self) -> Tick:
        self._tick()
        self.ticks += 1
        return Tick((self.port61 & 3) == 3, self.pit)

    def _tick(self) -> None:  # noqa: C901 - copy of the original's jumps
        if self.start:
            self.start = 0
            self.port61 |= 2
            label = "next_pattern"
        elif not self.busy:
            label = "stop"
        else:
            label = "step"
        guard = 0
        while True:
            guard += 1
            if guard > 10000:           # pattern of zeros only - in the game a loop within one tick
                label = "stop"
            if label == "next_pattern":
                if self.lst == 0:
                    label = "stop"
                    continue
                self.pat = self._w(self.lst)
                self.transpose = (self._b(self.lst + 2) + self.transpose_base) & 0xFF
                self.lst += 3
                label = "next_event"
            elif label == "next_event":
                si = self.pat
                if si == 0:
                    label = "stop"
                    continue
                self.pat += 2
                op = self._b(si)
                arg = self._b(si + 1)
                if op >= 0x80:
                    if op < 0xFB:
                        label = "stop"
                    elif op == 0xFF:
                        self.lst = self.lst_loop
                        self.loops += 1
                        label = "next_pattern"
                    elif op == 0xFE:
                        self.tempo = arg
                    elif op == 0xFD:
                        self.voice = Voice.from_bytes(self.vm.get(arg))
                        self.voice_changes.append((self.ticks, arg))
                    elif op == 0xFC:
                        label = "next_pattern"
                    else:                       # FB - the speaker stays as it was
                        self.busy = self.start = 0
                        self.lst = 0
                        return
                    continue
                n = arg & 0x7F if op else arg
                length = (self.tempo * n) & 0xFFFF
                self.events.append(NoteEvent(self.ticks, si, self._cur_pattern(), op, arg,
                                             (op + self.transpose) if op else None, length))
                if op == 0:
                    self.off_left = length
                    self.on_left = 0
                    label = "gate_off"
                    continue
                v = self.voice
                off = 0 if (arg & 0x80 or v.shift == 0) else length >> v.shift
                self.off_left = off
                self.on_left = length - off
                if self.on_left == 0:
                    label = "gate_off"
                    continue
                self.note = op + self.transpose
                self.div = self._divs(self.note)
                self.pit = self.div
                self.port61 |= 1
                self.arp_cnt = v.arp_init
                self.arp_idx = 0
                self.vib_ofs = 0
                self.vib_cnt = v.vib_delay
                self.vib_dir = v.vib_dir if v.vib_dir else 1
                label = "step"
            elif label == "step":
                if self.on_left:
                    self.on_left -= 1
                    if self.on_left:
                        label = "effects"
                        continue
                    self.port61 &= ~1
                    self.start = 0
                    return
                label = "off_part"
            elif label == "off_part":
                if self.off_left:
                    self.off_left -= 1
                    return
                label = "next_event"
            elif label == "gate_off":
                self.port61 &= ~1
                label = "off_part"
            elif label == "effects":
                self._effects()
                return
            else:                               # stop
                self.busy = self.start = 0
                self.port61 &= ~3
                return

    def _effects(self) -> None:
        v = self.voice
        if self.arp_cnt and (self.arp_cnt - 1) & 0xFFFF == 0:
            self.arp_cnt = v.arp_reload
            self.arp_idx = (self.arp_idx + 1) & 0xFFFF
            i = self.arp_idx & v.arp_mask
            raw = v.raw
            d = raw[8 + i] if 8 + i < len(raw) else 0      # the mask may go past the table
            self.div = self._divs(d + self.note)
        elif self.arp_cnt:
            self.arp_cnt -= 1
        if self.vib_cnt:
            self.vib_cnt -= 1
        else:
            for _ in range(2):                  # in the game: a hang when both bounds fail
                if self.vib_dir >= 0:
                    val = self.vib_ofs + v.vib_step
                    ok = val <= v.vib_max
                else:
                    val = self.vib_ofs - v.vib_step
                    ok = val >= v.vib_min
                if ok:
                    self.vib_ofs = _s16(val)
                    break
                if v.vib_dir == 0:
                    self.vib_dir = -self.vib_dir
                    continue
                self.vib_ofs = 0
                break
            self.vib_cnt = v.vib_period
        self.pit = (self.vib_ofs + self.div) & 0xFFFF

    def _cur_pattern(self) -> int:
        return self._w(self.lst - 3) if self.lst >= 3 else 0


def _s16(x: int) -> int:
    x &= 0xFFFF
    return x - 0x10000 if x & 0x8000 else x


@dataclass
class Render:
    ticks: list[Tick]
    events: list[NoteEvent]
    loop_tick: int | None       # tick of the first loop (FF) - length of one pass
    voice_changes: list[tuple[int, int]]

    @property
    def seconds(self) -> float:
        return len(self.ticks) / TICK_HZ


def run(songs: Songs, voices: VoiceMemory, n: int, exe: ExeMusic | None = None,
        loops: int = 1, max_seconds: float = 600.0) -> Render:
    """Plays song n until ``loops`` passes (FF), a stop or ``max_seconds``."""
    p = Player(songs, voices, exe)
    p.play(n)
    out: list[Tick] = []
    loop_tick = None
    limit = int(max_seconds * TICK_HZ)
    while len(out) < limit:
        before = p.loops
        t = p.tick()
        if p.loops != before and loop_tick is None:
            loop_tick = len(out)
        if p.loops >= loops:
            break
        out.append(t)
        if not p.playing:
            break
    events = [e for e in p.events if e.tick < len(out)]
    return Render(out, events, loop_tick, p.voice_changes)
