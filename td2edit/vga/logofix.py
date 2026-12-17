# -----------------------------------------------------------------------
# Test Drive 2: The Duel VGA patcher, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""Manual fixes of the Accolade logo (`acc_` in ACCOLADE.VSH).

The logo is generated automatically from the Amiga logo fitted to the PC layout (`screens.accolade_logo`), but
single pixels where PC and Amiga shapes meet are easier to fix by hand. Workflow:

  python -m td2edit.vga logo-export work/logo/acc_.png     # 272x34 bitmap with the logo palette (+ x8 preview)
  (edit in any program - palette colors only, size unchanged)
  python -m td2edit.vga logo-import work/logo/acc_.png     # differences -> td2edit/vga/acc_poprawki.json

Only the list of changed pixels (x, y, Amiga palette index) stays in the repository, not the game graphics.
Index 0 = background (black). The fixes are applied at the end of `accolade_logo`.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

FIXES = Path(__file__).with_name("acc_poprawki.json")
PREVIEW = 8


def load() -> list[tuple[int, int, int]]:
    if not FIXES.exists():
        return []
    return [tuple(p) for p in json.loads(FIXES.read_text(encoding="utf-8"))["piksele"]]


def apply(out: np.ndarray, fixes: list[tuple[int, int, int]] | None = None) -> np.ndarray:
    """Applies the fixes to the logo in Amiga palette indices (0 = background)."""
    for x, y, k in load() if fixes is None else fixes:
        out[y, x] = k
    return out


def _logo(pc_dir: Path, ports: Path, fixed: bool) -> tuple[np.ndarray, list[tuple[int, int, int]]]:
    from td2edit.fmt.archive import Archive
    from td2edit.vga import screens
    from td2edit.vga.amiga import AmigaDisks
    disks = AmigaDisks(ports)
    px, pal = screens.ilbm(disks.get("pics/title2"))
    comps = screens._components(px, grow=6)
    pc = screens._pc(Archive.read_file(pc_dir / "ACCOLADE.PES"), "acc_")
    spr = screens.accolade_logo(px, comps[0], pc, fixes=[] if not fixed else None)
    v = spr.pixels.astype(np.int16) - screens.DYN_BASE
    return np.where(v > 0, v, 0).astype(np.uint8), [tuple(int(c) for c in rgb) for rgb in pal]


def export(dst: Path, pc_dir: Path, ports: Path) -> list[Path]:
    """Logo (with the current fixes) as a palettized PNG + an enlarged preview."""
    from PIL import Image
    logo, pal = _logo(pc_dir, ports, fixed=True)
    dst.parent.mkdir(parents=True, exist_ok=True)
    im = Image.fromarray(logo, "P")
    im.putpalette([c for rgb in pal for c in rgb] + [0] * (768 - 3 * len(pal)))
    im.save(dst)
    big = dst.with_name(dst.stem + "_x%d.png" % PREVIEW)
    im.convert("RGB").resize((logo.shape[1] * PREVIEW, logo.shape[0] * PREVIEW), Image.NEAREST).save(big)
    pal_img = dst.with_name(dst.stem + "_paleta.png")
    sw = Image.new("RGB", (32 * len(pal), 32))
    for k, rgb in enumerate(pal):
        sw.paste(rgb, (32 * k, 0, 32 * k + 32, 32))
    sw.save(pal_img)
    return [dst, big, pal_img]


def import_png(src: Path, pc_dir: Path, ports: Path, dst: Path = FIXES) -> int:
    """Differences of the fixed bitmap from the logo without fixes -> `dst`; returns the pixel count.
    Colors are mapped by RGB (programs reorder palettes); when several indices share a color,
    the index the pixel already had wins."""
    from PIL import Image
    base, pal = _logo(pc_dir, ports, fixed=False)
    rgb = np.asarray(Image.open(src).convert("RGB"))
    if rgb.shape[:2] != base.shape:
        raise ValueError("rozmiar %s zamiast %s" % (rgb.shape[1::-1], base.shape[::-1]))
    by_rgb: dict[tuple[int, int, int], list[int]] = {}
    for k, c in enumerate(pal):
        by_rgb.setdefault(c, []).append(k)
    fixes, unknown = [], set()
    for y in range(base.shape[0]):
        for x in range(base.shape[1]):
            c = tuple(int(v) for v in rgb[y, x])
            ks = by_rgb.get(c)
            if ks is None:
                unknown.add(c)
                continue
            k = int(base[y, x]) if base[y, x] in ks else ks[0]
            if k != base[y, x]:
                fixes.append((x, y, k))
    if unknown:
        raise ValueError("kolory spoza palety logo: %s" % sorted(unknown)[:8])
    dst.write_text(json.dumps({"opis": "Ręczne poprawki logo Accolade (x, y, indeks palety Amigi; 0 = tło), "
                                       "zob. td2edit/vga/logofix.py",
                               "piksele": [list(p) for p in fixes]}, ensure_ascii=False, indent=0) + "\n",
                   encoding="utf-8")
    return len(fixes)
