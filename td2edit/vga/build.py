# -----------------------------------------------------------------------
# Test Drive 2: The Duel VGA patcher, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""Building TD2VGA.EXE: a patch applied to the user's TD2EGA.EXE.

The patch code (``td2vga.asm``, NASM) has sections at fixed addresses of segment 06c9. The assembler produces a flat
segment image (``td2vga.bin``) and a section map (``td2vga.sections.json``) - both are in the repository,
so NASM is not needed for patching alone (``python -m td2edit.vga asm`` rebuilds them).

Patching: EXEPACK unpacked to a plain MZ (``Mz``), check that it is the same TD2EGA (image
hash), write the sections, remove relocations lying in the overwritten bytes.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

from td2edit.fmt.exe import Mz

HERE = Path(__file__).resolve().parent
ASM = HERE / "td2vga.asm"
BIN = HERE / "td2vga.bin"
SECTIONS = HERE / "td2vga.sections.json"

GFX_SEG = 0x06C9
GFX_BASE = GFX_SEG * 16

# SHA-1 of the TD2EGA.EXE image after EXEPACK unpacking - the version the patch was tested on.
ORIGINAL_SHA1 = "1d93134eb3699de27a83dc0d1595d030243f2e05"
# The same TD2EGA.EXE (1989) from the original disks, with its key-disk check (archive.org disk images):
# 14 bytes differ, all in the check (loader 13AC:..., main 009D:8), none in the patched areas. The bytes
# the check writes into segment 06c9 (424A/4275/42AD) are outside the patch too, so the patched program
# keeps the check as it is: with the original disk it starts, without it only the attract loop runs.
PROTECTED_SHA1 = "7908a1a5acd22a31d95952c52c657595ad5bf392"
SUPPORTED = {ORIGINAL_SHA1: "hard-disk release", PROTECTED_SHA1: "original disks, key-disk check kept"}

# Areas we may write to (offsets in segment 06c9, end exclusive).
# Code/data sections fit in dead areas of the old library; entry points are 3 bytes.
LIMITS = {
    "s_desc": (0xAF3A, 0xB0FE),
    "s_blit": (0x91D9, 0x9C58),
    "s_misc": (0x9CC5, 0xA530),
    "s_line": (0x8585, 0x89A2),
    "s_buf": (0xBB0B, 0xC132),
    "s_buf2": (0xC175, 0xC63E),
    "s_hood": (0x7DBF, 0x808A),     # between entry points and_clip_own and and_hot
    "s_snd": (0x80E2, 0x840A),      # digital sound (after the and_* entry points; snd_* entry points 80CD..80E1)
    "s_race": (0x8A27, 0x8CD8),     # race sound (dead fill_rect; entry points 8A0F..8A26)
    "s_race2": (0xC987, 0xCDA0),    # continued (dead draw_line_or); mixer buffers 8CE0..8DE0 in the dead
}                                   # dissolve4 code (they take no bytes in the image)
# Data patches in DGROUP (offset in DS: (old bytes, new bytes)). Stage 2: load_shapes (1748:000e)
# looks for `.VSH` first (VGA archive, unpacked, loaded directly like `.ESH`), then `.PES`:
# string ".ESH" -> ".VSH", extension table DS:68A4 [".PES", ".ESH", ""] -> [".VSH", ".PES", ""].
DGROUP_BASE = 0x178F * 16
DATA_PATCHES = {
    0x6891: (b".ESH", b".VSH"),
    0x68A4: (bytes.fromhex("8c689168"), bytes.fromhex("91688c68")),
}
VGA_EXT = ".VSH"

