# -----------------------------------------------------------------------
# Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""Image -> TD2 sprite (EGA 16 / CGA 4 colors): scaling to the slot, quantization, dithering, masks.

Flow of `image_to_sprite` (and `convert_pair`, which adds the mask):

1. Loading (PIL, path, bytes, numpy) -> RGBA. Background: alpha channel or color key `bg_key`
   (RGB color or ``"auto"`` = corner color). The key removes only the area **connected to the border**
   of the image (flood fill from the edge with tolerance), so the same color inside the object stays.
2. Cropping to the object (alpha rectangle) and fitting into the template's "content box": the rectangle
   the object occupies in the original (mask hole or non-zero pixels), so the new object stands
   in the same place relative to the hot spot. `fit`: ``contain`` (whole object, aspect ratio
   kept, aligned to the bottom - objects stand on the road), ``cover`` (fills the box, excess
   cropped), ``stretch`` (stretched). Scaling with premultiplied alpha (no dark
   fringes), with sharpening (unsharp mask) of the object interior on strong downscaling.
3. Quantization to the game palette (`td2edit.fmt.palette`): EGA16 or the game's CGA. Dithering:

   * ``"bayer"`` (4x4) / ``"bayer2"`` (2x2) - ordered, "pair mixing": for each pixel
     the pair of palette colors and the ratio that best render the color are chosen, and the Bayer
     matrix decides which of the two colors goes in a given spot. Gives regular checkerboards
     and lines like in 1989 graphics;
   * ``"floyd"`` - Floyd-Steinberg (serpentine, error does not leak into the background);
   * ``"none"`` - nearest color.

   Color distance: RGB with weights (2, 4, 3) - a cheap approximation of perception.
4. Small slots (shorter side of the box < `SMALL_SIDE`, e.g. objects 8x2, cars 16x6): dithering over a few
   pixels is noise, so the image is rendered at `SMALL_FACTOR`x higher resolution,
   quantized without dithering, and each output pixel gets the **dominant color** of its block
   (block coverage >= `SMALL_COVERAGE`, and for objects thinner than an output pixel - half the
   coverage of the best block, so thin posts do not vanish).

EGA color limit (`colors`): ``"all"`` (16; if the pixels do not fit the template's plane
layout, `Sprite.to_resource` switches to the full 4-plane layout - always safe, the file
a bit larger), ``"layout"`` (only colors that can be stored in the template's plane map - the layout
and resource size stay as in the original) or a list of indices.

Masks (AND, then OR of the image - `td2edit.fmt.sprite`): in the mask 15 (CGA: 3) = background, 0 = object;
the image has 0 outside the mask hole. A mask can differ in size from the image (``carM`` 264x58 with ``carS``
264x59, ``fa0M`` 16x7 with ``fac0`` 16x6) - it is always built in the mask template rectangle,
aligned by the hot spot (as in `find_mask_pairs`). The resulting sprite has the attribute
``coverage`` (bool (h, w)) - the object shape used for the mask.
"""
from __future__ import annotations

import io
from collections.abc import Iterable, Sequence
from os import PathLike
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

from td2edit.fmt import palette as _pal
from td2edit.fmt.sprite import Sprite, _best_alignment
from td2edit.i18n import tr

__all__ = [
    "DITHERS", "FITS", "load_image", "key_background", "layout_colors", "quantize",
    "content_box", "image_to_sprite", "make_mask", "convert_pair", "ega_to_cga", "pair_to_cga",
    "rescale_series", "series_pairs", "composite", "EGA_TO_CGA_GAME",
]

DITHERS = ("floyd", "bayer", "bayer2", "none")
FITS = ("contain", "cover", "stretch")

SMALL_SIDE = 16
"""Content box with a shorter side below this value -> "dominant color" mode without dithering."""
SMALL_FACTOR = 4
SMALL_COVERAGE = 0.4
ALPHA_THRESHOLD = 0.5

_W = np.array([2.0, 4.0, 3.0], np.float32)          # weights of the R, G, B channels in color distance

_BAYER2 = np.array([[0, 2], [3, 1]], np.float32)
_BAYER4 = np.array([[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]], np.float32)

EGA_TO_CGA_GAME: dict[int, tuple[int, int, int, int]] = {
    0: (0, 0, 0, 0), 1: (2, 2, 2, 2), 2: (3, 0, 0, 1), 3: (1, 0, 0, 1),
    4: (2, 2, 2, 2), 5: (2, 0, 0, 2), 6: (2, 0, 0, 2), 7: (1, 1, 1, 1),
    8: (2, 2, 2, 2), 9: (1, 1, 1, 1), 10: (3, 1, 1, 3), 11: (1, 1, 1, 1),
    12: (2, 2, 2, 2), 13: (3, 3, 3, 3), 14: (2, 2, 2, 2), 15: (3, 3, 3, 3),
}
"""EGA color -> 2x2 pattern (top left, top right, bottom left, bottom right) in the game's CGA palette.

