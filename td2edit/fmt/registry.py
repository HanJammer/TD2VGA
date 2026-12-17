# -----------------------------------------------------------------------
# Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""Game registries: CARS.DAT, SCENES.DAT, select.dat.

Source: ref/test-drive-2-sdl3/port/spec/game_flow.md section 4.4 (cars_load/scenes_load/select_load) and 5.1-5.3.

The game reads them in MS C text mode: ``fscanf("%s %s")`` (cars), ``fscanf("%s %s %d")``
(sceneries), ``fscanf("%d %d %d %s %s %s")`` (select.dat). Tokens are split by any whitespace,
``^Z`` (0x1A) is end of file, an empty code ends the list, and the loop reads at most 31 entries
(the 31st overwrites memory past the array - the registry accepts 30, package installation 29 by default,
because with 30 the game reads a byte past the array - ``SAFE_MAX_*``). Code <= 4 chars, name <= 18 chars
(``_`` is displayed as a space). The game installer writes ``"%s %s\\n"`` (in text mode
CR LF); the original files end with ``^Z``.

API: names are returned in "human" form (``_`` -> space); on write spaces go back to ``_``.
Codes are kept byte for byte (``ec_`` stays lowercase); comparisons are case-insensitive
(the game uses ``stricmp``).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from ..i18n import tr

__all__ = [
    "MAX_CARS", "MAX_SCENES", "SAFE_MAX_CARS", "SAFE_MAX_SCENES", "MAX_STAGES", "MAX_CODE", "MAX_NAME",
    "CAR_SUFFIXES", "SCENERY_SUFFIXES",
    "RegistryError", "validate_code", "validate_name", "name_to_field", "field_to_name",
    "parse_cars", "format_cars", "read_cars", "write_cars",
    "parse_scenes", "format_scenes", "read_scenes", "write_scenes",
    "Selection", "parse_select", "format_select", "read_select", "write_select",
]

MAX_CARS = 30          # the 31st entry overlaps DS:90A8 (cars) / DS:8A1C (sceneries); with exactly
                       # 30 the game loop checks code[0] already past the array (diff_easy / drive_of_type[0]),
                       # so 30 ends the list cleanly only if that byte = 0 (unverified; 29 is safe)
MAX_SCENES = 30
SAFE_MAX_CARS = 29     # default package installation limit: the 30th entry is uncertain (see above)
SAFE_MAX_SCENES = 29
MAX_STAGES = 10        # hisc.dat and scenery record arrays have 10 slots
MAX_CODE = 4           # char code[5]
MAX_NAME = 18          # field_to_name pads to 18 chars

# Longest suffixes appended to the code when building file names (DOS name <= 8 chars).
CAR_SUFFIXES = ("ST", "DASH", "REAR", "ROAD", ".BIN", "O.BIN", ".SS")
SCENERY_SUFFIXES = ("CAR1", "CAR2", "CAR3", "ICON", "HISC.DAT", ".FNT", "9.DAT", "9.SGN")

EOF_MARK = b"\x1a"
_CODE_RE = re.compile(r"^[A-Za-z0-9_]+$")


class RegistryError(ValueError):
    """Registry syntax or limit error."""


def _stem_len(suffix: str) -> int:
    return len(suffix.split(".")[0])


def validate_code(code: str, kind: str = "car") -> list[str]:
    """Returns the list of errors for a car code (``kind="car"``) or scenery code (``"scenery"``); empty = OK.

    Letters, digits and ``_`` are allowed (a safe subset of DOS 8.3 names). The code plus the longest
    file name suffix (``DASH``/``REAR``/``ROAD``, ``CAR1``/``ICON``/``HISC``) must fit
    in 8 chars - together with the ``char[5]`` buffer limit this gives <= 4 chars.
    """
    errs = []
    if kind not in ("car", "scenery"):
        raise ValueError(tr("kind musi być 'car' albo 'scenery'", "kind must be 'car' or 'scenery'"))
    if not code:
        return [tr("pusty kod", "empty code")]
    if not _CODE_RE.fullmatch(code):
        errs.append(tr("kod %r: dozwolone tylko litery, cyfry i _",
                       "code %r: only letters, digits and _ allowed") % code)
    if len(code) > MAX_CODE:
        errs.append(tr("kod %r: najwyżej %d znaki", "code %r: at most %d characters") % (code, MAX_CODE))
    sufs = CAR_SUFFIXES if kind == "car" else SCENERY_SUFFIXES
    longest = max(_stem_len(s) for s in sufs)
    if len(code) + longest > 8:
        errs.append(tr("kod %r: kod + sufiks (%d zn.) przekracza 8 znaków nazwy DOS",
                        "code %r: code + suffix (%d chars) exceeds the 8 characters of a DOS name") % (code, longest))
    return errs


def validate_name(name: str) -> list[str]:
    """Name in human form (spaces allowed). Returns a list of errors."""
    errs = []
    field = name_to_field(name)
    if not field:
        errs.append(tr("pusta nazwa", "empty name"))
    if len(field) > MAX_NAME:
        errs.append(tr("nazwa %r: najwyżej %d znaków", "name %r: at most %d characters") % (name, MAX_NAME))
    if any(not (0x21 <= ord(c) <= 0x7E) for c in field):
        errs.append(tr("nazwa %r: tylko drukowalne znaki ASCII (spacja zamienia się na _)",
                        "name %r: printable ASCII characters only (a space becomes _)") % name)
    return errs


