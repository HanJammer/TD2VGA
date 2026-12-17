# -----------------------------------------------------------------------
# Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""Approximate OPL2 (YM3812) software synthesizer for previewing TD2VGA music as WAV.

This is an approximation for preview in the editor, not a cycle-exact emulator (for that use DOSBox).
Each channel is rendered in vectorised numpy segments between the register writes that touch it
(about 1.7 s for two passes of song 1, 128 s of music).

What is modelled (and how roughly):

- phase: f = fnum * 49716 / 2**(20 - block) * MULT (MULT 0.5, 1..10, 10, 12, 12, 15, 15), phase reset
  to 0 on key-on (rising edge of B0h bit 5 only - rewriting B0h with the key held does not retrigger);
- waveforms 0-3 (sine, half sine, abs sine, quarter "pulse" sine), honoured only while WSE (reg 01h
  bit 5) is set - with WSE clear the real chip plays a sine whatever E0h holds; TD2VGA's `opl_init`
  zeroes registers 01h-F5h and then writes 01h=20h, and `render_stream` replays that;
- levels: TL 0.75 dB/step, KSL from the Nuked OPL3 table (codes 1/2/3 = 3/1.5/6 dB per octave),
  operators silent from ~96 dB down;
- FM (CNT=0): a full-scale modulator shifts the carrier phase by MOD_DEPTH cycles (+/-4 cycles = 8 pi,
  as in MAME/Nuked); additive (CNT=1): both operators summed;
- modulator feedback FB 1-7: phase offset (y[n-1] + y[n-2]) * 2**(FB - 7) cycles (FB 7 = 4 pi, FB 1 =
  pi/16). The recursion is solved per segment by a few damped Jacobi iterations instead of a
  per-sample loop - accurate while the loop gain stays below 1 (all TD2VGA timbres), bounded otherwise;
- envelope: attack exponential in dB, decay/release linear in dB with times from the YM3812 datasheet
  (attack 2826 ms, decay 39281 ms for 96 dB at rate 4, halving every 4 rate steps, AR 15 instant),
  KSR rate offset, SL 3 dB steps (15 = 93 dB), EGT sustain vs percussive (decay goes on with RR);
