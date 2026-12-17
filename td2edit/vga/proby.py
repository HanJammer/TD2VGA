# -----------------------------------------------------------------------
# Test Drive 2: The Duel VGA patcher, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""Game copy options for tests: start from a chosen stage and short stages (quickly to the gas station).

    python -m td2edit.vga game TD2 work\\vga\\game --etap TDS2:3 --krotki

**Start from a stage** (`--etap SCN:N`, N = digit in the file name `<SCN>N.DAT`, 0 = first stage, in the game
"Section N+1"): `run_game` (0267:15e4) starts from `stage = 0` (`mov word [865Ah], 0` at 0267:164B) -
in the copy's `TD2VGA.EXE` the constant is changed to N, and `SELECT.DAT` selects scenery SCN. Everything that
depends on the stage number stays consistent, because the game itself counts from N: files `<SCN>N.DAT`/`.SGN`
(the DAT points to its scenery archive), `last_stage`, the station attendant `gas_attendant[stage-1]`, stage
records in `<SCN>HISC.DAT` (slot N), "Section N+1". The game code is shared, so another scenery chosen in the
menu also starts from N - when stage N does not exist (only CCC has stage 6), the game will not find the file.
`TD2EGA.EXE` in the copy stays original (starts from stage 0).

**Short stage** (`--krotki [J]`): the end of a stage is road objects, not the length field. The station is records
with objects 0x0A (station zone), 0x0B (sign) and 0x0C (past the station) ca. 224-202 units before the end of the
stream; the finish (+3A5h) = length - 201 is only the mile counter and points, fuel = length - 10 units.
That is why just reducing +3A5h gave 0.0 miles and no station. A short stage cuts the segment [A, B) out of the road
stream, so that the station zone falls J units after the cut (`short_cut`): preferably at a place where the
switch state matches - XOR of record flags (barriers, cliffs, tunnels) and parity of objects 0x17/0x18/0x19
(tunnel style, median strip, background); otherwise from the start (A = 0), and the state difference is
evened out by 1-2 units at the beginning with a record with those flags / a switch object (a free slot in
the record table). Past the cut the road thus looks as in the original. Right-terrain zones and traffic
(per mille of length) are recalculated, length, finish and stream end are computed anew, the VGA tail stays
at `race.TAIL`. Not evened out: density of random scenery (0x1A/0x1B) and roadside objects placed
70 units ahead just before the cut.
"""
from __future__ import annotations

import re
import struct
from pathlib import Path

from td2edit.fmt import dsi
from td2edit.fmt.exe import Mz
from td2edit.fmt.stage import OBJ_GAS_ZONE, ZONE_BIAS, RoadRecord, Stage, TrafficCar, Zone

from . import race

__all__ = ["START_STAGE", "OptionError", "parse_stage_arg", "scenery_stages", "check_stage", "patch_start_stage", "select_scenery",
           "short_cut", "shorten_stage", "shorten_dat", "SHORT_UNITS"]

START_STAGE = 0x0267 * 16 + 0x164B      # run_game: mov word [865Ah], 0  (C7 06 5A 86 imm16)
START_BYTES = bytes.fromhex("c7065a86")
SHORT_UNITS = 100                       # default number of road units before the station zone (~ 0.24 miles)
TOGGLES = (0x18, 0x17, 0x19)            # objects toggling style flags 0x38C..0x38E


class OptionError(ValueError):
    pass


def parse_stage_arg(text: str) -> tuple[str, int]:
    """'TDS2:3' -> ('TDS2', 3)."""
    m = re.fullmatch(r"\s*([A-Za-z0-9_]{1,8})\s*:\s*(\d)\s*", text or "")
    if not m:
        raise OptionError("stage as SCENERY:N, e.g. TDS2:3 (N = digit of the file <SCN>N.DAT, from 0)")
    return m.group(1).upper(), int(m.group(2))


def scenery_stages(pc_dir) -> dict[str, tuple[str, int]]:
    """SCENES.DAT: {CODE in uppercase: (code as in the file, number of stages)}."""
    out = {}
    for line in (Path(pc_dir) / "SCENES.DAT").read_text("latin-1").splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[-1].isdigit():
            out[parts[0].upper()] = (parts[0], int(parts[-1]))
    return out


def check_stage(pc_dir, scn: str, n: int) -> str:
    """Checks SCN:N against SCENES.DAT and the files; returns the scenery code as in SCENES.DAT."""
    table = scenery_stages(pc_dir)
    if scn not in table:
        raise OptionError("unknown scenery %s (known: %s)" % (scn, ", ".join(sorted(table))))
    code, count = table[scn]
    if not 0 <= n < count:
        raise OptionError("scenery %s has stages 0..%d" % (scn, count - 1))
    if not (Path(pc_dir) / ("%s%d.DAT" % (scn, n))).exists():
        raise OptionError("missing file %s%d.DAT" % (scn, n))
    return code


def patch_start_stage(mz: Mz, n: int) -> None:
    """First game stage = n (0-based) in the program image (TD2EGA or TD2VGA)."""
    img = mz.image
    a = START_STAGE
    if bytes(img[a:a + 4]) != START_BYTES:
        raise OptionError("no \"stage = ...\" at 0267:164B - unknown program")
    struct.pack_into("<H", img, a + 4, n)


def select_scenery(path, code: str) -> None:
    """Sets the scenery in SELECT.DAT (format "%d %d %d %s %s %s"; missing file = game defaults)."""
    path = Path(path)
    parts = path.read_text("latin-1").split() if path.exists() else []
    if len(parts) < 6:
        parts = ["0", "0", "0", "F40", "P959", "TDS2"]
    parts[5] = code
    path.write_bytes(" ".join(parts[:6]).encode("latin-1"))


# ------------------------------------------------------------------ short stage
def _keys(st: Stage) -> list[tuple[int, int]]:
    """Switch state before each unit (and one more after the last): (XOR of flags, style parities)."""
    x = par = 0
    out = [(0, 0)]
    for b in st.stream:
        r = st.record_of(b)
        x ^= r.flags
        if r.obj in TOGGLES:
            par ^= 1 << TOGGLES.index(r.obj)
        out.append((x, par))
    return out


def short_cut(st: Stage, before: int = SHORT_UNITS) -> tuple[int, int, int]:
    """Segment [A, B) to cut out and the switch state to even out at the cut.

    B <= station zone - `before`. First a "clean" cut (same state at A and B, shortest result);
    if it gives a stage more than `SLACK` units longer than cutting from the very start (A = 0, B = limit),
    the latter is used, and the state difference (XOR of flags, style parities) is evened out by extra units at
    the beginning (`_fix_units`). Returns (A, B, state difference as a number: flags | parities << 8)."""
    gas = next((u for u, b in enumerate(st.stream) if st.record_of(b).obj == OBJ_GAS_ZONE), None)
    if gas is None:
        raise OptionError("stage without a gas station zone (object 0x0A)")
    b_max = gas - max(0, int(before))
    if b_max <= 0:
        raise OptionError("the gas station is only %d units after the start - nothing to shorten" % gas)
    keys = _keys(st)
    first: dict[tuple[int, int], int] = {}
    best = None
    for b in range(b_max + 1):
        a = first.setdefault(keys[b], b)
        if a < b and (best is None or a - b < best[0] - best[1]):
            best = (a, b)
    x, par = keys[b_max]
    fix = x | par << 8
    if best is not None and best[0] - best[1] <= _fix_count(fix) - b_max + SLACK:
        return best[0], best[1], 0
    return 0, b_max, fix


SLACK = 150                 # how many units longer a stage with a "clean" cut may be


def _fix_count(fix: int) -> int:
    return (1 if fix & 0xFF else 0) + bin(fix >> 8).count("1")


def _fix_units(st: Stage, fix: int, wide: int) -> list[int]:
    """Units for the start of a short stage: a record with flags = the XOR difference and one record each
    with a style switch object (curvature and slope 0). Existing records or free slots
    in the table (indices the stream does not use) - modifies `st.records`."""
    want = []
    if fix & 0xFF:
        want.append(RoadRecord(fix & 0xFF, 0, 0, 0))
    for i, obj in enumerate(TOGGLES):
        if fix >> 8 & 1 << i:
            want.append(RoadRecord(0, 0, 0, obj))
    free = [i for i in range(1, len(st.records)) if i not in st.used_records()]
    out = []
    for rec in want:
        idx = next((i for i, r in enumerate(st.records) if r == rec), None)
        if idx is None:
            if not free:
                raise OptionError("no free road record to restore the road state")
            idx = free.pop(0)
            st.records[idx] = rec
        out.append(idx | wide)
    return out


def shorten_stage(st: Stage, before: int = SHORT_UNITS) -> tuple[Stage, int, int]:
    """Short version of a stage (new object); also returns the cut segment (A, B)."""
    a, b, fix = short_cut(st, before)
    old_len = st.length
    s = Stage.from_bytes(st.to_bytes())
    ins = _fix_units(s, fix, st.stream[b] & 0x80) if fix else []
    s.stream = st.stream[:a] + ins + st.stream[b:]
    s.recompute_lengths()
    shift = b - a - len(ins)

    def unit(u: int) -> int:       # unit after the cut; cut out -> start of the insert
        return u if u < a else (a if u < b else u - shift)

    zones = []
    for z in st.zones:
        lo, hi = unit(z.start - ZONE_BIAS), unit(z.end - ZONE_BIAS)
        if hi > lo:
            zones.append(Zone(max(1, lo + ZONE_BIAS), hi + ZONE_BIAS, z.a, z.b))
    s.zones = zones
    for attr in ("traffic_left", "traffic_right"):
        cars = []
        for c in getattr(st, attr):
            u = c.unit(old_len)
            if not a <= u < b:
                cars.append(TrafficCar(c.type, min(999, unit(u) * 1000 // s.length), c.sub, c.x))
        setattr(s, attr, cars)
    return s, a, b


def shorten_dat(packed: bytes, before: int = SHORT_UNITS) -> bytes:
    """Packed `<SCN>n.DAT` (original or with a VGA tail at `race.TAIL`) -> short stage."""
    raw = dsi.unpack(packed)
    vga = len(raw) >= race.TAIL + 4 and raw[race.TAIL:race.TAIL + 3] == b"VGA"
    body, tail = (raw[:race.TAIL], raw[race.TAIL:]) if vga else (raw, b"")
    st = Stage.from_bytes(body)
    short, _a, _b = shorten_stage(st, before)
    out = short.to_bytes()
    if vga:     # VGA tail stays at TAIL: after a shorter stream, more zero padding
        out += bytes(race.TAIL - len(out)) + tail
    return dsi.pack(out)