def name_to_field(name: str) -> str:
    """As 0432:0006: strips trailing spaces, spaces -> ``_``."""
    return name.rstrip(" ").replace(" ", "_")


def field_to_name(field: str) -> str:
    """As the game's field_to_name: ``_`` -> space (without padding to 18)."""
    return field.replace("_", " ")


def _tokens(data: bytes) -> list[str]:
    text = data.split(EOF_MARK, 1)[0].decode("latin-1")
    return text.split()


def _check_entry(code: str, name: str, kind: str):
    errs = validate_code(code, kind) + validate_name(name)
    if errs:
        raise RegistryError("; ".join(errs))


def _check_unique(codes):
    seen = set()
    for c in codes:
        k = c.casefold()
        if k in seen:
            raise RegistryError(tr("powtórzony kod %r (gra porównuje bez wielkości liter)",
                                   "duplicate code %r (the game compares case-insensitively)") % c)
        seen.add(k)


# ---------------------------------------------------------------- CARS.DAT

def parse_cars(data: bytes) -> list[tuple[str, str]]:
    """Reads as cars_load: token pairs up to ``^Z``/end, at most 31 entries."""
    toks = _tokens(data)
    out = []
    i = 0
    while i < len(toks) and len(out) < MAX_CARS + 1:
        code = toks[i]
        name = toks[i + 1] if i + 1 < len(toks) else ""
        out.append((code, field_to_name(name)))
        i += 2
    return out


def format_cars(entries, check: bool = True) -> bytes:
    entries = [(c, n) for c, n in entries]
    if check:
        if len(entries) > MAX_CARS:
            raise RegistryError(tr("za dużo aut: %d > %d", "too many cars: %d > %d") % (len(entries), MAX_CARS))
        if not entries:
            raise RegistryError(tr("pusta lista aut - gra nie wystartuje", "empty car list - the game will not start"))
        for c, n in entries:
            _check_entry(c, n, "car")
        _check_unique(c for c, _ in entries)
    lines = "".join("%s %s\r\n" % (c, name_to_field(n)) for c, n in entries)
    return lines.encode("latin-1") + EOF_MARK


def read_cars(path) -> list[tuple[str, str]]:
    return parse_cars(Path(path).read_bytes())


def write_cars(path, entries, check: bool = True) -> None:
    Path(path).write_bytes(format_cars(entries, check))


# ---------------------------------------------------------------- SCENES.DAT

def parse_scenes(data: bytes) -> list[tuple[str, str, int]]:
    """Reads as scenes_load: triples ``code name stages``."""
    toks = _tokens(data)
    out = []
    i = 0
    while i < len(toks) and len(out) < MAX_SCENES + 1:
        code = toks[i]
        name = toks[i + 1] if i + 1 < len(toks) else ""
        try:
            stages = int(toks[i + 2]) if i + 2 < len(toks) else 0
        except ValueError as e:
            raise RegistryError(tr("SCENES.DAT: liczba etapów %r nie jest liczbą",
                                   "SCENES.DAT: stage count %r is not a number")
                                % toks[i + 2]) from e
        out.append((code, field_to_name(name), stages))
        i += 3
    return out


def format_scenes(entries, check: bool = True) -> bytes:
    entries = [(c, n, int(s)) for c, n, s in entries]
    if check:
        if len(entries) > MAX_SCENES:
            raise RegistryError(tr("za dużo scenerii: %d > %d",
                                   "too many sceneries: %d > %d") % (len(entries), MAX_SCENES))
        if not entries:
            raise RegistryError(tr("pusta lista scenerii - gra nie wystartuje",
                                   "empty scenery list - the game will not start"))
        for c, n, s in entries:
            _check_entry(c, n, "scenery")
            if not 1 <= s <= MAX_STAGES:
                raise RegistryError(tr("sceneria %r: liczba etapów %d poza 1..%d",
                                       "scenery %r: stage count %d outside 1..%d")
                                    % (c, s, MAX_STAGES))
        _check_unique(c for c, _, _ in entries)
    lines = "".join("%s %s %d\r\n" % (c, name_to_field(n), s) for c, n, s in entries)
    return lines.encode("latin-1") + EOF_MARK


def read_scenes(path) -> list[tuple[str, str, int]]:
    return parse_scenes(Path(path).read_bytes())


def write_scenes(path, entries, check: bool = True) -> None:
    Path(path).write_bytes(format_scenes(entries, check))


# ---------------------------------------------------------------- select.dat

@dataclass
class Selection:
    """select.dat: drives of the extra disks (0 = none) and the player's last selection."""
    car_drive: int = 0
    scenery_drive: int = 0
    play_drive: int = 0
    car: str = "F40"
    opponent: str = "P959"
    scenery: str = "TDS2"


def parse_select(data: bytes) -> Selection:
    toks = _tokens(data)
    if len(toks) < 6:
        return Selection()  # on a read error the game keeps its values - here the defaults
    return Selection(int(toks[0]), int(toks[1]), int(toks[2]), toks[3], toks[4], toks[5])


def format_select(sel: Selection) -> bytes:
    """As select_save: ``"%d %d %d %s %s %s"`` with no line ending and no ``^Z``."""
    return ("%d %d %d %s %s %s" % (sel.car_drive, sel.scenery_drive, sel.play_drive,
                                   sel.car, sel.opponent, sel.scenery)).encode("latin-1")


def read_select(path) -> Selection:
    p = Path(path)
    return parse_select(p.read_bytes()) if p.exists() else Selection()


def write_select(path, sel: Selection) -> None:
    Path(path).write_bytes(format_select(sel))
