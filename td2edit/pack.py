# -----------------------------------------------------------------------
# Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""Game directory, cloning cars and sceneries, packs (export/install/uninstall).

Which files the game loads (ref/test-drive-2-sdl3/port/spec/game_flow.md section 5.5, section 4.6, section 4.11):

Car ``C`` (names built by ``concat(code, sufiks)``, archives get ``.PES``/``.PCS``):
  ``C.BIN`` (stage), ``CO.BIN`` (stage, when C is the opponent), ``C.SS`` (showroom),
  archives ``CST`` (showroom, car selection, results), ``CDASH`` (cockpit), ``CREAR`` (menu, high scores),
  ``CROAD`` (opponent car on the road).
Scenery ``S`` with ``n`` stages:
  ``S<i>.DAT`` (i = 0..n-1, packed), ``S<i>.SGN`` (optional; when present, the game also reads
  ``S.FNT``), archives ``SCAR1``-``SCAR3`` and ``SICON`` plus the archive whose name is
  in the first 20 B of the unpacked ``S<i>.DAT`` (e.g. ``TDS20.DAT`` -> ``TDS2DEST``).
  ``S`` + ``hisc.dat`` is created by the game (high scores) - not part of the pack.

The game joins names case-insensitively (DOS); on disk and in packs we use uppercase.
Pack = files + ``pack.json`` (directory or zip).

Pack safety: a pack may contain only files of its own code (car: ``car_file_names``,
scenery: stage files, ``<S>.FNT``, archives ``<S>...`` and archives named in the stage headers)
and never base game files (``BASE_FILES``, programs). Installing never overwrites - even
with ``overwrite`` - base files or files of other registry entries. Installed files
are recorded in the manifest ``_td2edit_installed/<kind>_<KOD>.json``; uninstall removes only files
with the code prefix or listed in the manifest.
"""
from __future__ import annotations

import json
import os
import re
import struct
import zipfile
from dataclasses import dataclass
from pathlib import Path

from td2edit.fmt import dsi
from td2edit.fmt import registry as reg
from td2edit.i18n import tr

__all__ = [
    "PACK_FORMAT", "PACK_VERSION", "PackError", "GameDir", "Pack",
    "read_stage_archive_name", "set_stage_archive_name",
    "clone_car", "clone_scenery", "export_pack", "load_pack", "install_pack", "uninstall",
    "BASE_FILES", "INSTALLED_DIR", "is_base_file", "file_owners",
]

PACK_FORMAT = "td2edit-pack"
PACK_VERSION = 1
ARCHIVE_EXTS = (".PES", ".PCS")      # EGA/Tandy and CGA
CAR_ARCHIVES = ("ST", "DASH", "REAR", "ROAD")
CAR_RAW = (".BIN", "O.BIN", ".SS")
SCN_ARCHIVES = ("CAR1", "CAR2", "CAR3", "ICON")
NAME_FIELD = 20                      # archive name at the start of the unpacked <S>n.DAT
INSTALLED_DIR = "_td2edit_installed"  # install manifests (directory in the game directory)
# Original game files that belong to no car or scenery - a pack does not contain them,
# install does not overwrite them, uninstall does not remove them.
BASE_FILES = frozenset("""
    DUEL.EXE TD2EGA.EXE TD2CGA.EXE TD2TDY.EXE TD2EGA.PIF RUNME.BAT
    CARS.DAT SCENES.DAT SELECT.DAT DISKID.DAT SONGS.BIN VOICES.BIN
    ROAD.PES ROAD.PCS COP.PES COP.PCS ACCOLADE.PES ACCOLADE.PCS DSITITLE.PES DSITITLE.PCS
    ENDGAME.PES ENDGAME.PCS GAMEDIFF.PES GAMEDIFF.PCS GAMEOPT.PES GAMEOPT.PCS
    GASSTUFF.PES GASSTUFF.PCS TESTDRV2.PES TESTDRV2.PCS
    CHKLIST.CPS FIRM.BBS INFOFIRM README.1ST README.IBM README.NOW C-OF-E.TXT TDS2HISC.BAK
