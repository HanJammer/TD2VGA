# -----------------------------------------------------------------------
# Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""TD2VGA music on OPL2 (AdLib / Sound Blaster): MIDI and SONGS.BIN -> stream of register writes.

The patched game (td2vga.asm, `opl_tick`) executes ready-made OPL2 register writes on every timer tick
(99.9985 Hz), so all the work (voice allocation, pitch bend, volume) happens here, in Python.

The streams live in an extended SONGS.BIN: the original unchanged (the speaker plays it as before), and from
offset `OPL_BASE` a header::

    "OPL\\x1A", u16 song count, u16 song offset [count]     (offsets from the start of the file)
    song: u16 loop offset (0 = no loop), then commands:
      01..7F  n pairs (register, value)
      80..FD  end of tick and (c - 80h) ticks of pause
      FE      end of song (silence)
      FF      jump to the loop offset

The timbres are our own (no third-party banks): a few 2-operator instruments named after the
General MIDI programs our songs use.
"""
from __future__ import annotations

import math
import struct
from dataclasses import dataclass, field
from pathlib import Path

from .songs import PIT_HZ, TICK_HZ

OPL_BASE = 0x300
OPL_MAGIC = b"OPL\x1a"
OPL_HZ = 49716.0
N_VOICES = 9
MOD_OFS = (0, 1, 2, 8, 9, 10, 16, 17, 18)


# -- timbres ------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Op:
    mult: int = 1
    tl: int = 0          # 0 = loudest, 63 = silence (0.75 dB)
    ar: int = 15
    dr: int = 0
    sl: int = 0
    rr: int = 7
    ws: int = 0
    sus: bool = True     # EGT: sustain until key release
    vib: bool = False
    am: bool = False
    ksr: bool = False
    ksl: int = 0

    def regs(self, op: int) -> list[tuple[int, int]]:
        return [(0x20 + op, (self.am << 7) | (self.vib << 6) | (self.sus << 5) | (self.ksr << 4) | self.mult),
                (0x40 + op, (self.ksl << 6) | self.tl),
                (0x60 + op, (self.ar << 4) | self.dr),
                (0x80 + op, (self.sl << 4) | self.rr),
                (0xE0 + op, self.ws)]


@dataclass(frozen=True)
class Patch:
    name: str
    mod: Op
    car: Op
    fb: int = 0
    additive: bool = False   # CNT=1: both operators audible
    transpose: int = 0
    drum: tuple[float, float, int] | None = None   # drum: (Hz at start, Hz at end, decay ticks)

    def regs(self, ch: int, car_tl: int, mod_tl: int | None = None) -> list[tuple[int, int]]:
        m = MOD_OFS[ch]
        out = self.mod.regs(m) + self.car.regs(m + 3)
        out[1] = (0x40 + m, (self.mod.ksl << 6) | (self.mod.tl if mod_tl is None else mod_tl))
        out[6] = (0x40 + m + 3, (self.car.ksl << 6) | car_tl)
        out.append((0xC0 + ch, 0x30 | (self.fb << 1) | int(self.additive)))
        return out


PATCHES: dict[int, Patch] = {
    # 81 Lead 2 (sawtooth): modulator feedback gives a spectrum close to a sawtooth; 3 TL steps
    # (2.25 dB) quieter so it does not mask the kick
    81: Patch("piła", Op(mult=1, tl=0x16, ar=15, dr=1, sl=1, rr=5),
              Op(mult=1, tl=3, ar=15, dr=1, sl=1, rr=6), fb=6),
    # 85 Lead 6 (voice) as a soft synth lead: envelopes held without brightness decay (a decaying
    # modulator sounded like a xylophone), but gently - weak modulation at the 1st harmonic with little
    # feedback (warm sawtooth instead of a harsh square), KSL attenuates overtones of high notes, short
    # attack and 3 dB below full volume (square x2 was obtrusive)
    85: Patch("synth lead", Op(mult=1, tl=0x22, ar=15, dr=0, sl=0, rr=6, vib=True, ksl=2),
              Op(mult=1, tl=4, ar=12, dr=0, sl=0, rr=6, vib=True), fb=3),
    # 116 Taiko: in the song it plays the kick role - in GM it is a deep drum sample regardless of the
    # note (here A4). Pitch drop 180 -> 50 Hz; additive (CNT=1): both operators at the same
    # pitch, phase reset on key-on, so they add up (+6 dB), feedback gives the "punch".
    116: Patch("stopa", Op(mult=1, tl=0x00, ar=15, dr=6, sl=15, rr=7, sus=False),
               Op(mult=1, tl=0, ar=15, dr=6, sl=15, rr=7, sus=False), fb=3, additive=True,
               drum=(180.0, 50.0, 8)),
    # PC speaker (songs from SONGS.BIN): square ~ sawtooth with less feedback
    -1: Patch("głośniczek", Op(mult=1, tl=0x1C, ar=15, dr=0, sl=0, rr=8),
              Op(mult=1, tl=0, ar=15, dr=0, sl=0, rr=9), fb=4),
}
DEFAULT_PATCH = 81


def freq_regs(hz: float) -> tuple[int, int]:
    """Frequency -> OPL2 (fnum, block)."""
    for block in range(8):
        fnum = round(hz * (1 << (20 - block)) / OPL_HZ)
        if fnum < 1024:
            return max(fnum, 1), block
    return 1023, 7


def note_hz(note: float) -> float:
    return 440.0 * 2 ** ((note - 69) / 12)


def atten(*gains: float) -> int:
    """TL attenuation (0.75 dB per step) for a product of gains 0..1 (roughly quadratic curve as in GM)."""
    g = 1.0
    for x in gains:
        g *= x
    if g <= 0:
        return 63
    return min(63, round(-40 * math.log10(g) / 0.75))


# -- MIDI ---------------------------------------------------------------------------------------

@dataclass
class MidiEvent:
    sec: float
    kind: str            # on, off, prog, ctl, bend
    ch: int
    a: int = 0
    b: int = 0


def _vlq(d: bytes, i: int) -> tuple[int, int]:
    v = 0
    while True:
        c = d[i]
        i += 1
        v = (v << 7) | (c & 0x7F)
        if c < 0x80:
            return v, i


def read_midi(data: bytes) -> tuple[list[MidiEvent], float]:
    """MIDI events (format 0/1) in seconds, sorted; second result: end of the song in seconds."""
    if data[:4] != b"MThd":
        raise ValueError("to nie plik MIDI")
    _fmt, ntr, div = struct.unpack(">HHH", data[8:14])
    if div & 0x8000:
        raise ValueError("SMPTE w MIDI nieobsługiwane")
    p, raw, tempos, end = 14, [], [(0, 500000)], 0
    for _ in range(ntr):
        if data[p:p + 4] != b"MTrk":
            raise ValueError("uszkodzona ścieżka MIDI")
        n = struct.unpack(">I", data[p + 4:p + 8])[0]
        d, p = data[p + 8:p + 8 + n], p + 8 + n
        i = tick = st = 0
        while i < len(d):
            dt, i = _vlq(d, i)
            tick += dt
            c = d[i]
            if c == 0xFF:
                ty = d[i + 1]
                ln, i = _vlq(d, i + 2)
                if ty == 0x51:
                    tempos.append((tick, int.from_bytes(d[i:i + ln], "big")))
                i += ln
                continue
            if c in (0xF0, 0xF7):
                ln, i = _vlq(d, i + 1)
                i += ln
                continue
            if c & 0x80:
                st, i = c, i + 1
            hi, ch = st & 0xF0, st & 0x0F
            if hi in (0xC0, 0xD0):
                raw.append((tick, hi, ch, d[i], 0))
                i += 1
            else:
                raw.append((tick, hi, ch, d[i], d[i + 1]))
                i += 2
        end = max(end, tick)
    tempos.sort()

    def sec(t: int) -> float:
        s, last_t, us = 0.0, 0, 500000
        for tt, u in tempos:
            if tt > t:
                break
            s += (tt - last_t) * us / div / 1e6
            last_t, us = tt, u
        return s + (t - last_t) * us / div / 1e6

    out = []
    for tick, hi, ch, a, b in sorted(raw, key=lambda r: r[0]):
        s = sec(tick)
        if hi == 0x90 and b:
            out.append(MidiEvent(s, "on", ch, a, b))
        elif hi in (0x80, 0x90):
            out.append(MidiEvent(s, "off", ch, a))
        elif hi == 0xC0:
            out.append(MidiEvent(s, "prog", ch, a))
        elif hi == 0xB0:
            out.append(MidiEvent(s, "ctl", ch, a, b))
        elif hi == 0xE0:
            out.append(MidiEvent(s, "bend", ch, (b << 7) | a))
    return out, sec(end)


# -- register stream ------------------------------------------------------------------------------

@dataclass
class _Voice:
    ch: int = -1         # MIDI channel
    note: int = -1
    on: bool = False
    since: int = -1      # tick of the last change
    patch: int | None = None
    vel: int = 0
    hz: float | None = None   # drum: current frequency (note and pitch bend do not matter)
    drum_t: int = 0           # drum hit tick


@dataclass
class Stream:
    """Register writes grouped into ticks; `writes[t]` = list of (register, value)."""
    writes: list[list[tuple[int, int]]] = field(default_factory=list)
    _cache: dict[int, int] = field(default_factory=dict)
    _now: int = 0        # tick of the last write: writes do not go back in time (memory = play order)

    def at(self, t: int) -> list[tuple[int, int]]:
        while len(self.writes) <= t:
            self.writes.append([])
        return self.writes[t]

    def w(self, t: int, reg: int, val: int, force: bool = False) -> None:
        t = self._now = max(t, self._now)
        if not force and self._cache.get(reg) == val:
            return
        self._cache[reg] = val
        self.at(t).append((reg, val))

    def encode(self, loop: bool) -> bytes:
        """Stream commands (without the song header)."""
        out = bytearray()
        wait = 0
        for t, ws in enumerate(self.writes):
            if ws:
                if t:
                    _emit_wait(out, wait)
                wait = 0
                for k in range(0, len(ws), 0x7F):
                    part = ws[k:k + 0x7F]
                    out.append(len(part))
                    for r, v in part:
                        out += bytes((r, v))
            wait += 1
        _emit_wait(out, wait)
        out.append(0xFF if loop else 0xFE)
        return bytes(out)


def _emit_wait(out: bytearray, n: int) -> None:
    """n ticks to the next group of writes: 80h + pause, pause up to 7Dh per command."""
    while n > 0:
        k = min(n, 0x7E)
        out.append(0x80 + k - 1)
        n -= k


def midi_to_stream(data: bytes, bend_range: float = 2.0, poly: dict[int, int] | None = None) -> Stream:
    """MIDI file -> OPL2 writes in game ticks. `poly`: how many OPL voices per MIDI channel (default by
    the largest number of notes held at once + 1, at most 9 in total)."""
    evs, end_sec = read_midi(data)
    if poly is None:
        held: dict[int, set[int]] = {}
        need: dict[int, int] = {}
        for e in evs:
            if e.kind == "on":
                held.setdefault(e.ch, set()).add(e.a)
                need[e.ch] = max(need.get(e.ch, 0), len(held[e.ch]))
            elif e.kind == "off":
                held.get(e.ch, set()).discard(e.a)
        poly = {ch: n + 1 for ch, n in need.items()}
        while sum(poly.values()) > N_VOICES:
            ch = max(poly, key=lambda c: poly[c] - need[c])
            if poly[ch] - need[ch] <= 0:
                ch = max(poly, key=poly.get)
            poly[ch] -= 1
    voices, owner = [_Voice() for _ in range(N_VOICES)], []
    for ch, n in sorted(poly.items()):
        owner += [ch] * n
    if len(owner) > N_VOICES:
        raise ValueError("za dużo głosów: %d" % len(owner))
    prog: dict[int, int] = {}
    vol: dict[int, float] = {}
    bend: dict[int, float] = {}
    s = Stream()

    def sweep(until: int) -> None:
        """Drum pitch decay in ticks < until (before the event from tick until arrives)."""
        for k, v in enumerate(voices):
            if v.hz is None:
                continue
            d = _patch(prog, v.ch).drum
            for tt in range(max(v.drum_t + 1, s._now), min(until, v.drum_t + d[2] + 1)):
                i = tt - v.drum_t
                v.hz = d[0] * (d[1] / d[0]) ** (i / d[2]) * 2 ** ((v.note - 69) / 12)
                _pitch(s, tt, k, v, bend, prog, v.on)

    for e in evs:
        t = round(e.sec * TICK_HZ)
        sweep(t)
        if e.kind == "prog":
            prog[e.ch] = e.a
        elif e.kind == "ctl" and e.a == 7:
            vol[e.ch] = e.b / 127
            for k, v in enumerate(voices):
                if v.on and v.ch == e.ch:
                    _volume(s, t, k, v, prog, vol)
        elif e.kind == "bend":
            bend[e.ch] = (e.a - 8192) / 8192 * bend_range
            for k, v in enumerate(voices):
                if v.ch == e.ch and v.note >= 0:
                    _pitch(s, t, k, v, bend, prog, v.on)
        elif e.kind == "off":
            for k, v in enumerate(voices):
                if v.on and v.ch == e.ch and v.note == e.a:
                    v.on, v.since = False, t
                    _pitch(s, t, k, v, bend, prog, False)
        elif e.kind == "on":
            mine = [k for k in range(len(owner)) if owner[k] == e.ch]
            if not mine:
                continue
            free = [k for k in mine if not voices[k].on]
            k = min(free or mine, key=lambda j: voices[j].since)
            v = voices[k]
            if v.on or v.since == t:            # busy or released in this tick: new attack in the next one
                v.on = False
                _pitch(s, t, k, v, bend, prog, False)
                t += 1
            p = prog.get(e.ch, DEFAULT_PATCH)
            v.ch, v.note, v.on, v.since, v.vel = e.ch, e.a, True, t, e.b
            d = PATCHES.get(p, PATCHES[DEFAULT_PATCH]).drum
            v.hz, v.drum_t = (d[0] * 2 ** ((e.a - 69) / 12), t) if d else (None, 0)
            if v.patch != p:
                v.patch = p
                patch = PATCHES.get(p, PATCHES[DEFAULT_PATCH])
                for r, val in patch.regs(k, 0):
                    s.w(t, r, val)
            _volume(s, t, k, v, prog, vol)
            _pitch(s, t, k, v, bend, prog, True)
    last = round(end_sec * TICK_HZ)
    sweep(last)
    for k, v in enumerate(voices):
        if v.on:
            v.on = False
            _pitch(s, last, k, v, bend, prog, False)
    s.at(last)
    return s


def _patch(prog: dict[int, int], ch: int) -> Patch:
    return PATCHES.get(prog.get(ch, DEFAULT_PATCH), PATCHES[DEFAULT_PATCH])


def _volume(s: Stream, t: int, k: int, v: _Voice, prog, vol) -> None:
    p = _patch(prog, v.ch)
    tl = min(63, p.car.tl + atten(v.vel / 127, vol.get(v.ch, 100 / 127)))
    s.w(t, 0x40 + MOD_OFS[k] + 3, (p.car.ksl << 6) | tl)


def _pitch(s: Stream, t: int, k: int, v: _Voice, bend, prog, key: bool) -> None:
    p = _patch(prog, v.ch)
    hz = v.hz if v.hz is not None else note_hz(v.note + p.transpose + bend.get(v.ch, 0.0))
    fnum, block = freq_regs(hz)
    s.w(t, 0xA0 + k, fnum & 0xFF)
    s.w(t, 0xB0 + k, (0x20 if key else 0) | (block << 2) | (fnum >> 8))


def speaker_to_stream(ticks, loop: bool = False) -> Stream:
    """Speaker song tick by tick (`player.run(...).ticks`) -> one OPL voice with the "speaker" timbre.
    A looped one has exactly as many ticks as the original; a non-looped one - one more tick with key release."""
    s = Stream()
    patch = PATCHES[-1]
    for r, val in patch.regs(0, 0):
        s.w(0, r, val)
    on = False
    for t, tk in enumerate(ticks):
        if tk.on:
            fnum, block = freq_regs(PIT_HZ / (tk.div or 0x10000))
            s.w(t, 0xA0, fnum & 0xFF)
            s.w(t, 0xB0, 0x20 | (block << 2) | (fnum >> 8))
        elif on:
            s.w(t, 0xB0, s._cache.get(0xB0, 0) & 0x1F)
        on = tk.on
    if loop:
        s.at(len(ticks) - 1)
    else:
        if on:
            s.w(len(ticks), 0xB0, s._cache.get(0xB0, 0) & 0x1F)
        s.at(len(ticks))
    return s


# -- SONGS.BIN with OPL music -----------------------------------------------------------------------

def build_songs(orig: bytes, songs: dict[int, tuple[Stream, bool]]) -> bytes:
    """Extended SONGS.BIN: original + OPL header from `OPL_BASE` + song streams.

    `songs`: song number (as in `music_play`) -> (stream, whether looped)."""
    if len(orig) > OPL_BASE:
        raise ValueError("SONGS.BIN dłuższy niż %d B" % OPL_BASE)
    count = max(songs) + 1
    out = bytearray(orig) + bytes(OPL_BASE - len(orig))
    out += OPL_MAGIC + struct.pack("<H", count)
    table = len(out)
    out += bytes(2 * count)
    stop = len(out)                             # empty song (numbers without a stream)
    out += struct.pack("<H", 0) + bytes((0xFE,))
    offs = [stop] * count
    for n, (stream, loop) in sorted(songs.items()):
        start = len(out)
        body = stream.encode(loop)
        out += struct.pack("<H", start + 2 if loop else 0) + body
        offs[n] = start
    struct.pack_into("<%dH" % count, out, table, *offs)
    if len(out) > 0xFFF0:
        raise ValueError("muzyka OPL za długa: %d B (limit 64 KB)" % len(out))
    return bytes(out)


def read_songs(data: bytes) -> dict[int, tuple[int, bytes]]:
    """Streams from an extended SONGS.BIN: number -> (loop offset, commands)."""
    if data[OPL_BASE:OPL_BASE + 4] != OPL_MAGIC:
        return {}
    count = struct.unpack_from("<H", data, OPL_BASE + 4)[0]
    offs = struct.unpack_from("<%dH" % count, data, OPL_BASE + 6)
    return {n: (struct.unpack_from("<H", data, o)[0], data[o + 2:]) for n, o in enumerate(offs)}


def run_stream(data: bytes, start: int, ticks: int) -> list[list[tuple[int, int]]]:
    """Model of the patch's player: register writes in consecutive ticks (for comparison with the emulator)."""
    loop = struct.unpack_from("<H", data, start)[0]
    p, wait, out = start + 2, 0, []
    for _ in range(ticks):
        cur: list[tuple[int, int]] = []
        if wait:
            wait -= 1
        else:
            while True:
                c = data[p]
                p += 1
                if c < 0x80:
                    cur += [(data[p + 2 * i], data[p + 2 * i + 1]) for i in range(c)]
                    p += 2 * c
                elif c < 0xFE:
                    wait = c - 0x80
                    break
                elif c == 0xFF and loop:
                    p = loop
                else:
                    out.append(cur)
                    return out
        out.append(cur)
    return out


