# -----------------------------------------------------------------------
# Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""Assets for the "through the windshield" stage preview (`static/preview.js`).

`GET /api/scenery/{code}/stage/{n}/preview-assets[?car=KOD&png=1]` returns in a single JSON everything
the in-browser renderer needs to draw the forward view the way the game does
(ref: `port/spec/scene_render.md` section 3.5, section 4.4-4.10; `td2port/src/game/scene_*.c`):

* `stage` - `Stage.to_json()` (the renderer computes everything from it, so the editor can supply its own version),
  `geometry` - `road.geometry.to_dict()` (for the GUI, the renderer does not need it);
* `palette` - 16 EGA colors;
* `tables` - sprite handle tables in game order: `sky` (DS:0704, scenery archive from DAT),
  `scenery` (DS:1DB2, 208), `road` (DS:20F2, 132, `ROAD.PES`), `traffic` (DS:1A72.., 4 x 32:
  `<S>CAR1-3` and `COP`), `cop` (DS:1C72, 80), `dash` (DS:2FAC, 25, `<auto>DASH`), `dash_digits` (DS:3010, 12);
  value = sprite id or `null` (missing resource - the game leaves a zero handle);
* `sprites` - `{id: {name, archive, w, h, hot_x, hot_y, x, y, px, png?}}`: `px` is base64 of the
  palette index bytes (1 B per pixel, by rows), `png` - data URL of an RGBA image (transparency from
  the mask-image pairs in the game tables, for masks and OR/XOR sprites from pixel values);
* `pairs` - `{image, mask}` pairs from the game tables (blit AND of the mask, then OR of the image);
* `car_bin` - base64 of the `<auto>.BIN` file (positions of gauge needles, HUD digits and steering wheel marker);
* `signs` - 20 entries `<S>n.SGN` (`null` = missing), `font` - `<S>.FNT` glyphs `{char: [[x0,y0,x1,y1], ...]}`.