""".split())
PROGRAM_EXTS = (".EXE", ".COM", ".BAT", ".PIF", ".SYS")   # programs never in a pack
_STAGE_ERRORS = (ValueError, IndexError, struct.error)
_DOS_NAME = re.compile(r"^[A-Z0-9_$~!#%&\-{}()@'`^]{1,8}(\.[A-Z0-9_$~!#%&\-{}()@'`^]{1,3})?$")


class PackError(ValueError):
    """Pack error, code/file collision or game limit exceeded."""


def is_base_file(name: str) -> bool:
    """Base game file (program, registry, shared graphics) - untouchable for packs."""
    n = name.upper()
    return n in BASE_FILES or os.path.splitext(n)[1] in PROGRAM_EXTS


# ------------------------------------------------------------------ stage header

def read_stage_archive_name(raw: bytes) -> str:
    """Scenery archive name from the first 20 B of a stage (packed file or not)."""
    data = dsi.unpack(raw) if dsi.is_packed(raw) else raw
    return data[:NAME_FIELD].split(b"\0", 1)[0].decode("latin-1")


def set_stage_archive_name(raw: bytes, name: str, method: str = "rle") -> bytes:
    """Replaces the archive name in a stage: unpack, change 20 B, pack (``method``)."""
    nb = name.encode("latin-1")
    if not 1 <= len(nb) <= 8:
        raise PackError(tr("nazwa archiwum %r: 1..8 znaków (nazwa pliku DOS)",
                           "archive name %r: 1..8 characters (DOS file name)") % name)
    data = dsi.unpack(raw) if dsi.is_packed(raw) else raw
    new = nb.ljust(NAME_FIELD, b"\0") + data[NAME_FIELD:]
    return dsi.pack(new, method)


# ------------------------------------------------------------------ game directory

class GameDir:
    """Game directory (or a copy). File names resolved case-insensitively."""

    def __init__(self, path):
        self.path = Path(path)
        if not self.path.is_dir():
            raise FileNotFoundError(tr("brak katalogu gry: %s", "game directory not found: %s") % self.path)

    def __repr__(self):
        return "GameDir(%r)" % str(self.path)

    # -- files --
    def _index(self) -> dict[str, Path]:
        return {p.name.upper(): p for p in self.path.iterdir() if p.is_file()}

    def find(self, name: str) -> Path | None:
        """Path of the file with the given name (case-insensitive) or None."""
        return self._index().get(name.upper())

    def exists(self, name: str) -> bool:
        return self.find(name) is not None

    def read(self, name: str) -> bytes:
        p = self.find(name)
        if p is None:
            raise FileNotFoundError(tr("brak pliku %s w %s", "file %s missing in %s") % (name, self.path))
        return p.read_bytes()

    @property
    def cars_dat(self) -> Path:
        return self.find("CARS.DAT") or self.path / "CARS.DAT"

    @property
    def scenes_dat(self) -> Path:
        return self.find("SCENES.DAT") or self.path / "SCENES.DAT"

    @property
    def select_dat(self) -> Path:
        return self.find("SELECT.DAT") or self.path / "SELECT.DAT"

    # -- registries --
    def cars(self) -> list[tuple[str, str]]:
        return reg.read_cars(self.cars_dat)

    def sceneries(self) -> list[tuple[str, str, int]]:
        return reg.read_scenes(self.scenes_dat)

    def car_entry(self, code: str):
        for e in self.cars():
            if e[0].casefold() == code.casefold():
                return e
        return None

    def scenery_entry(self, code: str):
        for e in self.sceneries():
            if e[0].casefold() == code.casefold():
                return e
        return None

    # -- file sets --
    @staticmethod
    def car_file_names(code: str) -> list[str]:
        """Names of all car files the game may load (EGA and CGA)."""
        c = code.upper()
        names = [c + s for s in CAR_RAW]
        names += [c + a + e for a in CAR_ARCHIVES for e in ARCHIVE_EXTS]
        return names

    def car_files(self, code: str) -> list[Path]:
        """Existing car files (order as in ``car_file_names``)."""
        idx = self._index()
        return [idx[n] for n in self.car_file_names(code) if n in idx]

    def stage_count(self, code: str) -> int:
        """Number of stages from SCENES.DAT, and without an entry - the number of consecutive ``<S>n.DAT`` files."""
        e = self.scenery_entry(code)
        if e:
            return e[2]
        n = 0
        while n < reg.MAX_STAGES and self.exists("%s%d.DAT" % (code.upper(), n)):
            n += 1
        return n

    def stage_archives(self, code: str, stages: int | None = None) -> list[str]:
        """Scenery archive names from the stage headers (one per stage, may repeat)."""
        n = self.stage_count(code) if stages is None else stages
        out = []
        for i in range(n):
            p = self.find("%s%d.DAT" % (code.upper(), i))
            try:
                out.append(read_stage_archive_name(p.read_bytes()) if p else "")
            except _STAGE_ERRORS:
                out.append("")          # corrupt stage - no archive
        return out

    def scenery_file_names(self, code: str, stages: int | None = None,
                           include_hisc: bool = False) -> list[str]:
        """Names of scenery files the game may load (whether or not they exist)."""
        s = code.upper()
        n = self.stage_count(code) if stages is None else stages
        names = []
        for i in range(n):
            names += ["%s%d.DAT" % (s, i), "%s%d.SGN" % (s, i)]
        names.append(s + ".FNT")
        names += [s + a + e for a in SCN_ARCHIVES for e in ARCHIVE_EXTS]
        for arc in dict.fromkeys(self.stage_archives(code, n)):
            if arc:
                names += [arc.upper() + e for e in ARCHIVE_EXTS]
        if include_hisc:
            names.append(s + "HISC.DAT")
        return list(dict.fromkeys(names))

    def scenery_files(self, code: str, stages: int | None = None,
                      include_hisc: bool = False) -> list[Path]:
        idx = self._index()
        return [idx[n] for n in self.scenery_file_names(code, stages, include_hisc) if n in idx]

    def missing_files(self, kind: str, code: str) -> list[str]:
        """Files required by the EGA version that are missing (CGA ``.PCS`` - warning only)."""
        if kind == "car":
            c = code.upper()
            need = [c + s for s in CAR_RAW] + [c + a + ".PES" for a in CAR_ARCHIVES]
        else:
            s = code.upper()
            n = self.stage_count(code)
            need = ["%s%d.DAT" % (s, i) for i in range(n)]
            need += [s + a + ".PES" for a in SCN_ARCHIVES]
            need += [a.upper() + ".PES" for a in dict.fromkeys(self.stage_archives(code, n)) if a]
            if any(self.exists("%s%d.SGN" % (s, i)) for i in range(n)):
                need.append(s + ".FNT")
        return [x for x in need if not self.exists(x)]


# ------------------------------------------------------------------ pack in memory

@dataclass
class Pack:
    """Pack: metadata and files (uppercase name -> bytes)."""
    kind: str
    code: str
    name: str
    files: dict
    stages: int | None = None

    def meta(self) -> dict:
        d = {"format": PACK_FORMAT, "version": PACK_VERSION, "kind": self.kind,
             "code": self.code, "name": self.name, "files": sorted(self.files)}
        if self.kind == "scenery":
            d["stages"] = self.stages
        return d

    def allowed_files(self) -> tuple[set[str], list[str]]:
        """Names of files that may belong to this pack, and problems found while determining them
        (e.g. a corrupt stage header)."""
        c = self.code.upper()
        if self.kind == "car":
            return set(GameDir.car_file_names(c)), []
        probs = []
        n = self.stages if isinstance(self.stages, int) else 0
        allowed = {"%s%d.%s" % (c, i, e) for i in range(n) for e in ("DAT", "SGN")}
        allowed.add(c + ".FNT")
        allowed |= {c + a + e for a in SCN_ARCHIVES for e in ARCHIVE_EXTS}
        # other archives with the code prefix (e.g. CCCRED) - only .PES/.PCS
        allowed |= {f for f in self.files if f.startswith(c) and os.path.splitext(f)[1] in ARCHIVE_EXTS}
        for arc in self.stage_archives(probs):
            if arc:
                allowed |= {arc + e for e in ARCHIVE_EXTS}
        return allowed, probs

    def stage_archives(self, probs: list | None = None) -> list[str]:
        """Archives from the pack's stage headers (uppercase; "" for a missing/corrupt one)."""
        c = self.code.upper()
        out = []
        n = self.stages if isinstance(self.stages, int) else 0
        for i in range(min(n, reg.MAX_STAGES)):
            name = "%s%d.DAT" % (c, i)
            raw = self.files.get(name)
            arc = ""
            if raw is not None:
                try:
                    arc = read_stage_archive_name(raw).upper()
                except _STAGE_ERRORS as e:
                    if probs is not None:
                        probs.append(tr("etap %s uszkodzony: %s", "stage %s corrupt: %s") % (name, e))
                else:
                    if not _DOS_NAME.fullmatch(arc) or "." in arc:
                        if probs is not None:
                            probs.append(tr("etap %s: niepoprawna nazwa archiwum %r",
                                            "stage %s: invalid archive name %r") % (name, arc))
                        arc = ""
            out.append(arc)
        return out

    def check(self) -> list[str]:
        """Problems blocking installation (empty list = OK)."""
        p = []
        if self.kind not in ("car", "scenery"):
            return [tr("nieznany rodzaj paczki %r", "unknown pack kind %r") % self.kind]
        p += reg.validate_code(self.code, self.kind) + reg.validate_name(self.name)
        if p:
            return p
        for n in self.files:
            if not _DOS_NAME.fullmatch(n):
                p.append(tr("niepoprawna nazwa pliku DOS: %r", "invalid DOS file name: %r") % n)
        c = self.code.upper()
        if self.kind == "scenery" and (not isinstance(self.stages, int) or isinstance(self.stages, bool)
                                       or not 1 <= self.stages <= reg.MAX_STAGES):
            p.append(tr("liczba etapów %r poza 1..%d", "stage count %r outside 1..%d") % (self.stages, reg.MAX_STAGES))
            return p
        allowed, probs = self.allowed_files()
        p += probs
        for n in sorted(self.files):
            if is_base_file(n):
                p.append(tr("plik %s to plik bazowy gry - paczka nie może go zawierać",
                            "file %s is a base game file - a pack cannot contain it") % n)
            elif n not in allowed:
                owner = tr("auta", "car") if self.kind == "car" else tr("scenerii", "scenery")
                p.append(tr("plik %s nie należy do %s %s", "file %s does not belong to %s %s") % (n, owner, c))
        if self.kind == "car":
            need = [c + s for s in CAR_RAW] + [c + a + ".PES" for a in CAR_ARCHIVES]
        else:
            need = ["%s%d.DAT" % (c, i) for i in range(self.stages)]
            need += [c + a + ".PES" for a in SCN_ARCHIVES]
            need += [a + ".PES" for a in self.stage_archives() if a]
            if any("%s%d.SGN" % (c, i) in self.files for i in range(self.stages)):
                need.append(c + ".FNT")
        for n in dict.fromkeys(need):
            if n not in self.files:
                p.append(tr("brak pliku %s", "file %s missing") % n)
        return p


