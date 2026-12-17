# -----------------------------------------------------------------------
# Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""Graphics API: list of `.PES`/`.PCS` archives, sprites as PNG and pixel JSON, pixel saving;
`.VSH` archives of a TD2VGA copy (`td2edit.vga.vshapes`) - preview only (list and PNG)."""
from __future__ import annotations

import re

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import Response

from td2edit.i18n import tr

from . import sprites_adapter as sa

router = APIRouter(prefix="/api")

_ARCH = re.compile(r"^[A-Za-z0-9_$~!#%&\-{}()@'`^]{1,8}\.(PES|PCS|VSH)$", re.I)


def _is_vsh(p) -> bool:
    return p.suffix.upper() == ".VSH"


def _owners(game) -> dict[str, tuple[str, str]]:
    """Archive file name -> (kind, owner code)."""
    own = {}
    for c, _ in game.cars():
        for p in game.car_files(c):
            own.setdefault(p.name.upper(), ("auto", c))
    for s, _, n in game.sceneries():
        for p in game.scenery_files(s, n):
            own.setdefault(p.name.upper(), ("sceneria", s))
    return own


@router.get("/palette/{kind}")
def get_palette(kind: str):
    if kind not in ("ega", "cga"):
        raise HTTPException(404, tr("paleta ega albo cga", "palette ega or cga"))
    return {"kind": kind, "colors": sa.palette(kind)}


@router.get("/archives")
def list_archives(request: Request):
    game = request.app.state.project.require()
    own = _owners(game)
    out = []
    for p in sorted(game.path.iterdir(), key=lambda x: x.name.upper()):
        if p.is_file() and p.suffix.upper() in (".PES", ".PCS", ".VSH"):
            vsh = _is_vsh(p)          # TD2VGA: owner as for the .PES of the same name
            kind, code = own.get((p.stem + ".PES").upper() if vsh else p.name.upper(), ("gra", ""))
            out.append({"file": p.name, "kind": "vga" if vsh else sa.kind_of(p), "owner_kind": kind, "owner": code,
                        "size": p.stat().st_size})
    return {"archives": out, "caps": sa.CAPS}


def _path(game, file: str):
    if not _ARCH.fullmatch(file):
        raise HTTPException(400, tr("niepoprawna nazwa archiwum %r", "invalid archive name %r") % file)
    p = game.find(file)
    if p is None:
        raise HTTPException(404, tr("brak archiwum %s", "missing archive %s") % file)
    return p


@router.get("/archive/{file}")
def archive_sprites(file: str, request: Request):
    game = request.app.state.project.require()
    p = _path(game, file)
    try:
        sprites = sa.list_vsh(p) if _is_vsh(p) else sa.list_sprites(p)
    except (ValueError, IndexError) as e:
        raise HTTPException(422, tr("nie da się odczytać archiwum %s: %s", "cannot read archive %s: %s") % (file, e))
    if _is_vsh(p):
        return {"file": p.name, "kind": "vga", "sprites": sprites, "caps": dict(sa.CAPS, can_write=False),
                "palette": sa.palette("ega"), "readonly": True}
    return {"file": p.name, "kind": sa.kind_of(p), "sprites": sprites, "caps": sa.CAPS,
            "palette": sa.palette(sa.kind_of(p))}


@router.get("/archive/{file}/sprite/{index}.png")
def sprite_png(file: str, index: int, request: Request, scale: int = 1, transparent: int = 0):
    game = request.app.state.project.require()
    p = _path(game, file)
    try:
        data = (sa.vsh_png if _is_vsh(p) else sa.sprite_png)(p, index, scale, bool(transparent))
    except IndexError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))
    return Response(data, media_type="image/png", headers={"Cache-Control": "no-store"})


@router.get("/archive/{file}/sprite/{index}")
def sprite_json(file: str, index: int, request: Request):
    game = request.app.state.project.require()
    p = _path(game, file)
    if _is_vsh(p):
        raise HTTPException(422, tr("archiwa .VSH (TD2VGA) są tylko do podglądu", ".VSH archives (TD2VGA) are preview only"))
    try:
        return sa.get_sprite(p, index)
    except IndexError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))


@router.put("/archive/{file}/sprite/{index}")
def sprite_save(file: str, index: int, request: Request, body: dict = Body(...)):
    """Saves sprite pixels to the archive (backup of the archive before overwriting)."""
    proj = request.app.state.project
    game = proj.require_writable()
    p = _path(game, file)
    if _is_vsh(p):
        raise HTTPException(422, tr("archiwa .VSH (TD2VGA) są tylko do podglądu", ".VSH archives (TD2VGA) are preview only"))
    if not sa.CAPS["can_write"]:
        raise HTTPException(501, tr("zapis sprite'ów niedostępny - brak modułów td2edit.fmt.archive/sprite",
                                     "saving sprites unavailable - no td2edit.fmt.archive/sprite modules"))
    try:
        w, h = int(body["width"]), int(body["height"])
        px = body["pixels"]
        flat = [v for row in px for v in row] if px and isinstance(px[0], list) else list(px)
        if len(flat) != w * h:
            raise ValueError(tr("pikseli jest %d zamiast %d", "%d pixels instead of %d") % (len(flat), w * h))
    except (KeyError, ValueError, TypeError) as e:
        raise HTTPException(400, tr("niepoprawne dane sprite'a: %s", "invalid sprite data: %s") % e)
    bk = proj.backup(tr("zapis sprite'a %d w %s", "sprite save %d in %s") % (index, p.name))
    bk.save(p)
    try:
        sa.save_sprite(p, index, w, h, flat)
    except IndexError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))
    return {"ok": True, "written": [p.name], "backup": bk.info()}
