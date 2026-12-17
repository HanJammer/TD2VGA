# -----------------------------------------------------------------------
# Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""Graphics slot descriptions: resource name in the archive -> role, size, direction, scale, mask pair.

Sources: ref/test-drive-2-sdl3/FORMATS.md ("Archive contents"), port/spec/scene_render.md section 3.5
(sprite handle tables and scale order) and section 4.8, game_flow.md; mask-image pairs are computed by
`find_mask_pairs` (letter case conventions differ between archives - we do not guess from names).

The archive kind follows from the file name (`archive_type`): ``<C>ST`` / ``DASH`` / ``REAR`` / ``ROAD``
(car with a code of <= 4 characters), ``<S>CAR1-3`` (traffic), ``<S>ICON``, ``ROAD``, ``COP``, screens
(``ENDGAME``, ``GAMEOPT``...), titles, and the rest is a stage object archive (``TDS2DEST``, ``EC_0``,
``CCCRED``...; the name is in the stage header ``<S>n.DAT``).

Opponent car on the road (``<C>ROAD``) - as in the game data (not "8 directions x 5 sizes"):
``rcr0-7`` rear (8 sizes, masks ``rc0M-7M``), ``rac0-7`` rear after a crash (variant during
``opp_crash_timer``, masks ``ra?M``), ``fcr0-4`` front in the mirror (5 sizes, the game uses 0-3),
``fac0-4`` front after a crash, ``brk0-7`` brake lights (XOR blit - outside the automatic series).
Traffic (``<S>CAR1-3``, ``COP``): ``fcr0-7`` front (oncoming), ``rcr0-7`` rear, 8 sizes.
Roadside objects: ``sm0? sm1? md0? md1? lg0? lg1? hg0?...hg9?`` - 16 types x 5 scales, the
uppercase/lowercase pair is the image and the mask.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path

from td2edit.fmt.sprite import Sprite, find_mask_pairs
from td2edit.i18n import tr

__all__ = ["Slot", "archive_type", "describe_archive", "series_members", "ARCHIVE_LABELS"]

class _TrLabels(Mapping):
    """Read-only mapping of keys to (Polish, English) pairs; lookups return the current-language text."""

    def __init__(self, pairs: dict[str, tuple[str, str]]):
        self._pairs = pairs

    def __getitem__(self, key: str) -> str:
        return tr(*self._pairs[key])

    def __iter__(self):
        return iter(self._pairs)

    def __len__(self) -> int:
        return len(self._pairs)


ARCHIVE_LABELS = _TrLabels({
    "car_st": ("salon auta (bok, animacje, karta danych)", "car showroom (side, animations, spec sheet)"),
    "car_dash": ("kokpit auta", "car cockpit"),
    "car_rear": ("tył auta (menu, rekordy)", "car rear (menu, records)"),
    "car_road": ("auto przeciwnika na drodze", "opponent car on the road"),
    "traffic": ("auta ruchu ulicznego", "traffic cars"),
    "icon": ("ikona scenerii", "scenery icon"),
    "road": ("wspólne obiekty drogi (znaki, stacja, koniec gry)", "shared road objects (signs, station, game over)"),
    "cop": ("policja", "police"),
    "screen": ("ekran gry", "game screen"),
    "title": ("ekran tytułowy / logo", "title screen / logo"),
    "scenery": ("obiekty etapu (pobocze, horyzont)", "stage objects (roadside, horizon)"),
})

_SCREENS = {"ENDGAME", "GAMEOPT", "GAMEDIFF", "GASSTUFF"}
_TITLES = {"TESTDRV2", "ACCOLADE", "DSITITLE"}
_CAR_SUFFIX = (("DASH", "car_dash"), ("REAR", "car_rear"), ("ROAD", "car_road"), ("ST", "car_st"))


def archive_type(archive: str) -> tuple[str, str]:
    """(kind, code) from the archive file name, e.g. ``F40ST.PES`` -> ("car_st", "F40")."""
    stem = Path(archive).stem.upper()
    if stem == "ROAD":
        return "road", ""
    if stem == "COP":
        return "cop", ""
    if stem in _SCREENS:
        return "screen", stem
    if stem in _TITLES:
        return "title", stem
    m = re.fullmatch(r"(.{1,4})CAR([123])", stem)
    if m:
        return "traffic", m.group(1)
    if stem.endswith("ICON") and 1 <= len(stem) - 4 <= 4:
        return "icon", stem[:-4]
    for suf, kind in _CAR_SUFFIX:
        if stem.endswith(suf) and 1 <= len(stem) - len(suf) <= 4:
            return kind, stem[:-len(suf)]
    return "scenery", stem


