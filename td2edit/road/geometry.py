# -----------------------------------------------------------------------
# Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""TD2 track geometry: stage (`td2edit.fmt.stage.Stage`) -> top view, profile, objects; stream editing.

Scales (ref: `port/spec/simulation.md` section 1 "Units", section 4.9, section 5.3; `scene_render.md` section 4.4):

* road unit = 5280/420 ft ~ 12.57 ft (results count 420 units per mile);
* curvature: the game has no global map - heading is relative to the car. The front-view renderer
  adds `curve << 4` (degrees in 8.8 fixed point) per unit, i.e. **curve/16 deg per unit** - this is the scale we use
  (`DEG_PER_CURVE`). The simulation keeps a separate `heading += curve >> 1` in 1/1024 turn (~2.8 x more) only
  for scrolling the mountain and cloud backdrop; at that scale tracks wind into spirals (EC_5: 1159 deg). We export
  both (`heading_deg` and `sim_heading`). Choosing the renderer scale is our interpretation (a guess).
* width: carriageway edges at +/-500 lateral units (+/-900 on a wide road, +/-400 in a tunnel);
  from the renderer projection (half-width 1200/(i+4) px vs 2.9794*256/(i+4) px per road unit)
  500 lateral units ~ 1.573 road units ~ 19.8 ft.
* pitch: `pitch` is vertical curvature relative to the car (renderer: slope += pitch/2 * 1/256 deg per
  unit, counted from zero every frame). The data is not balanced, so the game has no absolute
  elevation. We compute the elevation profile with **leaky** integration of the slope (constant `SLOPE_DECAY_UNITS`),
  so one-sided humps (EC_2) do not give 30,000 ft - this is a preview approximation, not game data.
