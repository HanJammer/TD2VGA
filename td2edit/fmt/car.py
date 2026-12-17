# -----------------------------------------------------------------------
# Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""Car files: ``<C>.BIN`` (CarSpec), ``<C>O.BIN`` (OpponentSpec), ``<C>.SS`` (Showroom).

Sources (ref/test-drive-2-sdl3): ``port/spec/simulation.md`` sections 4.4-4.9, 5.1, 5.2, 7;
``port/spec/scene_render.md`` sections 4.12 and 5.4; ``port/spec/game_flow.md`` sections 4.6, 5.6; ``tools/td2car.py``.

``<C>.BIN``: the game copies 0x34F (847) B to DS:23A6 (0267:15e4). ``CAMA.BIN`` has 896 B - the extra
49 B are disk garbage the game does not read; we keep them in ``tail``.

Byte +0C3 has two owners: ``torque[80]`` (simulation) and the low byte of the ``hud_digit_y`` word
(y of the counter digits on the roof, scene_render 391f). In the model the sole owner is ``torque[80]``;
the high byte (+0C4) is held by ``hud_digit_y_hi``, and ``hud_digit_y`` is a property combining both.

Game units: ``speed`` is u16 in 1/256 mph (8.8), the simulation ticks at 10 Hz,
``rpm = ratio * speed >> 16`` (min 800), acceleration per tick =
``torque[min(rpm/128, 80)] * (ratio >> 8) >> 5 - DRAG[mph/4]`` (in 1/256 mph).
"""
from __future__ import annotations

import json
import re
import struct
from dataclasses import dataclass, field, fields
from typing import Any

from ..i18n import tr

__all__ = [
    "CAR_SIZE", "OPP_SIZE", "TORQUE_LEN", "DRAG", "CarSpec", "OpponentSpec", "Showroom",
]

CAR_SIZE = 0x34F
OPP_SIZE = 0x20
TORQUE_LEN = 81
N_RATIOS = 7
N_KNOBS = 16
N_GATE = 9
N_WHEEL = 61          # +0D3: 61 x {u8 x, u8 y}, index 0 = full right lock
N_SPEED_TIPS = 104    # +179..+249 (spec gives index (u8)(mph*2)/5; data runs up to +249)
N_RPM_TIPS = 128      # +24F..+34F
SPEED_TICK_HZ = 10

# DS:324A, drag table from the EXE (simulation.md section 4.7), index = mph/4, in 1/256 mph per tick.
DRAG = (0, 0, 0, 0, 0, 1, 1, 2, 2, 3, 4, 5, 6, 7, 8, 10, 11, 13, 14, 16, 18, 20, 22, 24, 26, 28, 30,
        33, 35, 38, 40, 43, 46, 49, 52, 55, 58, 62, 65, 69, 72, 76, 80, 84, 88, 92, 96, 100, 104,
        109, 113, 118, 122, 127, 132, 137, 142, 147, 152, 158, 163, 169, 174, 180)


def _u16(b, o):
    return struct.unpack_from("<H", b, o)[0]


def _u16s(b, o, n):
    return list(struct.unpack_from("<%dH" % n, b, o))


def _pairs8(b, o, n):
    return [[b[o + 2 * i], b[o + 2 * i + 1]] for i in range(n)]


# Layout: (offset, name, kind, count). Kinds: u8, u16, u32, u8s, u16s, xy16 (u16 pairs),
# xy8 (u8 pairs), raw (bytes as hex). Covers 0..0x34F without gaps; +0C3 handled separately.
_LAYOUT = [
    (0x000, "num_gears", "u8", 1),            # top gear (sequential and automatic), 4281
    (0x001, "unused_001", "u8", 1),
    (0x002, "rpm_max", "u16", 1),             # above it: engine blows at once; rpm clamped, 4639
    (0x004, "rpm_redline", "u16", 1),         # from this value a 30-tick counter to failure, 4639
    (0x006, "rpm_upshift", "u16", 1),         # automatic: shift up (rpm >=), 4281
    (0x008, "rpm_downshift", "u16", 1),       # automatic/demo: shift down (rpm <=, gear > 1)
    (0x00A, "unused_00a", "u16", 1),
    (0x00C, "grip", "u32", 1),                # skid when |steer| > grip / mph^2; low word
                                              # = suspension damage limit, 4674, 4a2e
    (0x010, "unused_010", "u16", 1),
    (0x012, "gear_ratios", "u16s", N_RATIOS),  # index = gear (0 = neutral, unused), 43c3
    (0x020, "knob_xy", "xy16", N_KNOBS),      # 0-6 gear positions (0 = neutral, its y = neutral row),
                                              # 7-15 gate slots; 4281, 43c3, 38f2
    (0x060, "gate_slot", "u8s", N_GATE),      # gate: joystick direction 0-8 -> knob index - 7
    (0x069, "gate_gear", "u8s", N_GATE),      # gate: joystick direction 0-8 -> gear
    (0x072, "engine_strength", "u8", 1),      # engine damage limit, clutch test; 4a2e, 4441
    (0x073, "torque", "u8s", TORQUE_LEN),     # torque by rpm/128 (index <= 80), 44ea
    # +0C3: hud_digit_y - low byte = torque[80], high = hud_digit_y_hi
    (0x0C4, "hud_digit_y_hi", "u8", 1),
    (0x0C5, "hud_digit_x", "u16s", 7),        # digit x: distance (hundreds, tens, ones),
                                              # time (m10, m1, s10, s1); 391f
    (0x0D3, "wheel_marker", "xy8", N_WHEEL),  # steering wheel dot positions, 3c3a
    (0x14D, "gauge_flags", "u16", 1),         # bit0 speed bar, bit1 speed digits,
                                              # bit2 rpm bar, bit3 rpm digits; 0 = needles
    (0x14F, "speed_bar_horizontal", "u16", 1),
    (0x151, "rpm_bar_horizontal", "u16", 1),
    (0x153, "speed_bar_limit", "u16", 1),
    (0x155, "rpm_bar_limit", "u16", 1),
    (0x157, "speed_bar_div", "u16", 1),       # low byte used (byte division)
    (0x159, "rpm_bar_div", "u16", 1),
    (0x15B, "speed_bar_offset", "u16", 1),
    (0x15D, "speed_bar_thickness", "u16", 1),
    (0x15F, "rpm_bar_offset", "u16", 1),
    (0x161, "rpm_bar_thickness", "u16", 1),
    (0x163, "inst_digit_y", "u16", 1),
    (0x165, "inst_digit_x", "u16s", 6),       # 3 speed digits, 3 rpm digits
    (0x171, "unknown_171", "raw", 4),
    (0x175, "speed_pivot", "u16s", 2),        # speed needle pivot or bar start (x, y)
    (0x179, "speed_needle", "xy8", N_SPEED_TIPS),  # speed needle tips {x, y}
    (0x249, "rpm_pivot", "u16s", 2),          # rpm needle pivot or bar start (x, y)
    (0x24D, "rpm_needle_shift7", "u16", 1),   # low byte != 0: index rpm >> 7 instead of >> 6
    (0x24F, "rpm_needle", "xy8", N_RPM_TIPS),  # rpm needle tips, index min(rpm, max) >> 6
]

_SIZES = {"u8": 1, "u16": 2, "u32": 4, "u8s": 1, "u16s": 2, "xy16": 4, "xy8": 2, "raw": 1}


def _check_layout():
    pos = 0
    for off, name, kind, n in _LAYOUT:
        if off == 0x0C4:
            assert pos == 0x0C4, name     # torque ends at +0C3 inclusive
        assert off == pos, "dziura/nakładka w układzie .BIN przy %s (+%03X, oczekiwano +%03X)" % (
            name, off, pos)
        pos = off + _SIZES[kind] * n
    assert pos == CAR_SIZE, hex(pos)


_check_layout()


def _read(b, off, kind, n):
    if kind == "u8":
        return b[off]
    if kind == "u16":
        return _u16(b, off)
    if kind == "u32":
        return struct.unpack_from("<I", b, off)[0]
    if kind == "u8s":
        return list(b[off:off + n])
    if kind == "u16s":
        return _u16s(b, off, n)
    if kind == "xy16":
        return [_u16s(b, off + 4 * i, 2) for i in range(n)]
    if kind == "xy8":
        return _pairs8(b, off, n)
    if kind == "raw":
        return bytes(b[off:off + n])
    raise ValueError(kind)


def _write(buf: bytearray, off, kind, n, v, name):
    try:
        if kind == "u8":
            buf[off] = v
        elif kind == "u16":
            struct.pack_into("<H", buf, off, v)
        elif kind == "u32":
            struct.pack_into("<I", buf, off, v)
        elif kind == "u8s":
            _need(v, n, name)
            buf[off:off + n] = bytes(v)
        elif kind == "u16s":
            _need(v, n, name)
            struct.pack_into("<%dH" % n, buf, off, *v)
        elif kind == "xy16":
            _need(v, n, name)
            for i, (x, y) in enumerate(v):
                struct.pack_into("<HH", buf, off + 4 * i, x, y)
        elif kind == "xy8":
            _need(v, n, name)
            for i, (x, y) in enumerate(v):
                buf[off + 2 * i] = x
                buf[off + 2 * i + 1] = y
        elif kind == "raw":
            _need(v, n, name)
            buf[off:off + n] = bytes(v)
    except (struct.error, ValueError, TypeError) as e:
        raise ValueError(tr("pole %s: wartość poza zakresem (%s)",
                            "field %s: value out of range (%s)") % (name, e)) from e


def _need(v, n, name):
    if len(v) != n:
        raise ValueError(tr("pole %s: oczekiwano %d elementów, jest %d", "field %s: expected %d items, got %d")
                         % (name, n, len(v)))


@dataclass
class CarSpec:
    """``<C>.BIN`` - physics, gearbox, torque curve, cockpit and gauge layout."""
    num_gears: int = 0
    unused_001: int = 0
    rpm_max: int = 0
    rpm_redline: int = 0
    rpm_upshift: int = 0
    rpm_downshift: int = 0
    unused_00a: int = 0
    grip: int = 0
    unused_010: int = 0
    gear_ratios: list = field(default_factory=lambda: [0] * N_RATIOS)
    knob_xy: list = field(default_factory=lambda: [[0, 0] for _ in range(N_KNOBS)])
    gate_slot: list = field(default_factory=lambda: [0] * N_GATE)
    gate_gear: list = field(default_factory=lambda: [0] * N_GATE)
    engine_strength: int = 0
    torque: list = field(default_factory=lambda: [0] * TORQUE_LEN)
    hud_digit_y_hi: int = 0
    hud_digit_x: list = field(default_factory=lambda: [0] * 7)
    wheel_marker: list = field(default_factory=lambda: [[0, 0] for _ in range(N_WHEEL)])
    gauge_flags: int = 0
    speed_bar_horizontal: int = 0
    rpm_bar_horizontal: int = 0
    speed_bar_limit: int = 0
    rpm_bar_limit: int = 0
    speed_bar_div: int = 0
    rpm_bar_div: int = 0
    speed_bar_offset: int = 0
    speed_bar_thickness: int = 0
    rpm_bar_offset: int = 0
    rpm_bar_thickness: int = 0
    inst_digit_y: int = 0
    inst_digit_x: list = field(default_factory=lambda: [0] * 6)
    unknown_171: bytes = b"\0" * 4
    speed_pivot: list = field(default_factory=lambda: [0, 0])
    speed_needle: list = field(default_factory=lambda: [[0, 0] for _ in range(N_SPEED_TIPS)])
    rpm_pivot: list = field(default_factory=lambda: [0, 0])
    rpm_needle_shift7: int = 0
    rpm_needle: list = field(default_factory=lambda: [[0, 0] for _ in range(N_RPM_TIPS)])
    tail: bytes = b""          # bytes past 0x34F (CAMA.BIN: 49 B), the game does not read them

    # -- +0C3 ---------------------------------------------------------------
    @property
    def hud_digit_y(self) -> int:
        """Word +0C3: y of the distance and time digits; the low byte is ``torque[80]``."""
        return self.torque[80] | (self.hud_digit_y_hi << 8)

    @hud_digit_y.setter
    def hud_digit_y(self, v: int) -> None:
        self.torque[80] = v & 0xFF
        self.hud_digit_y_hi = (v >> 8) & 0xFF

    # -- bytes --------------------------------------------------------------
    @classmethod
    def from_bytes(cls, data: bytes) -> "CarSpec":
        if len(data) < CAR_SIZE:
            raise ValueError(tr("plik .BIN ma %d B, oczekiwano co najmniej %d",
                                ".BIN file has %d B, expected at least %d")
                             % (len(data), CAR_SIZE))
        kw = {name: _read(data, off, kind, n) for off, name, kind, n in _LAYOUT}
        kw["tail"] = bytes(data[CAR_SIZE:])
        return cls(**kw)

    def to_bytes(self) -> bytes:
        buf = bytearray(CAR_SIZE)
        for off, name, kind, n in _LAYOUT:
            _write(buf, off, kind, n, getattr(self, name), name)
        return bytes(buf) + bytes(self.tail)

    @classmethod
    def read_file(cls, path) -> "CarSpec":
        with open(path, "rb") as f:
            return cls.from_bytes(f.read())

    def write_file(self, path) -> None:
        with open(path, "wb") as f:
            f.write(self.to_bytes())

    # -- JSON ---------------------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        d = {}
        for f_ in fields(self):
            v = getattr(self, f_.name)
            d[f_.name] = v.hex() if isinstance(v, (bytes, bytearray)) else v
        d["hud_digit_y"] = self.hud_digit_y  # informational only (derived)
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "CarSpec":
        kw = {}
        for f_ in fields(cls):
            if f_.name not in d:
                continue
            v = d[f_.name]
            if f_.name in ("unknown_171", "tail"):
                v = bytes.fromhex(v) if isinstance(v, str) else bytes(v)
            kw[f_.name] = v
        return cls(**kw)

    def to_json(self, indent=1) -> str:
        return json.dumps(self.to_dict(), indent=indent)

    @classmethod
    def from_json(cls, s: str) -> "CarSpec":
        return cls.from_dict(json.loads(s))

    # -- validation ---------------------------------------------------------
    def validate(self) -> list[str]:
        """List of problems (empty = OK). Checks ranges and consistency with how the game uses them."""
        p = []
        try:
            self.to_bytes()
        except ValueError as e:
            p.append(str(e))
            return p
        g = self.num_gears
        if not 1 <= g <= N_RATIOS - 1:
            p.append(tr("num_gears=%d: dozwolone 1..6 (przełożenia mają 7 miejsc z luzem)",
                         "num_gears=%d: allowed 1..6 (the ratio table has 7 slots including neutral)") % g)
        else:
            for i in range(1, g + 1):
                if self.gear_ratios[i] == 0:
                    p.append(tr("bieg %d: przełożenie 0", "gear %d: ratio 0") % i)
            for i in range(1, g):
                if self.gear_ratios[i] < self.gear_ratios[i + 1]:
                    p.append(tr("bieg %d ma mniejsze przełożenie niż %d",
                                "gear %d has a lower ratio than %d") % (i, i + 1))
        if not (self.rpm_downshift < self.rpm_upshift <= self.rpm_redline <= self.rpm_max):
            p.append(tr("obroty: oczekiwano downshift < upshift <= redline <= max",
                         "rpm: expected downshift < upshift <= redline <= max"))
        if self.rpm_downshift < 800:
            p.append(tr("rpm_downshift < 800 (gra nie schodzi poniżej 800 obr.)",
                         "rpm_downshift < 800 (the game does not go below 800 rpm)"))
        for d in range(N_GATE):
            s = self.gate_slot[d]
            if s + 7 >= N_KNOBS:
                p.append(tr("gate_slot[%d]=%d: indeks gałki %d poza 0..15",
                            "gate_slot[%d]=%d: knob index %d outside 0..15")
                         % (d, s, s + 7))
            gg = self.gate_gear[d]
            if gg > max(g, 0) or gg >= N_RATIOS:
                p.append(tr("gate_gear[%d]=%d: bieg poza 0..num_gears",
                            "gate_gear[%d]=%d: gear outside 0..num_gears") % (d, gg))
        if self.engine_strength == 0:
            p.append(tr("engine_strength=0 - silnik od razu uszkodzony",
                        "engine_strength=0 - engine blown from the start"))
        if self.hud_digit_y >= 200:
            p.append(tr("hud_digit_y=%d (bajt +0C3 = torque[80]) poza ekranem 0..199",
                         "hud_digit_y=%d (byte +0C3 = torque[80]) off screen 0..199") % self.hud_digit_y)
        shift = 7 if (self.rpm_needle_shift7 & 0xFF) else 6
        if not (self.gauge_flags & 0x0C) and (self.rpm_max >> shift) >= N_RPM_TIPS:
            p.append(tr("rpm_max >> %d = %d: indeks wskazówki obrotów poza tabelą (%d)",
                        "rpm_max >> %d = %d: rpm needle index outside the table (%d)")
                     % (shift, self.rpm_max >> shift, N_RPM_TIPS))
        if self.gauge_flags & 1 and (self.speed_bar_div & 0xFF) == 0:
            p.append(tr("pasek prędkości: dzielnik 0", "speed bar: divisor 0"))
        if self.gauge_flags & 4 and (self.rpm_bar_div & 0xFF) == 0:
            p.append(tr("pasek obrotów: dzielnik 0", "rpm bar: divisor 0"))
        return p

    # -- helper calculations for the GUI (game units, no conversion to Nm/hp) --------------
    def mph_at_rpm(self, gear: int, rpm: int) -> float:
        """Speed (mph) at given rpm in a gear: ``rpm * 256 / ratio``."""
        r = self.gear_ratios[gear]
        return rpm * 256 / r if r else 0.0

    def rpm_at_mph(self, gear: int, mph: float) -> int:
        """Rpm as update_rpm: ``ratio * speed >> 16``, minimum 800."""
        speed = int(mph * 256) & 0xFFFF
        return max(800, (self.gear_ratios[gear] * speed) >> 16)

    def torque_curve(self) -> list[tuple[int, int]]:
        """[(rpm, torque in game units)] - index i corresponds to rpm = i*128 (last: >= 10240)."""
        return [(i * 128, t) for i, t in enumerate(self.torque)]

    def accel(self, gear: int, mph: float) -> float:
        """Full-throttle acceleration in a gear (mph/s, 10 ticks/s) per engine/drag_apply."""
        speed = int(mph * 256) & 0xFFFF
        rpm = self.rpm_at_mph(gear, mph)
        i = min(((rpm << 1) & 0xFFFF) >> 8, 80)
        f = (self.torque[i] * (self.gear_ratios[gear] >> 8)) >> 5
        dr = DRAG[(speed >> 8) >> 2]
        return (f - dr) * SPEED_TICK_HZ / 256

    def gear_table(self) -> list[dict[str, Any]]:
        """For each gear: mph at redline and at rpm_max, and the speed at which drag
        equals drive (full throttle, counting up from low speeds)."""
        out = []
        for g in range(1, min(self.num_gears, N_RATIOS - 1) + 1):
            r = self.gear_ratios[g]
            if not r:
                continue
            drag_lim = None
            mph = 1
            while mph < 256:
                if self.accel(g, mph) <= 0:
                    drag_lim = mph
                    break
                mph += 1
            out.append({
                "gear": g, "ratio": r,
                "mph_at_redline": round(self.mph_at_rpm(g, self.rpm_redline), 1),
                "mph_at_rpm_max": round(self.mph_at_rpm(g, self.rpm_max), 1),
                "mph_drag_limit": drag_lim,
            })
        return out

    def top_speed(self) -> float:
        """Approximate top speed (mph): highest gear, min(redline, drag equilibrium)."""
        best = 0.0
        for row in self.gear_table():
            v = row["mph_at_redline"]
            if row["mph_drag_limit"] is not None:
                v = min(v, row["mph_drag_limit"])
            best = max(best, v)
        return best


# ---------------------------------------------------------------------- O.BIN

@dataclass
class OpponentSpec:
    """``<C>O.BIN`` - 16 x u16: opponent acceleration in 8 mph bands (DS:5616).

    accel = ((entry x difficulty_multiplier) >> 16) >> 1 minus drag (1/256 mph per tick); 0 = end
    of acceleration. Loaded only when the car is the computer opponent.
    """
    accel: list = field(default_factory=lambda: [0] * 16)
    tail: bytes = b""

    @classmethod
    def from_bytes(cls, data: bytes) -> "OpponentSpec":
        if len(data) < OPP_SIZE:
            raise ValueError(tr("plik O.BIN ma %d B, oczekiwano %d",
                                "O.BIN file has %d B, expected %d") % (len(data), OPP_SIZE))
        return cls(_u16s(data, 0, 16), bytes(data[OPP_SIZE:]))

    def to_bytes(self) -> bytes:
        _need(self.accel, 16, "accel")
        try:
            return struct.pack("<16H", *self.accel) + bytes(self.tail)
        except struct.error as e:
            raise ValueError(tr("accel: wartość poza 0..65535", "accel: value outside 0..65535")) from e

    @classmethod
    def read_file(cls, path) -> "OpponentSpec":
        with open(path, "rb") as f:
            return cls.from_bytes(f.read())

    def write_file(self, path) -> None:
        with open(path, "wb") as f:
            f.write(self.to_bytes())

    def to_dict(self) -> dict[str, Any]:
        return {"accel": list(self.accel), "tail": self.tail.hex()}

    @classmethod
    def from_dict(cls, d) -> "OpponentSpec":
        return cls(list(d["accel"]), bytes.fromhex(d.get("tail", "")))

    def to_json(self, indent=1) -> str:
        return json.dumps(self.to_dict(), indent=indent)

    @classmethod
    def from_json(cls, s: str) -> "OpponentSpec":
        return cls.from_dict(json.loads(s))

    def band_mph(self) -> list[tuple[int, int]]:
        """[(from mph, value)] - 8 mph bands."""
        return [(8 * i, v) for i, v in enumerate(self.accel)]

    def validate(self) -> list[str]:
        p = []
        if len(self.accel) != 16:
            p.append(tr("accel: oczekiwano 16 wartości", "accel: expected 16 values"))
        elif any(not 0 <= v <= 0xFFFF for v in self.accel):
            p.append(tr("accel: wartość poza 0..65535", "accel: value outside 0..65535"))
        elif self.accel[0] == 0:
            p.append(tr("accel[0] = 0 - przeciwnik nie ruszy", "accel[0] = 0 - the opponent will not move off"))
        return p


# ------------------------------------------------------------------------ .SS

_SS_RE = re.compile(rb"^(\s*)(-?\d+)(\s+)(-?\d+)(\s+)(-?\d+)(\s+)(\S*)", re.S)


@dataclass
class Showroom:
    """``<C>.SS`` - showroom window animation: ``sscanf("%d %d %d %s")`` from the first 256 B.

    ``total_frames`` - all frames; ``standing_frames`` - played while the car stands (window
    opening), the rest plays on driving off; ``ticks_per_frame`` - in 1/100 s; ``frames`` - 4-char
    sprite names from ``<C>ST`` (concatenated in the file without a separator).
    """
    total_frames: int = 0
    standing_frames: int = 0
    ticks_per_frame: int = 15
    frames: list = field(default_factory=list)
    seps: list = field(default_factory=lambda: ["", " ", " ", " "])  # whitespace between fields
    tail: bytes = b"\r\n\x1a"

    @classmethod
    def from_bytes(cls, data: bytes) -> "Showroom":
        m = _SS_RE.match(data)
        if not m:
            raise ValueError(tr("plik .SS: oczekiwano 'klatki stojące tiki nazwy'",
                                 ".SS file: expected 'frames standing ticks names'"))
        names = m.group(8).decode("latin-1")
        frames = [names[i:i + 4] for i in range(0, len(names), 4)]
        seps = [m.group(i).decode("latin-1") for i in (1, 3, 5, 7)]
        return cls(int(m.group(2)), int(m.group(4)), int(m.group(6)), frames, seps,
                   bytes(data[m.end():]))

    def to_bytes(self) -> bytes:
        s0, s1, s2, s3 = self.seps
        text = "%s%d%s%d%s%d%s%s" % (s0, self.total_frames, s1, self.standing_frames, s2,
                                     self.ticks_per_frame, s3, "".join(self.frames))
        return text.encode("latin-1") + bytes(self.tail)

    @classmethod
    def read_file(cls, path) -> "Showroom":
        with open(path, "rb") as f:
            return cls.from_bytes(f.read())

    def write_file(self, path) -> None:
        with open(path, "wb") as f:
            f.write(self.to_bytes())

    def to_dict(self) -> dict[str, Any]:
        return {"total_frames": self.total_frames, "standing_frames": self.standing_frames,
                "ticks_per_frame": self.ticks_per_frame, "frames": list(self.frames),
                "seps": list(self.seps), "tail": self.tail.hex()}

    @classmethod
    def from_dict(cls, d) -> "Showroom":
        return cls(d["total_frames"], d["standing_frames"], d["ticks_per_frame"], list(d["frames"]),
                   list(d.get("seps", ["", " ", " ", " "])), bytes.fromhex(d.get("tail", "0d0a1a")))

    def to_json(self, indent=1) -> str:
        return json.dumps(self.to_dict(), indent=indent)

    @classmethod
    def from_json(cls, s: str) -> "Showroom":
        return cls.from_dict(json.loads(s))

    def validate(self, sprite_names=None) -> list[str]:
        """Optional ``sprite_names`` - resource names from ``<C>ST`` for checking the frames."""
        p = []
        n = len(self.frames)
        if any(len(f) != 4 for f in self.frames):
            p.append(tr("każda nazwa klatki musi mieć 4 znaki", "every frame name must have 4 characters"))
        if any(c.isspace() for f in self.frames for c in f):
            p.append(tr("nazwy klatek bez białych znaków", "frame names must not contain whitespace"))
        if n > 50:
            p.append(tr("najwyżej 50 klatek (bufor nazw 200 znaków, tablica 50 wskaźników)",
                         "at most 50 frames (200-character name buffer, 50-pointer table)"))
        if not 1 <= self.total_frames <= n:
            p.append(tr("total_frames=%d: musi być 1..liczba nazw (%d)",
                        "total_frames=%d: must be 1..number of names (%d)")
                     % (self.total_frames, n))
        if not 0 <= self.standing_frames <= self.total_frames:
            p.append(tr("standing_frames=%d: musi być 0..total_frames", "standing_frames=%d: must be 0..total_frames")
                     % self.standing_frames)
        if self.ticks_per_frame <= 0:
            p.append(tr("ticks_per_frame musi być > 0 (dzielenie modulo w showroom_tick)",
                         "ticks_per_frame must be > 0 (modulo division in showroom_tick)"))
        if len(self.to_bytes()) - len(self.tail) > 255:
            p.append(tr("tekst dłuższy niż 255 B - gra czyta tylko pierwsze 256 B",
                         "text longer than 255 B - the game reads only the first 256 B"))
        if not self.tail[:1] or not self.tail[:1].isspace():
            p.append(tr("po nazwach musi być biały znak (CR LF), inaczej %s czyta śmieci z bufora",
                         "the names must be followed by whitespace (CR LF), otherwise %s reads garbage from the buffer"))
        if sprite_names is not None:
            have = set(sprite_names)
            miss = [f for f in self.frames if f not in have]
            if miss:
                p.append(tr("brak sprite'ów w <C>ST: %s", "sprites missing in <C>ST: %s") % " ".join(sorted(set(miss))))
        return p