Game directory: `request.app.state.project.require()` (GUI), and without a project `request.app.state.game_dir`
(standalone preview server). Nothing is written.
"""
from __future__ import annotations

import base64
import io
from functools import lru_cache
from pathlib import Path

import numpy as np
from fastapi import APIRouter, HTTPException, Request

from ..fmt.archive import Archive
from ..fmt.font import Font
from ..fmt.palette import EGA16
from ..fmt.sign import SignFile
from ..fmt.sprite import Sprite
from ..fmt.stage import Stage
from ..pack import GameDir
from ..i18n import tr
from ..road import geometry

__all__ = ["router", "build_assets", "TABLE_NAMES"]

router = APIRouter()


# --------------------------------------------------------------------------- name tables from TD2EGA.EXE
def _split4(s: str) -> list[str]:
    return [s[i:i + 4] for i in range(0, len(s), 4)]


def _scenery_names() -> list[str]:
    low = []
    for p in ("sm", "md", "lg"):
        for t in "01":
            low += ["%s%s%d" % (p, t, k) for k in range(5)]
    for t in range(10):
        low += ["hg%d%d" % (t, k) for k in range(5)]
    upper = [n.upper() for n in low]
    deco = _split4("rckarckbrckcrckdwed0wed1wed2wed3linAlinBlinClinD")
    deco2 = _split4("rckarckbrckcrckdwedAwedBwedCwedDlin1lin2lin3lin4")
    return low + upper + deco + [n.upper() for n in deco] + deco2 + [n.upper() for n in deco2]


TABLE_NAMES: dict[str, list[str]] = {
    # DS:0704 (optional), scenery archive
    "sky": _split4("rcfArcfarcfBrcfblcfAlcfalcfBlcfbmtn0mtn1mtn2clo1clo2clo3"),
    # DS:27BE (optional), mirror
    "sky_mirror": _split4("rcfCrcfcrcfDrcfdlcfClcfclcfDlcfdrmt0rmt1rmt2"),
    # DS:1DB2 (optional): 16 types x 5 scales in lowercase (masks), uppercase (images), cliff decorations
    "scenery": _scenery_names(),
    # DS:20F2, ROAD.PES (exactly as in the EXE, with repeats)
    "road": _split4(
        "pal0pal1pal2pal3pol0pol1pol2pol3"
        "sa30gsa2gsa3gsa4sa30sa32sa33sa34sa30sa32sa33sa34sa30sa32sa33sa34sa30rta2rta3rta4"
        "sa30rta2rta3rta4twa0twa2twa3twa4sa30sa32sa33sa34sa30sa32sa33sa34"
        "sp30gsn2gsn3gsn4sp30sp32sp33sp34sp30sp52sp53sp54sp30sp62sp63sp64sp30rtn2rtn3rtn4"
        "sp30ltn2ltn3ltn4twt0twt2twt3twt4sp30pls2pls3pls4sp30ple2ple3ple4"
        "pst0pst1pst2pst3rckarckbrckcrckdoil0oil1oil2oil3gra0gra1gra2gra3pot0pot1pot2pot3"
        "govrGOVRdgt0dgt1dgt2dgt3dgt4dgt5dgt6dgt7dgt8dgt9GST0GST1GST2GST3GST4gst0gst1gst2gst3gst4"
        "SMK0SMK1SMK2smk0smk1smk2smk3smk4smk5tick"),
    # DS:1A72 / 1AF2 / 1B72 / 1BF2: <S>CAR1..3 and COP
    "traffic": ["fc%dM" % k for k in range(8)] + ["fcr%d" % k for k in range(8)]
               + ["rc%dM" % k for k in range(8)] + ["rcr%d" % k for k in range(8)],
    # DS:1C72, COP.PES
    "cop": _split4("CLR0CLR1CLR2CLR3CLR4CLR5CLR6CLR7brk0brk1brk2brk3brk4brk5brk6brk7"
                   "CP0aCP0bCP0aCP0bCP1cCP1aCP1bCP1dCP2cCP2aCP2bCP2dCP3cCP3aCP3bCP3d"
                   "CP4cCP4aCP4bCP4dCP5cCP5aCP5bCP5dCP6cCP6aCP6bCP6dCP7cCP7aCP7bCP7d"
                   "cp0acp0bcp0acp0bcp1ccp1acp1bcp1dcp2ccp2acp2bcp2dcp3ccp3acp3bcp3d"
                   "cp4ccp4acp4bcp4dcp5ccp5acp5bcp5dcp6ccp6acp6bcp6dcp7ccp7acp7bcp7d"),
    # DS:2FAC, <auto>DASH
    "dash": ["dash", "dot", "dota", "gbo0", "gbox", "gnob", "gnab", "inl1", "inl2", "inl3", "inst",
             "mirr", "time", "rad0", "rad5", "rad4", "rad3", "rad2", "rad1", "radb", "roof", "whl1",
             "whl3", "hdcr", "hdcM"],
    # DS:3010, <auto>DASH - counter digits when car[0x14D] != 1
    "dash_digits": ["dgt%d" % k for k in range(10)] + ["spdo", "tach"],
}
assert len(TABLE_NAMES["scenery"]) == 208 and len(TABLE_NAMES["road"]) == 132
assert len(TABLE_NAMES["cop"]) == 80 and len(TABLE_NAMES["dash"]) == 25


def _mask_pairs() -> list[tuple[str, int, int]]:
    """(table, image index, mask index) - as the game routines blit them."""
    out = []
    for k in range(80):                       # scenery: AND lowercase, OR uppercase
        out.append(("scenery", k + 80, k))
    for b in (160, 184):                      # cliff decorations: AND uppercase (+12), OR lowercase
        for k in range(12):
            out.append(("scenery", b + k, b + k + 12))
    for k in (0, 2, 4, 6):                    # cliffs / portals: AND uppercase, OR lowercase
        out.append(("sky", k + 1, k))
    for k in range(4):
        out.append(("sky_mirror", 2 * k + 1, 2 * k))
    for k in range(4):                        # posts: pal AND, pol OR
        out.append(("road", 4 + k, k))
    for k in range(36):                       # signs: sa AND, sp OR
        out.append(("road", 44 + k, 8 + k))
    for k in range(5):                        # station: GST AND, gst OR
        out.append(("road", 117 + k, 112 + k))
    for k in range(3):
        out.append(("road", 125 + k, 122 + k))
    out.append(("road", 100, 101))            # govr / GOVR
    for k in range(8):                        # cars: fc?M/fcr?, rc?M/rcr?
        out.append(("traffic", 8 + k, k))
        out.append(("traffic", 24 + k, 16 + k))
    for k in range(32):                       # parked police: AND cp.., OR CP..
        out.append(("cop", 16 + k, 48 + k))
    out.append(("dash", 1, 2))                # dot / dota
    out.append(("dash", 5, 6))                # gnob / gnab
    out.append(("dash", 23, 24))              # hdcr / hdcM
    return out


MASK_PAIRS = _mask_pairs()
# sprites drawn with OR/XOR only (0 = transparent): tunnel lights SM00-04, pst posts, obstacles
OR_ONLY = {("scenery", k) for k in range(80, 85)} | {("road", k) for k in range(80, 100)} \
    | {("cop", k) for k in range(16)}


# --------------------------------------------------------------------------- loading from cache
@lru_cache(maxsize=64)
def _archive(path: str, mtime: float) -> Archive:
    return Archive.read_file(path)


def _load_archive(game: GameDir, name: str) -> Archive | None:
    p = game.find(name)
    if p is None:
        return None
    return _archive(str(p), p.stat().st_mtime)


def _sprite_entry(spr: Sprite, archive: str) -> dict:
    return {"name": spr.name.rstrip("\0 "), "archive": archive, "w": spr.width, "h": spr.height,
            "hot_x": spr.hot_x, "hot_y": spr.hot_y, "x": spr.x, "y": spr.y,
            "px": base64.b64encode(np.ascontiguousarray(spr.pixels, np.uint8).tobytes()).decode("ascii")}


def _png(spr: Sprite, mask: Sprite | None, or_only: bool, is_mask: bool) -> str:
    from PIL import Image
    pal = np.array(EGA16, np.uint8)
    rgb = pal[spr.pixels & 15]
    alpha = np.full(spr.pixels.shape, 255, np.uint8)
    if mask is not None:
        m = mask.aligned_to(spr, fill=15, by="hot")
        alpha[m == 15] = 0
    elif is_mask:
        alpha[spr.pixels == 15] = 0
    elif or_only:
        alpha[spr.pixels == 0] = 0
    buf = io.BytesIO()
    Image.fromarray(np.dstack([rgb, alpha]), "RGBA").save(buf, "PNG", optimize=False)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _stage_number_ok(n: int, stages: int) -> bool:
    return 0 <= n < max(stages, 1) and n <= 9


def build_assets(game_dir, code: str, n: int, car: str | None = None, png: bool = True) -> dict:
    """Dictionary of preview assets (see the module docstring). Raises KeyError / FileNotFoundError."""
    game = GameDir(game_dir)
    entry = game.scenery_entry(code)
    if entry is None:
        raise KeyError(tr("sceneria %r nie ma wpisu w SCENES.DAT", "scenery %r has no entry in SCENES.DAT") % code)
    scode, sname, stages = entry
    scode = scode.strip()
    if not _stage_number_ok(n, stages):
        raise KeyError(tr("sceneria %s ma etapy 0..%d", "scenery %s has stages 0..%d") % (scode, stages - 1))
    dat = game.find("%s%d.DAT" % (scode, n))
    if dat is None:
        raise FileNotFoundError(tr("brak pliku %s%d.DAT", "missing file %s%d.DAT") % (scode, n))
    stage = Stage.read_file(dat)
    sgn_path = game.find("%s%d.SGN" % (scode, n))
    sgn = SignFile.read_file(sgn_path) if sgn_path is not None else None
    fnt_path = game.find("%s.FNT" % scode)
    font = Font.read_file(fnt_path) if fnt_path is not None else None

    cars = game.cars()
    if car is None:
        car = cars[0][0] if cars else ""
    centry = game.car_entry(car) if car else None
    if car and centry is None:
        raise KeyError(tr("auto %r nie ma wpisu w CARS.DAT", "car %r has no entry in CARS.DAT") % car)
    ccode = centry[0].strip() if centry else ""

    missing: list[str] = []
    arcs: dict[str, tuple[str, Archive | None]] = {
        "scenery": (stage.scenery_name + ".PES", None),
        "road": ("ROAD.PES", None),
        "car1": (scode + "CAR1.PES", None),
        "car2": (scode + "CAR2.PES", None),
        "car3": (scode + "CAR3.PES", None),
        "cop": ("COP.PES", None),
        "dash": (ccode + "DASH.PES", None),
    }
    for k, (fname, _) in list(arcs.items()):
        a = _load_archive(game, fname) if fname and not fname.startswith(".") else None
        if a is None:
            missing.append(fname)
        arcs[k] = (fname, a)

    sprites: dict[str, dict] = {}
    decoded: dict[str, Sprite] = {}

    def ref(akey: str, name: str) -> str | None:
        fname, arc = arcs[akey]
        if arc is None:
            return None
        i = arc.find(name)
        if i < 0:
            return None
        sid = "%s/%s" % (fname.rsplit(".", 1)[0], name)
        if sid not in decoded:
            raw_name, data = arc.entries[i]
            decoded[sid] = Sprite.from_resource(raw_name, data, "ega")
        return sid

    tables: dict[str, list] = {
        "sky": [ref("scenery", nm) for nm in TABLE_NAMES["sky"]],
        "sky_mirror": [ref("scenery", nm) for nm in TABLE_NAMES["sky_mirror"]],
        "scenery": [ref("scenery", nm) for nm in TABLE_NAMES["scenery"]],
        "road": [ref("road", nm) for nm in TABLE_NAMES["road"]],
        "traffic": [[ref(a, nm) for nm in TABLE_NAMES["traffic"]] for a in ("car1", "car2", "car3", "cop")],
        "cop": [ref("cop", nm) for nm in TABLE_NAMES["cop"]],
        "dash": [ref("dash", nm) for nm in TABLE_NAMES["dash"]],
        "dash_digits": [ref("dash", nm) for nm in TABLE_NAMES["dash_digits"]],
    }
    # mandatory tables: the game aborts ("locateshape") when a resource is missing
    for tname, akey in (("road", "road"), ("cop", "cop")):
        for nm, sid in zip(TABLE_NAMES[tname], tables[tname]):
            if sid is None and arcs[akey][1] is not None:
                missing.append("%s:%s" % (arcs[akey][0], nm))
    for k, akey in enumerate(("car1", "car2", "car3", "cop")):
        for nm, sid in zip(TABLE_NAMES["traffic"], tables["traffic"][k]):
            if sid is None and arcs[akey][1] is not None:
                missing.append("%s:%s" % (arcs[akey][0], nm))

    pairs = []
    mask_of: dict[str, str] = {}
    for tname, ii, mi in MASK_PAIRS:
        tabs = tables[tname] if tname != "traffic" else None
        for tab in ([tables["traffic"][k] for k in range(4)] if tabs is None else [tabs]):
            img, msk = tab[ii], tab[mi]
            if img and msk and img not in mask_of:
                mask_of[img] = msk
                pairs.append({"image": img, "mask": msk})
    masks = set(mask_of.values())
    or_ids = {tables[t][k] for t, k in OR_ONLY if tables[t][k]}

    for sid, spr in decoded.items():
        e = _sprite_entry(spr, sid.split("/")[0])
        if png:
            m = decoded.get(mask_of.get(sid, ""))
            e["png"] = _png(spr, m, sid in or_ids, sid in masks and sid not in mask_of)
        sprites[sid] = e

    signs = None
    if sgn is not None:
        signs = []
        for slot in range(20):
            s = sgn.sign(slot)
            signs.append(None if s is None else s.to_json())
    fnt = font.to_json()["glyphs"] if font is not None else None
    bin_path = game.find(ccode + ".BIN") if ccode else None
    car_bin = base64.b64encode(bin_path.read_bytes()).decode("ascii") if bin_path is not None else None

    return {
        "format": "td2-preview-assets",
        "version": 1,
        "scenery": {"code": scode, "name": sname, "stages": stages, "stage": n,
                    "last_stage": n == stages - 1, "archive": stage.scenery_name},
        "car": ccode,
        "car_bin": car_bin,
        "stage": stage.to_json(),
        "geometry": geometry.to_dict(stage, sgn),
        "palette": [list(c) for c in EGA16],
        "tables": tables,
        "pairs": pairs,
        "sprites": sprites,
        "signs": signs,
        "font": fnt,
        "missing": missing,
        "warnings": stage.validate(),
    }


@router.get("/api/scenery/{code}/stage/{n}/preview-assets")
def preview_assets(code: str, n: int, request: Request, car: str | None = None, png: bool = True) -> dict:
    """Assets for the "windshield view" preview of stage `n` of scenery `code` (see `td2edit.app.preview_api`)."""
    project = getattr(request.app.state, "project", None)
    if project is not None:                  # full GUI (td2edit.app.server): current project
        game_dir = project.require().path
    else:                                    # standalone preview server (no project)
        game_dir = getattr(request.app.state, "game_dir", None)
    if not game_dir or not Path(game_dir).is_dir():
        raise HTTPException(400, tr("nie wybrano katalogu gry", "no game directory selected"))
    try:
        return build_assets(game_dir, code, n, car=car, png=png)
    except KeyError as e:
        raise HTTPException(404, str(e.args[0] if e.args else e))
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