# Far calls in the game code redirected to the sound entry points (s_snd): physical address of the offset word
# in the image -> (old offset, old segment, new offset, new segment). The segment relocation stays
# (only these 4 bytes are written; the key is the address of the offset word), so 0000 -> 06C9 also
# lands in the library.
FAR_CALLS = {
    0x00C0 * 16 + 0x0338: (0x6E59, GFX_SEG, 0x80CD, GFX_SEG),   # accolade_screen: res_find(a, "bull")
    0x00C0 * 16 + 0x0256: (0x0000, 0x0000, 0x80D0, GFX_SEG),    # title_screen: screen_reveal(1)
    0x0143 * 16 + 0x03CC: (0x6A6A, GFX_SEG, 0x80DC, GFX_SEG),   # showroom_drive: wait before the window
    0x0143 * 16 + 0x03F9: (0x7A10, GFX_SEG, 0x80DF, GFX_SEG),   # showroom_drive: window frame deadline
    0x0143 * 16 + 0x0455: (0x614C, GFX_SEG, 0x80D3, GFX_SEG),   # showroom_drive: timer_add_routine
    0x0143 * 16 + 0x05A4: (0x6180, GFX_SEG, 0x80D6, GFX_SEG),   # showroom_drive: timer_remove_routine
    # race (s_race): all calls in segment 06c9
    GFX_BASE + 0x3FE4: (0x614C, GFX_SEG, 0x8A0F, GFX_SEG),      # sim_stage_start: timer_add_routine(sfx_tick)
    GFX_BASE + 0x1B4F: (0x7946, GFX_SEG, 0x8A12, GFX_SEG),      # run_stage: sfx_set_loop (engine)
    GFX_BASE + 0x1B9C: (0x7971, GFX_SEG, 0x8A15, GFX_SEG),      # run_stage: sfx_clear_loop (end of drive)
    GFX_BASE + 0x1BD8: (0x7971, GFX_SEG, 0x8A18, GFX_SEG),      # run_stage: sfx_clear_loop (end of stage)
    GFX_BASE + 0x3538: (0x7977, GFX_SEG, 0x8A1B, GFX_SEG),      # crash_sequence: sfx_play(DS:549F)
    GFX_BASE + 0x3649: (0x7977, GFX_SEG, 0x8A1E, GFX_SEG),      # engine_smoke_sequence: sfx_play(DS:549F)
    GFX_BASE + 0x4A3A: (0x7977, GFX_SEG, 0x8A21, GFX_SEG),      # hit_object: sfx_play(DS:5494)
    GFX_BASE + 0x1C6E: (0x80CA, GFX_SEG, 0x8A24, GFX_SEG),      # run_stage, game over: and_own(GOVR)
}

# Patches in the game code: start -> end exclusive (sections "p_*", named by address).
PATCH_LIMITS = {
    0x0C17: 0x0C1A, 0x0DA9: 0x0DDB, 0x0DF9: 0x0E26, 0x0E3A: 0x0E67,
    0x29EE: 0x2A20, 0x2A3E: 0x2A6B, 0x2A7F: 0x2AAC,
    0x1CB1: 0x1CD5,
    0x3C41: 0x3C44, 0x3C4C: 0x3C4D, 0x3CCF: 0x3CD2, 0x3CD4: 0x3CD5,
    0x0094: 0x0099,
}


class BuildError(RuntimeError):
    pass


def find_nasm() -> str | None:
    for c in (os.environ.get("NASM"), shutil.which("nasm"),
              str(Path(os.environ.get("LOCALAPPDATA", "")) / "bin" / "NASM" / "nasm.exe"),
              r"C:\Program Files\NASM\nasm.exe"):
        if c and Path(c).is_file():
            return c
    return None


def _parse_map(text: str) -> dict[str, tuple[int, int]]:
    out = {}
    in_summary = False
    for line in text.splitlines():
        if line.startswith("-- Sections (summary)"):
            in_summary = True
            continue
        if in_summary:
            if line.startswith("--"):
                break
            parts = line.split()
            if len(parts) == 6 and parts[0] != "Vstart":
                _vstart, start, _stop, length, _cls, name = parts
                if int(length, 16):
                    out[name] = (int(start, 16), int(length, 16))
    return out


def assemble(asm: Path = ASM) -> tuple[bytes, dict[str, tuple[int, int]]]:
    """Assembles with NASM; returns (segment image from offset 0, sections {name: (start, length)})."""
    nasm = find_nasm()
    if not nasm:
        raise BuildError("nie znaleziono NASM (zmienna NASM albo nasm w PATH)")
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "out.bin"
        mp = Path(td) / "out.map"
        r = subprocess.run([nasm, "-f", "bin", "--before", "[map sections %s]" % mp.as_posix(),
                            "-o", str(out), str(asm)], capture_output=True, text=True)
        if r.returncode:
            raise BuildError("NASM:\n" + r.stdout + r.stderr)
        return out.read_bytes(), _parse_map(mp.read_text())


