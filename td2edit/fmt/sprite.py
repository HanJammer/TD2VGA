# -----------------------------------------------------------------------
# Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""TD2 sprites: resources of `.PES` (EGA, 16 colors) and `.PCS` (CGA, 4 colors) archives.

Header (16 B): ``u16 width_bytes, u16 height, s16 hot_x, s16 hot_y, s16 x, s16 y, u8 pm[4]``,
then pixel data. Source: ref/test-drive-2-sdl3/FORMATS.md ("Sprite resource"),
port/spec/platform.md 4.2, 4.22 and 5.1.

EGA (`.PES`), plane map `pm`:

* ``pm[k] & 0x0F`` - stored block k (1 bit/pixel, ``width_bytes x height`` B) goes to these
  color planes; the block list ends at the first ``pm[k]`` with a zero low nibble;
* ``pm[0] >> 4`` - planes cleared in the sprite rectangle (REPLACE and AND blits);
* ``pm[1] >> 4`` - planes set (REPLACE, OR) or inverted (XOR);
* ``pm[2] >> 4`` - bit k = block k stored in columns (the "UNFLIP" loader reverses this once after loading);
* ``pm[3] >> 4`` - padding bytes after each block (0 in all game files).

CGA (`.PCS`): one block of 2 bits/pixel (4 pixels per byte, high bits = left pixel);
``pm[2] >> 4`` is the storage mode: 0 rows, 1 columns, 2 columns with each column
"even rows first, then odd", 3 even rows as a column block, then
odd ones. The rest of the plane map is ignored by TD2CGA (sometimes holds garbage) - we preserve it.

Encoding (`Sprite.to_resource`):

* always a real encoding from the pixels (no stored original bytes); for unchanged
  pixels the output equals the original byte for byte, because no game sprite repeats a plane bit
  in the block list, so pixels <-> blocks is a bijection;