Derived from statistics of same-size `.PES`/`.PCS` pairs in the game files (most common pattern
of a 2x2 block of a solid EGA color): gray -> cyan, blue/brown/yellow -> red (brown
in a checkerboard with black), green -> white/black/cyan checkerboard. The game's CGA graphics were largely
redrawn by hand, so this only approximates their style (`ega_to_cga(method="game")`)."""


# -- loading and background -----------------------------------------------------------------------

def load_image(src) -> Image.Image:
    """RGBA image from a PIL.Image, path, bytes (PNG/JPEG/...) or numpy array (h, w, 3|4)."""
    if isinstance(src, Image.Image):
        img = src
    elif isinstance(src, (bytes, bytearray, memoryview)):
        img = Image.open(io.BytesIO(bytes(src)))
    elif isinstance(src, (str, PathLike)):
        img = Image.open(Path(src))
    elif isinstance(src, np.ndarray):
        img = Image.fromarray(src.astype(np.uint8))
    else:
        raise TypeError(tr("nieobsługiwane źródło obrazu: %r", "unsupported image source: %r") % type(src))
    img.load()
    return img.convert("RGBA")


def _parse_key(key, rgba: np.ndarray):
    if isinstance(key, str):
        k = key.strip().lower()
        if k == "auto":
            h, w = rgba.shape[:2]
            corners = np.array([rgba[0, 0], rgba[0, w - 1], rgba[h - 1, 0], rgba[h - 1, w - 1]],
                               np.int32)
            opaque = corners[corners[:, 3] >= 128, :3]
            if not len(opaque):         # transparent corners: the background is defined by alpha alone
                return None
            # the corner median is robust to one corner covered by the object
            return np.median(opaque, axis=0).astype(np.float32)
        if k.startswith("#") and len(k) == 7:
            return np.array([int(k[i:i + 2], 16) for i in (1, 3, 5)], np.float32)
        raise ValueError(tr("bg_key: 'auto', '#rrggbb' albo (r, g, b)", "bg_key: 'auto', '#rrggbb' or (r, g, b)"))
    arr = np.asarray(key, np.float32)
    if arr.shape != (3,):
        raise ValueError(tr("bg_key: 'auto', '#rrggbb' albo (r, g, b)", "bg_key: 'auto', '#rrggbb' or (r, g, b)"))
    return arr


def _grow(mask: np.ndarray, n: int = 1) -> np.ndarray:
    """3x3 dilation (8-neighborhood) n times."""
    m = mask.copy()
    for _ in range(n):
        g = m.copy()
        g[1:] |= m[:-1]
        g[:-1] |= m[1:]
        g[:, 1:] |= m[:, :-1]
        g[:, :-1] |= m[:, 1:]
        g[1:, 1:] |= m[:-1, :-1]
        g[:-1, :-1] |= m[1:, 1:]
        g[1:, :-1] |= m[:-1, 1:]
        g[:-1, 1:] |= m[1:, :-1]
        m = g
    return m


def _flood_from_border(near: np.ndarray) -> np.ndarray:
    """Pixels of `near` connected (4-neighborhood) to the image border."""
    seed = np.zeros_like(near)
    seed[0], seed[-1], seed[:, 0], seed[:, -1] = near[0], near[-1], near[:, 0], near[:, -1]
    limit = 4 * sum(near.shape) + 16
    for _ in range(limit):
        g = seed.copy()
        g[1:] |= seed[:-1]
        g[:-1] |= seed[1:]
        g[:, 1:] |= seed[:, :-1]
        g[:, :-1] |= seed[:, 1:]
        g &= near
        if np.array_equal(g, seed):
            break
        seed = g
    return seed


def key_background(img, key="auto", tol: float = 48.0, defringe: int = 1,
                   max_side: int = 768) -> Image.Image:
    """Zeroes the alpha of the background of color `key` connected to the image border.

    `key`: ``"auto"`` (color of the opaque corners; when all corners are transparent, the image
    is left unchanged - alpha defines the background), ``"#rrggbb"`` or (r, g, b); `tol` - max RGB distance;
    `defringe` - how many pixels the background "eats" into the object (removes the fringe blended with it).
    Large images are first downscaled to `max_side` (enough for slots <= 320 px).
    """
    im = load_image(img)
    if max(im.size) > max_side:
        sc = max_side / max(im.size)
        im = im.resize((max(1, round(im.width * sc)), max(1, round(im.height * sc))),
                       Image.Resampling.BOX)
    rgba = np.array(im)
    k = _parse_key(key, rgba)
    if k is None:
        return Image.fromarray(rgba, "RGBA")
    dist = np.sqrt(((rgba[..., :3].astype(np.float32) - k) ** 2).sum(-1))
    near = ((dist <= tol) & (rgba[..., 3] >= 8)) | (rgba[..., 3] < 8)
    bg = _flood_from_border(near)
    if defringe > 0:
        bg = bg | (_grow(bg, defringe) & (dist <= tol * 2.5))
    rgba[..., 3] = np.where(bg, 0, rgba[..., 3])
    return Image.fromarray(rgba, "RGBA")


# -- colors and quantization ----------------------------------------------------------------------

def layout_colors(template: Sprite) -> list[int]:
    """Indices of colors that fit the template's plane layout (EGA); CGA: all 4."""
    if template.kind == "cga":
        return [0, 1, 2, 3]
    out = []
    for v in range(16):
        probe = Sprite("test", np.full((1, 8), v, np.uint8), "ega", planemap=template.planemap)
        if probe.fits_planemap():
            out.append(v)
    return out