def _collect(game: GameDir, kind: str, code: str) -> Pack:
    if kind == "car":
        e = game.car_entry(code)
        if not e:
            raise PackError(tr("auta %r nie ma w CARS.DAT", "car %r is not in CARS.DAT") % code)
        files = {p.name.upper(): p.read_bytes() for p in game.car_files(e[0])}
        return Pack("car", e[0], e[1], files)
    if kind == "scenery":
        e = game.scenery_entry(code)
        if not e:
            raise PackError(tr("scenerii %r nie ma w SCENES.DAT", "scenery %r is not in SCENES.DAT") % code)
        files = {p.name.upper(): p.read_bytes() for p in game.scenery_files(e[0], e[2])}
        return Pack("scenery", e[0], e[1], files, e[2])
    raise PackError(tr("kind musi być 'car' albo 'scenery'", "kind must be 'car' or 'scenery'"))


def _rename(name: str, src: str, dst: str) -> str:
    if not name.upper().startswith(src.upper()):
        raise PackError(tr("plik %s nie zaczyna się od kodu %s",
                           "file %s does not start with the code %s") % (name, src))
    return dst.upper() + name[len(src):].upper()


def _check_new_entry(kind: str, code: str, name: str):
    errs = reg.validate_code(code, kind) + reg.validate_name(name)
    if errs:
        raise PackError("; ".join(errs))


