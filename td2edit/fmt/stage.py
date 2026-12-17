# -----------------------------------------------------------------------
# Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""Track stage `<SCN>n.DAT` (Test Drive II).

The file is packed (DSI), and once unpacked it is a memory image of DS:346A-52C7 (the game copies a fixed
0x1E5E bytes; a shorter file leaves the rest of memory unchanged). Layout (file offset = DS - 0x346A),
per ref/test-drive-2-sdl3: `port/spec/simulation.md` section 5.3, `port/spec/scene_render.md` section 5.1,
`port/spec/game_flow.md` (stage_results), `tools/td2road.py`:

    0x000  char[20]   stage scenery archive name (<name>.PES/.PCS), NUL-padded
    0x014  128 x 4    road records {u8 flags, s8 curve, s8 pitch, u8 object}; index = stream byte & 0x7F
    0x214  u8[12]     unused (zeros)
    0x220  u8[128]    roadside object ring - type (0xFF = none), initial state
    0x2A0  s8[128]    roadside object ring - side/offset (xW/8 from the edge; >0 right)
    0x320  5 x (u16 aux, u16 ega)  colors: left verge, right ground, shoulder, sky, far band
    0x334  u16[4]     score factor and 3 average speed thresholds (mph) for rating the run
    0x33C  zone[10]   right ground zones {u16 start, u16 end, s16 a, s16 b}, terminated by start = 0;
                      start/end counted from DS:3B33, i.e. stream unit + 30
    0x38C  u8[3]      style flags (initial state of toggles 0x18/0x17/0x19):
                      wide road also to the left (median lane), "open" tunnel style, no mountains/clouds
    0x38F  s8[20]     side of objects placed by codes 0x1C..0x2F
    0x3A3  u16        stream length in road units
    0x3A5  u16        finish unit (= length - 201 in all files)
    0x3A7  u16        stream end relative to DS:3B33 (= length + 30)
    0x3A9  car[50]    oncoming cars (left lanes) {u16 type, u16 pos /1000 of length, u16 sub, s16 x}; type&0xFF=0 ends
    0x539  car[50]    same-direction traffic (right lanes), same layout
    0x6C9  u8[30]     unused (zeros)
    0x6E7  u8[len]    road stream: bit 7 = wide road, bits 0-6 = record index
           + tail     71 look-ahead bytes past the end: 70 x 00 + FF in the originals