def _colors(colors, template: Sprite | None, ncol: int) -> list[int]:
    if colors is None or (isinstance(colors, str) and colors == "all"):
        return list(range(ncol))
    if isinstance(colors, str) and colors == "layout":
        if template is None:
            return list(range(ncol))
        return layout_colors(template)
    out = sorted({int(c) for c in colors})
    if not out or out[0] < 0 or out[-1] >= ncol:
        raise ValueError(tr("kolory poza paletą 0..%d: %r",
                            "colours outside the palette 0..%d: %r") % (ncol - 1, colors))
    return out


def _nearest(rgb: np.ndarray, pal: np.ndarray) -> np.ndarray:
    d = (((rgb[..., None, :] - pal) ** 2) * _W).sum(-1)
    return d.argmin(-1)


MIX_PENALTY = 0.6
"""Penalty for mixing distant colors in Bayer dithering (x variance of the mix). 0 - always mixes
when that reduces the error; ~0.6 - colors close to the palette stay flat, and checkerboards
appear in transitions (as in the game graphics); >= 1 - almost no dithering."""


def _bayer_pairs(rgb: np.ndarray, pal: np.ndarray, thr: np.ndarray,
                 penalty: float = MIX_PENALTY) -> np.ndarray:
    """Ordered "pair mixing" dithering (rgb (n, 3), thresholds thr (n,)) -> indices into `pal`."""
    m = len(pal)
    ia, ib = np.triu_indices(m)
    a, b = pal[ia], pal[ib]                     # (K, 3)
    d = b - a
    dd = (d * d * _W).sum(-1)                   # (K,)
    out = np.empty(len(rgb), np.int64)
    step = 4096
    for s in range(0, len(rgb), step):
        p = rgb[s:s + step]                     # (n, 3)
        pa = p[:, None, :] - a[None]            # (n, K, 3)
        t = np.where(dd > 0, (pa * d * _W).sum(-1) / np.maximum(dd, 1e-9), 0.0)
        t = np.clip(t, 0.0, 1.0)
        res = pa - t[..., None] * d
        err = (res * res * _W).sum(-1) + penalty * dd * t * (1.0 - t)
        k = err.argmin(1)
        tk = t[np.arange(len(p)), k]
        out[s:s + step] = np.where(thr[s:s + step] < tk, ib[k], ia[k])
    return out


