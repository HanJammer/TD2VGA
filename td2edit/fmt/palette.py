# -----------------------------------------------------------------------
# Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""TD2 color palettes: EGA 16 colors (TD2EGA/TD2TDY) and CGA 4 colors (TD2CGA).

Source: ref/test-drive-2-sdl3/port/spec/platform.md 4.5 and 5.1, tools/td2res.py.

* EGA: mode 0Dh, game palette DS:6848 = ``00 01 02 03 04 05 06 07 10 11 12 13 14 15 16 17`` -
  the standard 16 colors. The only change is the crash "flash" (DS:2E10): dark and light
  halves swapped (`EGA_FLASH`).
* CGA: TD2CGA sets mode 4, then port 3D8h = 0Eh (color burst off -> mode 5 palette:
  cyan/red/white instead of cyan/magenta/white) and 3D9h = 30h (intensity, background 0 = black).
  Game colors: black, light cyan, light red, white (`CGA_GAME`). On a crash the game toggles
  3D9h between 30h and 00h, i.e. to the non-intensity version: black, cyan, red, light gray
  (`CGA_GAME_DIM`). Note: on cards/emulators that ignore the burst bit in RGB mode the same
  game shows in the cyan/magenta/white palette (`CGA_PALETTES["1_high"]`).
"""
from __future__ import annotations

import numpy as np

__all__ = [
    "EGA16", "EGA_FLASH", "CGA_GAME", "CGA_GAME_DIM", "CGA_PALETTES",
    "palette_for", "palette_array", "flat_palette", "nearest_indices",
]

RGB = tuple[int, int, int]

EGA16: list[RGB] = [
    (0, 0, 0), (0, 0, 170), (0, 170, 0), (0, 170, 170),
    (170, 0, 0), (170, 0, 170), (170, 85, 0), (170, 170, 170),
    (85, 85, 85), (85, 85, 255), (85, 255, 85), (85, 255, 255),
    (255, 85, 85), (255, 85, 255), (255, 255, 85), (255, 255, 255),
]
"""Standard 16 EGA colors (index = pixel value from the 4 planes)."""

EGA_FLASH: list[RGB] = EGA16[8:] + EGA16[:8]
"""Crash "flash" palette (DS:2E10): light and dark halves swapped."""

CGA_GAME: list[RGB] = [(0, 0, 0), (85, 255, 255), (255, 85, 85), (255, 255, 255)]
"""TD2CGA palette: 3D8h = 0Eh (mode 5 palette), 3D9h = 30h (intensity): black, light cyan,
light red, white."""

CGA_GAME_DIM: list[RGB] = [(0, 0, 0), (0, 170, 170), (170, 0, 0), (170, 170, 170)]
"""TD2CGA during the crash flash (3D9h = 00h): black, cyan, red, light gray."""

CGA_PALETTES: dict[str, list[RGB]] = {
    "game": CGA_GAME,
    "game_dim": CGA_GAME_DIM,
    # standard CGA mode 4 palettes (for comparison / other hardware); background = black
    "0_low": [(0, 0, 0), (0, 170, 0), (170, 0, 0), (170, 85, 0)],
    "0_high": [(0, 0, 0), (85, 255, 85), (255, 85, 85), (255, 255, 85)],
    "1_low": [(0, 0, 0), (0, 170, 170), (170, 0, 170), (170, 170, 170)],
    "1_high": [(0, 0, 0), (85, 255, 255), (255, 85, 255), (255, 255, 255)],
    "5_low": CGA_GAME_DIM,
    "5_high": CGA_GAME,
}


def palette_for(kind: str) -> list[RGB]:
    """Default palette for a graphics kind: "ega" (16) or "cga" (4, as in TD2CGA)."""
    if kind == "ega":
        return EGA16
    if kind == "cga":
        return CGA_GAME
    raise ValueError("nieznany rodzaj grafiki %r (ega|cga)" % kind)


def palette_array(pal: str | list[RGB]) -> np.ndarray:
    """Palette as an (n, 3) uint8 array; `pal` = "ega" / "cga" or an RGB list."""
    if isinstance(pal, str):
        pal = palette_for(pal)
    return np.array(pal, np.uint8)


def flat_palette(pal: str | list[RGB]) -> list[int]:
    """Palette in `PIL.Image.putpalette` format (padded with black to 256 colors)."""
    arr = palette_array(pal)
    flat = arr.reshape(-1).tolist()
    return flat + [0] * (768 - len(flat))


def nearest_indices(rgb: np.ndarray, pal: str | list[RGB]) -> np.ndarray:
    """Nearest palette color (Euclidean distance in RGB) for an (..., 3) array."""
    p = palette_array(pal).astype(np.int32)
    a = np.asarray(rgb, np.int32)[..., None, :3]
    d = ((a - p) ** 2).sum(-1)
    return d.argmin(-1).astype(np.uint8)