def build_game_songs(game, midi: bytes | None) -> tuple[bytes, dict[int, tuple[Stream, bool]]]:
    """SONGS.BIN with OPL2 music: song 1 from MIDI (without MIDI - like 2 and 3), 2 and 3 converted from the speaker
    (PC game directory)."""
    from .player import run as run_speaker
    from .songs import ExeMusic, Songs, VoiceMemory
    game = Path(game)
    orig = (game / "SONGS.BIN").read_bytes()
    songs = Songs(orig)
    voices = (game / "VOICES.BIN").read_bytes() if (game / "VOICES.BIN").exists() else b""
    exe = ExeMusic.from_exe(game / "TD2EGA.EXE") if (game / "TD2EGA.EXE").exists() else ExeMusic.default()
    streams = {1: (midi_to_stream(midi), True)} if midi else {}
    for n in (1, 2, 3):
        if n in streams:
            continue
        r = run_speaker(songs, VoiceMemory(voices, orig, "heap", exe.voice), n, exe)
        loop = r.loop_tick is not None
        streams[n] = (speaker_to_stream(r.ticks, loop), loop)
    return build_songs(orig, streams), streams


def _main(argv: list[str]) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m td2edit.music.opl",
                                 description="SONGS.BIN z muzyką OPL2 dla TD2VGA")
    ap.add_argument("game", help="katalog gry PC (SONGS.BIN, VOICES.BIN, TD2EGA.EXE)")
    ap.add_argument("midi", help="utwór 1 (tytuł i menu) jako MIDI")
    ap.add_argument("out", help="wynikowy SONGS.BIN (np. w kopii gry w work/)")
    a = ap.parse_args(argv)
    data, streams = build_game_songs(a.game, Path(a.midi).read_bytes())
    Path(a.out).write_bytes(data)
    for n, (s, loop) in sorted(streams.items()):
        print("utwór %d: %d tików (%.1f s), %d zapisów%s" % (n, len(s.writes), len(s.writes) / TICK_HZ,
                                                            sum(map(len, s.writes)), ", pętla" if loop else ""))
    print("%s: %d B" % (a.out, len(data)))
    return 0


if __name__ == "__main__":
    import sys
    raise SystemExit(_main(sys.argv[1:]))
