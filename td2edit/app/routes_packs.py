# -----------------------------------------------------------------------
# Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""Pack API: cloning, zip export, install, uninstall, running in DOSBox.

Every operation that writes to the game directory first backs up the files it will overwrite or
delete (`CARS.DAT`/`SCENES.DAT` registries, files of the car/scenery being uninstalled).
"""
from __future__ import annotations

import re
import struct
import tempfile
import zipfile
from pathlib import Path

from fastapi import APIRouter, Body, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response

from td2edit import pack as pk
from td2edit.i18n import tr

from .project import EXPORT_DIR, ensure_not_original, local_path

# pack read errors (corrupt zip, pack.json, stage header) -> 400, not 500
_LOAD_ERRORS = (pk.PackError, zipfile.BadZipFile, ValueError, OSError, KeyError, TypeError, IndexError,
                struct.error)

router = APIRouter(prefix="/api")


def _kind(kind: str) -> str:
    if kind not in ("car", "scenery"):
        raise HTTPException(400, tr("rodzaj musi być 'car' albo 'scenery'", "kind must be 'car' or 'scenery'"))
    return kind


def _err(e: Exception):
    raise HTTPException(409 if isinstance(e, pk.PackError) else 400, str(e))


@router.get("/registry")
def registry(request: Request):
    game = request.app.state.project.require()
    cars = [{"code": c, "name": n, "missing": game.missing_files("car", c)} for c, n in game.cars()]
    scen = []
    for s, n, k in game.sceneries():
        scen.append({"code": s, "name": n, "stages": k, "archives": game.stage_archives(s, k),
                     "missing": game.missing_files("scenery", s)})
    return {"cars": cars, "sceneries": scen}


@router.post("/packs/clone")
def clone(request: Request, body: dict = Body(...)):
    proj = request.app.state.project
    game = proj.require_writable()
    kind = _kind(body.get("kind", ""))
    src, code, name = str(body.get("src", "")), str(body.get("code", "")), str(body.get("name", ""))
    bk = proj.backup(tr("klon %s %s -> %s", "clone %s %s -> %s") % (kind, src, code))
    bk.save(game.cars_dat if kind == "car" else game.scenes_dat)
    try:
        if kind == "car":
            written = pk.clone_car(game, src, code, name)
            amap = {}
        else:
            written, amap = pk.clone_scenery(game, src, code, name)
    except (pk.PackError, ValueError, FileNotFoundError) as e:
        _err(e)
    return {"ok": True, "written": [Path(p).name for p in written], "archives": amap, "backup": bk.info()}


def _zip_bytes(game, kind: str, code: str) -> tuple[bytes, str]:
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / ("%s.zip" % code.upper())
        try:
            pk.export_pack(game, kind, code, out)
        except (pk.PackError, ValueError, FileNotFoundError) as e:
            _err(e)
        return out.read_bytes(), out.name


@router.get("/packs/export/{kind}/{code}.zip")
def export_download(kind: str, code: str, request: Request):
    game = request.app.state.project.require()
    data, name = _zip_bytes(game, _kind(kind), code)
    return Response(data, media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="%s"' % name})


@router.post("/packs/export")
def export_to_disk(request: Request, body: dict = Body(...)):
    """Writes the zip to disk: `out` (a .zip file or a directory); default `<gra>/_td2edit_export/<KOD>.zip`
    (only in a working copy - nothing is written to the original). `out` must not lie in a game directory
    without a working-copy marker (409) nor be a UNC path (400)."""
    proj = request.app.state.project
    out = body.get("out")
    if out is not None and not isinstance(out, str):
        raise HTTPException(400, tr("out musi być ścieżką", "out must be a path"))
    game = proj.require() if out else proj.require_writable()
    kind, code = _kind(body.get("kind", "")), str(body.get("code", ""))
    if out:
        out = local_path(out)
        if out.suffix.lower() != ".zip":
            out = out / ("%s.zip" % code.upper())
        out = ensure_not_original(out)
    else:
        out = game.path / EXPORT_DIR / ("%s.zip" % code.upper())
    try:
        pk.export_pack(game, kind, code, out)
    except (pk.PackError, ValueError, FileNotFoundError, OSError) as e:
        _err(e)
    return {"ok": True, "path": str(out)}


def _install(proj, game, pack_obj: pk.Pack, overwrite: bool):
    probs = pack_obj.check()               # before the backup: pack with foreign files -> 409
    if probs:
        raise HTTPException(409, tr("paczka %s: %s", "pack %s: %s") % (pack_obj.code, "; ".join(probs)))
    bk = proj.backup(tr("instalacja paczki %s %s", "pack install %s %s") % (pack_obj.kind, pack_obj.code))
    bk.save(game.cars_dat if pack_obj.kind == "car" else game.scenes_dat)
    idx = {p.name.upper(): p for p in game.path.iterdir() if p.is_file()}
    bk.save(*(idx[n] for n in pack_obj.files if n in idx))
    try:
        written = pk.install_pack(pack_obj, game, overwrite=overwrite)
    except (pk.PackError, ValueError) as e:
        _err(e)
    return {"ok": True, "kind": pack_obj.kind, "code": pack_obj.code, "name": pack_obj.name,
            "written": [Path(p).name for p in written], "backup": bk.info()}


@router.post("/packs/install")
async def install(request: Request, file: UploadFile | None = File(None), path: str | None = Form(None),
                  overwrite: bool = Form(False)):
    """Installs a pack from an uploaded zip (`file`) or from a path on disk (`path`: zip or directory)."""
    proj = request.app.state.project
    game = proj.require_writable()
    try:
        if file is not None:
            data = await file.read()
            with tempfile.TemporaryDirectory() as d:
                zp = Path(d) / "pack.zip"
                zp.write_bytes(data)
                pack_obj = pk.load_pack(zp)
        elif path:
            pack_obj = pk.load_pack(local_path(path))
        else:
            raise HTTPException(400, tr("podaj plik zip albo ścieżkę paczki", "give a zip file or a pack path"))
    except _LOAD_ERRORS as e:
        raise HTTPException(400, tr("nie da się wczytać paczki: %s", "cannot read the pack: %s") % e)
    return _install(proj, game, pack_obj, overwrite)


@router.post("/packs/inspect")
async def inspect(file: UploadFile = File(...)):
    """Preview of a pack zip's contents before installing."""
    data = await file.read()
    try:
        with tempfile.TemporaryDirectory() as d:
            zp = Path(d) / "pack.zip"
            zp.write_bytes(data)
            p = pk.load_pack(zp)
        problems = p.check()
    except _LOAD_ERRORS as e:
        raise HTTPException(400, tr("nie da się wczytać paczki: %s", "cannot read the pack: %s") % e)
    return {"meta": p.meta(), "problems": problems}