@dataclass
class Slot:
    """Description of one resource for the GUI and the generator."""
    archive: str
    name: str
    kind: str                       # "ega" | "cga"
    width: int
    height: int
    role: str                       # e.g. car_side, car_rear, scenery_object, mask, ...
    label: str                      # description in the current message language, e.g. "car side in the showroom"
    prompt_role: str | None = None  # prompt template key (generate.PROMPTS) or None
    direction: str | None = None    # "bok" (side) | "tyl" (rear) | "przod" (front), Polish | None
    group: str | None = None        # series (e.g. "rcr#", "hg9#"), # = scale number
    scale: int | None = None        # 0 = smallest / farthest
    scales: int | None = None       # number of scales in the series
    mask: str | None = None         # name of this image's mask
    mask_of: str | None = None      # if this is a mask - name of the image
    auto_series: bool = False       # the series can be made from one image (rescale_series)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def size_label(self) -> str:
        return "%dx%d" % (self.width, self.height)

    def title(self) -> str:
        """Full description: "car side in showroom 264x59", "roadside object (hg9), scale 3 of 5 - 64x88"."""
        t = self.label
        if self.scale is not None and self.scales:
            t += tr(", skala %d z %d", ", scale %d of %d") % (self.scale + 1, self.scales)
        return "%s %s" % (t, self.size_label)


# (name pattern, role, (Polish, English) description, direction, prompt role, automatic series)
# The description may use {n} (digit/letter from the name). The direction stays Polish (a value, not a label).
_R = tuple[str, str, tuple[str, str], str | None, str | None, bool]