def _floyd(rgb: np.ndarray, pal: np.ndarray, cov: np.ndarray, strength: float = 0.85) -> np.ndarray:
    h, w, _ = rgb.shape
    work = rgb.astype(np.float32).copy()
    out = np.zeros((h, w), np.int64)
    for y in range(h):
        rev = y & 1
        xs = range(w - 1, -1, -1) if rev else range(w)
        dx = -1 if rev else 1
        for x in xs:
            if not cov[y, x]:
                continue
            v = work[y, x]
            k = int((((pal - v) ** 2) * _W).sum(-1).argmin())
            out[y, x] = k
            e = (v - pal[k]) * strength
            nx = x + dx
            if 0 <= nx < w and cov[y, nx]:
                work[y, nx] += e * (7 / 16)
            if y + 1 < h:
                if 0 <= x - dx < w and cov[y + 1, x - dx]:
                    work[y + 1, x - dx] += e * (3 / 16)
                if cov[y + 1, x]:
                    work[y + 1, x] += e * (5 / 16)
                if 0 <= nx < w and cov[y + 1, nx]:
                    work[y + 1, nx] += e * (1 / 16)
    return out


def quantize(rgb: np.ndarray, palette, colors: Sequence[int] | None = None, dither: str = "floyd",
             coverage: np.ndarray | None = None, mix_penalty: float = MIX_PENALTY) -> np.ndarray:
    """RGB (h, w, 3) -> palette indices (uint8). `colors` - allowed indices (default all);
    pixels outside `coverage` get 0 and take no part in dithering."""
    if dither not in DITHERS:
        raise ValueError("dither: %s" % "|".join(DITHERS))
    full = _pal.palette_array(palette).astype(np.float32)
    allowed = np.array(sorted(colors) if colors is not None else range(len(full)), np.int64)
    pal = full[allowed]
    rgb = np.asarray(rgb, np.float32)[..., :3]
    h, w = rgb.shape[:2]
    cov = np.ones((h, w), bool) if coverage is None else np.asarray(coverage, bool)
    if dither == "none" or len(pal) == 1:
        k = _nearest(rgb, pal)
    elif dither == "floyd":
        k = _floyd(rgb, pal, cov)
    else:
        mat = _BAYER4 if dither == "bayer" else _BAYER2
        n = mat.size
        thr = ((mat + 0.5) / n)[np.arange(h)[:, None] % mat.shape[0], np.arange(w)[None] % mat.shape[1]]
        k = _bayer_pairs(rgb.reshape(-1, 3), pal, thr.reshape(-1), mix_penalty).reshape(h, w)
    out = allowed[k].astype(np.uint8)
    out[~cov] = 0
    return out


# -- geometry -------------------------------------------------------------------------------------

def _bbox(mask: np.ndarray):
    ys, xs = np.nonzero(mask)
    if not len(ys):
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def content_box(template: Sprite, mask: Sprite | None = None, by: str | None = None):
    """Rectangle (x0, y0, x1, y1) of the object in the template: the mask hole (aligned to the template)
    or non-zero pixels; a mask template: its zeros. Empty -> whole sprite."""
    full = (0, 0, template.width, template.height)
    if template.is_mask:
        box = _bbox(template.pixels == 0)
    elif mask is not None:
        by = by or _best_alignment(mask, template)
        box = _bbox(mask.aligned_to(template, fill=mask.ncolors - 1, by=by) == 0)
    else:
        box = _bbox(template.pixels != 0)
    return box or full


def _trim(im: Image.Image) -> Image.Image:
    a = np.array(im.getchannel("A"))
    box = _bbox(a > 24)
    if box is None:
        return im
    return im.crop(box)