Road unit = 256 subunits = 5280/420 ft (~12.57 ft); results count 420 units per mile.
"""
from __future__ import annotations

import json
import struct
from dataclasses import dataclass, field
from pathlib import Path

from . import dsi
from ..i18n import tr

__all__ = [
    "Stage", "RoadRecord", "Colour", "Zone", "TrafficCar",
    "IMAGE_SIZE", "STREAM_OFFSET", "LOOKAHEAD", "MAX_UNITS", "FINISH_OFFSET", "END_OFFSET",
    "FLAG_NAMES", "OBJECT_NAMES", "COLOUR_NAMES", "STYLE_FLAG_NAMES", "object_name", "flag_names",
]

IMAGE_SIZE = 0x1E5E           # bytes the game copies to DS:346A
STREAM_OFFSET = 0x6E7         # DS:3B51
LOOKAHEAD = 71                # bytes past the stream end read ahead (ROAD[pos + 0x47])
MAX_UNITS = IMAGE_SIZE - STREAM_OFFSET - LOOKAHEAD   # 5936 units fit in the memory image
FINISH_OFFSET = 201           # finish = length - 201 (in all files)
END_OFFSET = 30               # field 0x3A7 = length + 30
ZONE_BIAS = 30                # zone start/end counted from DS:3B33 = unit + 30
N_RECORDS = 128
N_ZONES = 10
N_TRAFFIC = 50
N_PLACED = 20                 # codes 0x1C..0x2F

# Record flag bits. They are toggles: region state = current XOR flags of successive records
# (bit 0 is replaced by bit 7 of the stream byte). Simulation and renderer read them slightly differently.
FLAG_WIDE = 0x01              # never in records - comes from bit 7 of the stream byte
FLAG_RIGHT_BARRIER = 0x02     # barrier on the right (sim: collision at the edge)
FLAG_RIGHT_DROPOFF = 0x04     # drop-off on the right (car falls; renderer: sky below the horizon)
FLAG_RIGHT_CLIFF = 0x08       # rock wall on the right (renderer); sim: no random scenery on the right
FLAG_LEFT_BARRIER = 0x10      # barrier on the left
FLAG_LEFT_DROPOFF = 0x20      # drop-off on the left
FLAG_LEFT_CLIFF = 0x40        # rock wall on the left; sim: no random scenery on the left
FLAG_TUNNEL = 0x80            # tunnel / narrow section: edges +/-400 are walls (bridges = 0x80 + 0x24/0x12)

FLAG_NAMES = {
    FLAG_WIDE: "wide",
    FLAG_RIGHT_BARRIER: "right_barrier",
    FLAG_RIGHT_DROPOFF: "right_dropoff",
    FLAG_RIGHT_CLIFF: "right_cliff",
    FLAG_LEFT_BARRIER: "left_barrier",
    FLAG_LEFT_DROPOFF: "left_dropoff",
    FLAG_LEFT_CLIFF: "left_cliff",
    FLAG_TUNNEL: "tunnel",
}

# Record object codes (handler table DS:33E6 has 48 entries: 0x00..0x2F).
OBJ_GAS_ZONE = 0x0A           # station zone (stopping = end of stage); on the last stage - the finish
OBJ_STAGE_END = 0x0B          # renderer: gas station sign / FINISH banner
OBJ_PAST_STATION = 0x0C       # past the station (stopping = out of fuel)
OBJ_PARKED_COP = 0x15
OBJ_ROADBLOCK = 0x16
OBJ_PLACED_FIRST = 0x1C
OBJ_PLACED_LAST = 0x2F
OBJ_MAX = 0x2F

# (Polish, English) pairs - resolved with tr() when read (object_name()).
OBJECT_NAMES = {
    0x00: ("brak", "none"),
    0x0A: ("strefa stacji benzynowej (meta na ostatnim etapie)", "gas station zone (finish on the last stage)"),
    0x0B: ("koniec etapu (tablica stacji / baner FINISH)", "stage end (station sign / FINISH banner)"),
    0x0C: ("za stacją (zatrzymanie = brak paliwa)", "past the station (stopping = out of fuel)"),
    0x15: ("zaparkowana policja (radar 80 jednostek dalej)", "parked police (radar 80 units ahead)"),
    0x16: ("blokada policji (60 jednostek dalej, powyżej 50 mph)", "police roadblock (60 units ahead, above 50 mph)"),
    0x17: ("przełącznik stylu tunelu (DS:37F7)", "tunnel style toggle (DS:37F7)"),
    0x18: ("przełącznik pasa środkowego (DS:37F6)", "median lane toggle (DS:37F6)"),
    0x19: ("przełącznik tła gór/chmur (DS:37F8)", "mountains/clouds backdrop toggle (DS:37F8)"),
    0x1A: ("gęstość scenerii += 0x10", "scenery density += 0x10"),
    0x1B: ("gęstość scenerii -= 0x10", "scenery density -= 0x10"),
}

COLOUR_NAMES = ("left_verge", "right_ground", "shoulder", "sky", "far_band")
STYLE_FLAG_NAMES = ("wide_left", "tunnel_open", "no_backdrop")


def object_name(code: int) -> str:
    """Description of a road record object code (in the current message language)."""
    if code in OBJECT_NAMES:
        return tr(*OBJECT_NAMES[code])
    if 1 <= code <= 9:
        return tr("znak drogowy %d (słupki po obu stronach)", "road sign %d (posts on both sides)") % code
    if code in (0x0D, 0x0E, 0x0F, 0x10, 0x11, 0x12, 0x13, 0x14):
        kind = (("kamienie", "rocks"), ("olej", "oil"), ("żwir", "gravel"), ("dziura", "pothole"))[(code - 0x0D) // 2]
        return tr("przeszkoda: %s (%s pas)", "obstacle: %s (%s lane)") % (
            tr(*kind), tr("lewy", "left") if code & 1 else tr("prawy", "right"))
    if OBJ_PLACED_FIRST <= code <= OBJ_PLACED_LAST:
        return tr("obiekt pobocza / billboard %d (typ %d)", "roadside object / billboard %d (type %d)") % (
            code - OBJ_PLACED_FIRST, (code - 0x16) * 5)
    return tr("nieznany kod 0x%02X", "unknown code 0x%02X") % code


def flag_names(flags: int) -> list[str]:
    return [n for b, n in FLAG_NAMES.items() if flags & b]


def _s8(v: int) -> int:
    return v - 256 if v >= 128 else v


def _u8(v: int) -> int:
    return v & 0xFF


@dataclass
class RoadRecord:
    """Road record: flags (XOR toggles), curvature, pitch (vertical curvature), object."""
    flags: int = 0
    curve: int = 0      # s8; renderer: heading += curve/16 deg per unit, simulation: += curve>>1 (1/1024 turn)
    pitch: int = 0      # s8; renderer: pitch += pitch/2 (1/256 deg) per unit - relative to the car
    obj: int = 0        # object code 0x00..0x2F

    def to_bytes(self) -> bytes:
        return bytes((self.flags & 0xFF, _u8(self.curve), _u8(self.pitch), self.obj & 0xFF))

    @classmethod
    def from_bytes(cls, b: bytes) -> "RoadRecord":
        return cls(b[0], _s8(b[1]), _s8(b[2]), b[3])

    def is_empty(self) -> bool:
        return not (self.flags or self.curve or self.pitch or self.obj)


@dataclass
class Colour:
    """Color word pair. EGA uses the low nibble of `ega` (e.g. 0x6666 -> 6).

    `aux` - first word of the pair, not read by the EGA renderer. Values 0x8888/0xAAAA/0x5555 look
    like 2 bpp patterns for CGA (guess, unverified)."""
    aux: int = 0
    ega: int = 0

    @property
    def ega_index(self) -> int:
        return self.ega & 0x0F


@dataclass
class Zone:
    """Right ground zone: right road boundary = edge + 2 x value (linear from a to b);
    beyond it the car sinks, random scenery on the right is disabled.

    `start`/`end` as stored in the file: stream unit + 30 (relative to DS:3B33)."""
    start: int = 0
    end: int = 0
    a: int = 0
    b: int = 0

    @property
    def start_unit(self) -> int:
        return self.start - ZONE_BIAS

    @property
    def end_unit(self) -> int:
        return self.end - ZONE_BIAS


@dataclass
class TrafficCar:
    """Traffic car placed before the start.

    type: low byte 1..4 = car <SCN>CAR1..3 / variant (for right lanes the game adds 4 = rear view);
    pos: position in /1000 of stage length; sub, x: always 0 in files (the game overwrites x = -/+200)."""
    type: int = 1
    pos: int = 0
    sub: int = 0
    x: int = 0

    def unit(self, length: int) -> int:
        return self.pos * length // 1000


def _parse_list(d: bytes, off: int, count: int, size: int, fmt: str, end_test) -> tuple[list, bytes]:
    items = []
    k = 0
    while k < count:
        vals = struct.unpack_from(fmt, d, off + size * k)
        if end_test(vals):
            break
        items.append(vals)
        k += 1
    tail = bytes(d[off + size * k: off + size * count])
    return items, tail


@dataclass
class Stage:
    """Track stage. All file fields are named; unknown bytes are kept and written back."""
    scenery_name: str = ""
    records: list[RoadRecord] = field(default_factory=lambda: [RoadRecord() for _ in range(N_RECORDS)])
    roadside_types: list[int] = field(default_factory=lambda: [0xFF] * N_RECORDS)   # roadside ring (u8)
    roadside_sides: list[int] = field(default_factory=lambda: [0] * N_RECORDS)      # s8
    colours: dict[str, Colour] = field(default_factory=lambda: {n: Colour() for n in COLOUR_NAMES})
    score_factor: int = 0                     # 0x334 (DS:379E)
    rating_speeds: list[int] = field(default_factory=lambda: [0, 0, 0])   # 0x336..0x33A, mph thresholds
    zones: list[Zone] = field(default_factory=list)
    flags: list[int] = field(default_factory=lambda: [0, 0, 0])            # 0x38C..0x38E (STYLE_FLAG_NAMES)
    placed_sides: list[int] = field(default_factory=lambda: [8] * N_PLACED)  # 0x38F, s8, codes 0x1C..0x2F
    length: int = 0                           # 0x3A3
    finish: int = 0                           # 0x3A5
    stream_end: int = 0                       # 0x3A7 (= length + 30)
    traffic_left: list[TrafficCar] = field(default_factory=list)   # oncoming (0x3A9)
    traffic_right: list[TrafficCar] = field(default_factory=list)  # same direction (0x539)
    stream: list[int] = field(default_factory=list)                # `length` stream bytes
    # --- unknown bytes / padding (preserved) ---
    name_tail: bytes = b""                    # bytes after NUL in the name field (20 B)
    unused_214: bytes = bytes(12)
    unused_6c9: bytes = bytes(30)
    zones_tail: bytes = b""                   # bytes from the zone terminator up to 0x38C
    traffic_left_tail: bytes = b""            # bytes from the list terminator to the end of 400 B
    traffic_right_tail: bytes = b""
    stream_tail: bytes = bytes(LOOKAHEAD - 1) + b"\xff"   # look-ahead and everything beyond

    # ------------------------------------------------------------------ binary
    @classmethod
    def from_bytes(cls, data: bytes) -> "Stage":
        d = bytes(data)
        if len(d) < STREAM_OFFSET:
            raise ValueError(tr("etap za krótki: %d B (minimum 0x%X)", "stage too short: %d B (minimum 0x%X)")
                             % (len(d), STREAM_OFFSET))
        raw_name = d[0:20]
        nul = raw_name.find(b"\0")
        if nul < 0:
            nul = 20
        s = cls()
        s.scenery_name = raw_name[:nul].decode("latin-1")
        s.name_tail = raw_name[nul:]
        s.records = [RoadRecord.from_bytes(d[0x14 + 4 * i:0x18 + 4 * i]) for i in range(N_RECORDS)]
        s.unused_214 = d[0x214:0x220]
        s.roadside_types = list(d[0x220:0x2A0])
        s.roadside_sides = [_s8(v) for v in d[0x2A0:0x320]]
        words = struct.unpack_from("<10H", d, 0x320)
        s.colours = {n: Colour(words[2 * i], words[2 * i + 1]) for i, n in enumerate(COLOUR_NAMES)}
        s.score_factor, *rs = struct.unpack_from("<4H", d, 0x334)
        s.rating_speeds = list(rs)
        zs, s.zones_tail = _parse_list(d, 0x33C, N_ZONES, 8, "<2H2h", lambda v: v[0] == 0)
        s.zones = [Zone(*v) for v in zs]
        s.flags = list(d[0x38C:0x38F])
        s.placed_sides = [_s8(v) for v in d[0x38F:0x3A3]]
        s.length, s.finish, s.stream_end = struct.unpack_from("<3H", d, 0x3A3)
        left, s.traffic_left_tail = _parse_list(d, 0x3A9, N_TRAFFIC, 8, "<3Hh", lambda v: v[0] & 0xFF == 0)
        right, s.traffic_right_tail = _parse_list(d, 0x539, N_TRAFFIC, 8, "<3Hh", lambda v: v[0] & 0xFF == 0)
        s.traffic_left = [TrafficCar(*v) for v in left]
        s.traffic_right = [TrafficCar(*v) for v in right]
        s.unused_6c9 = d[0x6C9:STREAM_OFFSET]
        body = d[STREAM_OFFSET:]
        n = min(s.length, len(body))
        s.stream = list(body[:n])
        s.stream_tail = body[n:]
        return s

    def to_bytes(self, full_image: bool = False) -> bytes:
        """Stage memory image. `full_image=True` pads with zeros to 0x1E5E B (full image)."""
        out = bytearray()
        name = self.scenery_name.encode("latin-1")
        if len(name) > 20:
            raise ValueError(tr("nazwa archiwum scenerii dłuższa niż 20 B", "scenery archive name longer than 20 B"))
        nb = name + self.name_tail
        nb = (nb + bytes(20))[:20] if len(nb) != 20 else nb
        out += nb
        for r in self.records:
            out += r.to_bytes()
        out += self.unused_214
        out += bytes(v & 0xFF for v in self.roadside_types)
        out += bytes(_u8(v) for v in self.roadside_sides)
        for n in COLOUR_NAMES:
            c = self.colours[n]
            out += struct.pack("<2H", c.aux & 0xFFFF, c.ega & 0xFFFF)
        out += struct.pack("<4H", self.score_factor, *self.rating_speeds)
        out += self._pack_list([struct.pack("<2H2h", z.start, z.end, z.a, z.b) for z in self.zones],
                               self.zones_tail, N_ZONES * 8)
        out += bytes(v & 0xFF for v in self.flags)
        out += bytes(_u8(v) for v in self.placed_sides)
        out += struct.pack("<3H", self.length, self.finish, self.stream_end)
        for lst, tail in ((self.traffic_left, self.traffic_left_tail),
                          (self.traffic_right, self.traffic_right_tail)):
            out += self._pack_list([struct.pack("<3Hh", c.type, c.pos, c.sub, c.x) for c in lst],
                                   tail, N_TRAFFIC * 8)
        out += self.unused_6c9
        assert len(out) == STREAM_OFFSET, hex(len(out))
        out += bytes(b & 0xFF for b in self.stream)
        out += self.stream_tail
        if full_image and len(out) < IMAGE_SIZE:
            out += bytes(IMAGE_SIZE - len(out))
        return bytes(out)

    @staticmethod
    def _pack_list(items: list[bytes], tail: bytes, size: int) -> bytes:
        b = b"".join(items)
        rest = size - len(b)
        if rest < 0:
            raise ValueError(tr("lista za długa (%d B > %d B)", "list too long (%d B > %d B)") % (len(b), size))
        # the preserved tail fits only if the number of entries has not changed
        if len(tail) == rest:
            return b + tail
        return b + bytes(rest)

    # ------------------------------------------------------------------ files
    @classmethod
    def read_file(cls, path) -> "Stage":
        return cls.from_bytes(dsi.unpack(Path(path).read_bytes()))

    def write_file(self, path, method: str = "rle", full_image: bool = False) -> None:
        Path(path).write_bytes(dsi.pack(self.to_bytes(full_image=full_image), method))

    # ------------------------------------------------------------------ derived fields
    @property
    def style(self) -> dict[str, int]:
        return dict(zip(STYLE_FLAG_NAMES, self.flags))

    def record_of(self, stream_byte: int) -> RoadRecord:
        return self.records[stream_byte & 0x7F]

    def used_records(self) -> set[int]:
        return {b & 0x7F for b in self.stream}

    def recompute_lengths(self) -> None:
        """Sets length/finish/stream_end from the stream length (finish = length - 201)."""
        self.length = len(self.stream)
        self.finish = max(0, self.length - FINISH_OFFSET)
        self.stream_end = self.length + END_OFFSET

    # ------------------------------------------------------------------ JSON
    def to_json(self) -> dict:
        """JSON-compatible dict (readable field names, unknown bytes as hex)."""
        return {
            "format": "td2-stage",
            "version": 1,
            "scenery_name": self.scenery_name,
            "length": self.length,
            "finish": self.finish,
            "stream_end": self.stream_end,
            "style": self.style,
            "colours": {n: {"ega": c.ega, "aux": c.aux} for n, c in self.colours.items()},
            "score_factor": self.score_factor,
            "rating_speeds": list(self.rating_speeds),
            "records": [{"flags": r.flags, "curve": r.curve, "pitch": r.pitch, "obj": r.obj}
                        for r in self.records],
            "roadside_types": list(self.roadside_types),
            "roadside_sides": list(self.roadside_sides),
            "placed_sides": list(self.placed_sides),
            "zones": [{"start": z.start, "end": z.end, "a": z.a, "b": z.b} for z in self.zones],
            "traffic_left": [{"type": c.type, "pos": c.pos, "sub": c.sub, "x": c.x} for c in self.traffic_left],
            "traffic_right": [{"type": c.type, "pos": c.pos, "sub": c.sub, "x": c.x} for c in self.traffic_right],
            "stream": list(self.stream),
            "unknown": {
                "name_tail": self.name_tail.hex(),
                "unused_214": self.unused_214.hex(),
                "unused_6c9": self.unused_6c9.hex(),
                "zones_tail": self.zones_tail.hex(),
                "traffic_left_tail": self.traffic_left_tail.hex(),
                "traffic_right_tail": self.traffic_right_tail.hex(),
                "stream_tail": self.stream_tail.hex(),
            },
        }

    @classmethod
    def from_json(cls, obj) -> "Stage":
        """Inverse of to_json(); accepts a dict or JSON text."""
        if isinstance(obj, (str, bytes)):
            obj = json.loads(obj)
        s = cls()
        s.scenery_name = obj["scenery_name"]
        s.length = int(obj["length"])
        s.finish = int(obj["finish"])
        s.stream_end = int(obj.get("stream_end", s.length + END_OFFSET))
        st = obj.get("style", {})
        s.flags = [int(st.get(n, 0)) for n in STYLE_FLAG_NAMES]
        s.colours = {n: Colour(int(c.get("aux", 0)), int(c["ega"])) for n, c in obj["colours"].items()}
        for n in COLOUR_NAMES:
            s.colours.setdefault(n, Colour())
        s.score_factor = int(obj.get("score_factor", 0))
        s.rating_speeds = [int(v) for v in obj.get("rating_speeds", [0, 0, 0])]
        recs = obj["records"]
        s.records = [RoadRecord(int(r["flags"]), int(r["curve"]), int(r["pitch"]), int(r["obj"])) for r in recs]
        s.records += [RoadRecord() for _ in range(N_RECORDS - len(s.records))]
        s.roadside_types = [int(v) for v in obj["roadside_types"]]
        s.roadside_sides = [int(v) for v in obj["roadside_sides"]]
        s.placed_sides = [int(v) for v in obj["placed_sides"]]
        s.zones = [Zone(int(z["start"]), int(z["end"]), int(z["a"]), int(z["b"])) for z in obj["zones"]]
        s.traffic_left = [TrafficCar(int(c["type"]), int(c["pos"]), int(c.get("sub", 0)), int(c.get("x", 0)))
                          for c in obj["traffic_left"]]
        s.traffic_right = [TrafficCar(int(c["type"]), int(c["pos"]), int(c.get("sub", 0)), int(c.get("x", 0)))
                           for c in obj["traffic_right"]]
        s.stream = [int(v) for v in obj["stream"]]
        unk = obj.get("unknown", {})
        s.name_tail = bytes.fromhex(unk.get("name_tail", ""))
        s.unused_214 = bytes.fromhex(unk.get("unused_214", "00" * 12))
        s.unused_6c9 = bytes.fromhex(unk.get("unused_6c9", "00" * 30))
        s.zones_tail = bytes.fromhex(unk.get("zones_tail", ""))
        s.traffic_left_tail = bytes.fromhex(unk.get("traffic_left_tail", ""))
        s.traffic_right_tail = bytes.fromhex(unk.get("traffic_right_tail", ""))
        s.stream_tail = bytes.fromhex(unk.get("stream_tail", "00" * (LOOKAHEAD - 1) + "ff"))
        return s

    # ------------------------------------------------------------------ validation
    def validate(self) -> list[str]:
        """List of problems: strings starting with "BLAD: " (error: the game will not load it or will overwrite memory)
        or "UWAGA: " (warning: unusual, but also occurs in the originals or is acceptable)."""
        p: list[str] = []

        def err(msg: str) -> None:
            p.append("BŁĄD: " + msg)

        def warn(msg: str) -> None:
            p.append("UWAGA: " + msg)

        # ranges of fields written by struct.pack in to_bytes() (otherwise writing raises an exception);
        # rng() returns False only for a value that is not a number (further tests would crash)
        def rng(label: str, v, lo: int, hi: int) -> bool:
            if isinstance(v, bool) or not isinstance(v, int):
                err(tr("%s: %r nie jest liczbą całkowitą", "%s: %r is not an integer") % (label, v))
                return False
            if not lo <= v <= hi:
                err(tr("%s = %d poza zakresem %d..%d", "%s = %d out of range %d..%d") % (label, v, lo, hi))
            return True

        U16, S16 = (0, 0xFFFF), (-0x8000, 0x7FFF)
        ok = all([rng(tr("długość", "length"), self.length, *U16), rng(tr("meta", "finish"), self.finish, *U16),
                  rng(tr("pole końca strumienia", "stream end field"), self.stream_end, *U16),
                  rng(tr("współczynnik punktów", "score factor"), self.score_factor, *U16)])
        if len(self.rating_speeds) != 3:
            err(tr("progów prędkości jest %d zamiast 3", "%d speed thresholds instead of 3") % len(self.rating_speeds))
        for i, v in enumerate(self.rating_speeds):
            ok &= rng(tr("próg prędkości %d", "speed threshold %d") % i, v, *U16)
        for n in COLOUR_NAMES:
            c = self.colours.get(n) if isinstance(self.colours, dict) else None
            if c is None:
                err(tr("brak koloru %s", "colour %s missing") % n)
                ok = False
                continue
            lab = tr("kolor %s", "colour %s") % n
            ok &= rng(lab + " (aux)", c.aux, *U16) & rng(lab + " (ega)", c.ega, *U16)
        for i, z in enumerate(self.zones):
            lab = tr("strefa %d", "zone %d") % i
            ok &= (rng(lab + ": start", z.start, *U16) & rng(lab + tr(": koniec", ": end"), z.end, *U16)
                   & rng(lab + ": a", z.a, *S16) & rng(lab + ": b", z.b, *S16))
        for side, lst in ((tr("lewy", "left"), self.traffic_left), (tr("prawy", "right"), self.traffic_right)):
            for i, c in enumerate(lst):
                lab = tr("ruch %s, auto %d", "%s traffic, car %d") % (side, i)
                ok &= (rng(lab + tr(": typ",
                                    ": type"), c.type, *U16) & rng(lab + tr(": pozycja", ": position"), c.pos, *U16)
                       & rng(lab + ": sub", c.sub, *U16) & rng(lab + ": x", c.x, *S16))
        for lab, lst in ((tr("flagi stylu", "style flags"), self.flags), (tr("strumień", "stream"), self.stream)):
            ok &= all([rng(lab, v, -(1 << 31), (1 << 31) - 1) for v in lst])
        for i, r in enumerate(self.records):
            ok &= all([rng(tr("rekord %d: %s", "record %d: %s") % (i, k), getattr(r, k), -(1 << 31), (1 << 31) - 1)
                       for k in ("flags", "curve", "pitch", "obj")])
        name = self.scenery_name
        if not isinstance(name, str):
            err(tr("nazwa archiwum scenerii nie jest tekstem", "scenery archive name is not text"))
            return p
        if not ok:
            return p                      # further tests assume integers
        if not name:
            err(tr("brak nazwy archiwum scenerii", "scenery archive name missing"))
        try:
            name.encode("latin-1")
        except UnicodeEncodeError:
            err(tr("nazwa archiwum scenerii zawiera znaki spoza latin-1",
                   "scenery archive name contains characters outside latin-1"))
        if len(name.encode("latin-1", "replace")) > 19:
            err(tr("nazwa archiwum scenerii dłuższa niż 19 znaków", "scenery archive name longer than 19 characters"))
        if len(self.records) != N_RECORDS:
            err(tr("rekordów drogi jest %d zamiast 128", "%d road records instead of 128") % len(self.records))
        for i, r in enumerate(self.records):
            if not -128 <= r.curve <= 127 or not -128 <= r.pitch <= 127:
                err(tr("rekord %d: krzywizna/nachylenie poza zakresem s8",
                       "record %d: curve/pitch out of s8 range") % i)
            if not 0 <= r.flags <= 255:
                err(tr("rekord %d: flagi poza zakresem u8", "record %d: flags out of u8 range") % i)
            if r.flags & FLAG_WIDE:
                warn(tr("rekord %d: bit 0x01 we flagach (szerokość drogi pochodzi z bitu 7 strumienia)",
                         "record %d: bit 0x01 in flags (road width comes from bit 7 of the stream)") % i)
            if not 0 <= r.obj <= OBJ_MAX:
                err(tr("rekord %d: kod obiektu 0x%02X poza tablicą obsługi (0x00..0x2F)",
                        "record %d: object code 0x%02X outside the handler table (0x00..0x2F)") % (i, r.obj))
        for name_, lst, lo, hi in (("roadside_types", self.roadside_types, 0, 255),
                                   ("roadside_sides", self.roadside_sides, -128, 127),
                                   ("placed_sides", self.placed_sides, -128, 127)):
            want = N_PLACED if name_ == "placed_sides" else N_RECORDS
            if len(lst) != want:
                err(tr("%s: %d wartości zamiast %d", "%s: %d values instead of %d") % (name_, len(lst), want))
            if any(not lo <= v <= hi for v in lst):
                err(tr("%s: wartość poza zakresem", "%s: value out of range") % name_)
        if len(self.flags) != 3:
            err(tr("flag stylu jest %d zamiast 3", "%d style flags instead of 3") % len(self.flags))
        # length and stream
        n = len(self.stream)
        if n != self.length:
            err(tr("długość %d różni się od długości strumienia %d", "length %d differs from the stream length %d")
                % (self.length, n))
        if n > MAX_UNITS:
            err(tr("strumień za długi: %d > %d jednostek (obraz pamięci 0x1E5E B)",
                   "stream too long: %d > %d units (memory image 0x1E5E B)") % (n, MAX_UNITS))
        total = STREAM_OFFSET + n + len(self.stream_tail)
        if total > IMAGE_SIZE:
            err(tr("etap zajmuje %d B > 0x1E5E B obrazu pamięci",
                   "stage takes %d B > 0x1E5E B of the memory image") % total)
        if len(self.stream_tail) < LOOKAHEAD:
            warn(tr("ogon look-ahead ma %d B < %d B",
                    "look-ahead tail has %d B < %d B") % (len(self.stream_tail), LOOKAHEAD))
        if self.finish >= self.length:
            err(tr("meta (%d) za końcem strumienia (%d)",
                   "finish (%d) past the end of the stream (%d)") % (self.finish, self.length))
        elif self.finish != self.length - FINISH_OFFSET:
            warn(tr("meta %d != długość - 201 (%d) - jak we wszystkich oryginałach",
                    "finish %d != length - 201 (%d) - as in all the originals") % (self.finish, self.length - FINISH_OFFSET))
        if self.stream_end != self.length + END_OFFSET:
            warn(tr("pole końca strumienia %d != długość + 30 (%d)", "stream end field %d != length + 30 (%d)")
                 % (self.stream_end, self.length + END_OFFSET))
        undefined = sorted(i for i in self.used_records() if i < len(self.records) and self.records[i].is_empty() and i != 0)
        if undefined:
            warn(tr("strumień używa pustych rekordów: %s", "stream uses empty records: %s") % undefined[:20])
        if any(not 0 <= b <= 255 for b in self.stream):
            err(tr("bajt strumienia poza zakresem 0..255", "stream byte out of range 0..255"))
        # flag state at the end (XOR toggles)
        state = 0
        for b in self.stream:
            state ^= self.records[b & 0x7F].flags
        if state & 0xFE:
            warn(tr("po przejechaniu etapu zostają włączone flagi: %s (niesparowane przełączniki)",
                    "flags left on after driving the stage: %s (unpaired toggles)")
                 % ", ".join(flag_names(state & 0xFE)))
        # gas station / finish
        objs = {}
        for u, b in enumerate(self.stream):
            o = self.records[b & 0x7F].obj
            objs.setdefault(o, []).append(u)
        if OBJ_GAS_ZONE not in objs:
            warn(tr("brak obiektu strefy stacji/mety (0x0A) w strumieniu",
                    "no station/finish zone object (0x0A) in the stream"))
        elif all(u > self.finish for u in objs[OBJ_GAS_ZONE]):
            warn(tr("strefa stacji (0x0A) leży za metą", "station zone (0x0A) lies past the finish"))
        if OBJ_STAGE_END not in objs:
            warn(tr("brak obiektu końca etapu (0x0B) w strumieniu", "no stage end object (0x0B) in the stream"))
        # zones
        if len(self.zones) > N_ZONES - 1:
            err(tr("stref jest %d; zmieszczą się najwyżej 9 (dziesiąta nie ma terminatora)",
                   "%d zones; at most 9 fit (the tenth has no terminator)") % len(self.zones))
        prev_end = 0
        for i, z in enumerate(self.zones):
            if z.start == 0:
                err(tr("strefa %d: start = 0 kończy listę", "zone %d: start = 0 ends the list") % i)
            if z.end <= z.start:
                warn(tr("strefa %d: koniec <= początek", "zone %d: end <= start") % i)
            if z.start < prev_end:
                warn(tr("strefa %d: strefy nieposortowane lub nachodzą", "zone %d: zones unsorted or overlapping") % i)
            if z.end > self.length + END_OFFSET:
                warn(tr("strefa %d: koniec za końcem strumienia", "zone %d: end past the end of the stream") % i)
            prev_end = z.end
        # traffic
        for side, lst in ((tr("lewy", "left"), self.traffic_left), (tr("prawy", "right"), self.traffic_right)):
            if len(lst) > N_TRAFFIC:
                err(tr("ruch %s: %d aut > 50", "%s traffic: %d cars > 50") % (side, len(lst)))
            last = -1
            for i, c in enumerate(lst):
                if not 1 <= (c.type & 0xFF) <= 4:
                    err(tr("ruch %s, auto %d: typ %d poza 1..4",
                           "%s traffic, car %d: type %d outside 1..4") % (side, i, c.type & 0xFF))
                if not 0 <= c.pos <= 1000:
                    err(tr("ruch %s, auto %d: pozycja %d/1000 poza 0..1000",
                           "%s traffic, car %d: position %d/1000 outside 0..1000")
                        % (side, i, c.pos))
                if c.pos < last:
                    warn(tr("ruch %s, auto %d: pozycje nieposortowane",
                            "%s traffic, car %d: positions unsorted") % (side, i))
                last = c.pos
        return p
