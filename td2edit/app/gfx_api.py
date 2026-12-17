# -----------------------------------------------------------------------
# Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""Graphics API for the GUI: importing an image into a slot, AI generation, writing to the archive, slot descriptions.

The router `router` (prefix ``/api/gfx``) is included by the server (`td2edit.app.server`) if the module exists.
Game directory: `request.app.state.project` (the server's `Project`: `.require()`, `.require_writable()`,
`.backup(label)`), and without it `request.app.state.game_dir` (e.g. in tests). Writes to the archive
always make a backup in ``<gra>/_td2edit_backup/<timestamp>/``.

Endpoints:

* ``GET  /api/gfx/slots?archive=F40ST.PES`` - description of all slots of an archive;
* ``GET  /api/gfx/backends`` - active AI backend (without keys);
* ``POST /api/gfx/import`` (multipart: ``file``, ``archive``, ``sprite``, ``dither``, ``fit``,
  ``bg_key``, ``colors``, ``series``, ``mix_penalty``) - preview and pixels, no write;
* ``POST /api/gfx/generate`` (JSON: ``archive``, ``sprite``, ``prompt``/``subject``, ``n``) -
  AI candidates (raw image + conversion result);
* ``POST /api/gfx/apply`` (JSON: ``archive``, ``sprites``: [{``name``, ``pixels``}], ``cga``) -
  write to the archive (optionally also a CGA version to the paired ``.PCS``).