@router.post("/packs/uninstall")
def uninstall(request: Request, body: dict = Body(...)):
    if body.get("confirm") is not True:
        raise HTTPException(400, tr("deinstalacja wymaga potwierdzenia (confirm: true)",
                                     "uninstalling needs confirmation (confirm: true)"))
    proj = request.app.state.project
    game = proj.require_writable()
    kind, code = _kind(body.get("kind", "")), str(body.get("code", ""))
    bk = proj.backup(tr("deinstalacja %s %s", "uninstall %s %s") % (kind, code))
    if kind == "car":
        bk.save(game.cars_dat, *game.car_files(code))
    else:
        e = game.scenery_entry(code)
        if e:
            bk.save(game.scenes_dat, *game.scenery_files(e[0], e[2], include_hisc=True))
    try:
        removed = pk.uninstall(game, kind, code)
    except (pk.PackError, ValueError) as e:
        _err(e)
    return {"ok": True, "removed": [Path(p).name for p in removed], "backup": bk.info()}


@router.post("/dosbox/launch")
def dosbox_launch(request: Request, body: dict = Body(default={})):
    from td2edit import dosbox
    game = request.app.state.project.require_writable()   # the game writes select.dat and *HISC.DAT
    exe = str(body.get("exe") or "TD2EGA")
    if not re.fullmatch(r"[A-Za-z0-9_]{1,8}", exe):
        raise HTTPException(400, tr("niepoprawna nazwa programu", "invalid program name"))
    if not Path(dosbox.DOSBOX).exists():
        raise HTTPException(500, tr("nie znaleziono DOSBox Staging: %s (zmienna DOSBOX)",
                                     "DOSBox Staging not found: %s (DOSBOX variable)") % dosbox.DOSBOX)
    try:
        vga = exe.upper() == "TD2VGA"                     # TD2VGA: VGA card, Sound Blaster and OPL
        proc = dosbox.launch(game.path, exe=exe, machine="vga" if vga else "ega", sound=True)
    except dosbox.DosboxError as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "pid": proc.pid}
