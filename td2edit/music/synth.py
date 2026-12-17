# -----------------------------------------------------------------------
# Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""Synthesis: PC speaker (PIT channel 2) and the Tandy 1000 / PCjr sound chip (SN76489, 3.579545 MHz clock).

The square wave is computed with oversampling (x8) and averaged down to 44.1 kHz - less aliasing on high
notes. Phase is continuous between ticks, as in the real counter.
"""
from __future__ import annotations

import io
import wave

import numpy as np

from .player import Tick
from .songs import PIT_HZ, TICK_HZ

RATE = 44100
OVER = 8
SN_CLOCK = 3579545
SN_MAX_N = 1023
SN_PERIODIC = 15            # SN76489 periodic noise period (15-bit register, TI)


def sn_divider(f: float) -> int:
    """SN76489 frequency register for frequency f (no range limit)."""
    return max(1, round(SN_CLOCK / (32.0 * f)))


def tandy_plan(div: int, bass: str = "octave") -> tuple[float, str]:
    """How to play a note with PIT divisor ``div`` on the SN76489: (frequency, channel).

    The lowest tone note is 3579545 / (32*1023) ~ 109.3 Hz. Lower notes:
    ``octave`` - one octave (two, ...) higher; ``noise`` - periodic noise (channel 3, frequency /15)."""
    f = PIT_HZ / (div or 0x10000)
    n = sn_divider(f)
    if n <= SN_MAX_N:
        return SN_CLOCK / (32.0 * n), "ton"
    if bass == "noise":
        n3 = min(SN_MAX_N, max(1, round(SN_CLOCK / (32.0 * f * SN_PERIODIC))))
        return SN_CLOCK / (32.0 * n3 * SN_PERIODIC), "szum"
    while n > SN_MAX_N:
        f *= 2
        n = sn_divider(f)
    return SN_CLOCK / (32.0 * n), "ton"


def render(ticks: list[Tick], synth: str = "speaker", volume: float = 0.25, bass: str = "octave") -> np.ndarray:
    """float32 samples (-1..1) for a tick sequence."""
    if synth not in ("speaker", "tandy"):
        raise ValueError("syntezator: speaker albo tandy")
    hi_rate = RATE * OVER
    per_tick = hi_rate / TICK_HZ
    total = int(round(len(ticks) * per_tick))
    out = np.zeros(total, dtype=np.float32)
    phase = 0.0
    pos = 0.0
    for t in ticks:
        a = int(round(pos))
        pos += per_tick
        b = int(round(pos))
        if not t.on or b <= a:
            continue
        if synth == "speaker":
            f, duty = PIT_HZ / (t.div or 0x10000), 0.5
        else:
            f, kind = tandy_plan(t.div, bass)
            duty = 0.5 if kind == "ton" else 1.0 / SN_PERIODIC
        step = f / hi_rate
        ph = phase + step * np.arange(b - a)
        frac = ph - np.floor(ph)
        out[a:b] = np.where(frac < duty, volume, -volume)
        phase = float((phase + step * (b - a)) % 1.0)
    # oversampling -> 44.1 kHz (mean of OVER samples); silence = 0, symmetric wave - no DC component
    n = len(out) // OVER
    return out[: n * OVER].reshape(n, OVER).mean(axis=1).astype(np.float32)


def to_wav(pcm: np.ndarray) -> bytes:
    data = (np.clip(pcm, -1, 1) * 32767).astype("<i2").tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(data)
    return buf.getvalue()
