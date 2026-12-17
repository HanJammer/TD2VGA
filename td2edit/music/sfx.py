# -----------------------------------------------------------------------
# Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""PC speaker sound effects of the race (engine, crash, bump, siren, tire squeal) for previews.

Model of the effect stream player `sfx_tick` (06c9:6269, ref `port/spec/platform.md` section 4.15). A stream
is a byte code in DGROUP: ``op >= 0`` = note with divisor `sfx_div[op]` (DS:5F2E) and u16 duration (d+1 ticks),
``FE s`` = cut shift, ``FD/FC/FB n16`` = loop start, ``FA/F9/F8`` = loop end, ``F7/F6/F5`` = break, ``FF`` = end.
Slots 0x55, 0x56 and 0x58 of the divisor table are rewritten by the race code every tick:

* 0x55 - engine: `DS:30E8[rpm >> 6]` (rpm display DS:332A);
* 0x56 - siren (two tones 0x7D0 / 0x5DC, 40 ticks each), tire squeal 0x8E8, otherwise 0xFFFF;
* 0x58 - noise: `DS:32AE[counter & 31]`, the counter grows by 1 every tick.

Streams used here: engine loop DS:1352 (4 ticks of slot 0x55 + 2 ticks of slot 0x56), crash DS:549F
(102 ticks of noise), bump DS:5494 (22 ticks). The race code picks the slot values from its own state;
the presets below fix them (e.g. constant rpm), so this is a preview, not a replay of a drive.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path

from td2edit.fmt.exe import load_image

from .player import Tick
from .songs import _DS_SFX_DIVS, _find_ds

ENGINE_LOOP, CRASH, BUMP = 0x1352, 0x549F, 0x5494
RPM_TABLE, NOISE_TABLE = 0x30E8, 0x32AE
SLOT_ENGINE, SLOT_EXTRA, SLOT_NOISE = 0x55, 0x56, 0x58
SIREN_TONES = (0x7D0, 0x5DC)
SIREN_TICKS = 40
SQUEAL = 0x8E8
SILENT = 0xFFFF

# preview id -> (stream, ticks, engine rpm or None, extra slot mode)
EFFECTS: dict[str, tuple[int, int, int | None, str]] = {
    "engine_idle": (ENGINE_LOOP, 300, 900, ""),
    "engine_2500": (ENGINE_LOOP, 300, 2500, ""),
    "engine_4500": (ENGINE_LOOP, 300, 4500, ""),
    "engine_6500": (ENGINE_LOOP, 300, 6500, ""),
    "engine_siren": (ENGINE_LOOP, 480, 2500, "siren"),
    "engine_squeal": (ENGINE_LOOP, 300, 2500, "squeal"),
    "crash": (CRASH, 110, None, ""),
    "bump": (BUMP, 30, None, ""),
}


@dataclass
class SfxData:
    """DGROUP of TD2EGA/CGA/TDY.EXE (streams and tables of the effects)."""
    im: bytes
    ds: int

    @classmethod
    def from_exe(cls, path) -> "SfxData":
        im = load_image(path)
        ds = _find_ds(im)
        if ds is None:
            raise ValueError("%s: effect data not found" % Path(path).name)
        return cls(bytes(im), ds)

    def u8(self, off: int) -> int:
        return self.im[self.ds + off]

    def u16(self, off: int) -> int:
        return struct.unpack_from("<H", self.im, self.ds + off)[0]

    def div(self, op: int) -> int:
        return self.u16(_DS_SFX_DIVS + 2 * op)

    def rpm_div(self, rpm: int) -> int:
        return self.u16(RPM_TABLE + ((rpm >> 5) & 0xFFFE))

    def noise_div(self, n: int) -> int:
        return self.u16(NOISE_TABLE + 2 * (n & 31))


def play(data: SfxData, stream: int, ticks: int, slots=None, loop: bool = False) -> list[Tick]:
    """Speaker state on every tick for one stream (`loop` - like `sfx_set_loop`: restarts at the end).
    `slots(tick) -> {op: divisor}` overrides divisor table entries before each tick."""
    out: list[Tick] = []
    off: int | None = stream
    shift = 0
    note_left = note_cut = 0
    cnt, start, end = [0, 0, 0], [0, 0, 0], [0, 0, 0]
    on, div = False, 0
    over: dict[int, int] = {}
    for t in range(ticks):
        if slots:
            over = slots(t)
        if note_left:
            old = note_left
            note_left -= 1
            if old == note_cut:
                on = False
            out.append(Tick(on, div))
            continue
        guard = 0
        while True:
            guard += 1
            if off is None or guard > 10000:
                on = False
                break
            op = data.u8(off)
            if op < 0x80:
                note_left = data.u16(off + 1)
                off += 3
                if op == 0:
                    note_cut = 0
                    on = False
                    break
                note_cut = note_left >> shift if shift else 0
                div = over.get(op, data.div(op))
                on = True
                break
            k = 0x100 - op
            if k == 1 or k > 0x0B:                  # FF (and 80..F4): end of stream
                if loop:
                    off = stream
                    continue
                off = None
                on = False
                break
            if k == 2:
                shift = data.u8(off + 1)
                off += 2
            elif k in (3, 4, 5):
                cnt[k - 3] = data.u16(off + 1)
                off += 3
                start[k - 3] = off
            elif k in (6, 7, 8):
                i = k - 6
                cnt[i] = (cnt[i] - 1) & 0xFFFF
                if cnt[i] & 0x8000:
                    off += 1
                else:
                    end[i] = off
                    off = start[i]
            else:
                i = k - 9
                off = end[i] if cnt[i] == 0 else off + 1
        out.append(Tick(on, div))
    return out


def effect_ticks(data: SfxData, name: str) -> list[Tick]:
    """Ticks of a preview from `EFFECTS`."""
    stream, ticks, rpm, extra = EFFECTS[name]

    def slots(t: int) -> dict[int, int]:
        s = {SLOT_NOISE: data.noise_div(t)}
        if rpm is not None:
            s[SLOT_ENGINE] = data.rpm_div(rpm)
        if extra == "siren":
            s[SLOT_EXTRA] = SIREN_TONES[(t // SIREN_TICKS) & 1]
        elif extra == "squeal":
            s[SLOT_EXTRA] = SQUEAL
        else:
            s[SLOT_EXTRA] = SILENT
        return s
    return play(data, stream, ticks, slots, loop=stream == ENGINE_LOOP)