def _resize_rgba(im: Image.Image, w: int, h: int, sharpen: bool) -> np.ndarray:
    """RGBA -> float (h, w, 4) 0..255, scaling with premultiplied alpha, optionally sharpened."""
    src_w, src_h = im.size
    pm = im.convert("RGBa")
    # strong downscaling: first BOX to ~3x the target (averages), then LANCZOS
    if src_w > 3 * w and src_h > 3 * h:
        pm = pm.resize((max(w * 3, 1), max(h * 3, 1)), Image.Resampling.BOX)
    pm = pm.resize((max(w, 1), max(h, 1)), Image.Resampling.LANCZOS)
    straight = np.array(pm.convert("RGBA"), np.float32)
    if sharpen and w >= 3 and h >= 3:
        rgb_img = Image.fromarray(straight[..., :3].clip(0, 255).astype(np.uint8), "RGB")
        sh = np.array(rgb_img.filter(ImageFilter.UnsharpMask(radius=1.0, percent=70, threshold=2)),
                      np.float32)
        a = straight[..., 3]
        inner = (a >= 250)
        inner = inner & ~_grow(~inner, 1)       # interior only - the edge does not pick up a dark fringe
        straight[..., :3] = np.where(inner[..., None], sh, straight[..., :3])
    return straight


def _place(im: Image.Image, W: int, H: int, box, fit: str, anchor: str, scale: int = 1,
           sharpen: bool = True) -> np.ndarray:
    """Image fitted into the `box` area of a W x H canvas (everything x `scale`) -> float RGBA."""
    if fit not in FITS:
        raise ValueError("fit: %s" % "|".join(FITS))
    x0, y0, x1, y1 = (v * scale for v in box)
    bw, bh = x1 - x0, y1 - y0
    canvas = np.zeros((H * scale, W * scale, 4), np.float32)
    sw, sh = im.size
    if fit == "stretch":
        tw, th = bw, bh
    else:
        f = (min if fit == "contain" else max)(bw / sw, bh / sh)
        tw, th = max(1, round(sw * f)), max(1, round(sh * f))
    big_reduction = sw > 2 * tw and sh > 2 * th
    arr = _resize_rgba(im, tw, th, sharpen and big_reduction)
    # position within the box
    if anchor == "center":
        ox, oy = x0 + (bw - tw) // 2, y0 + (bh - th) // 2
    elif anchor == "bottom":
        ox, oy = x0 + (bw - tw) // 2, y1 - th
    elif anchor == "top":
        ox, oy = x0 + (bw - tw) // 2, y0
    else:
        raise ValueError("anchor: center|bottom|top")
    # crop to the canvas (cover may stick out)
    cx0, cy0 = max(ox, x0), max(oy, y0)
    cx1, cy1 = min(ox + tw, x1), min(oy + th, y1)
    if cx1 > cx0 and cy1 > cy0:
        canvas[cy0:cy1, cx0:cx1] = arr[cy0 - oy:cy1 - oy, cx0 - ox:cx1 - ox]
    return canvas


# -- image -> sprite ------------------------------------------------------------------------------

def _palette_for(kind: str, palette):
    return palette if palette is not None else _pal.palette_for(kind)


