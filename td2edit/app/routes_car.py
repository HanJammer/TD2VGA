# -----------------------------------------------------------------------
# Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""Car editor API: `<C>.BIN` (CarSpec), `<C>O.BIN` (OpponentSpec), `<C>.SS` (Showroom).

`validate()` in `fmt.car` returns messages without a level. Levels are assigned here: gear ratio order
and rpm threshold order, and a downshift threshold below 800 are "UWAGA" (warning - the game runs, just oddly),
the rest (field ranges, gate and knob indices, showroom frames, empty gear ratios etc.) is "BLAD" (error).
"""
from __future__ import annotations

from fastapi import APIRouter, Body, HTTPException, Request

from td2edit.fmt.car import DRAG, CarSpec, OpponentSpec, Showroom
from td2edit.i18n import tr

from . import sprites_adapter as sa

router = APIRouter(prefix="/api")

# warnings in both message languages (texts from fmt.car.CarSpec.validate)
WARN_PREFIXES = ("obroty:", "rpm:", "rpm_downshift < 800")
WARN_PARTS = (" ma mniejsze przełożenie niż ", " has a lower ratio than ")


def _level(msg: str) -> str:
    if msg.startswith(WARN_PREFIXES) or any(s in msg for s in WARN_PARTS):
        return "warning"
    return "error"


def _files(game, code: str):
    e = game.car_entry(code)
    if not e:
        raise HTTPException(404, tr("auta %r nie ma w CARS.DAT", "car %r is not in CARS.DAT") % code)
    c = e[0].upper()
    return e, c + ".BIN", c + "O.BIN", c + ".SS", c + "ST.PES"


def _st_names(game, st: str) -> list[str] | None:
    p = game.find(st)
    if p is None:
        return None
    return [s["name"].rstrip() for s in sa.list_sprites(p)]


def _analysis(spec: CarSpec, opp: OpponentSpec, ss: Showroom, st_names) -> dict:
    probs = []
    for src, msgs in (("BIN", spec.validate()), ("O.BIN", opp.validate()), ("SS", ss.validate(st_names))):
        probs += [{"level": _level(m), "text": "%s: %s" % (src, m)} for m in msgs]
    perf = {}
    if not any(p["level"] == "error" and p["text"].startswith("BIN") for p in probs):
        try:
            gears = spec.gear_table()
            curves = []
            for g in range(1, min(spec.num_gears, 6) + 1):
                # above rpm_max the engine dies - the curve makes no sense beyond it (torque[80] is also a counter byte)
                curves.append({"gear": g, "accel": [round(spec.accel(g, v), 3) if spec.rpm_at_mph(g, v) <= spec.rpm_max
                                                    else None for v in range(0, 256, 4)]})
            perf = {"gears": gears, "top_speed": round(spec.top_speed(), 1), "accel_mph": list(range(0, 256, 4)),
                    "accel": curves}
        except (IndexError, ZeroDivisionError, ValueError, TypeError):
            perf = {}
    return {"problems": probs, "perf": perf}


def _parse(body: dict):
    try:
        return (CarSpec.from_dict(body["spec"]), OpponentSpec.from_dict(body["opp"]),
                Showroom.from_dict(body["ss"]))
    except (KeyError, ValueError, TypeError) as e:
        raise HTTPException(400, tr("niepoprawny JSON auta: %s", "invalid car JSON: %s") % e)


@router.get("/car/{code}")
def get_car(code: str, request: Request):
    game = request.app.state.project.require()
    e, b, o, s, st = _files(game, code)
    try:
        spec = CarSpec.from_bytes(game.read(b))
        opp = OpponentSpec.from_bytes(game.read(o))
        ss = Showroom.from_bytes(game.read(s))
    except FileNotFoundError as ex:
        raise HTTPException(404, str(ex))
    names = _st_names(game, st)
    out = {"code": e[0], "name": e[1], "spec": spec.to_dict(), "opp": opp.to_dict(), "ss": ss.to_dict(),
           "st_archive": game.find(st).name if game.find(st) else None, "st_sprites": names,
           "drag": list(DRAG), "files": [p.name for p in game.car_files(e[0])],
           "missing": game.missing_files("car", e[0])}
    out.update(_analysis(spec, opp, ss, names))
    return out


@router.post("/car/{code}/analyze")
def analyze_car(code: str, request: Request, body: dict = Body(...)):
    game = request.app.state.project.require()
    _, _, _, _, st = _files(game, code)
    spec, opp, ss = _parse(body)
    return _analysis(spec, opp, ss, _st_names(game, st))


@router.put("/car/{code}")
def save_car(code: str, request: Request, body: dict = Body(...)):
    """Saves the changed car files (backup before overwriting). Errors block saving (422)."""
    proj = request.app.state.project
    game = proj.require_writable()
    e, b, o, s, st = _files(game, code)
    spec, opp, ss = _parse(body)
    an = _analysis(spec, opp, ss, _st_names(game, st))
    if any(p["level"] == "error" for p in an["problems"]):
        raise HTTPException(422, {"message": tr("auto ma błędy - zapis zablokowany", "the car has errors - saving blocked"),
                                 "problems": an["problems"]})
    bk = proj.backup(tr("zapis auta %s", "car save %s") % e[0])
    written = []
    for name, data in ((b, spec.to_bytes()), (o, opp.to_bytes()), (s, ss.to_bytes())):
        p = game.find(name) or game.path / name
        if p.exists() and p.read_bytes() == data:
            continue
        bk.save(p)
        p.write_bytes(data)
        written.append(p.name)
    return {"ok": True, "written": written, "backup": bk.info(), "problems": an["problems"]}