# ------------------------------------------------------------------ cloning

def _is_game(dest) -> bool:
    if isinstance(dest, GameDir):
        return True
    p = Path(dest)
    return (p / "CARS.DAT").exists() or any(x.name.upper() == "CARS.DAT" for x in p.glob("*"))


def _deliver(pack: Pack, game: GameDir, dest, overwrite: bool) -> list[Path]:
    if dest is None:
        dest = game
    if _is_game(dest):
        g = dest if isinstance(dest, GameDir) else GameDir(dest)
        return _install(pack, g, overwrite)
    return _write_dir(pack, Path(dest), overwrite)


def clone_car(game, src_code: str, dst_code: str, dst_name: str, dest=None,
              overwrite: bool = False) -> list[Path]:
    """Clones car ``src_code`` as ``dst_code``/``dst_name``.

    ``dest``: None or a game directory (``GameDir``/path with CARS.DAT) - files go into the game
    and an entry is appended to CARS.DAT; another path - pack directory (files + ``pack.json``).
    Car files do not contain the code inside (verified on all 12 cars), so only the names
    change. Returns the written paths.
    """
    game = game if isinstance(game, GameDir) else GameDir(game)
    _check_new_entry("car", dst_code, dst_name)
    src = _collect(game, "car", src_code)
    files = {_rename(n, src.code, dst_code): b for n, b in src.files.items()}
    return _deliver(Pack("car", dst_code, dst_name, files), game, dest, overwrite)