_RULES: dict[str, list[_R]] = {
    "car_st": [
        (r"carS", "car_side", ("bok auta w salonie", "car side in the showroom"), "bok", "car_side", False),
        (r"carM", "mask", ("maska boku auta (bez rozpoznanej pary)",
                           "car side mask (no recognised pair)"), "bok", None, False),
        (r"wnd(\w)", "showroom_anim", ("animacja szyby w salonie, klatka {n}",
                                       "showroom window animation, frame {n}"), "bok", None, False),
        (r"fac(\w)", "showroom_anim", ("animacja okna z kierowcą w salonie, klatka {n}",
                                       "showroom window-with-driver animation, frame {n}"), "bok",
         None, False),
        (r"frm(\w)", "wheel", ("przednie koło (obrót), klatka {n}",
                               "front wheel (rotation), frame {n}"), "bok", "wheel", False),
        (r"rrm(\w)", "wheel", ("tylne koło (obrót), klatka {n}",
                               "rear wheel (rotation), frame {n}"), "bok", "wheel", False),
        (r"logo", "logo", ("logo marki", "make logo"), None, "logo", False),
        (r"stat", "spec_sheet", ("karta danych auta", "car spec sheet"), None, None, False),
    ],
    "car_dash": [
        (r"dash", "cockpit", ("deska rozdzielcza", "dashboard"), "przód", "cockpit", False),
        (r"roof", "cockpit", ("dach z licznikiem kilometrów",
                              "roof with the odometer"), "przód", None, False),
        (r"inst", "cockpit", ("zegary", "gauges"), "przód", None, False),
        (r"whl(\w)", "cockpit", ("kierownica, pozycja {n}",
                                 "steering wheel, position {n}"), "przód", None, False),
        (r"gbo(\w)|gbox", "cockpit", ("skrzynia biegów (kulisa)",
                                      "gearbox (shift gate)"), "przód", None, False),
        (r"gnob", "cockpit", ("gałka zmiany biegów", "gear knob"), "przód", None, False),
        (r"mirr", "cockpit", ("lusterko wsteczne", "rear-view mirror"), "przód", None, False),
        (r"hdcr", "hood", ("maska auta widziana z kabiny",
                           "car hood seen from the cockpit"), "przód", "hood", False),
        (r"rad(\w)", "cockpit", ("lampki antyradaru ({n})",
                                 "radar detector lights ({n})"), None, None, False),
        (r"dgt(\w)", "digit", ("cyfra {n}", "digit {n}"), None, None, False),
        (r"(spdo|tach|time|dot_|dota|dot|inl\w)", "cockpit", ("element kokpitu ({n})",
                                                              "cockpit element ({n})"), None, None,
         False),
    ],
    "car_rear": [
        (r"logL", "car_rear", ("tył auta, duży (menu, rekordy)",
                               "car rear, large (menu, records)"), "tył", "car_rear", False),
        (r"logS", "car_rear", ("tył auta, mały", "car rear, small"), "tył", "car_rear", False),
    ],
    "car_road": [
        (r"rcr(\d)", "car_rear", ("przeciwnik od tyłu", "opponent from behind"), "tył", "car_rear", True),
        (r"rac(\d)", "car_rear_crash", ("przeciwnik od tyłu po kraksie",
                                        "opponent from behind after a crash"), "tył", "car_rear_crash",
         True),
        (r"fcr(\d)", "car_front", ("przeciwnik od przodu (lusterko)",
                                   "opponent from the front (mirror)"), "przód", "car_front", True),
        (r"fac(\d)", "car_front_crash", ("przeciwnik od przodu po kraksie (lusterko)",
                                         "opponent from the front after a crash (mirror)"), "przód",
         "car_front_crash", True),
        (r"brk(\d)", "brake_lights", ("światła stopu (XOR)", "brake lights (XOR)"), "tył", None, False),
    ],
    "traffic": [
        (r"fcr(\d)", "car_front", ("auto ruchu z naprzeciwka (przód)",
                                   "oncoming traffic car (front)"), "przód", "traffic_front",
         True),
        (r"rcr(\d)", "car_rear", ("auto ruchu z przodu (tył)",
                                  "traffic car ahead (rear)"), "tył", "traffic_rear", True),
    ],
    "cop": [
        (r"fcr(\d)", "car_front", ("policja od przodu",
                                   "police from the front"), "przód", "police_front", True),
        (r"rcr(\d)", "car_rear", ("policja od tyłu", "police from behind"), "tył", "police_rear", True),
        (r"CLR(\d)", "light_bar", ("koguty (XOR)", "light bar (XOR)"), None, None, False),
        (r"brk(\d)", "brake_lights", ("światła stopu policji (XOR)",
                                      "police brake lights (XOR)"), "tył", None, False),
        (r"CP(\d\w)", "police_parked", ("policja przy drodze, klatka {n}",
                                        "police by the road, frame {n}"), "bok", None, False),
    ],
    "icon": [
        (r"picl", "icon", ("ikona scenerii, duża (wybór scenerii)",
                           "scenery icon, large (scenery selection)"), None, "scenery_icon", False),
        (r"pics", "icon", ("ikona scenerii, mała", "scenery icon, small"), None, "scenery_icon", False),
    ],
    "scenery": [
        (r"(sm|md|lg|hg)(\d)(\d)", "scenery_object", ("obiekt pobocza {n}", "roadside object {n}"), None,
         "scenery_object", True),
        (r"mtn(\d)", "horizon", ("góry na horyzoncie, część {n}",
                                 "mountains on the horizon, part {n}"), None, "horizon", False),
        (r"rmt(\d)", "horizon", ("góry w lusterku, część {n}",
                                 "mountains in the mirror, part {n}"), None, "horizon", False),
        (r"clo(\d)", "clouds", ("chmury, część {n}", "clouds, part {n}"), None, "clouds", False),
        (r"rcf(\w)", "cliff", ("klif po prawej ({n})", "cliff on the right ({n})"), None, None, False),
        (r"lcf(\w)", "cliff", ("klif po lewej ({n})", "cliff on the left ({n})"), None, None, False),
        (r"rck(\w)", "cliff_deco", ("skały przy klifie ({n})",
                                    "rocks by the cliff ({n})"), None, None, False),
        (r"wed(\w)", "cliff_deco", ("dekoracja klifu ({n})", "cliff decoration ({n})"), None, None, False),
        (r"lin(\w)", "cliff_deco", ("linia przy klifie ({n})", "line by the cliff ({n})"), None, None, False),
        (r"!PAT", "pattern", ("wzór wypełnienia", "fill pattern"), None, None, False),
    ],
    "road": [
        (r"pal(\d)", "road_object", ("słupek, rozmiar {n}", "post, size {n}"), None, None, False),
        (r"pol(\d)", "road_object", ("słupek (obraz), rozmiar {n}",
                                     "post (image), size {n}"), None, None, False),
        (r"(s[pa]|gs[na]|lt[na]|pl[es]|rt[na]|tw[ta])\w\w?", "sign", ("znak drogowy",
                                                                      "road sign"), None, None,
         False),
        (r"rck(\w)", "road_object", ("kamienie na drodze ({n})",
                                     "rocks on the road ({n})"), None, None, False),
        (r"tick", "road_object", ("znacznik (tick)", "marker (tick)"), None, None, False),
        (r"(gst|GST)(\d)", "gas_sign", ("znak stacji benzynowej, rozmiar {n}",
                                        "gas station sign, size {n}"), None, None, False),
        (r"(smk|SMK)(\d)", "smoke", ("dym, klatka {n}", "smoke, frame {n}"), None, None, False),
        (r"(govr|GOVR)", "game_over", ("napis GAME OVER", "GAME OVER caption"), None, None, False),
        (r"dgt(\d)", "digit", ("cyfra {n}", "digit {n}"), None, None, False),
        (r"(oil|gra|pot|pst)(\d)", "road_object", ("obiekt na drodze, rozmiar {n}",
                                                   "object on the road, size {n}"), None, None,
         False),
    ],
}