def image_to_sprite(img, template: Sprite, kind: str | None = None, dither: str = "floyd",
                    fit: str = "contain", bg_key=None, *, colors="all", palette=None,
                    mask: Sprite | None = None, region: str = "content", anchor: str = "bottom",
                    small: bool | None = None, bg_tol: float = 48.0,
                    mix_penalty: float = MIX_PENALTY, trim: bool = True) -> Sprite:
    """Image -> sprite with the template's size and header (hot spot, position, plane map).

    `kind`: "ega" | "cga" (default as the template); `dither`: floyd | bayer | bayer2 | none;
    `fit`: contain | cover | stretch; `bg_key`: None (image alpha), "auto", "#rrggbb", (r, g, b);
    `colors`: "all" | "layout" | list of indices; `mask`: the template's paired mask (defines the content
    box); `region`: "content" (object box in the template) | "full" (whole sprite);
    `small`: force "dominant color" mode (None = automatic); `mix_penalty` - how
    eagerly Bayer mixes colors (`MIX_PENALTY`); `trim=False` - no cropping of the source to the
    object (image already prepared at slot size: ``region="full", fit="stretch"``).

    A template that is a mask yields a mask (0 = object, 15/3 = background). The result has a ``coverage`` attribute.
    """
    kind = kind or template.kind
    ncol = 16 if kind == "ega" else 4
    pal = _palette_for(kind, palette)
    im = load_image(img)
    if bg_key is not None:
        im = key_background(im, bg_key, bg_tol)
    if trim:
        im = _trim(im)
    W, H = template.width, template.height
    box = content_box(template, mask) if region == "content" else (0, 0, W, H)
    if region not in ("content", "full"):
        raise ValueError("region: content|full")
    bw, bh = box[2] - box[0], box[3] - box[1]
    allowed = _colors(colors, template if kind == template.kind else None, ncol)
    if small is None:
        small = min(bw, bh) < SMALL_SIDE
    if small:
        k = SMALL_FACTOR
        hi = _place(im, W, H, box, fit, anchor, scale=k)
        cov_hi = hi[..., 3] >= 255 * ALPHA_THRESHOLD
        idx_hi = quantize(hi[..., :3], pal, allowed, "none", cov_hi)
        cov_b = cov_hi.reshape(H, k, W, k).transpose(0, 2, 1, 3).reshape(H, W, k * k)
        idx_b = idx_hi.reshape(H, k, W, k).transpose(0, 2, 1, 3).reshape(H, W, k * k)
        frac = cov_b.mean(-1)
        # a thin object (post narrower than an output pixel) must not vanish: threshold relative to
        # the best covered block
        coverage = frac >= min(SMALL_COVERAGE, 0.5 * float(frac.max()))
        coverage &= frac > 0
        counts = np.stack([((idx_b == c) & cov_b).sum(-1) for c in range(ncol)], -1)
        px = counts.argmax(-1).astype(np.uint8)
        px[~coverage] = 0
    else:
        arr = _place(im, W, H, box, fit, anchor)
        coverage = arr[..., 3] >= 255 * ALPHA_THRESHOLD
        px = quantize(arr[..., :3], pal, allowed, dither, coverage, mix_penalty)
    if template.is_mask:
        full = ncol - 1
        px = np.where(coverage, 0, full).astype(np.uint8)
    out = Sprite(template.name, px, kind, template.hot_x, template.hot_y, template.x, template.y,
                 template.planemap if kind == template.kind else None)
    out.mask_of = template.mask_of
    out.coverage = coverage
    return out


def make_mask(sprite: Sprite, template: Sprite | None = None, grow: int = 0,
              by: str = "hot") -> Sprite:
    """AND mask for an image: 0 where the object is (`sprite.coverage` or pixels != 0), the rest
    15 (EGA) / 3 (CGA). With `template` (mask from the archive) - the template's size and header, shape
    aligned by the hot spot (``by="hot"``) or position (``by="pos"``); `grow` - how many
    pixels the mask is larger than the object (black outline, as in some of the game masks)."""
    cov = getattr(sprite, "coverage", None)
    if cov is None or cov.shape != sprite.pixels.shape:
        cov = sprite.pixels != 0
    if grow:
        cov = _grow(cov, grow)
    full = sprite.ncolors - 1
    if template is not None:
        probe = Sprite(sprite.name, cov.astype(np.uint8), sprite.kind, sprite.hot_x, sprite.hot_y,
                       sprite.x, sprite.y)
        placed = probe.aligned_to(template, fill=0, by=by).astype(bool)
        px = np.where(placed, 0, full).astype(np.uint8)
        m = Sprite(template.name, px, sprite.kind, template.hot_x, template.hot_y, template.x,
                   template.y, template.planemap if template.kind == sprite.kind else None)
        m.coverage = placed
    else:
        name = sprite.name.rstrip("\0 ")[:3] + "M"
        m = Sprite(name, np.where(cov, 0, full).astype(np.uint8), sprite.kind, sprite.hot_x,
                   sprite.hot_y, sprite.x, sprite.y, bytes((0x0F, 0x00, 0x00, 0x00)))
        m.coverage = cov
    m.mask_of = sprite.name
    return m