def _fit_name(code: str, rest: str, taken: set[str]) -> str:
    """``code + rest`` truncated to 8 characters, unique in ``taken`` (case-insensitive)."""
    code = code.upper()
    room = 8 - len(code)
    cand = code + rest.upper()[:room]
    k = 0
    while cand in taken or not cand:
        k += 1
        tag = str(k)
        cand = code + rest.upper()[:max(room - len(tag), 0)] + tag
        if len(cand) > 8:
            raise PackError(tr("nie da się utworzyć unikalnej nazwy archiwum dla %s",
                               "cannot create a unique archive name for %s") % code)
    return cand


def clone_scenery(game, src_code: str, dst_code: str, dst_name: str, dest=None,
                  overwrite: bool = False, archive_map: dict | None = None):
    """Clones a scenery. Stage archives get names ``dst_code + rest`` (truncated to 8 chars,
    unique), the ``<S>n.DAT`` headers are rewritten (unpack, 20 B, ``dsi.pack(.., "rle")``).
    ``<S>hisc.dat`` is not copied. ``archive_map`` allows custom names (old -> new).

    Returns ``(written paths, archive map old -> new)``.
    """
    game = game if isinstance(game, GameDir) else GameDir(game)
    _check_new_entry("scenery", dst_code, dst_name)
    src = _collect(game, "scenery", src_code)
    S, D = src.code.upper(), dst_code.upper()
    archives = list(dict.fromkeys(a.upper() for a in game.stage_archives(src.code, src.stages) if a))
    fixed = {D + x for x in SCN_ARCHIVES}
    user = {k.upper(): v.upper() for k, v in (archive_map or {}).items()}
    taken = set(fixed) | set(user.values())
    amap = {}
    for a in archives:
        if a in user:
            new = user[a]
            if not _DOS_NAME.fullmatch(new):
                raise PackError(tr("niepoprawna nazwa archiwum %r", "invalid archive name %r") % new)
        else:
            rest = a[len(S):] if a.startswith(S) else a
            new = _fit_name(D, rest, taken)
        taken.add(new)
        amap[a] = new
    files = {}
    for n, b in src.files.items():
        stem, ext = os.path.splitext(n)
        if stem in amap and ext in ARCHIVE_EXTS:
            files[amap[stem] + ext] = b
            continue
        new = _rename(n, S, D)
        if re.fullmatch(re.escape(S) + r"\d\.DAT", n):
            old = read_stage_archive_name(b).upper()
            b = set_stage_archive_name(b, amap.get(old, old))
        files[new] = b
    pack = Pack("scenery", dst_code, dst_name, files, src.stages)
    return _deliver(pack, game, dest, overwrite), amap


