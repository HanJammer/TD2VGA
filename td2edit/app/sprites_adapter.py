# -----------------------------------------------------------------------
# Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""Thin layer between the GUI and the graphics modules (`.PES`/`.PCS` archives, sprites, palettes).

The only place in `td2edit.app` that imports `td2edit.fmt.archive`, `td2edit.fmt.sprite`
and `td2edit.fmt.palette`. So a change in those modules' API touches only this file.

API (index = position in the archive name table, because names may contain NULs and non-URL characters):

    CAPS                                  {"backend": "fmt", "can_write": True}
    palette(kind) -> list[(r, g, b)]      "ega" (16) / "cga" (4, TD2CGA palette)
    kind_of(path) -> "ega"|"cga"
    list_sprites(path) -> list[dict]      index, name, width, height, hot_x, hot_y, x, y, planemap,
                                          is_mask, mask (index of the image's mask or None), mask_of
    get_sprite(path, index) -> dict       as above + pixels (list of h x w indices, row by row)
    sprite_png(path, index, scale, transparent) -> bytes
    save_sprite(path, index, width, height, pixels) -> None    write to the archive (RLE)
"""
import io
import struct
import threading
from pathlib import Path

import numpy as np
from PIL import Image

from td2edit.fmt import palette as _pal
from td2edit.fmt.archive import Archive as _Archive
from td2edit.fmt.sprite import Sprite as _Sprite
from td2edit.fmt.sprite import find_mask_pairs as _find_mask_pairs
from td2edit.i18n import tr

CAPS = {"backend": "fmt", "can_write": True}


def palette(kind: str) -> list[tuple[int, int, int]]:
    return [tuple(c) for c in _pal.palette_for(kind)]


def kind_of(path) -> str:
    return "cga" if Path(path).suffix.upper() == ".PCS" else "ega"


# ---------------------------------------------------------------------------------- cache
class _Entry:
    """Loaded archive: list of sprites (A objects or fallback ones) + mask pairs."""

    def __init__(self, sprites: list, names: list[str], pairs: dict[int, int], archive=None):
        self.sprites = sprites
        self.names = names
        self.pairs = pairs            # image index -> mask index
        self.archive = archive


_cache: dict[tuple[str, float, int], _Entry] = {}
_lock = threading.Lock()


def _load(path) -> _Entry:
    p = Path(path)
    st = p.stat()
    key = (str(p.resolve()), st.st_mtime, st.st_size)
    with _lock:
        e = _cache.get(key)
        if e is not None:
            return e
    e = _load_fmt(p)
    with _lock:
        for k in [k for k in _cache if k[0] == key[0]]:
            del _cache[k]
        _cache[key] = e
    return e


def _load_fmt(p: Path) -> _Entry:
    arc = _Archive.read_file(p)
    kind = kind_of(p)
    sprites, names = [], []
    for n, d in arc.entries:
        try:
            s = _Sprite.from_resource(n, d, kind)
        except (ValueError, IndexError, struct.error):
            s = None
        sprites.append(s)
        names.append(n)
    ok = {n: s for n, s in zip(names, sprites) if s is not None}
    pairs = {}
    try:
        idx = {n: i for i, n in enumerate(names)}
        pairs = {idx[a]: idx[b] for a, b in _find_mask_pairs(ok).items()}
    except Exception:  # noqa: BLE001 - mask pairing is only a hint
        pairs = {}
    return _Entry(sprites, names, pairs, arc)


# ---------------------------------------------------------------------------------- API
def _meta(e: _Entry, i: int) -> dict:
    s = e.sprites[i]
    mask_of = next((a for a, b in e.pairs.items() if b == i), None)
    base = {"index": i, "name": e.names[i].replace("\0", " ")}
    if s is None:
        return dict(base, error=tr("nie udało się zdekodować", "cannot decode"))
    return dict(base, width=s.width, height=s.height, hot_x=s.hot_x, hot_y=s.hot_y, x=s.x, y=s.y,
                planemap=bytes(s.planemap).hex(), is_mask=bool(s.is_mask or mask_of is not None),
                mask=e.pairs.get(i), mask_of=mask_of)


def list_sprites(path) -> list[dict]:
    e = _load(path)
    return [_meta(e, i) for i in range(len(e.sprites))]


def _sprite(e: _Entry, index: int):
    if not 0 <= index < len(e.sprites):
        raise IndexError(tr("brak sprite'a %d", "no sprite %d") % index)
    s = e.sprites[index]
    if s is None:
        raise ValueError(tr("sprite %d nie daje się zdekodować", "sprite %d cannot be decoded") % index)
    return s


def get_sprite(path, index: int) -> dict:
    e = _load(path)
    s = _sprite(e, index)
    d = _meta(e, index)
    d["kind"] = kind_of(path)
    d["palette"] = palette(d["kind"])
    d["pixels"] = s.pixels.astype(int).tolist()
    if d.get("mask") is not None and e.sprites[d["mask"]] is not None:
        m = e.sprites[d["mask"]]
        d["mask_pixels"] = _aligned(m, s).astype(int).tolist()
    return d


def _aligned(mask, img) -> np.ndarray:
    """Mask within the image rectangle (aligned by the hot spot), outside the mask: transparent."""
    return mask.aligned_to(img, fill=img.ncolors - 1)


def _rgba(s, kind: str, mask=None, transparent: bool = False) -> Image.Image:
    pal = np.array(palette(kind), np.uint8)
    rgb = pal[np.clip(s.pixels, 0, len(pal) - 1)]
    a = np.full(s.pixels.shape, 255, np.uint8)
    if transparent:
        full = len(pal) - 1
        if mask is not None:
            a[_aligned(mask, s) == full] = 0
        elif s.is_mask:
            a[s.pixels == full] = 0
    return Image.fromarray(np.dstack([rgb, a]), "RGBA")


def sprite_png(path, index: int, scale: int = 1, transparent: bool = False) -> bytes:
    e = _load(path)
    s = _sprite(e, index)
    m = e.pairs.get(index)
    img = _rgba(s, kind_of(path), e.sprites[m] if m is not None else None, transparent)
    scale = max(1, min(int(scale), 16))
    if scale > 1:
        img = img.resize((img.width * scale, img.height * scale), Image.NEAREST)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def save_sprite(path, index: int, width: int, height: int, pixels) -> None:
    """Replaces the sprite's pixels and saves the archive (RLE). Dimensions must match the original."""
    e = _load(path)
    s = _sprite(e, index)
    if (height, width) != (s.height, s.width):
        raise ValueError(tr("wymiary %dx%d różnią się od sprite'a %dx%d", "size %dx%d differs from the sprite %dx%d")
                         % (width, height, s.width, s.height))
    try:
        raw = np.asarray(pixels, dtype=np.int64).reshape(height, width)
    except (TypeError, ValueError, OverflowError) as e:
        raise ValueError(tr("piksele muszą być liczbami całkowitymi (%s)", "pixels must be integers (%s)") % e) from e
    ncol = 16 if s.kind == "ega" else 4
    if raw.size and (int(raw.min()) < 0 or int(raw.max()) >= ncol):
        raise ValueError(tr("indeks koloru poza zakresem 0..%d", "color index out of range 0..%d") % (ncol - 1))
    px = raw.astype(np.uint8)
    new = s.copy()
    new.pixels = px
    arc = _Archive.read_file(path)
    arc.entries[index] = (arc.entries[index][0], new.to_resource())
    arc.write_file(path, method="rle")
    with _lock:
        for k in [k for k in _cache if k[0] == str(Path(path).resolve())]:
            del _cache[k]


# ------------------------------------------------------------------ TD2VGA .VSH archives (preview only)
VSH_SOUNDS = ("sacc", "sttl", "sstr", "seng", "sfcr", "sfbu", "sfgo", "sfra", "sfsi", "sfsq")


def _vsh(path) -> list[tuple[str, bytes, int]]:
    """(name, data, offset) of the resources of an unpacked `.VSH` archive, in file order."""
    arc = _Archive.load(Path(path).read_bytes())
    out, pos = [], len(arc.preamble)
    by_name = dict(arc.entries)
    seen = set()
    for n in arc.order:
        if n in seen:
            continue
        seen.add(n)
        out.append((n, by_name[n], pos))
        pos += len(by_name[n])
    return out


def _vsh_kind(name: str, data: bytes) -> str:
    from td2edit.vga.vshapes import PALETTE_NAME, is_mp
    if name in VSH_SOUNDS and len(data) > 0x26:
        return "sound"
    if is_mp(data):
        return "vga"
    if name == PALETTE_NAME or (len(data) >= 7 and len(data) == 4 + 3 * (data[1] or 256) and data[0] + (data[1] or 256) <= 256):
        return "palette"
    try:
        _Sprite.from_resource(name, data, "ega")
        return "ega"
    except (ValueError, IndexError, struct.error):
        return "data"


def list_vsh(path) -> list[dict]:
    from td2edit.vga.vshapes import MPSprite
    out = []
    for i, (name, data, _off) in enumerate(_vsh(path)):
        kind = _vsh_kind(name, data)
        d = {"index": i, "name": name, "kind": kind, "width": 0, "height": 0, "hot_x": 0, "hot_y": 0, "x": 0, "y": 0,
             "planemap": kind, "is_mask": False, "mask": None, "mask_of": None}
        try:
            if kind == "vga":
                s = MPSprite.from_resource(name, data)
                d.update(width=s.width, height=s.height, hot_x=s.hot_x, hot_y=s.hot_y, x=s.x, y=s.y)
            elif kind == "ega":
                s = _Sprite.from_resource(name, data, "ega")
                d.update(width=s.width, height=s.height, hot_x=s.hot_x, hot_y=s.hot_y, x=s.x, y=s.y,
                         is_mask=bool(s.is_mask))
            elif kind != "palette":
                d["error"] = tr("dźwięk", "sound") if kind == "sound" else tr("dane", "data")
        except (ValueError, IndexError, struct.error) as e:
            d["error"] = str(e)
        if kind == "palette":
            d["error"] = tr("paleta", "palette")
        out.append(d)
    return out


def _stage_colors(path: Path) -> dict[int, tuple[int, int, int]]:
    """Race colors of a stage scenery archive `<SCN>V<n>.VSH` from the VGA tail of `<SCN><n>.DAT`."""
    import re
    from td2edit.fmt import dsi
    from td2edit.vga import race
    m = re.fullmatch(r"(.+)V(\d)", path.stem, re.I)
    if not m:
        return {}
    dat = next((p for p in path.parent.iterdir() if p.name.upper() == ("%s%s.DAT" % m.groups()).upper()), None)
    if dat is None:
        return {}
    try:
        tail = race.vga_tail(dsi.unpack(dat.read_bytes()))
    except ValueError:
        return {}
    if not tail:
        return {}
    pal = tail[4 + 16: 4 + 16 + 96]
    return {race.BASE + i: tuple((pal[3 * i + k] << 2) | (pal[3 * i + k] >> 4) for k in range(3))
            for i in range(len(pal) // 3)}


def vsh_png(path, index: int, scale: int = 1, transparent: bool = False) -> bytes:
    """A `.VSH` resource as PNG: multiplane sprites with their palette resource (constant or "on the fly"),
    stage scenery archives with the race colors of their stage; other DAC entries: EGA 0-15, grey."""
    from td2edit.vga.vshapes import DYN_BASE, MPSprite, Palette
    path = Path(path)
    res = _vsh(path)
    if not 0 <= index < len(res):
        raise IndexError(tr("brak zasobu %d", "no resource %d") % index)
    name, data, off = res[index]
    kind = _vsh_kind(name, data)
    if kind == "ega":
        img = _rgba(_Sprite.from_resource(name, data, "ega"), "ega", None, transparent)
    elif kind == "vga":
        dac = np.array([(v, v, v) for v in range(256)], np.uint8)
        dac[:16] = np.array(palette("ega"), np.uint8)
        for i, c in _stage_colors(path).items():
            dac[i] = c
        delta = MPSprite.pal_delta(data)
        pal_res = next((d for n, d, o in res if delta and o == off + delta), None)
        s = MPSprite.from_resource(name, data)
        if pal_res is not None:
            p = Palette.from_resource(pal_res)
            base = DYN_BASE if p.first == 0 else p.first
            for i, c in enumerate(p.colors):
                if base + i < 256 and not (p.first == 0 and i == 0):
                    dac[base + i] = c
        rgb = dac[s.pixels]
        a = np.full(s.pixels.shape, 255, np.uint8)
        if transparent:
            a[s.pixels == 0] = 0
        img = Image.fromarray(np.dstack([rgb, a]), "RGBA")
    else:
        raise ValueError(tr("%s to nie obraz", "%s is not an image") % name)
    scale = max(1, min(int(scale), 16))
    if scale > 1:
        img = img.resize((img.width * scale, img.height * scale), Image.NEAREST)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()