def _clip_to_mask(img: Sprite, mask: Sprite, by: str) -> None:
    """Zeroes image pixels outside the mask hole (the image is OR-ed onto the background)."""
    full = mask.ncolors - 1
    hole = mask.aligned_to(img, fill=full, by=by) == 0
    img.pixels = np.where(hole, img.pixels, 0).astype(np.uint8)
    cov = getattr(img, "coverage", None)
    img.coverage = hole if cov is None else (cov & hole)


def convert_pair(img, template: Sprite, mask_template: Sprite | None = None, *, grow: int = 0,
                 **kw) -> tuple[Sprite, Sprite | None]:
    """Image -> (image, mask) for a pair from the archive. Without `mask_template` mask = None.

    The mask has the size and header of `mask_template`, alignment as in the original pair; the image is
    zeroed outside the mask hole."""
    if mask_template is None:
        return image_to_sprite(img, template, mask=None, **kw), None
    by = _best_alignment(mask_template, template)
    sprite = image_to_sprite(img, template, mask=mask_template, **kw)
    mask = make_mask(sprite, mask_template, grow=grow, by=by)
    _clip_to_mask(sprite, mask, by)
    return sprite, mask


# -- EGA -> CGA -----------------------------------------------------------------------------------

def _reframe(px: np.ndarray, src: Sprite, dst: Sprite, fill: int) -> np.ndarray:
    probe = Sprite(src.name, px, "ega", src.hot_x, src.hot_y, src.x, src.y)
    return probe.aligned_to(dst, fill=fill, by="hot")


def ega_to_cga(sprite: Sprite, template: Sprite | None = None, method: str = "nearest",
               dither: str = "bayer", coverage: np.ndarray | None = None) -> Sprite:
    """EGA sprite -> CGA (game palette). `method`: ``"nearest"`` (nearest colors + dithering)
    or ``"game"`` (2x2 patterns `EGA_TO_CGA_GAME`). Masks: 15 -> 3, 0 -> 0, no dithering.

    `template` (sprite from `.PCS`) gives the size and header; a different size -> image moved
    by the hot spot (no scaling). `coverage` - object shape (default
    `sprite.coverage` or pixels != 0); outside it the result = 0."""
    if sprite.kind != "ega":
        raise ValueError(tr("%s nie jest sprite'em EGA", "%s is not an EGA sprite") % sprite.name)
    is_mask = sprite.is_mask or (template is not None and template.is_mask)
    cov = coverage if coverage is not None else getattr(sprite, "coverage", None)
    if cov is None or cov.shape != sprite.pixels.shape:
        cov = sprite.pixels != 0
    px, c = sprite.pixels, cov
    tgt = template
    if tgt is not None and (tgt.width, tgt.height, tgt.hot_x, tgt.hot_y) != (
            sprite.width, sprite.height, sprite.hot_x, sprite.hot_y):
        px = _reframe(px, sprite, tgt, 15 if is_mask else 0)
        c = _reframe(c.astype(np.uint8), sprite, tgt, 0).astype(bool)
    h, w = px.shape
    if is_mask:
        out_px = np.where(px == 15, 3, 0).astype(np.uint8)
        c = out_px == 0
    elif method == "game":
        pat = np.array([EGA_TO_CGA_GAME[i] for i in range(16)], np.uint8).reshape(16, 2, 2)
        yy, xx = np.arange(h)[:, None] & 1, np.arange(w)[None] & 1
        out_px = pat[px, yy, xx]
        out_px[~c] = 0
    elif method == "nearest":
        rgb = _pal.palette_array("ega").astype(np.float32)[px]
        out_px = quantize(rgb, "cga", None, dither, c)
    else:
        raise ValueError("method: nearest|game")
    if tgt is not None:
        out = Sprite(tgt.name, out_px, "cga", tgt.hot_x, tgt.hot_y, tgt.x, tgt.y,
                     tgt.planemap if tgt.kind == "cga" else None)
    else:
        out = Sprite(sprite.name, out_px, "cga", sprite.hot_x, sprite.hot_y, sprite.x, sprite.y)
    out.mask_of = sprite.mask_of
    out.coverage = c
    return out


