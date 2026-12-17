# -----------------------------------------------------------------------
# Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""Track editor API: stage read, stream operations (stateless), validation, save.

Editing happens client-side on the stage JSON (`Stage.to_json()`); undo/redo is a stack of
snapshots in the browser. Operations that shift zones and recompute length are computed by the server
(`POST .../analyze` with an `op` field), so the logic lives in one place (`td2edit.road.geometry`).
"""
from __future__ import annotations

import struct

from fastapi import APIRouter, Body, HTTPException, Request

from td2edit.fmt import dsi

from td2edit.fmt.font import Font
from td2edit.fmt.sign import SignFile
from td2edit.fmt.stage import (COLOUR_NAMES, FLAG_NAMES, LOOKAHEAD, MAX_UNITS, OBJ_MAX, STYLE_FLAG_NAMES,
                               Stage, object_name)
from td2edit.i18n import tr
from td2edit.road import geometry as geo
from td2edit.vga import race

router = APIRouter(prefix="/api")


def _project(request: Request):
    return request.app.state.project


def _scenery(game, code: str):
    e = game.scenery_entry(code)
    if not e:
        raise HTTPException(404, tr("scenerii %r nie ma w SCENES.DAT", "scenery %r is not in SCENES.DAT") % code)
    return e


def _stage_paths(game, code: str, n: int):
    e = _scenery(game, code)
    if not 0 <= n < e[2]:
        raise HTTPException(404, tr("sceneria %s ma %d etapów (0..%d)", "scenery %s has %d stages (0..%d)") % (e[0], e[2], e[2] - 1))
    s = e[0].upper()
    return e, "%s%d.DAT" % (s, n), "%s%d.SGN" % (s, n), s + ".FNT"


def normalize_tail(st: Stage) -> Stage:
    """Tail after the stream: after saving the full image (0x1E5E B) the look-ahead is followed by zeros only,
    which would overflow the image when the stream grows. Keep 71 B of look-ahead if the rest is zeros
    or zeros followed by the TD2VGA tail (`td2edit.vga.race`; `save_stage` puts it back at its fixed offset)."""
    t = st.stream_tail
    rest = t[LOOKAHEAD:].lstrip(b"\0")
    if len(t) > LOOKAHEAD and (not rest or rest[:4] in race.MAGICS):
        st.stream_tail = t[:LOOKAHEAD]
    return st


def problems(stage: Stage, sgn: SignFile | None = None, font: Font | None = None) -> list[dict]:
    out = []
    msgs = list(stage.validate())
    if sgn is not None:
        msgs += sgn.validate(font)
    for m in msgs:
        lvl, _, msg = m.partition(": ")
        level = "error" if lvl.startswith("B") else "warning"
        out.append({"level": level, "text": msg})
    return out


def _read_font(game, fnt: str) -> Font | None:
    p = game.find(fnt)
    return Font.read_file(p) if p else None


def _stage_from_json(obj) -> Stage:
    try:
        return normalize_tail(Stage.from_json(obj))
    except (KeyError, ValueError, TypeError) as e:
        raise HTTPException(400, tr("niepoprawny JSON etapu: %s", "invalid stage JSON: %s") % e)


def _sgn_from_json(obj) -> SignFile | None:
    if obj is None:
        return None
    try:
        return SignFile.from_json(obj)
    except (KeyError, ValueError, TypeError) as e:
        raise HTTPException(400, tr("niepoprawny JSON znaków: %s", "invalid sign JSON: %s") % e)


def _result(stage: Stage, sgn, font) -> dict:
    return {"stage": stage.to_json(), "geometry": geo.to_dict(stage, sgn), "problems": problems(stage, sgn, font)}


@router.get("/stage-meta")
def stage_meta():
    """Constants for the UI: flag names, object code descriptions, color names and style flag names."""
    return {
        "flags": [{"bit": b, "name": n} for b, n in FLAG_NAMES.items()],
        "objects": [{"code": c, "name": object_name(c)} for c in range(OBJ_MAX + 1)],
        "colours": list(COLOUR_NAMES),
        "style_flags": list(STYLE_FLAG_NAMES),
        "max_units": MAX_UNITS,
    }


@router.get("/scenery/{code}/stage/{n}")
def get_stage(code: str, n: int, request: Request):
    game = _project(request).require()
    e, dat, sgn_name, fnt = _stage_paths(game, code, n)
    p = game.find(dat)
    if p is None:
        raise HTTPException(404, tr("brak pliku %s", "missing file %s") % dat)
    stage = normalize_tail(Stage.read_file(p))
    sp = game.find(sgn_name)
    sgn = SignFile.read_file(sp) if sp else None
    font = _read_font(game, fnt)
    out = _result(stage, sgn, font)
    out.update({
        "code": e[0], "name": e[1], "stages": e[2], "index": n,
        "files": {"dat": p.name, "sgn": sp.name if sp else None, "fnt": fnt if font else None},
        "sgn": sgn.to_json() if sgn else None,
        "font": font.to_json() if font else None,
    })
    return out


def apply_op(stage: Stage, op: dict) -> None:
    """Stream edit operation (inclusive range: `from`..`to`)."""
    t = op.get("type")
    n = len(stage.stream)
    try:
        if t in ("assign", "wide", "delete", "duplicate"):
            a, b = int(op["from"]), int(op["to"])
            if a > b:
                a, b = b, a
            if not (0 <= a and b < n):
                raise HTTPException(400, tr("zakres %d..%d poza strumieniem 0..%d", "range %d..%d outside the stream 0..%d")
                                    % (a, b, n - 1))
        if t == "assign":
            rec = int(op["rec"])
            wide = op.get("wide")
            vals = [(rec | (b0 & 0x80)) if wide is None else (rec | (0x80 if wide else 0))
                    for b0 in stage.stream[a:b + 1]]
            if not 0 <= rec <= 127:
                raise ValueError(tr("indeks rekordu poza 0..127", "record index outside 0..127"))
            geo.set_units(stage, a, vals)
        elif t == "wide":
            w = bool(op.get("wide"))
            geo.set_units(stage, a, [(v & 0x7F) | (0x80 if w else 0) for v in stage.stream[a:b + 1]])
        elif t == "insert":
            at, count = int(op["at"]), int(op.get("count", 1))
            if count < 1:
                raise ValueError(tr("liczba jednostek < 1", "unit count < 1"))
            wide = op.get("wide")
            geo.insert_units(stage, at, count, rec=int(op.get("rec", 0)), wide=None if wide is None else bool(wide))
        elif t == "delete":
            geo.delete_units(stage, a, b - a + 1)
        elif t == "duplicate":
            geo.insert_units(stage, b + 1, list(stage.stream[a:b + 1]))
        elif t == "recompute":
            geo.recompute(stage)
        else:
            raise HTTPException(400, tr("nieznana operacja %r", "unknown operation %r") % t)
    except (IndexError, ValueError, KeyError, TypeError) as e:
        raise HTTPException(400, tr("operacja %s: %s", "operation %s: %s") % (t, e))


@router.post("/scenery/{code}/stage/{n}/analyze")
def analyze_stage(code: str, n: int, request: Request, body: dict = Body(...)):
    """Recomputes geometry and validation of the edited stage; optionally runs `op` first."""
    game = _project(request).require()
    _, _, _, fnt = _stage_paths(game, code, n)
    stage = _stage_from_json(body.get("stage"))
    sgn = _sgn_from_json(body.get("sgn"))
    op = body.get("op")
    if op:
        apply_op(stage, op)
    return _result(stage, sgn, _read_font(game, fnt))


@router.put("/scenery/{code}/stage/{n}")
def save_stage(code: str, n: int, request: Request, body: dict = Body(...)):
    """Saves the stage (`.DAT`, full memory image, RLE) and - if it changed - `.SGN`.
    Backup before overwriting. Validation errors (`BLAD`) block saving (422)."""
    proj = _project(request)
    game = proj.require_writable()
    e, dat, sgn_name, fnt = _stage_paths(game, code, n)
    stage = _stage_from_json(body.get("stage"))
    sgn = _sgn_from_json(body.get("sgn"))
    font = _read_font(game, fnt)
    probs = problems(stage, sgn, font)
    if any(p["level"] == "error" for p in probs):
        raise HTTPException(422, {"message": tr("etap ma błędy - zapis zablokowany", "the stage has errors - saving blocked"),
                                 "problems": probs})
    if sgn is not None and font is None:
        raise HTTPException(422, {"message": tr("znaki .SGN wymagają czcionki %s", ".SGN signs need the font %s") % fnt,
                                 "problems": probs})
    dat_path = game.find(dat) or game.path / dat
    sgn_path = game.find(sgn_name) or game.path / sgn_name
    sgn_bytes = sgn.to_bytes() if sgn is not None else None
    write_sgn = sgn_bytes is not None and (not sgn_path.exists() or sgn_path.read_bytes() != sgn_bytes)
    try:                                             # TD2VGA copy: keep the color tail at its offset
        vtail = race.vga_tail(dsi.unpack(dat_path.read_bytes())) if dat_path.exists() else None
    except ValueError:
        vtail = None
    try:
        data = stage.to_bytes(full_image=vtail is None)     # before backup and write: an error leaves the file intact
        if vtail is not None:
            data = race.with_vga_tail(data, vtail)
    except (ValueError, OverflowError, struct.error) as ex:
        raise HTTPException(400, tr("nie da się zapisać etapu - wartość poza zakresem pola pliku: %s",
                                     "cannot save the stage - value out of range of a file field: %s") % ex)
    bk = proj.backup(tr("zapis etapu %s %d", "stage save %s %d") % (e[0], n))
    bk.save(dat_path, *( [sgn_path] if write_sgn else []))
    dat_path.write_bytes(dsi.pack(data, "rle"))
    written = [dat_path.name]
    if write_sgn:
        sgn_path.write_bytes(sgn_bytes)
        written.append(sgn_path.name)
    return {"ok": True, "written": written, "backup": bk.info(), "problems": probs}