_SCN_TYPES = {"sm": ("mały", "small"), "md": ("średni", "medium"), "lg": ("duży", "large"), "hg": ("wysoki", "tall")}


def _match(kind: str, key: str):
    for pat, role, label, direction, prole, auto in _RULES.get(kind, []):
        m = re.fullmatch(pat, key, re.I if kind in ("scenery", "road") else 0)
        if m:
            n = next((g for g in reversed(m.groups()) if g), key) if m.groups() else key
            if kind == "scenery" and role == "scenery_object":
                t, typ = m.group(1).lower(), m.group(2)
                return (role, tr("obiekt pobocza %s%s (%s)",
                                 "roadside object %s%s (%s)") % (t, typ, tr(*_SCN_TYPES[t])),
                        direction, prole, auto)
            return role, tr(*label).format(n=n), direction, prole, auto
    return None


def _group(key: str) -> tuple[str, int] | None:
    """Series = name with the last digit replaced by '#': ``hg93`` -> (``hg9#``, 3), ``rc4M`` -> (``rc#M``, 4)."""
    digits = [i for i, c in enumerate(key) if c.isdigit()]
    if not digits:
        return None
    i = digits[-1]
    return key[:i] + "#" + key[i + 1:], int(key[i])


def describe_archive(sprites: Mapping[str, Sprite], archive: str) -> list[Slot]:
    """Slots of all sprites in the archive (name table order). Sets mask pairs."""
    kind_a, _code = archive_type(archive)
    pairs = find_mask_pairs(sprites)
    masks = {m: i for i, m in pairs.items()}
    keys = {n: n.rstrip("\0 ") for n in sprites}
    groups: dict[str, list[tuple[int, str]]] = {}
    for n in sprites:
        g = _group(keys[n])
        if g:
            groups.setdefault(g[0], []).append((g[1], n))
    out = []
    for n, s in sprites.items():
        key = keys[n]
        slot = Slot(archive=Path(archive).name, name=n, kind=s.kind, width=s.width,
                    height=s.height, role="other", label=tr("zasób %s", "resource %s") % key)
        if n in masks:
            img = masks[n]
            base = _match(kind_a, keys[img])
            slot.role, slot.mask_of = "mask", img
            slot.label = tr("maska dla %s", "mask for %s") % keys[img] + (" (%s)" % base[1] if base else "")
            slot.direction = base[2] if base else None
            slot.auto_series = bool(base and base[4])
        else:
            m = _match(kind_a, key)
            if m:
                slot.role, slot.label, slot.direction, slot.prompt_role, slot.auto_series = m
            elif kind_a in ("screen", "title"):
                slot.role = "screen_part"
                slot.label = tr("element ekranu %s (%s)", "screen element %s (%s)") % (Path(archive).stem.upper(), key)
            slot.mask = pairs.get(n)
        g = _group(key)
        if g and len(groups[g[0]]) > 1 and (slot.auto_series or slot.role in (
                "scenery_object", "car_rear", "car_front", "mask")):
            members = sorted(groups[g[0]])
            slot.group = g[0]
            slot.scale = [d for d, _ in members].index(g[1])
            slot.scales = len(members)
        if kind_a == "car_road" and slot.role == "car_front":
            slot.notes.append(tr("gra używa rozmiarów 0-3 (lusterko)", "the game uses sizes 0-3 (mirror)"))
        out.append(slot)
    return out


def series_members(slots: list[Slot], name: str) -> list[str]:
    """Names of the whole scale series for resource `name`: the group's images and their masks (for `rescale_series`).

    Empty list when the resource does not belong to a series that can be made from one image."""
    by = {s.name: s for s in slots}
    s = by.get(name)
    if s is None:
        return []
    if s.mask_of:
        s = by[s.mask_of]
    if not s.group or not s.auto_series:
        return []
    imgs = sorted((x for x in slots if x.group == s.group and x.mask_of is None),
                  key=lambda x: x.scale)
    out = []
    for x in imgs:
        out.append(x.name)
        if x.mask:
            out.append(x.mask)
    return out