# ------------------------------------------------------------------ packs: write/read

def _write_dir(pack: Pack, out: Path, overwrite: bool) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    written = []
    for n, b in sorted(pack.files.items()):
        p = out / n
        if p.exists() and not overwrite:
            raise PackError(tr("plik %s już istnieje", "file %s already exists") % p)
        p.write_bytes(b)
        written.append(p)
    mp = out / "pack.json"
    mp.write_text(json.dumps(pack.meta(), indent=1, ensure_ascii=False), encoding="utf-8")
    written.append(mp)
    return written


def export_pack(game, kind: str, code: str, out) -> Path:
    """Exports a car/scenery as a pack: ``out`` ending in ``.zip`` - zip, otherwise a directory."""
    game = game if isinstance(game, GameDir) else GameDir(game)
    pack = _collect(game, kind, code)
    out = Path(out)
    if out.suffix.lower() == ".zip":
        out.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("pack.json", json.dumps(pack.meta(), indent=1, ensure_ascii=False))
            for n, b in sorted(pack.files.items()):
                z.writestr(n, b)
    else:
        _write_dir(pack, out, overwrite=True)
    return out


def load_pack(src) -> Pack:
    """Loads a pack from a zip or directory. Takes only files listed in ``pack.json``
    (by name only, ignoring paths in the archive)."""
    src = Path(src)
    if src.is_dir():
        mp = src / "pack.json"
        if not mp.exists():
            raise PackError(tr("brak pack.json w %s", "no pack.json in %s") % src)
        meta = json.loads(mp.read_text(encoding="utf-8"))
        index = {p.name.upper(): p for p in src.iterdir() if p.is_file()}
        reader = lambda n: index[n].read_bytes() if n in index else None  # noqa: E731
    else:
        with zipfile.ZipFile(src) as z:
            blobs = {}
            meta = None
            for info in z.infolist():
                if info.is_dir():
                    continue
                base = info.filename.replace("\\", "/").rsplit("/", 1)[-1].upper()
                if base == "PACK.JSON":
                    meta = json.loads(z.read(info).decode("utf-8"))
                    continue
                if base in blobs:
                    raise PackError(tr("plik %s powtórzony w zipie", "file %s repeated in the zip") % base)
                blobs[base] = z.read(info)
        if meta is None:
            raise PackError(tr("brak pack.json w %s", "no pack.json in %s") % src)
        reader = blobs.get
    if not isinstance(meta, dict) or meta.get("format") != PACK_FORMAT:
        raise PackError(tr("to nie jest paczka %s", "not a %s pack") % PACK_FORMAT)
    if int(meta.get("version", 0)) > PACK_VERSION:
        raise PackError(tr("paczka w nowszej wersji formatu (%s)",
                           "pack in a newer format version (%s)") % meta.get("version"))
    for key in ("kind", "code", "name"):
        if not isinstance(meta.get(key), str):
            raise PackError(tr("pack.json: brak pola %r", "pack.json: field %r missing") % key)
    files = {}
    for n in meta.get("files", []):
        n = str(n).upper()
        if "/" in n or "\\" in n or n in (".", ".."):
            raise PackError(tr("niedozwolona nazwa pliku %r", "file name %r not allowed") % n)
        b = reader(n)
        if b is None:
            raise PackError(tr("brak pliku %s w paczce", "file %s missing in the pack") % n)
        files[n] = b
    return Pack(meta.get("kind"), meta.get("code"), meta.get("name"), files, meta.get("stages"))