def pair_to_cga(img: Sprite, mask: Sprite | None, img_tpl: Sprite | None = None,
                mask_tpl: Sprite | None = None, **kw) -> tuple[Sprite, Sprite | None]:
    """EGA pair (image, mask) -> CGA pair. The mask is mapped exactly, the image zeroed outside its
    hole (shared shape, also when the CGA templates differ in size from the EGA ones)."""
    cimg = ega_to_cga(img, img_tpl, **kw)
    if mask is None:
        return cimg, None
    cmask = ega_to_cga(mask, mask_tpl)
    by = _best_alignment(mask_tpl, img_tpl) if (mask_tpl is not None and img_tpl is not None) \
        else "hot"
    _clip_to_mask(cimg, cmask, by)
    return cimg, cmask


# -- scale series ---------------------------------------------------------------------------------

def series_pairs(templates: Iterable[Sprite]) -> dict[str, str]:
    """Image -> its mask among the templates (by `mask_of` set by `find_mask_pairs`)."""
    ts = list(templates)
    names = {t.name for t in ts}
    return {t.mask_of: t.name for t in ts if t.mask_of is not None and t.mask_of in names}


def rescale_series(img, templates: Sequence[Sprite], **kw) -> list[Sprite]:
    """One image -> a whole series (e.g. 5 scales of a scenery object, 8 car sizes).

    Templates may include masks (recognized by `mask_of`, set by `find_mask_pairs`) -
    they are built from their image's shape. Result in `templates` order. Small sizes go
    through "dominant color" mode (`SMALL_SIDE`); `kw` parameters as in `image_to_sprite`
    (plus `grow` for masks)."""
    src = load_image(img)
    bg_key = kw.pop("bg_key", None)
    if bg_key is not None:
        src = key_background(src, bg_key, kw.pop("bg_tol", 48.0))
    grow = kw.pop("grow", 0)
    by_name = {t.name: t for t in templates}
    pairs = series_pairs(templates)
    mask_names = set(pairs.values())
    done: dict[str, Sprite] = {}
    for t in templates:
        if t.name in mask_names:
            continue
        if t.name in pairs:
            s, m = convert_pair(src, t, by_name[pairs[t.name]], grow=grow, **kw)
            done[t.name], done[m.name] = s, m
        else:
            done[t.name] = image_to_sprite(src, t, **kw)
    return [done[t.name] for t in templates]


# -- preview --------------------------------------------------------------------------------------

def composite(img: Sprite, mask: Sprite | None = None, background=(85, 85, 255), scale: int = 1,
              palette=None, by: str | None = None) -> Image.Image:
    """Preview as in the game: ``(background AND mask) OR image`` on a solid background.

    The canvas covers the image and the mask (the mask can be larger - in the game AND also clears its excess).
    `background` - RGB color (the nearest palette color is used) or a palette index."""
    pal = _pal.palette_array(_palette_for(img.kind, palette))
    full = img.ncolors - 1
    if isinstance(background, int):
        bg_idx = background
    else:
        bg_idx = int(_nearest(np.asarray(background, np.float32), pal.astype(np.float32)))
    by = by or (_best_alignment(mask, img) if mask is not None else "hot")

    def origin(s: Sprite):          # top left corner in the shared coordinate system
        return (-s.hot_x, -s.hot_y) if by == "hot" else (s.x, s.y)

    parts = [img] + ([mask] if mask is not None else [])
    x0 = min(origin(s)[0] for s in parts)
    y0 = min(origin(s)[1] for s in parts)
    x1 = max(origin(s)[0] + s.width for s in parts)
    y1 = max(origin(s)[1] + s.height for s in parts)
    field = np.full((y1 - y0, x1 - x0), bg_idx, np.uint8)
    if mask is not None:
        mx, my = origin(mask)
        field[my - y0:my - y0 + mask.height, mx - x0:mx - x0 + mask.width] &= mask.pixels
    ix, iy = origin(img)
    field[iy - y0:iy - y0 + img.height, ix - x0:ix - x0 + img.width] |= img.pixels
    out = Image.fromarray(pal[field], "RGB")
    if scale != 1:
        out = out.resize((out.width * scale, out.height * scale), Image.Resampling.NEAREST)
    return out