"""
from __future__ import annotations

import math
import unicodedata
from dataclasses import dataclass

from PIL import Image, ImageDraw, ImageFont

from ..fmt.stage import (
    FLAG_LEFT_CLIFF, FLAG_LEFT_DROPOFF, FLAG_RIGHT_CLIFF, FLAG_RIGHT_DROPOFF, FLAG_TUNNEL, FLAG_NAMES,
    FLAG_LEFT_BARRIER, FLAG_RIGHT_BARRIER, OBJ_GAS_ZONE, OBJ_PARKED_COP, OBJ_PAST_STATION, OBJ_PLACED_FIRST,
    OBJ_PLACED_LAST, OBJ_ROADBLOCK, OBJ_STAGE_END, ZONE_BIAS, RoadRecord, Stage, object_name,
)
from ..i18n import tr

__all__ = [
    "UNIT_FT", "UNITS_PER_MILE", "DEG_PER_CURVE", "LATERAL_PER_UNIT", "UnitState", "walk", "regions",
    "roadside_objects", "traffic_positions", "elevation_profile", "set_record", "set_units", "insert_units",
    "delete_units", "recompute", "to_dict", "render_topview",
]

UNITS_PER_MILE = 420
UNIT_FT = 5280 / UNITS_PER_MILE          # ~ 12.57 ft
DEG_PER_CURVE = 1 / 16                   # degrees per unit per 1 of curvature (renderer, 06c9:0338)
SIM_HEADING_UNITS = 1024                 # simulation heading: 1/1024 turn, += curve >> 1
LATERAL_PER_UNIT = 500 / 1.5734          # lateral units per road unit (~ 318)
SLOPE_DECAY_UNITS = 60                   # slope decay constant (game view depth = 60 units)
PLACED_OBJECT_DELAY = 69                 # object 0x1C..0x2F from position j appears at about unit j + 69
RING_INITIAL_UNITS = 70                  # the initial roadside ring is visible in units 1..70
ROAD_EDGE = 500
WIDE_EDGE = 900
TUNNEL_EDGE = 400


@dataclass
class UnitState:
    """State at stream unit `unit` (after entering it)."""
    unit: int
    byte: int
    rec: int
    wide: bool
    flags: int          # current region state (XOR of record flags, bit 0 = wide road)
    curve: int
    pitch: int
    obj: int
    heading_deg: float  # heading in degrees (renderer scale), 0 = start, + = to the right
    sim_heading: int    # simulation heading in 1/1024 turn (for the backdrop)
    x: float            # ft, + = east (right of the start heading)
    z: float            # ft, + = north (start heading)
    slope_deg: float    # approximate slope (leaky), + = uphill
    elevation: float    # approximate elevation in ft (from the start)


def walk(stage: Stage, deg_per_curve: float = DEG_PER_CURVE, units: int | None = None) -> list[UnitState]:
    """Walks the stream like the simulation (06c9:4674) and returns the state at each unit (length `length`)."""
    n = len(stage.stream) if units is None else min(units, len(stage.stream))
    out: list[UnitState] = []
    flags = 0
    heading = 0.0
    sim_h = 0
    x = z = 0.0
    slope = 0.0
    elev = 0.0
    decay = math.exp(-1.0 / SLOPE_DECAY_UNITS)
    for u in range(n):
        b = stage.stream[u]
        r = stage.records[b & 0x7F]
        flags = ((flags & 0xFE) | (b >> 7)) ^ r.flags
        heading += r.curve * deg_per_curve
        sim_h += r.curve >> 1
        a = math.radians(heading)
        x += math.sin(a) * UNIT_FT
        z += math.cos(a) * UNIT_FT
        slope = slope * decay + r.pitch / 2 / 256
        elev += math.tan(math.radians(max(-80.0, min(80.0, slope)))) * UNIT_FT
        out.append(UnitState(u, b, b & 0x7F, bool(b & 0x80), flags, r.curve, r.pitch, r.obj,
                             heading, sim_h, x, z, slope, elev))
    return out


def regions(pts: list[UnitState], bit: int) -> list[tuple[int, int]]:
    """Unit ranges [from, to] with the region state bit set."""
    out, start = [], None
    for p in pts:
        on = bool(p.flags & bit)
        if on and start is None:
            start = p.unit
        if not on and start is not None:
            out.append((start, p.unit - 1))
            start = None
    if start is not None and pts:
        out.append((start, pts[-1].unit))
    return out


def edge_lateral(p: UnitState) -> int:
    if p.flags & FLAG_TUNNEL:
        return TUNNEL_EDGE
    return WIDE_EDGE if p.wide else ROAD_EDGE


def roadside_objects(stage: Stage, sgn=None, pts: list[UnitState] | None = None) -> list[dict]:
    """Objects on the track: signs, obstacles, station, police, billboards (codes 0x1C..0x2F), initial ring.

    Each: {unit, kind, code, lateral (lateral units, + = right), label, ...}.
    `sgn` - optional `td2edit.fmt.sign.SignFile` (billboard texts)."""
    pts = pts if pts is not None else walk(stage)
    n = len(pts)
    out: list[dict] = []

    def sign_text(idx: int) -> str | None:
        if sgn is None or not 0 <= idx < len(sgn.slots):
            return None
        s = sgn.sign(idx)
        return s.text if s is not None else None

    # initial ring (the game shows it only at the start; later the scenery is random)
    for k in range(min(RING_INITIAL_UNITS, len(stage.roadside_types))):
        t = stage.roadside_types[k]
        if t == 0xFF or k + 1 >= n:
            continue
        side = stage.roadside_sides[k]
        edge = edge_lateral(pts[k + 1])
        lat = (edge if side > 0 else -edge) + side * edge / 8
        obj = {"unit": k + 1, "kind": "scenery", "code": t, "lateral": lat, "side": side,
               "label": "sceneria typ %d" % t, "sprite_index": t // 5}
        if t >= 30:
            obj["sgn_index"] = (t - 30) // 5
            txt = sign_text(obj["sgn_index"])
            if txt:
                obj["text"] = txt
        out.append(obj)
    for p in pts:
        o = p.obj
        if not o:
            continue
        edge = edge_lateral(p)
        base = {"unit": p.unit, "code": o, "label": object_name(o)}
        if 1 <= o <= 9:
            out.append(dict(base, kind="road_sign", lateral=edge, both_sides=True))
        elif 0x0D <= o <= 0x14:
            out.append(dict(base, kind="obstacle", lateral=-200 if o & 1 else 200))
        elif o == OBJ_GAS_ZONE:
            out.append(dict(base, kind="gas_zone", lateral=edge))
        elif o == OBJ_STAGE_END:
            out.append(dict(base, kind="stage_end", lateral=edge))
        elif o == OBJ_PAST_STATION:
            out.append(dict(base, kind="past_station", lateral=edge))
        elif o == OBJ_PARKED_COP:
            out.append(dict(base, kind="parked_cop", lateral=edge, target_unit=p.unit + 79))
        elif o == OBJ_ROADBLOCK:
            out.append(dict(base, kind="roadblock", lateral=0, target_unit=p.unit + 59))
        elif OBJ_PLACED_FIRST <= o <= OBJ_PLACED_LAST:
            idx = o - OBJ_PLACED_FIRST
            side = stage.placed_sides[idx] if idx < len(stage.placed_sides) else 0
            u = p.unit + PLACED_OBJECT_DELAY
            ref = pts[min(u, n - 1)]
            e2 = edge_lateral(ref)
            lat = (e2 if side > 0 else -e2) + side * e2 / 8
            obj = dict(base, kind="placed", unit=u, code_unit=p.unit, lateral=lat, side=side,
                       type=(o - 0x16) * 5, sgn_index=idx)
            txt = sign_text(idx)
            if txt:
                obj["text"] = txt
            out.append(obj)
        else:
            out.append(dict(base, kind="marker", lateral=0))
    return out


def traffic_positions(stage: Stage) -> list[dict]:
    """Traffic cars: {unit, lane: 'left'|'right', type, pos (/1000), lateral}."""
    out = []
    for lane, lst, lat in (("left", stage.traffic_left, -200), ("right", stage.traffic_right, 200)):
        for i, c in enumerate(lst):
            out.append({"index": i, "lane": lane, "type": c.type & 0xFF, "pos": c.pos,
                        "unit": c.unit(stage.length), "lateral": lat})
    return out


def elevation_profile(pts: list[UnitState]) -> dict[str, list]:
    return {"unit": [p.unit for p in pts], "pitch": [p.pitch for p in pts],
            "slope_deg": [round(p.slope_deg, 4) for p in pts], "elevation_ft": [round(p.elevation, 2) for p in pts]}


# ---------------------------------------------------------------------------------------------- editing
def recompute(stage: Stage) -> None:
    """Length, finish (= length - 201) and stream end from the current stream."""
    stage.recompute_lengths()


def set_record(stage: Stage, index: int, flags: int | None = None, curve: int | None = None,
               pitch: int | None = None, obj: int | None = None) -> RoadRecord:
    """Changes fields of record `index` (0..127); None = unchanged. The change affects every unit using this record."""
    if not 0 <= index < len(stage.records):
        raise IndexError(tr("rekord %d poza tablicą 0..127", "record %d outside the table 0..127") % index)
    r = stage.records[index]
    if flags is not None:
        if not 0 <= flags <= 255:
            raise ValueError(tr("flagi poza 0..255", "flags outside 0..255"))
        r.flags = flags
    if curve is not None:
        if not -128 <= curve <= 127:
            raise ValueError(tr("krzywizna poza -128..127", "curve outside -128..127"))
        r.curve = curve
    if pitch is not None:
        if not -128 <= pitch <= 127:
            raise ValueError(tr("nachylenie poza -128..127", "pitch outside -128..127"))
        r.pitch = pitch
    if obj is not None:
        if not 0 <= obj <= 0x2F:
            raise ValueError(tr("kod obiektu poza 0x00..0x2F", "object code outside 0x00..0x2F"))
        r.obj = obj
    return r


def _byte(rec: int, wide: bool) -> int:
    if not 0 <= rec <= 127:
        raise ValueError(tr("indeks rekordu %d poza 0..127", "record index %d outside 0..127") % rec)
    return rec | (0x80 if wide else 0)


def set_units(stage: Stage, at: int, values: list[int]) -> None:
    """Overwrites stream bytes from unit `at` (byte = record | 0x80 for a wide road)."""
    if at < 0 or at + len(values) > len(stage.stream):
        raise IndexError(tr("zakres poza strumieniem", "range outside the stream"))
    for i, v in enumerate(values):
        if not 0 <= v <= 255:
            raise ValueError(tr("bajt strumienia poza 0..255", "stream byte outside 0..255"))
        stage.stream[at + i] = v


def _shift_zones(stage: Stage, at: int, delta: int) -> None:
    """Shifts zones past the edit point (zone stored as unit + 30)."""
    pos = at + ZONE_BIAS
    keep = []
    for z in stage.zones:
        if delta < 0:
            cut_end = pos - delta              # removed range [pos, cut_end)
            def mv(v):
                if v >= cut_end:
                    return v + delta
                return min(v, pos) if v > pos else v
            z.start, z.end = mv(z.start), mv(z.end)
            if z.end <= z.start:
                continue
        else:
            if z.start >= pos:
                z.start += delta
            if z.end >= pos:
                z.end += delta
        keep.append(z)
    stage.zones = keep


def insert_units(stage: Stage, at: int, values: list[int] | int, rec: int = 0, wide: bool | None = None) -> None:
    """Inserts units before position `at`.

    `values` - list of stream bytes or a number of units with record `rec` (width as the unit
    before `at`, unless `wide` is given). Zones past the point shift; length and finish are recomputed.
    Traffic positions are in /1000, so they scale by themselves."""
    if not 0 <= at <= len(stage.stream):
        raise IndexError(tr("pozycja %d poza strumieniem", "position %d outside the stream") % at)
    if isinstance(values, int):
        if wide is None:
            wide = bool(stage.stream[at - 1] & 0x80) if at > 0 and stage.stream else False
        values = [_byte(rec, wide)] * values
    for v in values:
        if not 0 <= v <= 255:
            raise ValueError(tr("bajt strumienia poza 0..255", "stream byte outside 0..255"))
    stage.stream[at:at] = list(values)
    _shift_zones(stage, at, len(values))
    recompute(stage)


def delete_units(stage: Stage, at: int, count: int) -> None:
    """Removes `count` units from position `at`; zones shift, length and finish are recomputed."""
    if count < 0 or at < 0 or at + count > len(stage.stream):
        raise IndexError(tr("zakres poza strumieniem", "range outside the stream"))
    del stage.stream[at:at + count]
    _shift_zones(stage, at, -count)
    recompute(stage)


# ---------------------------------------------------------------------------------------------- export
def to_dict(stage: Stage, sgn=None, deg_per_curve: float = DEG_PER_CURVE) -> dict:
    """Geometry for the frontend (everything JSON-serializable)."""
    pts = walk(stage, deg_per_curve)
    xs = [round(p.x, 2) for p in pts]
    zs = [round(p.z, 2) for p in pts]
    return {
        "scale": {"unit_ft": UNIT_FT, "units_per_mile": UNITS_PER_MILE, "deg_per_curve": deg_per_curve,
                  "lateral_per_unit": LATERAL_PER_UNIT, "coords": tr("ft, x = prawo/wschód, z = przód/północ",
                                                                     "ft, x = right/east, z = forward/north")},
        "meta": {
            "scenery_name": stage.scenery_name, "length": stage.length, "finish": stage.finish,
            "miles": round(stage.length / UNITS_PER_MILE, 3),
            "net_heading_deg": round(pts[-1].heading_deg, 2) if pts else 0.0,
            "sim_net_heading_deg": round(pts[-1].sim_heading * 360 / SIM_HEADING_UNITS, 2) if pts else 0.0,
            "bounds": ({"min_x": min(xs), "max_x": max(xs), "min_z": min(zs), "max_z": max(zs)} if pts else None),
        },
        "units": {
            "x": xs, "z": zs,
            "heading_deg": [round(p.heading_deg, 4) for p in pts],
            "sim_heading": [p.sim_heading for p in pts],
            "byte": [p.byte for p in pts],
            "rec": [p.rec for p in pts],
            "wide": [int(p.wide) for p in pts],
            "flags": [p.flags for p in pts],
            "curve": [p.curve for p in pts],
            "pitch": [p.pitch for p in pts],
            "obj": [p.obj for p in pts],
            "slope_deg": [round(p.slope_deg, 4) for p in pts],
            "elevation_ft": [round(p.elevation, 2) for p in pts],
        },
        "regions": {name: regions(pts, bit) for bit, name in FLAG_NAMES.items()},
        "objects": roadside_objects(stage, sgn, pts),
        "traffic": traffic_positions(stage),
        "zones": [{"start_unit": z.start_unit, "end_unit": z.end_unit, "a": z.a, "b": z.b} for z in stage.zones],
        "finish": {"unit": stage.finish,
                   "x": xs[stage.finish] if 0 <= stage.finish < len(xs) else None,
                   "z": zs[stage.finish] if 0 <= stage.finish < len(zs) else None},
    }


# ---------------------------------------------------------------------------------------------- render
def _load_font(size: int):
    for name in ("arial.ttf", "segoeui.ttf", "DejaVuSans.ttf", "C:/Windows/Fonts/arial.ttf"):
        try:
            return ImageFont.truetype(name, size), True
        except OSError:
            continue
    return ImageFont.load_default(), False


def _fold(text: str, unicode_ok: bool) -> str:
    if unicode_ok:
        return text
    t = text.replace("ł", "l").replace("Ł", "L")
    return unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode("ascii")


COL_ROAD = (60, 60, 60)
COL_WIDE = (40, 110, 200)
COL_TUNNEL = (130, 60, 170)
COL_DROPOFF = (220, 120, 30)
COL_CLIFF = (140, 95, 60)


def render_topview(stage: Stage, sgn=None, size: tuple[int, int] = (1000, 800), title: str | None = None,
                   deg_per_curve: float = DEG_PER_CURVE, profile: bool = True) -> Image.Image:
    """Top-view stage map with markers (start, finish, station, police, billboards, traffic, special sections)
    and an elevation profile strip (approximation) at the bottom."""
    W, H = size
    PH = 170 if profile else 0
    img = Image.new("RGB", (W, H + PH), (250, 250, 244))
    dr = ImageDraw.Draw(img)
    font, uni = _load_font(13)
    small, _ = _load_font(11)
    pts = walk(stage, deg_per_curve)
    if not pts:
        dr.text((10, 10), tr("pusty strumień", "empty stream"), fill=(0, 0, 0), font=font)
        return img
    xs = [0.0] + [p.x for p in pts]
    zs = [0.0] + [p.z for p in pts]
    minx, maxx, minz, maxz = min(xs), max(xs), min(zs), max(zs)
    top, pad = 64, 60
    sc = min((W - 2 * pad) / max(1.0, maxx - minx), (H - top - pad) / max(1.0, maxz - minz))
    ox = pad + ((W - 2 * pad) - (maxx - minx) * sc) / 2 - minx * sc
    oy = top + ((H - top - pad) - (maxz - minz) * sc) / 2 + maxz * sc

    def P(i: int) -> tuple[float, float]:       # i = index into xs/zs (0 = start before unit 0)
        return ox + xs[i] * sc, oy - zs[i] * sc

    def side_pt(u: int, lateral: float, min_px: float = 7) -> tuple[float, float]:
        """Point offset sideways from the centerline at unit u (in pixels, as the road is too narrow at map scale)."""
        u = max(0, min(u, len(pts) - 1))
        a = math.radians(pts[u].heading_deg)
        cx, cy = P(u + 1)
        d = 0 if lateral == 0 else math.copysign(max(min_px, abs(lateral) / LATERAL_PER_UNIT * UNIT_FT * sc), lateral)
        return cx + math.cos(a) * d, cy + math.sin(a) * d

    # road
    for i, p in enumerate(pts):
        col = COL_ROAD
        w = 2
        if p.wide:
            col, w = COL_WIDE, 4
        if p.flags & (FLAG_LEFT_CLIFF | FLAG_RIGHT_CLIFF):
            col = COL_CLIFF
        if p.flags & (FLAG_LEFT_DROPOFF | FLAG_RIGHT_DROPOFF):
            col = COL_DROPOFF
        if p.flags & FLAG_TUNNEL:
            col, w = COL_TUNNEL, 5
        dr.line([P(i), P(i + 1)], fill=col, width=w)
    # barriers - thin line at the side
    for p in pts:
        if p.flags & (FLAG_LEFT_BARRIER | FLAG_RIGHT_BARRIER) and p.unit % 3 == 0:
            for bit, lat in ((FLAG_LEFT_BARRIER, -1), (FLAG_RIGHT_BARRIER, 1)):
                if p.flags & bit:
                    x, y = side_pt(p.unit, lat * 600, 5)
                    dr.point((x, y), fill=(120, 120, 120))
    # right ground zones
    for z in stage.zones:
        for u in range(max(0, z.start_unit), min(len(pts), z.end_unit), 4):
            x, y = side_pt(u, 900, 9)
            dr.point((x, y), fill=(30, 140, 200))
    # traffic
    for t in traffic_positions(stage):
        x, y = side_pt(t["unit"], t["lateral"], 5)
        c = (200, 40, 40) if t["lane"] == "left" else (40, 160, 60)
        dr.rectangle([x - 2, y - 2, x + 2, y + 2], fill=c)
    # objects
    labelled = 0
    for o in roadside_objects(stage, sgn, pts):
        u, k = o["unit"], o["kind"]
        if u >= len(pts):
            continue
        if k == "gas_zone":
            x, y = side_pt(u, 900, 14)
            dr.rectangle([x - 6, y - 6, x + 6, y + 6], outline=(0, 150, 0), width=2)
            dr.text((x + 9, y - 7), "GAS", fill=(0, 120, 0), font=small)
        elif k == "stage_end":
            x, y = side_pt(u, 0)
            dr.ellipse([x - 3, y - 3, x + 3, y + 3], outline=(0, 120, 0), width=2)
        elif k == "parked_cop":
            x, y = side_pt(min(o["target_unit"], len(pts) - 1), 700, 10)
            dr.ellipse([x - 5, y - 5, x + 5, y + 5], fill=(30, 30, 220))
        elif k == "roadblock":
            x, y = side_pt(min(o["target_unit"], len(pts) - 1), 0)
            dr.ellipse([x - 5, y - 5, x + 5, y + 5], fill=(220, 30, 30))
        elif k == "obstacle":
            x, y = side_pt(u, o["lateral"], 3)
            dr.line([x - 3, y - 3, x + 3, y + 3], fill=(200, 0, 0), width=2)
            dr.line([x - 3, y + 3, x + 3, y - 3], fill=(200, 0, 0), width=2)
        elif k == "road_sign":
            for s in (-1, 1):
                x, y = side_pt(u, s * o["lateral"], 6)
                dr.rectangle([x - 2, y - 2, x + 2, y + 2], fill=(230, 180, 0))
        elif k in ("placed", "scenery"):
            x, y = side_pt(u, o["lateral"], 10)
            if o.get("text"):
                dr.rectangle([x - 3, y - 3, x + 3, y + 3], fill=(150, 40, 40))
                label = o["text"].replace("\n", " ").strip()
                label = " ".join(label.split())[:22]
                dr.text((x + 5, y - 6), _fold(label, uni), fill=(150, 40, 40), font=small)
                labelled += 1
            else:
                dr.ellipse([x - 2, y - 2, x + 2, y + 2], fill=(90, 140, 60))
    # start and finish
    sx, sy = P(0)
    dr.ellipse([sx - 7, sy - 7, sx + 7, sy + 7], fill=(0, 0, 0))
    dr.text((sx + 10, sy + 2), "START", fill=(0, 0, 0), font=font)
    if 0 <= stage.finish < len(pts):
        a = math.radians(pts[stage.finish].heading_deg)
        fx, fy = P(stage.finish + 1)
        dx, dy = math.cos(a) * 12, math.sin(a) * 12
        dr.line([fx - dx, fy - dy, fx + dx, fy + dy], fill=(0, 0, 0), width=4)
        dr.text((fx + 12, fy + 4), _fold(tr("META %d", "FINISH %d") % stage.finish, uni), fill=(0, 0, 0), font=font)
    ex, ey = P(len(pts))
    dr.rectangle([ex - 3, ey - 3, ex + 3, ey + 3], outline=(0, 0, 0))
    # header and scale
    head = title or stage.scenery_name
    dr.text((10, 6), _fold(tr("%s   archiwum %s   %d jedn. (%.2f mi), meta %d, kierunek netto %+.0f deg",
                              "%s   archive %s   %d units (%.2f mi), finish %d, net heading %+.0f deg") % (
        head, stage.scenery_name, stage.length, stage.length / UNITS_PER_MILE, stage.finish,
        pts[-1].heading_deg), uni), fill=(0, 0, 0), font=font)
    dr.text((10, 24), _fold(tr("droga: szara zwykła, niebieska szeroka, fioletowa tunel, pomarańczowa urwisko, "
                               "brązowa ściana skalna; kropki z boku: bariera (szare), strefa prawego terenu (niebieskie)",
                               "road: grey normal, blue wide, purple tunnel, orange drop-off, brown rock wall; "
                               "side dots: barrier (grey), right ground zone (blue)"), uni),
            fill=(80, 80, 80), font=small)
    dr.text((10, 38), _fold(tr("GAS stacja, niebieska kropka radar, czerwona blokada, x przeszkoda, żółte znaki, "
                               "czerwony tekst billboard, kwadraciki ruch (czerwone naprzeciw, zielone ten sam kierunek)",
                               "GAS station, blue dot radar, red roadblock, x obstacle, yellow signs, red text billboard, "
                               "small squares traffic (red oncoming, green same direction)"), uni),
            fill=(80, 80, 80), font=small)
    mile_px = 5280 * sc
    bar = 1.0
    while mile_px * bar > W / 3:
        bar /= 2
    while mile_px * bar < 40:
        bar *= 2
    y0 = H - 18
    dr.line([10, y0, 10 + mile_px * bar, y0], fill=(0, 0, 0), width=2)
    dr.text((14 + mile_px * bar, y0 - 8), "%g mi" % bar, fill=(0, 0, 0), font=small)
    # profile
    if profile:
        t0 = H + 22
        mid = t0 + (PH - 40) / 2
        els = [p.elevation for p in pts]
        lo, hi = min(els + [0.0]), max(els + [0.0])
        span = max(50.0, hi - lo)
        n = len(pts)
        dr.line([30, H + 4, W - 30, H + 4], fill=(200, 200, 200))
        dr.text((30, H + 6), _fold(tr("profil wysokości (przybliżenie z pitch, %.0f ft rozpiętości); kreski: pitch; "
                                      "pionowe: zielona stacja, czarna meta",
                                      "elevation profile (approximated from pitch, %.0f ft span); ticks: pitch; "
                                      "verticals: green station, black finish") % (hi - lo), uni),
                fill=(0, 0, 0), font=small)
        def PX(u):
            return 30 + u * (W - 60) / max(1, n - 1)
        def PY(e):
            return t0 + (PH - 40) - (e - lo) / span * (PH - 50)
        for p in pts:
            if p.pitch:
                x = PX(p.unit)
                dr.line([x, mid, x, mid - p.pitch * 0.4], fill=(170, 210, 170))
        prev = None
        for p in pts:
            q = (PX(p.unit), PY(p.elevation))
            if prev:
                dr.line([prev, q], fill=(30, 120, 30), width=2)
            prev = q
        for o in roadside_objects(stage, None, pts):
            if o["kind"] == "gas_zone":
                x = PX(o["unit"])
                dr.line([x, t0, x, t0 + PH - 40], fill=(0, 160, 0))
        if 0 <= stage.finish < n:
            x = PX(stage.finish)
            dr.line([x, t0, x, t0 + PH - 40], fill=(0, 0, 0))
    return img