def file_owners(game: GameDir, skip: tuple[str, str] | None = None) -> dict[str, str]:
    """File name (uppercase) -> description of the registry entry it belongs to ("auto F40",
    "sceneria TDS2" - Polish labels). ``skip=(kind, kod)`` skips one entry (e.g. the one being uninstalled)."""
    own: dict[str, str] = {}
    sk = (skip[0], skip[1].casefold()) if skip else None
    for c, _ in game.cars():
        if sk != ("car", c.casefold()):
            for n in game.car_file_names(c):
                own.setdefault(n, "auto %s" % c)
    for s, _, k in game.sceneries():
        if sk != ("scenery", s.casefold()):
            for n in game.scenery_file_names(s, k, include_hisc=True):
                own.setdefault(n, "sceneria %s" % s)
    return own


def _manifest_path(game: GameDir, kind: str, code: str) -> Path:
    return game.path / INSTALLED_DIR / ("%s_%s.json" % (kind, code.upper()))


def _read_manifest(game: GameDir, kind: str, code: str) -> set[str]:
    p = _manifest_path(game, kind, code)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return {str(n).upper() for n in data.get("files", []) if isinstance(n, str)}
    except (OSError, ValueError, AttributeError):
        return set()


def _write_manifest(game: GameDir, pack: Pack) -> None:
    p = _manifest_path(game, pack.kind, pack.code)
    p.parent.mkdir(exist_ok=True)
    p.write_text(json.dumps({"kind": pack.kind, "code": pack.code, "name": pack.name,
                             "files": sorted(pack.files)}, indent=1, ensure_ascii=False), encoding="utf-8")


def _install(pack: Pack, game: GameDir, overwrite: bool = False, limit: int | None = None) -> list[Path]:
    probs = pack.check()
    if probs:
        raise PackError(tr("paczka %s: %s", "pack %s: %s") % (pack.code, "; ".join(probs)))
    if pack.kind == "car":
        entries = game.cars()
        safe, hard, what = reg.SAFE_MAX_CARS, reg.MAX_CARS, tr("aut", "cars")
    else:
        entries = game.sceneries()
        safe, hard, what = reg.SAFE_MAX_SCENES, reg.MAX_SCENES, tr("scenerii", "sceneries")
    limit = safe if limit is None else min(int(limit), hard)
    if any(e[0].casefold() == pack.code.casefold() for e in entries):
        raise PackError(tr("kod %r jest już zajęty", "code %r is already taken") % pack.code)
    if len(entries) >= limit:
        msg = tr("limit gry: najwyżej %d %s", "game limit: at most %d %s") % (limit, what)
        if limit < hard:
            msg += tr(" (%d. wpis jest niepewny - gra może czytać pamięć za tablicą, %d. ją nadpisuje)",
                      " (entry %d is uncertain - the game may read memory past the array, entry %d overwrites it)") % (
                hard, hard + 1)
        raise PackError(msg)
    # all checks before the first write
    owners = file_owners(game)
    idx = game._index()
    mine = _read_manifest(game, pack.kind, pack.code)
    c = pack.code.upper()
    blocked, clash = [], []
    for n in sorted(pack.files):
        if is_base_file(n):
            blocked.append(tr("%s (plik bazowy gry)", "%s (base game file)") % n)
        elif n in owners:
            blocked.append(tr("%s (należy do: %s)", "%s (belongs to: %s)") % (n, owners[n]))
        elif n in idx:
            if n.startswith(c) or n in mine:
                clash.append(n)
            else:
                blocked.append(tr("%s (plik gry spoza paczki)", "%s (game file outside the pack)") % n)
    if blocked:
        raise PackError(tr("paczka %s nie może nadpisać plików: %s",
                           "pack %s cannot overwrite files: %s") % (pack.code, ", ".join(blocked)))
    if clash and not overwrite:
        raise PackError(tr("pliki już istnieją w katalogu gry: %s",
                           "files already exist in the game directory: %s") % " ".join(clash))
    written = []
    for n, b in sorted(pack.files.items()):
        p = idx.get(n, game.path / n)
        p.write_bytes(b)
        written.append(p)
    _write_manifest(game, pack)
    if pack.kind == "car":
        reg.write_cars(game.cars_dat, entries + [(pack.code, pack.name)], check=False)
    else:
        reg.write_scenes(game.scenes_dat, entries + [(pack.code, pack.name, pack.stages)], check=False)
    return written