- tremolo (1 / 4.8 dB at 3.7 Hz) and vibrato (7 / 14 cents at 6.07 Hz) as sine LFOs, no rhythm mode.
"""
from __future__ import annotations

import math
import struct

import numpy as np

from .opl import OPL_BASE, OPL_HZ, OPL_MAGIC, run_stream
from .songs import TICK_HZ
from .synth import RATE, to_wav

__all__ = ["Opl2", "RATE", "render_stream", "song_ticks", "to_wav"]

MULT = (0.5, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 10, 12, 12, 15, 15)
KSL_ROM = (0, 32, 40, 45, 48, 51, 53, 55, 56, 58, 59, 60, 61, 62, 63, 64)
KSL_SHIFT = (None, 1, 2, 0)          # KSL code -> right shift of the 6 dB/oct table (None = off)
EG_STEP = 0.1875                     # dB per envelope unit
SILENT_DB = 95.8                     # 511 units: the operator is silent
ATTACK_S = 2.82624                   # attack 0 -> 100 % at rate 4 (AR 1, no KSR offset)
DECAY_S = 39.28064                   # decay/release 0 -> 96 dB at rate 4
MOD_DEPTH = 4.0                      # carrier phase shift in cycles for a full-scale modulator
CH_GAIN = 0.25                       # fixed output scale per channel (render_stream normalises anyway)
FB_ITER = 6                          # damped iterations of the feedback recursion
VIB_HZ = OPL_HZ / 8192
AM_HZ = OPL_HZ / 13432
FADE_S = 4.0                         # fade-out of looped songs
TAIL_S = 1.0                         # release tail after a song that ends
PEAK = 0.9                           # normalised output peak
QUIET = 3e-5                         # channel quieter than ~-90 dB in a segment: skipped

ATTACK, DECAY, SUSTAIN, RELEASE, OFF = range(5)


def _wave(ph: np.ndarray, ws: int) -> np.ndarray:
    """OPL2 waveform for a phase in cycles."""
    s = np.sin(np.float32(2 * np.pi) * ph)
    if ws == 0:
        return s
    if ws == 1:
        return np.maximum(s, 0.0)
    if ws == 2:
        return np.abs(s)
    return np.where((ph - np.floor(ph)) % 0.5 < 0.25, np.abs(s), np.float32(0))


def _attack_k(rate: int) -> float:
    """Attack: exponential decrease of the dB level, coefficient per sample (inf = instant, 0 = stuck)."""
    if rate == 0:
        return 0.0
    if rate >= 60:
        return math.inf
    t = ATTACK_S / 2 ** (rate // 4 - 1) / (1 + (rate % 4) / 4)
    return math.log(96 / EG_STEP) / (t * RATE)


def _decay_d(rate: int) -> float:
    """Decay/release: dB per sample (0 = stuck)."""
    if rate == 0:
        return 0.0
    t = DECAY_S / 2 ** (min(rate, 63) // 4 - 1) / (1 + (rate % 4) / 4)
    return 96.0 / (t * RATE)


class _Op:
    __slots__ = ("stage", "level", "phase")

    def __init__(self) -> None:
        self.stage, self.level, self.phase = OFF, 96.0, 0.0

    def envelope(self, n: int, k_att: float, d_dr: float, sl: float, d_rr: float, egt: bool) -> np.ndarray:
        """Envelope level (dB of attenuation) for the next n samples; updates the state."""
        out = np.empty(n)
        i = 0
        while i < n:
            st, lv = self.stage, self.level
            if st == ATTACK:
                if k_att == math.inf or lv <= EG_STEP:
                    self.stage, self.level = DECAY, 0.0
                    continue
                if k_att == 0:
                    out[i:] = lv
                    break
                m = min(n - i, max(1, math.ceil(math.log(lv / EG_STEP) / k_att)))
                out[i:i + m] = lv * np.exp(-k_att * np.arange(m))
                self.level = lv * math.exp(-k_att * m)
                i += m
                if self.level <= EG_STEP:
                    self.stage, self.level = DECAY, 0.0
            elif st in (DECAY, RELEASE):
                target, d = (sl, d_dr) if st == DECAY else (96.0, d_rr)
                if lv >= target:
                    self.level = target
                    self.stage = OFF if st == RELEASE else (SUSTAIN if egt else RELEASE)
                    continue
                if d == 0:
                    out[i:] = lv
                    break
                m = min(n - i, max(1, math.ceil((target - lv) / d)))
                out[i:i + m] = lv + d * np.arange(m)
                self.level = min(target, lv + d * m)
                i += m
            elif st == SUSTAIN:
                if not egt:
                    self.stage = RELEASE
                    continue
                out[i:] = lv
                break
            else:
                out[i:] = 96.0
                self.level = 96.0
                break
        return out


class Opl2:
    """OPL2 register file and 9 two-operator channels; mono float32 at RATE.

    `write` applies a register write at the current time, `render(n)` returns the next n samples (phases
    and envelopes continue across calls). Internally every channel is rendered lazily, only up to the
    moment one of its registers changes."""

    def __init__(self) -> None:
        self.regs = bytearray(256)
        self.ops = [_Op() for _ in range(18)]
        self.fb_hist = [[0.0, 0.0] for _ in range(9)]     # last two modulator outputs (y[n-2], y[n-1])
        self._t = 0                  # samples requested so far (absolute time)
        self._base = 0               # absolute time of _buf[0]
        self._buf = np.zeros(RATE, dtype=np.float64)
        self._done = [0] * 9         # absolute time up to which each channel is rendered

    # -- registers ------------------------------------------------------------------------------

    @staticmethod
    def _op_of(reg: int) -> tuple[int, int] | None:
        """Operator register -> (channel, 0 modulator / 1 carrier); None for unused offsets."""
        off = reg & 0x1F
        if off > 0x15 or off % 8 > 5:
            return None
        return (off // 8) * 3 + (off % 8) % 3, (off % 8) // 3

    def _channels_of(self, reg: int) -> list[int]:
        if 0x20 <= reg <= 0x95 or 0xE0 <= reg <= 0xF5:
            r = self._op_of(reg)
            return [r[0]] if r else []
        if 0xA0 <= reg <= 0xC8 and (reg & 0x0F) <= 8:
            return [reg & 0x0F]
        if reg in (0x01, 0x08, 0xBD):
            return list(range(9))
        return []

    def write(self, reg: int, val: int) -> None:
        reg, val = reg & 0xFF, val & 0xFF
        for ch in self._channels_of(reg):
            self._flush(ch)
        old = self.regs[reg]
        self.regs[reg] = val
        if 0xB0 <= reg <= 0xB8:
            ch = reg - 0xB0
            if val & 0x20 and not old & 0x20:
                for op in self.ops[2 * ch:2 * ch + 2]:
                    op.stage, op.phase = ATTACK, 0.0
            elif old & 0x20 and not val & 0x20:
                for op in self.ops[2 * ch:2 * ch + 2]:
                    if op.stage != OFF:
                        op.stage = RELEASE

    # -- time -----------------------------------------------------------------------------------

    def _advance(self, n: int) -> None:
        self._t += n
        need = self._t - self._base
        if need > len(self._buf):
            self._buf = np.concatenate([self._buf, np.zeros(max(need, 2 * len(self._buf)) - len(self._buf))])

    def render(self, n_samples: int) -> np.ndarray:
        """Next n samples (float32, mono, RATE) with the current registers."""
        self._advance(n_samples)
        for ch in range(9):
            self._flush(ch)
        out = self._buf[:self._t - self._base].astype(np.float32)
        self._base = self._t
        self._buf = np.zeros(max(len(self._buf) // 2, RATE), dtype=np.float64)
        return out

    # -- synthesis ------------------------------------------------------------------------------

    def _flush(self, ch: int) -> None:
        s0, s1 = self._done[ch], self._t
        if s1 <= s0:
            return
        self._done[ch] = s1
        out = self._channel(ch, s0, s1)
        if out is not None:
            self._buf[s0 - self._base:s1 - self._base] += out

    def _channel(self, ch: int, s0: int, s1: int) -> np.ndarray | None:
        """Channel output in [s0, s1) with constant registers, or None when silent."""
        n = s1 - s0
        r = self.regs
        b0 = r[0xB0 + ch]
        fnum, block = r[0xA0 + ch] | (b0 & 3) << 8, (b0 >> 2) & 7
        c0 = r[0xC0 + ch]
        fb, additive = (c0 >> 1) & 7, bool(c0 & 1)
        wse = bool(r[0x01] & 0x20)
        bd = r[0xBD]
        nts = (r[0x08] >> 6) & 1
        mod, car = self.ops[2 * ch], self.ops[2 * ch + 1]
        base_hz = fnum * OPL_HZ / 2 ** (20 - block)
        if mod.stage == OFF and car.stage == OFF:
            for k, op in ((0, mod), (1, car)):
                op.phase = (op.phase + base_hz * MULT[r[0x20 + self._off(ch, k)] & 15] / RATE * n) % 1.0
            self.fb_hist[ch] = [0.0, 0.0]
            return None
        t = (s0 + np.arange(n)) / RATE
        amp, ph, ws = [], [], []
        for k, op in ((0, mod), (1, car)):
            o = self._off(ch, k)
            r20, r40, r60, r80 = r[0x20 + o], r[0x40 + o], r[0x60 + o], r[0x80 + o]
            rof = (block * 2 + ((fnum >> (8 if nts else 9)) & 1)) >> (0 if r20 & 0x10 else 2)

            def rate(v: int) -> int:
                return min(63, 4 * v + rof) if v else 0

            sl = (r80 >> 4) & 15
            att = op.envelope(n, _attack_k(rate(r60 >> 4)), _decay_d(rate(r60 & 15)),
                              93.0 if sl == 15 else 3.0 * sl, _decay_d(rate(r80 & 15)), bool(r20 & 0x20))
            att += (r40 & 63) * 0.75
            ksl = KSL_SHIFT[r40 >> 6]
            if ksl is not None:
                att += max(0, KSL_ROM[fnum >> 6] * 4 - (8 - block) * 32) / (1 << ksl) * EG_STEP
            if r20 & 0x80:                                 # tremolo
                att += (4.8 if bd & 0x80 else 1.0) * (0.5 - 0.5 * np.cos(2 * np.pi * AM_HZ * t))
            a = np.exp(att.astype(np.float32) * np.float32(-math.log(10) / 20))
            if att.max() >= SILENT_DB:
                a[att >= SILENT_DB] = 0.0
            inc = base_hz * MULT[r20 & 15] / RATE
            if r20 & 0x40:                                 # vibrato
                depth = 2 ** ((14 if bd & 0x40 else 7) / 1200) - 1
                incs = inc * (1 + depth * np.sin(2 * np.pi * VIB_HZ * t))
                p = np.cumsum(incs)
                p[1:] = p[:-1]
                p[0] = 0.0
                p += op.phase
                op.phase = float((op.phase + incs.sum()) % 1.0)
            else:
                p = op.phase + inc * np.arange(n)
                op.phase = (op.phase + inc * n) % 1.0
            p -= np.floor(p)                               # wrap in float64, then float32 is precise
            amp.append(a)
            ph.append(p.astype(np.float32))
            ws.append((r[0xE0 + o] & 3) if wse else 0)
        loud = float(amp[1].max())
        if additive:
            loud = max(loud, float(amp[0].max()))
        if loud < QUIET:
            self.fb_hist[ch] = [0.0, 0.0]
            return None
        y = self._modulator(ch, amp[0], ph[0], ws[0], fb)
        if additive:
            out = y + amp[1] * _wave(ph[1], ws[1])
        else:
            out = amp[1] * _wave(ph[1] + np.float32(MOD_DEPTH) * y, ws[1])
        return out * np.float32(CH_GAIN)

    @staticmethod
    def _off(ch: int, k: int) -> int:
        return (ch // 3) * 8 + ch % 3 + 3 * k

    def _modulator(self, ch: int, amp: np.ndarray, ph: np.ndarray, ws: int, fb: int) -> np.ndarray:
        """Modulator output with self-feedback: y[n] = amp * W(ph + (y[n-1] + y[n-2]) * 2**(fb-7)).

        Solved for the whole segment by damped Jacobi iterations (exact for the first samples, a
        fixed-point iteration for the slowly varying rest). Checked against a per-sample loop: harmonic
        amplitudes within ~4 % of the fundamental while the loop gain stays below 1."""
        n = len(ph)
        if not amp.max() > 0:
            self.fb_hist[ch] = [0.0, 0.0]
            return np.zeros(n, dtype=np.float32)
        y = amp * _wave(ph, ws)
        if fb:
            k = np.float32(2.0 ** (fb - 7))
            z = np.empty(n + 2, dtype=np.float32)        # z[i + 2] = y[i], z[0:2] = previous segment
            z[:2] = self.fb_hist[ch]
            for it in range(FB_ITER + 1):
                z[2:] = y
                new = amp * _wave(ph + k * (z[1:n + 1] + z[:n]), ws)
                y = new if it == FB_ITER else np.float32(0.5) * (y + new)
        hist = np.concatenate((np.asarray(self.fb_hist[ch], dtype=np.float32), y))[-2:]
        self.fb_hist[ch] = [float(hist[0]), float(hist[1])]
        return y


# -- SONGS.BIN streams ---------------------------------------------------------------------------

def song_offset(data: bytes, song: int) -> int:
    """Absolute offset of an OPL song in an extended SONGS.BIN (its u16 loop offset)."""
    if data[OPL_BASE:OPL_BASE + 4] != OPL_MAGIC:
        raise ValueError("SONGS.BIN without OPL music")
    count = struct.unpack_from("<H", data, OPL_BASE + 4)[0]
    if not 0 <= song < count:
        raise ValueError("no OPL song %d (songs: %d)" % (song, count))
    return struct.unpack_from("<H", data, OPL_BASE + 6 + 2 * song)[0]


def _count_ticks(data: bytes, p: int) -> tuple[int, int]:
    """Ticks from command offset p up to FEh/FFh; second result: the end command."""
    ticks = 0
    while True:
        c = data[p]
        p += 1
        if c < 0x80:
            p += 2 * c
        elif c < 0xFE:
            ticks += c - 0x80 + 1
        else:
            return ticks, c


def song_ticks(data: bytes, song: int) -> tuple[int, int | None]:
    """(ticks of the first pass, ticks of the loop body or None when the song ends)."""
    start = song_offset(data, song)
    loop = struct.unpack_from("<H", data, start)[0]
    first, end = _count_ticks(data, start + 2)
    if end == 0xFF and loop:
        return first, _count_ticks(data, loop)[0]
    return first + 1, None


def render_stream(data: bytes, song: int, seconds: float | None = None, loops: int = 1) -> np.ndarray:
    """Song from an extended SONGS.BIN as float32 mono at RATE, normalised to PEAK.

    Without `seconds`: a looped song plays its first pass plus `loops` more loop bodies and fades out
    over the last FADE_S seconds; a song that ends gets a TAIL_S release tail. With `seconds`: exactly
    that long (a looped song fades out at the end)."""
    start = song_offset(data, song)
    first, body = song_ticks(data, song)
    if seconds is not None:
        total = int(round(seconds * RATE))
        ticks = int(math.ceil(seconds * TICK_HZ)) + 1
    elif body is None:
        ticks = first
        total = int(round(first * RATE / TICK_HZ)) + int(TAIL_S * RATE)
    else:
        ticks = first + max(0, loops) * body
        total = int(round(ticks * RATE / TICK_HZ))
    writes = run_stream(data, start, ticks) if ticks else []
    chip = Opl2()
    chip.write(0x01, 0x20)          # TD2VGA opl_init: everything zeroed, waveform select enabled
    pos = 0
    for i, ws in enumerate(writes):
        if pos >= total:
            break
        for reg, val in ws:
            chip.write(reg, val)
        nxt = min(total, int(round((i + 1) * RATE / TICK_HZ)))
        chip._advance(nxt - pos)
        pos = nxt
    chip._advance(total - pos)
    pcm = chip.render(0)[:total]
    if body is not None and len(pcm):
        m = min(len(pcm) // 4, int(FADE_S * RATE))
        if m:
            pcm[-m:] *= np.linspace(1.0, 0.0, m, dtype=np.float32)
    peak = float(np.max(np.abs(pcm))) if len(pcm) else 0.0
    if peak > 0:
        pcm *= PEAK / peak
    return pcm.astype(np.float32)
