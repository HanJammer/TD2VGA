# -----------------------------------------------------------------------
# Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""GUI project state: current game directory, backups before writing, protection of the original.

A game directory is a "working copy" when it has the `_td2edit.json` marker (created by "Create working copy"
or "Mark as working copy"). The server does not write to a directory without the marker (e.g. the original `TD2/`)
- it returns 409 asking for a working copy.

Every write goes through `Project.backup()`: before a file is overwritten or deleted, a copy goes
to `<gra>/_td2edit_backup/<timestamp>/` (one directory per operation, unique names).
"""
from __future__ import annotations

import json
import os
import shutil
import threading
from datetime import datetime
from pathlib import Path

from fastapi import HTTPException

from td2edit.i18n import tr
from td2edit.pack import GameDir

MARKER = "_td2edit.json"
BACKUP_DIR = "_td2edit_backup"
EXPORT_DIR = "_td2edit_export"


def _is_unc(text: str) -> bool:
    t = str(text).strip().replace("/", "\\")
    return t.startswith("\\\\") or os.path.normpath(t).replace("/", "\\").startswith("\\\\")


def reject_unc(path) -> None:
    """400 for a UNC network path (``\\\\server\\share``, ``//server``, ``\\\\?\\UNC\\...``)."""
    if _is_unc(str(path)):
        raise HTTPException(400, tr("ścieżki sieciowe (UNC) są niedozwolone: %s",
                                    "network (UNC) paths are not allowed: %s") % path)


def local_path(raw) -> Path:
    """Local path given by the user. UNC paths are rejected (400) on the text alone -
    before anything touches the disk or network - and once more after expanding ``~``."""
    if not isinstance(raw, (str, os.PathLike)) or not str(raw).strip():
        raise HTTPException(400, tr("podaj ścieżkę", "enter a path"))
    reject_unc(raw)
    p = Path(str(raw).strip()).expanduser()
    reject_unc(p)
    return p


def is_game_dir(d: Path) -> bool:
    return (d / "CARS.DAT").is_file() or (d / "cars.dat").is_file()


def ensure_not_original(out: Path) -> Path:
    """Write target outside a game directory without a working-copy marker (the original is not changed).
    Returns the resolved path (``resolve``); 409 when it lies in the original, 400 for an explicit UNC path.
    A network drive mapped to a letter (``resolve`` yields UNC) is allowed - the user chose it."""
    out = local_path(out)
    r = out.resolve()
    for d in [r, *r.parents]:
        try:
            if d.is_dir() and is_game_dir(d) and not (d / MARKER).is_file():
                raise HTTPException(409, tr("%s leży w katalogu gry %s, który nie jest kopią roboczą - "
                                            "wybierz inne miejsce",
                                            "%s lies in the game directory %s, which is not a working copy - "
                                            "choose another location") % (out, d))
        except OSError:
            continue
    return r


class Backup:
    """One write operation: copies files into a shared backup directory (created lazily)."""

    _lock = threading.Lock()

    def __init__(self, game_path: Path, label: str = ""):
        self.game_path = Path(game_path)
        self.label = label
        self.dir: Path | None = None
        self.files: list[str] = []

    def _ensure_dir(self) -> Path:
        if self.dir is None:
            root = self.game_path / BACKUP_DIR
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            with Backup._lock:
                root.mkdir(exist_ok=True)
                cand = root / stamp
                k = 1
                while cand.exists():
                    k += 1
                    cand = root / ("%s-%d" % (stamp, k))
                cand.mkdir()
            self.dir = cand
            if self.label:
                (cand / "_opis.txt").write_text(self.label + "\n", encoding="utf-8")
        return self.dir

    def save(self, *paths) -> None:
        """Copies existing files (paths or names relative to the game directory); skips missing ones."""
        for p in paths:
            p = Path(p)
            if not p.is_absolute():
                p = self.game_path / p
            if not p.is_file() or p.name in self.files:
                continue
            shutil.copy2(p, self._ensure_dir() / p.name)
            self.files.append(p.name)

    def info(self) -> dict | None:
        if self.dir is None:
            return None
        return {"dir": str(self.dir), "files": list(self.files)}


class Project:
    """Current game directory (or none). Kept in `app.state.project`."""

    def __init__(self, path=None, settings_path: Path | None = None):
        self.game: GameDir | None = None
        self.settings_path = Path(settings_path) if settings_path else None
        if path is None and self.settings_path and self.settings_path.exists():
            try:
                last = json.loads(self.settings_path.read_text(encoding="utf-8")).get("last_game")
                if last and Path(last).is_dir():
                    path = last
            except (OSError, ValueError):
                pass
        if path is not None:
            self.open(path)

    # ------------------------------------------------------------------ directory selection
    def open(self, path) -> GameDir:
        p = local_path(path)
        if not p.is_dir():
            raise HTTPException(404, tr("brak katalogu: %s", "directory not found: %s") % p)
        if not any(x.name.upper() == "CARS.DAT" for x in p.iterdir() if x.is_file()):
            raise HTTPException(400, tr("w katalogu %s nie ma CARS.DAT - to nie jest katalog Test Drive II",
                                        "%s has no CARS.DAT - this is not a Test Drive II directory") % p)
        self.game = GameDir(p.resolve())
        self._remember()
        return self.game

    def _remember(self) -> None:
        if self.game is not None:
            self.set_setting("last_game", str(self.game.path))

    # ------------------------------------------------------------------ settings (~/.td2edit/settings.json)
    def settings(self) -> dict:
        if not self.settings_path or not self.settings_path.exists():
            return {}
        try:
            d = json.loads(self.settings_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return d if isinstance(d, dict) else {}

    def set_setting(self, key: str, value) -> None:
        """Stores one key; the other keys of the settings file are kept."""
        if not self.settings_path:
            return
        d = self.settings()
        d[key] = value
        try:
            self.settings_path.parent.mkdir(parents=True, exist_ok=True)
            self.settings_path.write_text(json.dumps(d), encoding="utf-8")
        except OSError:
            pass

    def require(self) -> GameDir:
        if self.game is None:
            raise HTTPException(400, tr("nie wybrano katalogu gry", "no game directory selected"))
        return self.game

    @property
    def is_workcopy(self) -> bool:
        return self.game is not None and (self.game.path / MARKER).is_file()

    def require_writable(self) -> GameDir:
        g = self.require()
        if not self.is_workcopy:
            raise HTTPException(409, tr("katalog %s wygląda na oryginał gry - utwórz kopię roboczą "
                                        "albo oznacz go jako kopię roboczą",
                                        "%s looks like the original game - create a working copy "
                                        "or mark it as a working copy") % g.path)
        return g

    def mark_workcopy(self, source: str | None = None) -> None:
        g = self.require()
        data = {"format": "td2edit-workcopy", "created": datetime.now().isoformat(timespec="seconds")}
        if source:
            data["source"] = source
        (g.path / MARKER).write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")

    def make_workcopy(self, dest) -> GameDir:
        g = self.require()
        dest = local_path(dest)
        if dest.exists() and not dest.is_dir():
            raise HTTPException(400, tr("%s to plik, a nie katalog - podaj katalog kopii roboczej",
                                        "%s is a file, not a directory - enter a directory for the working copy") % dest)
        if dest.exists() and any(dest.iterdir()):
            raise HTTPException(409, tr("katalog docelowy %s istnieje i nie jest pusty",
                                        "target directory %s exists and is not empty") % dest)
        src = g.path.resolve()
        d = dest.resolve()
        if d == src or src in d.parents:
            raise HTTPException(400, tr("kopia nie może leżeć w katalogu gry", "the copy cannot be inside the game directory"))
        shutil.copytree(src, d, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns(BACKUP_DIR, EXPORT_DIR, MARKER))
        self.open(d)
        self.mark_workcopy(str(src))
        return self.game

    # ------------------------------------------------------------------ backups
    def backup(self, label: str = "") -> Backup:
        return Backup(self.require().path, label)

    def backups(self) -> list[dict]:
        g = self.require()
        root = g.path / BACKUP_DIR
        if not root.is_dir():
            return []
        out = []
        for d in sorted(root.iterdir(), reverse=True):
            if d.is_dir():
                desc = d / "_opis.txt"
                out.append({"name": d.name,
                            "label": desc.read_text(encoding="utf-8").strip() if desc.exists() else "",
                            "files": sorted(p.name for p in d.iterdir() if p.name != "_opis.txt")})
        return out

    def info(self) -> dict:
        if self.game is None:
            return {"path": None}
        g = self.game
        return {"path": str(g.path), "workcopy": self.is_workcopy,
                "vga": g.find("TD2VGA.EXE") is not None,      # TD2VGA copy (python -m td2edit.vga game)
                "suggested_copy": str(g.path.parent / (g.path.name + tr("_kopia", "_copy")))}