def install_pack(src, game, overwrite: bool = False, limit: int | None = None) -> list[Path]:
    """Installs a pack (zip/directory/``Pack``) into the game: copies files, appends the registry entry
    and writes the install manifest. Refuses on a taken code, an exceeded limit
    (default 29 entries - ``reg.SAFE_MAX_*``; ``limit`` up to 30) or an existing file
    (``overwrite``). Never overwrites base game files or files of other registry entries."""
    game = game if isinstance(game, GameDir) else GameDir(game)
    pack = src if isinstance(src, Pack) else load_pack(src)
    return _install(pack, game, overwrite, limit)


def uninstall(game, kind: str, code: str, remove_hisc: bool = True) -> list[Path]:
    """Removes car/scenery files and the registry entry. Removes only files with the code prefix or
    recorded in the install manifest - never base game files or files that also belong to
    another entry (e.g. a shared scenery archive). Does not remove the last car/scenery (the game will not
    start without them). select.dat stays - the game falls back to the first entry by itself."""
    game = game if isinstance(game, GameDir) else GameDir(game)
    if kind == "car":
        entries = game.cars()
        mine = [e for e in entries if e[0].casefold() == code.casefold()]
        if not mine:
            raise PackError(tr("auta %r nie ma w CARS.DAT", "car %r is not in CARS.DAT") % code)
        targets = game.car_files(mine[0][0])
    elif kind == "scenery":
        entries = game.sceneries()
        mine = [e for e in entries if e[0].casefold() == code.casefold()]
        if not mine:
            raise PackError(tr("scenerii %r nie ma w SCENES.DAT", "scenery %r is not in SCENES.DAT") % code)
        targets = game.scenery_files(mine[0][0], mine[0][2], include_hisc=remove_hisc)
    else:
        raise PackError(tr("kind musi być 'car' albo 'scenery'", "kind must be 'car' or 'scenery'"))
    rest = [e for e in entries if e not in mine]
    if not rest:
        raise PackError(tr("nie można usunąć ostatniego wpisu - gra wymaga auta i scenerii",
                           "cannot remove the last entry - the game needs a car and a scenery"))
    own_code = mine[0][0]
    prefix = own_code.upper()
    manifest = _read_manifest(game, kind, own_code)
    others = file_owners(game, skip=(kind, own_code))
    idx = game._index()
    targets = list(dict.fromkeys(targets + [idx[n] for n in sorted(manifest) if n in idx]))
    removed = []
    for p in targets:
        n = p.name.upper()
        if is_base_file(n) or n in others:
            continue
        if not (n.startswith(prefix) or n in manifest):
            continue
        p.unlink()
        removed.append(p)
    if kind == "car":
        reg.write_cars(game.cars_dat, rest, check=False)
    else:
        reg.write_scenes(game.scenes_dat, rest, check=False)
    mp = _manifest_path(game, kind, own_code)
    if mp.exists():
        mp.unlink()
    return removed