* EGA: if the new pixels fit the original layout (constant planes have a constant value, planes
  from a shared block have equal bits), the layout (with column flags) is kept. If not -
  we switch to `FULL_PLANEMAP` = ``01 02 04 08``: four blocks stored in rows, one per plane,
  no constant planes. Why this is safe: the blitter (platform.md 4.2) first performs the constant
  operations (REPLACE/AND: ``pm[0]>>4`` -> clear; REPLACE/OR: ``pm[1]>>4`` -> set; XOR:
  ``pm[1]>>4`` -> invert), then for each block ``plane = OP(plane, block)``. A cleared plane
  gives the same as a stored block of zeros (REPLACE: 0, AND: 0, OR and XOR: unchanged - and there the game
  does not clear either), a set plane the same as a block of ones (REPLACE and OR: 1, AND: unchanged - as in the game,
  XOR: invert), and a block for several planes the same as several identical blocks. So every original
  layout is, under every operation, equivalent to a 4-plane layout with the same pixels.
  ``01 02 04 08`` occurs 198 times in the game (e.g. ``roof``, ``wnd2``); storing in rows bypasses the
  UNFLIP buffer (8032 B), and having no constant planes avoids the EGA bug in screen blits with ``x & 7 != 0``
  (platform.md 9.1 #1). Cost: 4 blocks instead of 1-3, i.e. a larger file;
* CGA: every storage mode is a bijection, so the plane map is always kept (a new sprite without
  a template: ``01 02 04 08``, mode 0 - the most common map in `.PCS`).

Masks: AND blit of the mask, then OR of the image (e.g. ``carM`` + ``carS`` in the showroom, game_flow.md). In a mask
pixel 15 (all planes 1) = transparent background, 0 = image area; the image is 0 outside the shape.
Mask-image pairs are found by `find_mask_pairs` (name rules from scene_render.md 3.5 + pixel
check).

CLI::

    python -m td2edit.fmt.sprite export FILE.PES DIR [--scale N]
    python -m td2edit.fmt.sprite sheet FILE.PES [FILE.PCS ...] OUT.png [--scale N]
"""
from __future__ import annotations

import struct
import sys
from collections.abc import Mapping
from pathlib import Path

import numpy as np

from . import palette as _pal
from ..i18n import tr

__all__ = ["Sprite", "FULL_PLANEMAP", "CGA_PLANEMAP", "find_mask_pairs", "load_sprites",
           "contact_sheet"]

FULL_PLANEMAP = bytes((0x01, 0x02, 0x04, 0x08))
"""EGA fallback layout: 4 blocks in rows, block k -> plane k, no constant planes."""
CGA_PLANEMAP = bytes((0x01, 0x02, 0x04, 0x08))
"""Map for a new CGA sprite (mode 0 = rows)."""

UNFLIP_SCRATCH = 0x1F6 * 16     # loader buffer for a column block (8032 B)
_HDR = struct.Struct("<HHhhhh4s")


def _stored_masks(pm: bytes) -> list[int]:
    out = []
    for v in pm:
        if not v & 0x0F:
            break
        out.append(v & 0x0F)
    return out


def _cga_unflip(px: np.ndarray, w: int, h: int, mode: int) -> np.ndarray:
    """Block stored in mode `mode` -> rows (h, w)."""
    if mode == 0:
        return px.reshape(h, w)
    if mode == 1:
        return px.reshape(w, h).T
    out = np.zeros((h, w), np.uint8)
    ne, no = (h + 1) // 2, h // 2
    if mode == 2:
        col = px.reshape(w, h)
        out[0::2] = col[:, :ne].T
        out[1::2] = col[:, ne:].T
        return out
    if mode == 3:
        out[0::2] = px[:w * ne].reshape(w, ne).T
        out[1::2] = px[w * ne:w * ne + w * no].reshape(w, no).T
        return out
    raise ValueError(tr("nieobsługiwany tryb CGA %d (gra odrzuca >= 4)",
                        "unsupported CGA mode %d (the game rejects >= 4)") % mode)


def _cga_flip(rows: np.ndarray, mode: int) -> np.ndarray:
    """Inverse of `_cga_unflip`: rows (h, w) -> bytes stored in mode `mode`."""
    h, w = rows.shape
    if mode == 0:
        return rows.reshape(-1)
    if mode == 1:
        return rows.T.reshape(-1)
    ne = (h + 1) // 2
    if mode == 2:
        col = np.empty((w, h), np.uint8)
        col[:, :ne] = rows[0::2].T
        col[:, ne:] = rows[1::2].T
        return col.reshape(-1)
    if mode == 3:
        return np.concatenate([rows[0::2].T.reshape(-1), rows[1::2].T.reshape(-1)])
    raise ValueError(tr("nieobsługiwany tryb CGA %d (gra odrzuca >= 4)",
                        "unsupported CGA mode %d (the game rejects >= 4)") % mode)


class Sprite:
    """Sprite as an array of palette indices (h, w) + header and storage layout from the original."""

    def __init__(self, name: str, pixels: np.ndarray, kind: str = "ega", hot_x: int = 0,
                 hot_y: int = 0, x: int = 0, y: int = 0, planemap: bytes | None = None,
                 extra: bytes = b"", pads: list[bytes] | None = None):
        if kind not in ("ega", "cga"):
            raise ValueError(tr("kind musi być 'ega' albo 'cga'", "kind must be 'ega' or 'cga'"))
        self.name = name
        self.kind = kind
        self.pixels = np.ascontiguousarray(pixels, dtype=np.uint8)
        if self.pixels.ndim != 2:
            raise ValueError(tr("pixels musi być tablicą 2D (h, w)", "pixels must be a 2D array (h, w)"))
        self.hot_x, self.hot_y, self.x, self.y = hot_x, hot_y, x, y
        if planemap is None:
            planemap = FULL_PLANEMAP if kind == "ega" else CGA_PLANEMAP
        self.planemap = bytes(planemap)
        if len(self.planemap) != 4:
            raise ValueError(tr("planemap ma 4 bajty", "planemap has 4 bytes"))
        self.extra = bytes(extra)           # bytes after the blocks (e.g. EC_4.PCS mtn2)
        self.pads = list(pads) if pads else None   # padding after blocks (pm[3] >> 4), original
        self.mask_of: str | None = None     # image name, if this sprite is its mask

    # -- properties ---------------------------------------------------------------------------

    @property
    def width(self) -> int:
        return int(self.pixels.shape[1])

    @property
    def height(self) -> int:
        return int(self.pixels.shape[0])

    @property
    def ppb(self) -> int:
        """Pixels per byte: 8 (EGA) or 4 (CGA)."""
        return 8 if self.kind == "ega" else 4

    @property
    def width_bytes(self) -> int:
        return -(-self.width // self.ppb)

    @property
    def ncolors(self) -> int:
        return 16 if self.kind == "ega" else 4

    @property
    def is_mask(self) -> bool:
        """AND mask: `find_mask_pairs` marked the sprite as a mask, or the name ends with 'M'
        and the pixels are two-tone 0/15 (otherwise ``wndM`` - a window animation frame - would be a mask)."""
        if self.mask_of is not None:
            return True
        return self.name.rstrip("\0 ").endswith("M") and _is_two_tone(self)

    def copy(self) -> "Sprite":
        s = Sprite(self.name, self.pixels.copy(), self.kind, self.hot_x, self.hot_y, self.x,
                   self.y, self.planemap, self.extra, self.pads)
        s.mask_of = self.mask_of
        return s

    def __repr__(self) -> str:
        return "Sprite(%r, %s, %dx%d, hot=(%d,%d), pos=(%d,%d), pm=%s)" % (
            self.name, self.kind, self.width, self.height, self.hot_x, self.hot_y, self.x, self.y,
            self.planemap.hex())

    # -- decoding -----------------------------------------------------------------------------

    @classmethod
    def from_resource(cls, name: str, data: bytes, kind: str) -> "Sprite":
        data = bytes(data)
        if len(data) < 16:
            raise ValueError(tr("%s: za krótki zasób (%d B)", "%s: resource too short (%d B)") % (name, len(data)))
        wb, h, hx, hy, x, y, pm = _HDR.unpack_from(data, 0)
        if kind == "ega":
            pixels, extra, pads = _decode_ega(data, wb, h, pm)
        elif kind == "cga":
            pixels, extra, pads = _decode_cga(data, wb, h, pm)
        else:
            raise ValueError(tr("kind musi być 'ega' albo 'cga'", "kind must be 'ega' or 'cga'"))
        return cls(name, pixels, kind, hx, hy, x, y, pm, extra, pads)

    # -- encoding -----------------------------------------------------------------------------

    def _check_pixels(self) -> None:
        if self.pixels.size and int(self.pixels.max()) >= self.ncolors:
            raise ValueError(tr("%s: indeks koloru >= %d", "%s: colour index >= %d") % (self.name, self.ncolors))
        if self.width % self.ppb:
            raise ValueError(tr("%s: szerokość %d nie jest wielokrotnością %d",
                                "%s: width %d is not a multiple of %d") % (
                self.name, self.width, self.ppb))
        if self.width_bytes > 255 or self.height > 255:
            raise ValueError(tr("%s: blitter mnoży szerokość w bajtach i wysokość 8-bitowo (maks. 255)",
                                "%s: the blitter multiplies the byte width and height in 8 bits (max 255)")
                             % self.name)

    def fits_planemap(self, planemap: bytes | None = None) -> bool:
        """Whether the pixels can be stored in the `planemap` layout (default: current) losslessly."""
        pm = bytes(planemap) if planemap is not None else self.planemap
        if self.kind == "cga":
            return True
        blob = bytes(16) + _encode_ega(self.pixels, pm, self.pads)
        dec, _, _ = _decode_ega(blob, self.width_bytes, self.height, pm)
        return np.array_equal(dec, self.pixels)

    def layout_for_encoding(self) -> bytes:
        """Plane map `to_resource` will use: the current one if the pixels fit, otherwise
        `FULL_PLANEMAP` (EGA). Column flags are dropped when a block would exceed the UNFLIP buffer."""
        pm = self.planemap
        if self.kind == "cga":
            return pm
        if (pm[2] >> 4) and not (pm[3] >> 4) and self.width_bytes * self.height > UNFLIP_SCRATCH:
            pm = bytes((pm[0], pm[1], pm[2] & 0x0F, pm[3]))
        if self.fits_planemap(pm):
            return pm
        return FULL_PLANEMAP

    def to_resource(self, kind: str | None = None) -> bytes:
        """Resource (header + data). For unchanged pixels byte for byte as the original."""
        if kind is not None and kind != self.kind:
            raise ValueError(tr("sprite %s jest %s, nie %s (konwersja: gfx.convert)",
                                "sprite %s is %s, not %s (conversion: gfx.convert)") % (
                self.name, self.kind, kind))
        self._check_pixels()
        pm = self.layout_for_encoding()
        pads = self.pads if pm == self.planemap else None
        if self.kind == "ega":
            body = _encode_ega(self.pixels, pm, pads)
        else:
            body = _encode_cga(self.pixels, pm, pads)
        hdr = _HDR.pack(self.width_bytes, self.height, self.hot_x, self.hot_y, self.x, self.y, pm)
        return hdr + body + self.extra

    # -- images -------------------------------------------------------------------------------

    def palette(self, palette=None) -> list:
        return list(palette) if palette is not None else _pal.palette_for(self.kind)

    def to_image(self, palette=None):
        """PIL image in 'P' mode (pixel indices preserved, game EGA16/CGA palette)."""
        from PIL import Image
        img = Image.fromarray(self.pixels, "P")
        img.putpalette(_pal.flat_palette(self.palette(palette)))
        return img

    def to_rgba(self, mask: "Sprite | None" = None, palette=None):
        """RGBA image. With a mask (aligned by hotspot): transparent where
        the mask is 15 or absent. A mask alone: 15 = transparent, 0 = black."""
        from PIL import Image
        pal = _pal.palette_array(self.palette(palette))
        rgb = pal[self.pixels]
        alpha = np.full(self.pixels.shape, 255, np.uint8)
        full = self.ncolors - 1
        if mask is not None:
            m = mask.aligned_to(self, fill=full, by=_best_alignment(mask, self))
            alpha[m == full] = 0
        elif self.is_mask:
            alpha[self.pixels == full] = 0
        return Image.fromarray(np.dstack([rgb, alpha]), "RGBA")

    def aligned_to(self, other: "Sprite", fill: int = 0, by: str = "hot") -> np.ndarray:
        """Pixels of this sprite in the `other` rectangle, aligned by hotspot
        (``by="hot"``, "hot" blits: top-left corner = point - hot) or by own position
        (``by="pos"``, "own" blits: top-left corner = x, y)."""
        out = np.full(other.pixels.shape, fill, np.uint8)
        if by == "hot":
            dx, dy = other.hot_x - self.hot_x, other.hot_y - self.hot_y
        elif by == "pos":
            dx, dy = self.x - other.x, self.y - other.y
        else:
            raise ValueError("by = 'hot' | 'pos'")
        h, w = self.pixels.shape
        H, W = out.shape
        x0, y0 = max(0, dx), max(0, dy)
        x1, y1 = min(W, dx + w), min(H, dy + h)
        if x1 > x0 and y1 > y0:
            out[y0:y1, x0:x1] = self.pixels[y0 - dy:y1 - dy, x0 - dx:x1 - dx]
        return out

    @classmethod
    def from_image(cls, img, name: str, kind: str = "ega", template: "Sprite | None" = None,
                   palette=None, **header) -> "Sprite":
        """Sprite from an image already in the game palette.

        'P' image: indices taken directly (must be < 16 / < 4). Other modes: nearest palette
        color; in RGBA pixels with alpha < 128 become 0 (image) or 15/3 (mask). Width
        padded to a multiple of 8 (EGA) / 4 (CGA) - with zeros, or in a mask with the "transparent" color.
        Header (hot_x, hot_y, x, y, planemap) from `template`, overridden by `header`.
        """
        from PIL import Image  # noqa: F401
        ncol = 16 if kind == "ega" else 4
        is_mask = name.rstrip("\0 ").endswith("M") or bool(template is not None and template.is_mask)
        if img.mode == "P":
            px = np.array(img, np.uint8)
            if px.size and int(px.max()) >= ncol:
                raise ValueError(tr("indeks koloru >= %d w obrazie 'P'", "colour index >= %d in the 'P' image") % ncol)
        else:
            rgba = np.array(img.convert("RGBA"))
            px = _pal.nearest_indices(rgba[..., :3], palette or _pal.palette_for(kind))
            px[rgba[..., 3] < 128] = (ncol - 1) if is_mask else 0
        ppb = 8 if kind == "ega" else 4
        padw = -px.shape[1] % ppb
        if padw:
            px = np.pad(px, ((0, 0), (0, padw)), constant_values=(ncol - 1) if is_mask else 0)
        hdr = dict(hot_x=0, hot_y=0, x=0, y=0, planemap=None)
        if template is not None:
            if template.kind != kind:
                raise ValueError(tr("wzorzec jest %s, a sprite ma być %s",
                                    "the template is %s but the sprite should be %s") % (template.kind, kind))
            hdr.update(hot_x=template.hot_x, hot_y=template.hot_y, x=template.x, y=template.y,
                       planemap=template.planemap)
        hdr.update(header)
        return cls(name, px, kind, **hdr)


# -- codecs ---------------------------------------------------------------------------------------

def _decode_ega(data: bytes, wb: int, h: int, pm: bytes):
    masks = _stored_masks(pm)
    pad = pm[3] >> 4
    colflags = (pm[2] >> 4) if not pm[3] & 0xF0 else 0
    bs = wb * h
    need = 16 + len(masks) * (bs + pad)
    if len(data) < need:
        raise ValueError(tr("zasób EGA za krótki: %d B, potrzeba %d",
                            "EGA resource too short: %d B, need %d") % (len(data), need))
    stored = 0
    for m in masks:
        stored |= m
    idx = np.full((h, wb * 8), (pm[1] >> 4) & ~stored & 0x0F, np.uint8)
    pads = []
    o = 16
    for k, m in enumerate(masks):
        raw = np.frombuffer(data, np.uint8, count=bs, offset=o)
        rows = raw.reshape(wb, h).T if colflags >> k & 1 else raw.reshape(h, wb)
        idx |= np.unpackbits(rows, axis=1) * np.uint8(m)
        o += bs
        pads.append(data[o:o + pad])
        o += pad
    return idx, data[o:], (pads if pad else None)


def _encode_ega(pixels: np.ndarray, pm: bytes, pads: list[bytes] | None = None) -> bytes:
    h, w = pixels.shape
    masks = _stored_masks(pm)
    pad = pm[3] >> 4
    colflags = (pm[2] >> 4) if not pm[3] & 0xF0 else 0
    out = bytearray()
    done = 0
    for k, m in enumerate(masks):
        plane = (m & ~done & -(m & ~done)) or (m & -m)   # lowest not-yet-written plane of the block
        done |= m
        bits = (pixels >> (plane.bit_length() - 1)) & 1
        rows = np.packbits(bits, axis=1) if w else np.zeros((h, 0), np.uint8)
        out += (rows.T if colflags >> k & 1 else rows).tobytes()
        if pad:
            p = pads[k] if pads and k < len(pads) and len(pads[k]) == pad else bytes(pad)
            out += p
    return bytes(out)


def _decode_cga(data: bytes, wb: int, h: int, pm: bytes):
    pad = pm[3] >> 4
    mode = (pm[2] >> 4) if not pm[3] & 0xF0 else 0
    bs = wb * h
    if len(data) < 16 + bs + pad:
        raise ValueError(tr("zasób CGA za krótki: %d B, potrzeba %d",
                            "CGA resource too short: %d B, need %d") % (len(data), 16 + bs + pad))
    raw = np.frombuffer(data, np.uint8, count=bs, offset=16)
    rows = _cga_unflip(raw, wb, h, mode)
    px = np.empty((h, wb * 4), np.uint8)
    for j in range(4):
        px[:, j::4] = (rows >> (6 - 2 * j)) & 3
    o = 16 + bs
    pads = [data[o:o + pad]] if pad else None
    return px, data[o + pad:], pads


def _encode_cga(pixels: np.ndarray, pm: bytes, pads: list[bytes] | None = None) -> bytes:
    h, w = pixels.shape
    pad = pm[3] >> 4
    mode = (pm[2] >> 4) if not pm[3] & 0xF0 else 0
    rows = np.zeros((h, w // 4), np.uint8)
    for j in range(4):
        rows |= (pixels[:, j::4] & 3) << (6 - 2 * j)
    body = _cga_flip(rows, mode).tobytes()
    if pad:
        body += pads[0] if pads and len(pads[0]) == pad else bytes(pad)
    return body


# -- archives and masks ---------------------------------------------------------------------------

def load_sprites(path, kind: str | None = None) -> dict[str, Sprite]:
    """All sprites of a `.PES`/`.PCS` archive (name table order)."""
    from .archive import Archive
    path = Path(path)
    if kind is None:
        kind = "cga" if path.suffix.upper() == ".PCS" else "ega"
    arc = Archive.read_file(path)
    return {n: Sprite.from_resource(n, d, kind) for n, d in arc.entries}


def _is_two_tone(s: Sprite) -> bool:
    full = s.ncolors - 1
    return bool(s.pixels.size) and bool(np.all((s.pixels == 0) | (s.pixels == full)))


MASK_TOLERANCE = 0.05
"""Fraction of non-zero image pixels allowed to fall outside the mask "hole" (game data has
single sloppy pixels, e.g. DODGST carS has 1 in 10444)."""
NAMED_MASK_TOLERANCE = 0.35
"""Looser threshold for pairs given directly by names in the game code (xyNM, carM...): small CGA
sprites have masks shifted by a pixel (COP.PCS fc0M/fcr0: 24%)."""


def _mask_score(mask: Sprite, img: Sprite, by: str | None = None) -> float | None:
    """Fraction of non-zero image pixels lying where the mask is not 0. Alignment by
    hotspot or by position (`by`; None = the better of both). None if `mask` cannot
    be a mask (not two-tone 0/15)."""
    if mask is img or not _is_two_tone(mask) or not np.any(mask.pixels == 0):
        return None
    nz = img.pixels != 0
    best = None
    for b in ((by,) if by else ("hot", "pos")):
        m = mask.aligned_to(img, fill=mask.ncolors - 1, by=b)
        sc = float(np.sum(nz & (m != 0))) / max(1, int(np.sum(nz)))
        best = sc if best is None else min(best, sc)
    return best


def _best_alignment(mask: Sprite, img: Sprite) -> str:
    sh, sp = _mask_score(mask, img, "hot"), _mask_score(mask, img, "pos")
    if sh is None or sp is None or sh <= sp:
        return "hot"
    return "pos"


def _ok(mask: Sprite, img: Sprite, tol: float = MASK_TOLERANCE) -> bool:
    sc = _mask_score(mask, img)
    return sc is not None and sc <= tol


# Name pairs from the game code (scene_render.md 3.5, 5.5; game_flow.md): mask -> image
_EXPLICIT = {"copM": "xcop", "gnab": "gnob", "ARRW": "arrw", "carM": "carS", "hdcM": "hdcr"}
# Pairs differing in case: prefix (lowercase) -> whether the mask is written in lowercase
_CASE_MASK_LOWER = {"sm": True, "md": True, "lg": True, "hg": True, "cp": True,
                    "rck": False, "wed": False, "lin": False, "rcf": False, "lcf": False,
                    "gst": False, "smk": False, "govr": False}


def _case_rule(a: str, b: str) -> bool | None:
    """True if, per game convention, `a` is the mask of the pair (a, b) that differs in case."""
    low = a.lower()
    for pre in sorted(_CASE_MASK_LOWER, key=len, reverse=True):
        if low.startswith(pre):
            # the position of the case difference decides which name is "lowercase"
            diff = [i for i in range(len(a)) if a[i] != b[i]]
            a_lower = all(a[i].islower() for i in diff)
            return a_lower == _CASE_MASK_LOWER[pre]
    return None


def find_mask_pairs(sprites: Mapping[str, Sprite]) -> dict[str, str]:
    """Image -> mask (AND) pairs in one archive. Sets `mask_of` in the masks found.

    Name rules from the game code (scene_render.md 3.5/5.5, game_flow.md):

    * ``xyNM`` -> ``xy?N``: fc0M/fcr0, rc0M/rcr0, fa0M/fac0, ra0M/rac0, gu0M/guy0, co0M/cop0,
      coAM/copA; explicit: carM/carS, hdcM/hdcr, copM/xcop, gnab/gnob, ARRW/arrw;
    * names differing in one letter, where the mask has "a": sa30/sp30, gsa2/gsn2, twa0/twt0,
      rta2/rtn2 (road sign masks - uncertain, inferred from names and pixels);
    * names differing in case: sceneries sm/md/lg/hg - mask lowercase; rocks and decorations
      rck/wed/lin, cliffs rcf/lcf (rcfA/rcfa), GST/SMK/GOVR in ROAD - mask uppercase; COP cp/CP -
      mask lowercase; others - decided by the border (a mask has a "transparent" border of 15).

    Each pair must pass the pixel check: the mask is two-tone 0/15, and at most
    `MASK_TOLERANCE` (pairs from names: `NAMED_MASK_TOLERANCE`) of the image's non-zero pixels outside its
    zeros, aligned by hotspot or by position (hdcM/hdcr have different hot
    but the same position - drawn with an "own" blit). That is why e.g. ``wndM`` (a window
    animation frame from P959.SS, colored) is not a mask.
    """
    names = list(sprites)
    key = {n: n.rstrip("\0 ") for n in names}
    by_key = {key[n]: n for n in names}
    pairs: dict[str, str] = {}
    masks: set[str] = set()

    def take(img: str, mask: str, tol: float = MASK_TOLERANCE) -> bool:
        if img in pairs or img in masks or mask in masks or mask in pairs:
            return False
        if not _ok(sprites[mask], sprites[img], tol):
            return False
        pairs[img] = mask
        masks.add(mask)
        return True

    # 1) explicit pairs and masks with a name ending in 'M'
    for mk, ik in _EXPLICIT.items():
        if mk in by_key and ik in by_key:
            take(by_key[ik], by_key[mk], NAMED_MASK_TOLERANCE)
    for mn in names:
        k = key[mn]
        if len(k) != 4 or not k.endswith("M") or mn in masks:
            continue
        cands = [n for n in names if len(key[n]) == 4 and not key[n].endswith("M")
                 and key[n][:2] == k[:2] and key[n][3] == k[2]]
        cands += [n for n in names if len(key[n]) == 4 and not key[n].endswith("M")
                  and key[n][:3] == k[:3]]
        scored = [(_mask_score(sprites[mn], sprites[c]), c) for c in cands if c not in pairs]
        scored = sorted((sc, c) for sc, c in scored if sc is not None)
        for _, c in scored:
            if take(c, mn, NAMED_MASK_TOLERANCE):
                break
    # 2) one letter differs, the mask has 'a'
    for a in names:
        ka = key[a]
        if a in masks or a in pairs or len(ka) != 4:
            continue
        for b in names:
            kb = key[b]
            if b == a or len(kb) != 4:
                continue
            diff = [i for i in range(4) if ka[i] != kb[i]]
            if len(diff) == 1 and ka[diff[0]] == "a" and kb[diff[0]].isalpha() \
                    and kb[diff[0]].lower() != "a" and take(b, a):
                break
    # 3) letter case
    for a in names:
        if a in masks or a in pairs:
            continue
        ka = key[a]
        for b in names:
            kb = key[b]
            if b == a or b in masks or b in pairs or len(kb) != len(ka) or ka.lower() != kb.lower():
                continue
            rule = _case_rule(ka, kb)
            # a pair from the game's naming convention gets the looser check (EC_0 HG92/hg92: the PC mask
            # itself misses 11 % of the image), a pair guessed from pixels the strict one
            tol = MASK_TOLERANCE if rule is None else NAMED_MASK_TOLERANCE
            if rule is None:
                sa, sb = _mask_score(sprites[a], sprites[b]), _mask_score(sprites[b], sprites[a])
                if sa is not None and (sb is None or sa < sb or
                                       (sa == sb and _border_full(sprites[a]) >= _border_full(sprites[b]))):
                    rule = True
                else:
                    rule = False
            if (take(b, a, tol) if rule else take(a, b, tol)):
                break
    for img, m in pairs.items():
        sprites[m].mask_of = img
    return pairs


def _border_full(s: Sprite) -> float:
    p = s.pixels
    full = s.ncolors - 1
    edge = np.concatenate([p[0], p[-1], p[:, 0], p[:, -1]])
    return float(np.mean(edge == full)) if edge.size else 0.0


# -- contact sheet and CLI ------------------------------------------------------------------------

def contact_sheet(sprites: Mapping[str, Sprite], title: str = "", scale: int = 2,
                  max_width: int = 1280):
    """Contact sheet: each sprite (enlarged) with name, size and plane map."""
    from PIL import Image, ImageDraw
    pad, label_h = 6, 22
    cells = []
    for n, s in sprites.items():
        im = s.to_image().convert("RGB")
        if scale != 1:
            im = im.resize((max(1, im.width * scale), max(1, im.height * scale)), Image.NEAREST)
        cells.append((n, s, im))
    rows: list[list] = [[]]
    x = pad
    for c in cells:
        cw = max(c[2].width, 86) + pad
        if rows[-1] and x + cw > max_width:
            rows.append([])
            x = pad
        rows[-1].append(c)
        x += cw
    heights = [max((c[2].height for c in r), default=0) + label_h + pad for r in rows]
    W = max_width
    H = sum(heights) + pad + (20 if title else 0)
    sheet = Image.new("RGB", (W, H), (48, 48, 64))
    dr = ImageDraw.Draw(sheet)
    y = pad
    if title:
        dr.text((pad, 4), title, fill=(255, 255, 255))
        y += 20
    for r, rh in zip(rows, heights):
        x = pad
        for n, s, im in r:
            dr.text((x, y), "%s %dx%d" % (n.replace("\0", "_"), s.width, s.height),
                    fill=(255, 255, 160))
            dr.text((x, y + 10), s.planemap.hex() + (" M" if s.is_mask else ""),
                    fill=(170, 170, 200))
            dr.rectangle([x - 1, y + label_h - 1, x + im.width, y + label_h + im.height],
                         outline=(110, 110, 130))
            sheet.paste(im, (x, y + label_h))
            x += max(im.width, 86) + pad
        y += rh
    return sheet


def _main(argv: list[str]) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m td2edit.fmt.sprite",
                                 description="Eksport sprite'ów z archiwów .PES/.PCS Test Drive II")
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export", help="PNG (tryb P, indeksy palety) każdego zasobu")
    e.add_argument("plik")
    e.add_argument("katalog")
    e.add_argument("--scale", type=int, default=1)
    sh = sub.add_parser("sheet", help="arkusz kontaktowy jednego lub kilku archiwów")
    sh.add_argument("pliki", nargs="+", help="archiwa, ostatni argument = wyjściowy PNG")
    sh.add_argument("--scale", type=int, default=2)
    a = ap.parse_args(argv)
    from PIL import Image
    if a.cmd == "export":
        out = Path(a.katalog)
        out.mkdir(parents=True, exist_ok=True)
        sprites = load_sprites(a.plik)
        stem = Path(a.plik).name.replace(".", "_")
        for n, s in sprites.items():
            im = s.to_image()
            if a.scale != 1:
                im = im.resize((im.width * a.scale, im.height * a.scale), Image.NEAREST)
            safe = n.replace("\0", "_").replace("!", "_").replace(" ", "_")
            im.save(out / ("%s_%s.png" % (stem, safe)))
        print("%d sprite'ów -> %s" % (len(sprites), out))
        return 0
    *srcs, dst = a.pliki
    if not srcs:
        ap.error("podaj archiwa i plik wyjściowy")
    sheets = []
    for src in srcs:
        sprites = load_sprites(src)
        pairs = find_mask_pairs(sprites)
        title = "%s - %d zasobow, pary maska/obraz: %s" % (
            Path(src).name, len(sprites), ", ".join("%s/%s" % (m, i) for i, m in pairs.items()))
        sheets.append(contact_sheet(sprites, title[:200], a.scale))
    if len(sheets) == 1:
        sheets[0].save(dst)
    else:
        W = max(s.width for s in sheets)
        full = Image.new("RGB", (W, sum(s.height for s in sheets)), (0, 0, 0))
        y = 0
        for s in sheets:
            full.paste(s, (0, y))
            y += s.height
        full.save(dst)
    print("arkusz -> %s" % dst)
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