def check_sections(sections: dict[str, tuple[int, int]]) -> None:
    for name, (start, length) in sections.items():
        end = start + length
        if name in LIMITS:
            lo, hi = LIMITS[name]
        elif name.startswith("p_") and start in PATCH_LIMITS:
            lo, hi = start, PATCH_LIMITS[start]
        elif name.startswith("e_"):
            lo, hi = start, start + 3
        else:
            raise BuildError("nieznana sekcja %s" % name)
        if start < lo or end > hi:
            raise BuildError("sekcja %s (%04X..%04X) poza obszarem %04X..%04X" % (name, start, end, lo, hi))
    spans = sorted((s, s + n, k) for k, (s, n) in sections.items())
    for (s1, e1, k1), (s2, e2, k2) in zip(spans, spans[1:]):
        if s2 < e1:
            raise BuildError("sekcje %s i %s nachodzą na siebie" % (k1, k2))


def rebuild_artifacts() -> dict[str, tuple[int, int]]:
    """Assembles and writes td2vga.bin + td2vga.sections.json (into the repository)."""
    blob, sections = assemble()
    check_sections(sections)
    BIN.write_bytes(blob)
    SECTIONS.write_text(json.dumps({k: list(v) for k, v in sorted(sections.items())}, indent=1) + "\n")
    return sections


def load_artifacts() -> tuple[bytes, dict[str, tuple[int, int]]]:
    if not BIN.is_file() or not SECTIONS.is_file():
        raise BuildError("missing td2vga.bin - run: python -m td2edit.vga asm")
    secs = {k: (v[0], v[1]) for k, v in json.loads(SECTIONS.read_text()).items()}
    return BIN.read_bytes(), secs


def image_hash(mz: Mz) -> str:
    return hashlib.sha1(bytes(mz.image)).hexdigest()


def patch(exe: bytes | Path | str, blob: bytes | None = None,
          sections: dict[str, tuple[int, int]] | None = None, check_hash: bool = True) -> tuple[Mz, dict]:
    """Returns (patched program, report)."""
    mz = Mz.read(exe)
    h = image_hash(mz)
    if check_hash and h not in SUPPORTED:
        raise BuildError("unknown TD2EGA.EXE (image SHA-1 %s) - the patch knows: %s"
                         % (h, "; ".join("%s (%s)" % (v, k[:12]) for k, v in SUPPORTED.items())))
    if blob is None or sections is None:
        blob, sections = load_artifacts()
    check_sections(sections)
    img = mz.image
    written: list[tuple[int, int]] = []
    for name, (start, length) in sections.items():
        a = GFX_BASE + start
        img[a:a + length] = blob[start:start + length]
        written.append((a, a + length))
    for off, (before, after) in DATA_PATCHES.items():
        a = DGROUP_BASE + off
        if bytes(img[a:a + len(before)]) != before:
            raise BuildError("unexpected data at DS:%04X" % off)
        img[a:a + len(after)] = after
        written.append((a, a + len(after)))
    for a, (o0, s0, o1, s1) in FAR_CALLS.items():
        if bytes(img[a:a + 4]) != struct.pack("<HH", o0, s0):
            raise BuildError("unexpected far call at %05X" % a)
        img[a:a + 4] = struct.pack("<HH", o1, s1)
        written.append((a, a + 2))
    dropped = [(s, o) for s, o in mz.relocs
               if any(lo <= s * 16 + o < hi or lo <= s * 16 + o + 1 < hi for lo, hi in written)]
    mz.relocs = [r for r in mz.relocs if r not in dropped]
    return mz, {"sections": len(sections), "bytes": sum(e - s for s, e in written),
                "edition": SUPPORTED.get(h, "unknown"), "image_sha1": h,
                "dropped_relocs": ["%04x:%04x" % r for r in dropped]}