Sprite in responses: ``name, kind, width, height, hot_x, hot_y, x, y, mask_of, pixels`` (rows of
palette indices), ``png`` (base64, mode P in the game palette) and for images with a mask ``preview``
(base64, composited as in the game on a blue background).
"""
from __future__ import annotations

import base64
import io
import shutil
from datetime import datetime
from pathlib import Path, PurePath

import numpy as np
from fastapi import APIRouter, Body, File, Form, HTTPException, Query, Request, UploadFile
from PIL import Image, UnidentifiedImageError

from td2edit.fmt.archive import Archive
from td2edit.fmt.sprite import Sprite, find_mask_pairs
from td2edit.gfx import convert as cv
from td2edit.gfx import generate as gen
from td2edit.gfx.slots import ARCHIVE_LABELS, archive_type, describe_archive, series_members
from td2edit.i18n import tr

router = APIRouter(prefix="/api/gfx", tags=["grafika"])

BACKUP_DIR = "_td2edit_backup"
MAX_UPLOAD = 25 * 1024 * 1024
MAX_CANDIDATES = 4


# -- game directory and backups -------------------------------------------------------------------

def get_game_dir(request: Request) -> Path:
    """Game directory: the server project (`app.state.project`) or `app.state.game_dir`."""
    proj = getattr(request.app.state, "project", None)
    if proj is not None:
        return Path(proj.require().path)
    gd = getattr(request.app.state, "game_dir", None)
    if not gd:
        raise HTTPException(400, tr("nie wybrano katalogu gry", "no game directory selected"))
    return Path(gd)


def _writable_game_dir(request: Request) -> Path:
    proj = getattr(request.app.state, "project", None)
    if proj is not None:
        return Path(proj.require_writable().path)
    return get_game_dir(request)


def _backup(request: Request, game: Path, label: str, files: list[Path]) -> dict | None:
    """Backs up files before writing: via `Project.backup`, and without a project - the same directory layout."""
    proj = getattr(request.app.state, "project", None)
    if proj is not None and hasattr(proj, "backup"):
        b = proj.backup(label)
        b.save(*files)
        return b.info()
    existing = [f for f in files if f.is_file()]
    if not existing:
        return None
    root = game / BACKUP_DIR
    root.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    d, k = root / stamp, 1
    while d.exists():
        k += 1
        d = root / ("%s-%d" % (stamp, k))
    d.mkdir()
    (d / "_opis.txt").write_text(label + "\n", encoding="utf-8")
    for f in existing:
        shutil.copy2(f, d / f.name)
    return {"dir": str(d), "files": [f.name for f in existing]}


def _resolve_archive(game: Path, rel: str) -> Path:
    """Path of a `.PES`/`.PCS` archive relative to the game directory (no escaping the directory);
    case-insensitive, as in DOS."""
    if not rel or not rel.strip():
        raise HTTPException(400, tr("podaj archiwum (np. F40ST.PES)", "give an archive (e.g. F40ST.PES)"))
    pp = PurePath(rel.replace("\\", "/"))
    if pp.is_absolute() or pp.drive or any(part in ("..", "") for part in pp.parts):
        raise HTTPException(400, tr("archiwum musi być ścieżką względną w katalogu gry",
                                     "the archive must be a path relative to the game directory"))
    if pp.suffix.upper() not in (".PES", ".PCS"):
        raise HTTPException(400, tr("archiwum grafiki ma rozszerzenie .PES albo .PCS",
                                     "a graphics archive has the extension .PES or .PCS"))
    p = game.joinpath(*pp.parts)
    if not p.is_file():
        parent = p.parent
        if parent.is_dir():
            for c in parent.iterdir():
                if c.name.upper() == p.name.upper() and c.is_file():
                    p = c
                    break
    if not p.is_file():
        raise HTTPException(404, tr("brak archiwum %s", "missing archive %s") % rel)
    try:
        p.resolve().relative_to(game.resolve())
    except ValueError:
        raise HTTPException(400, tr("archiwum poza katalogiem gry", "archive outside the game directory"))
    return p


def _kind(p: Path) -> str:
    return "cga" if p.suffix.upper() == ".PCS" else "ega"


def _load(p: Path) -> tuple[Archive, dict[str, Sprite]]:
    try:
        arc = Archive.read_file(p)
        kind = _kind(p)
        sprites = {n: Sprite.from_resource(n, d, kind) for n, d in arc.entries}
    except (ValueError, OSError) as e:
        raise HTTPException(422, tr("nie można wczytać %s: %s", "cannot read %s: %s") % (p.name, e))
    find_mask_pairs(sprites)
    return arc, sprites


def _name(sprites: dict[str, Sprite], name: str) -> str:
    """Resource name in the archive (compared as in the game: padded with spaces, NUL = space)."""
    key = (name or "").replace("\0", " ").rstrip()
    for n in sprites:
        if n.replace("\0", " ").rstrip() == key:
            return n
    raise HTTPException(404, tr("brak zasobu %r", "missing resource %r") % name)


# -- serialization --------------------------------------------------------------------------------

def _png(img: Image.Image) -> str:
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _sprite_json(s: Sprite, mask: Sprite | None = None) -> dict:
    out = {"name": s.name, "kind": s.kind, "width": s.width, "height": s.height,
           "hot_x": s.hot_x, "hot_y": s.hot_y, "x": s.x, "y": s.y, "mask_of": s.mask_of,
           "pixels": s.pixels.tolist(), "png": _png(s.to_image())}
    if mask is not None:
        out["mask"] = mask.name
        out["preview"] = _png(cv.composite(s, mask, background=(85, 85, 255)))
    return out


def _sprites_json(items: list[Sprite]) -> list[dict]:
    by = {s.name: s for s in items}
    masks = {s.mask_of: s for s in items if s.mask_of}
    return [_sprite_json(s, masks.get(s.name)) for s in by.values()]


def _parse_bg_key(v: str | None):
    if v is None:
        return None
    v = v.strip()
    if not v or v.lower() == "none":
        return None
    if v.lower() == "auto" or (v.startswith("#") and len(v) == 7):
        return v
    raise HTTPException(400, "bg_key: none | auto | #rrggbb")


def _check_opts(dither: str, fit: str, colors: str) -> None:
    if dither not in cv.DITHERS:
        raise HTTPException(400, "dither: %s" % "|".join(cv.DITHERS))
    if fit not in cv.FITS:
        raise HTTPException(400, "fit: %s" % "|".join(cv.FITS))
    if colors not in ("all", "layout"):
        raise HTTPException(400, "colors: all|layout")


def _convert(img, sprites: dict[str, Sprite], name: str, series: bool, archive: str,
             **kw) -> list[Sprite]:
    """Image -> slot sprite (with the paired mask) or a whole series of scales."""
    t = sprites[name]
    if t.mask_of:                       # a mask was selected - convert its image
        name, t = t.mask_of, sprites[t.mask_of]
    if series:
        slots = describe_archive(sprites, archive)
        names = series_members(slots, name)
        if names:
            return cv.rescale_series(img, [sprites[n] for n in names], **kw)
    mask_name = next((m for m, s in sprites.items() if s.mask_of == name), None)
    s, m = cv.convert_pair(img, t, sprites[mask_name] if mask_name else None, **kw)
    return [s] + ([m] if m is not None else [])


# -- endpoints ------------------------------------------------------------------------------------

@router.get("/slots")
def slots(request: Request, archive: str = Query(...)):
    game = get_game_dir(request)
    p = _resolve_archive(game, archive)
    _, sprites = _load(p)
    sl = describe_archive(sprites, p.name)
    typ, code = archive_type(p.name)
    items = []
    for s in sl:
        d = s.to_dict()
        d["title"] = s.title()
        d["series"] = series_members(sl, s.name)
        items.append(d)
    return {"archive": p.name, "type": typ, "type_label": ARCHIVE_LABELS.get(typ, typ),
            "code": code, "kind": _kind(p), "slots": items}


@router.get("/backends")
def backends(request: Request):
    be = _backend(request, None)
    return {"active": be.info(), "available": ["openai", "comfyui", "null"],
            "config": str(gen.config_path()), "prompt_roles": sorted(gen.PROMPTS)}


def _pick(sprites: dict[str, Sprite], arc: Archive, sprite: str | None, index) -> str:
    """Resource by position in the archive (`index`, as in the GUI) or by name."""
    if index is not None and str(index).strip() != "":
        try:
            i = int(index)
        except ValueError:
            raise HTTPException(400, tr("index musi być liczbą", "index must be a number"))
        if not 0 <= i < len(arc.entries):
            raise HTTPException(404, tr("brak zasobu o indeksie %d", "no resource with index %d") % i)
        name = arc.entries[i][0]
        if sprite and name.replace("\0", " ").rstrip() != sprite.replace("\0", " ").rstrip():
            raise HTTPException(409, tr("zasób %d to %r, nie %r", "resource %d is %r, not %r") % (i, name, sprite))
        return name
    if not sprite:
        raise HTTPException(400, tr("podaj sprite albo index", "give sprite or index"))
    return _name(sprites, sprite)


def _data_url(img: Image.Image) -> str:
    return "data:image/png;base64," + _png(img)


@router.post("/import")
async def import_image(request: Request, file: UploadFile = File(...), archive: str = Form(...),
                       sprite: str | None = Form(None), index: int | None = Form(None),
                       dither: str = Form("bayer"), fit: str = Form("contain"),
                       bg_key: str | None = Form(None), colors: str = Form("all"),
                       series: bool = Form(False), mix_penalty: float = Form(cv.MIX_PENALTY)):
    """Image -> slot pixels (no write). ``sprite`` = the selected resource (if it is a mask - the mask),
    ``sprites`` = everything produced (image + paired mask or a whole series of scales)."""
    _check_opts(dither, fit, colors)
    key = _parse_bg_key(bg_key)
    raw = await file.read(MAX_UPLOAD + 1)
    if len(raw) > MAX_UPLOAD:
        raise HTTPException(413, tr("plik większy niż %d MB", "file larger than %d MB") % (MAX_UPLOAD // 2 ** 20))
    try:
        img = cv.load_image(raw)
    except (UnidentifiedImageError, OSError, ValueError):
        raise HTTPException(400, tr("nie rozpoznano obrazu (PNG, JPEG, GIF, BMP, WebP...)",
                                     "image not recognized (PNG, JPEG, GIF, BMP, WebP...)"))
    game = get_game_dir(request)
    p = _resolve_archive(game, archive)
    arc, sprites = _load(p)
    name = _pick(sprites, arc, sprite, index)
    out = _convert(img, sprites, name, series, p.name, dither=dither, fit=fit, bg_key=key,
                   colors=colors, mix_penalty=float(mix_penalty))
    items = _sprites_json(out)
    main = next(d for d in items if d["name"] == name)
    preview = main.get("preview") or main["png"]
    slot = next((s for s in describe_archive(sprites, p.name) if s.name == name), None)
    return {"archive": p.name, "name": name, "slot": slot.to_dict() if slot else None,
            "saved": False, "sprite": main, "preview": "data:image/png;base64," + preview,
            "sprites": items}


def _backend(request: Request, name: str | None) -> gen.Backend:
    be = getattr(request.app.state, "gfx_backend", None)      # injected (tests)
    if be is not None and name is None:
        return be
    try:
        return gen.make_backend(gen.load_config(), name)
    except (ValueError, OSError) as e:
        raise HTTPException(400, tr("konfiguracja backendu AI: %s", "AI backend configuration: %s") % e)


def _num(body: dict, key: str, default, typ=float):
    v = body.get(key, default)
    try:
        return typ(v) if v is not None else None
    except (TypeError, ValueError):
        raise HTTPException(400, tr("%s: niepoprawna wartość", "%s: invalid value") % key)


@router.post("/generate")
def generate(request: Request, body: dict = Body(...)):
    """AI candidates for a slot.

    Input (GUI): ``{"prompt", "template": {"archive", "sprite", "index", ...}}``; also flat
    ``archive``/``sprite``/``index``. ``prompt`` is the user's description - we append the game style and a request
    for a magenta background (``raw_prompt: true`` = send unchanged); empty prompt -> slot role template
    (+ ``subject``). Output: ``images`` - AI images with the background already removed (PNG with alpha, <= 768 px;
    the GUI imports the clicked one via /import) and ``candidates`` - the same after conversion to the slot."""
    tpl = body.get("template") or {}
    archive = tpl.get("archive") or body.get("archive")
    sprite = tpl.get("sprite") or body.get("sprite")
    index = tpl.get("index", body.get("index"))
    if not archive or (sprite is None and index is None):
        raise HTTPException(400, tr("podaj template: {archive, sprite/index}", "give template: {archive, sprite/index}"))
    n = _num(body, "n", 1, int)
    if not 1 <= n <= MAX_CANDIDATES:
        raise HTTPException(400, "n: 1..%d" % MAX_CANDIDATES)
    dither, fit = body.get("dither", "bayer"), body.get("fit", "contain")
    colors = body.get("colors", "all")
    _check_opts(dither, fit, colors)
    key = _parse_bg_key(body.get("bg_key", "auto"))
    mix = _num(body, "mix_penalty", cv.MIX_PENALTY)
    seed = _num(body, "seed", None, int)
    game = get_game_dir(request)
    p = _resolve_archive(game, archive)
    arc, sprites = _load(p)
    name = _pick(sprites, arc, sprite, index)
    if sprites[name].mask_of:
        name = sprites[name].mask_of
    slot = next(s for s in describe_archive(sprites, p.name) if s.name == name)
    role = body.get("role") or slot.prompt_role
    user = (body.get("prompt") or "").strip()
    if user and body.get("raw_prompt"):
        prompt = user
    elif user:
        prompt = user + ", " + gen.STYLE
    else:
        prompt = gen.build_prompt(role, body.get("subject"))
    be = _backend(request, body.get("backend"))
    t = sprites[name]
    mask_name = next((m for m, s in sprites.items() if s.mask_of == name), None)
    try:
        w, h = be.request_size(t.width, t.height)
        images = be.generate(prompt, w, h, n=n, seed=seed)
    except gen.GenerateError as e:
        raise HTTPException(502, str(e))
    out_images, cands = [], []
    for im in images[:n]:
        keyed = cv.key_background(im, key) if key else cv.load_image(im)
        s, m = cv.convert_pair(keyed, t, sprites[mask_name] if mask_name else None, dither=dither,
                               fit=fit, colors=colors, mix_penalty=mix)
        out_images.append(_data_url(keyed))
        cands.append({"image": out_images[-1], "sprites": _sprites_json([s] + ([m] if m else []))})
    return {"archive": p.name, "sprite": name, "prompt": prompt, "backend": be.info(),
            "images": out_images, "candidates": cands}


def _pixels(raw, tpl: Sprite) -> np.ndarray:
    try:
        px = np.array(raw, dtype=np.int64)
    except (ValueError, TypeError):
        raise HTTPException(400, tr("%s: piksele to lista wierszy liczb", "%s: pixels are a list of rows of numbers") % tpl.name)
    if px.shape != tpl.pixels.shape:
        raise HTTPException(400, tr("%s: rozmiar %s, slot ma %dx%d", "%s: size %s, the slot is %dx%d") % (
            tpl.name, "x".join(map(str, px.shape[::-1])), tpl.width, tpl.height))
    if px.size and (px.min() < 0 or px.max() >= tpl.ncolors):
        raise HTTPException(400, tr("%s: indeksy kolorów 0..%d", "%s: color indices 0..%d") % (tpl.name, tpl.ncolors - 1))
    return px.astype(np.uint8)


@router.post("/apply")
def apply(request: Request, body: dict = Body(...)):
    archive = body.get("archive")
    items = body.get("sprites")
    single = body.get("name", body.get("sprite"))
    if single is not None and body.get("pixels") is not None:
        items = (items or []) + [{"name": single, "pixels": body["pixels"]}]
    if not archive or not items:
        raise HTTPException(400, tr("podaj archive i sprites: [{name, pixels}]", "give archive and sprites: [{name, pixels}]"))
    game = _writable_game_dir(request)
    p = _resolve_archive(game, archive)
    arc, sprites = _load(p)
    new: dict[str, Sprite] = {}
    for it in items:
        name = _name(sprites, it.get("name", it.get("sprite", "")))
        t = sprites[name]
        s = t.copy()
        s.pixels = _pixels(it.get("pixels"), t)
        new[name] = s
    files = [p]
    cga_plan = None
    if body.get("cga") and _kind(p) == "ega":
        pcs = p.with_suffix(".PCS")
        if not pcs.is_file():
            pcs = next((c for c in p.parent.iterdir() if c.name.upper() == pcs.name.upper()), None)
        if pcs is None or not pcs.is_file():
            raise HTTPException(404, tr("brak pary CGA %s", "no CGA pair %s") % p.with_suffix(".PCS").name)
        cga_plan = pcs
        files.append(pcs)
    written_cga: list[str] = []
    cga_arc = None
    if cga_plan is not None:
        cga_arc, cga_sprites = _load(cga_plan)
        method = body.get("cga_method", "nearest")
        dither = body.get("dither", "bayer")
        if method not in ("nearest", "game") or dither not in cv.DITHERS:
            raise HTTPException(400, "cga_method: nearest|game, dither: %s" % "|".join(cv.DITHERS))
        cga_new: dict[str, Sprite] = {}
        masks = {s.mask_of: n for n, s in sprites.items() if s.mask_of}
        for name, s in new.items():
            if s.mask_of:
                continue
            mname = masks.get(name)
            mask = new.get(mname) if mname else None
            if mask is None and mname:
                mask = sprites[mname]
            ct = cga_sprites.get(name)
            if ct is None:
                continue
            cmt = cga_sprites.get(mname) if mname else None
            ci, cm = cv.pair_to_cga(s, mask, ct, cmt, method=method, dither=dither)
            cga_new[name] = ci
            if cm is not None and mname in new and cmt is not None:
                cga_new[mname] = cm
        for name, s in new.items():       # masks without an image in the set
            if s.mask_of and name not in cga_new and name in cga_sprites:
                cga_new[name] = cv.ega_to_cga(s, cga_sprites[name])
        for name, cs in cga_new.items():
            cga_arc[name] = cs.to_resource("cga")
            written_cga.append(name)
    for name, s in new.items():
        arc[name] = s.to_resource(_kind(p))
    label = "gfx: %s %s" % (p.name, " ".join(new))
    backup = _backup(request, game, label, files)
    try:
        arc.write_file(p)
        if cga_arc is not None and cga_plan is not None:
            cga_arc.write_file(cga_plan)
    except ValueError as e:
        raise HTTPException(500, tr("zapis nieudany (kopia: %s): %s", "saving failed (backup: %s): %s") % (backup, e))
    return {"archive": p.name, "written": [f.name for f in files], "sprites": list(new),
            "cga_sprites": written_cga, "backup": backup}
