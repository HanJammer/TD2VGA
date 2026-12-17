# -----------------------------------------------------------------------
# Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""Running Test Drive II in DOSBox Staging: configuration, key input (autotype), window screenshots.

Screenshots are taken with WinAPI PrintWindow on the DOSBox window (works even when the window is covered).
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import hashlib
import os
import subprocess
import tempfile
import time
from pathlib import Path

from PIL import Image

from td2edit.i18n import tr

DOSBOX = Path(os.environ.get("DOSBOX", r"C:\Program Files\DOSBox Staging\dosbox.exe"))
# Configs live in one directory; name = hash of the contents, so the same config overwrites the same
# file, and old ones (> 1 day) are cleaned up on the next write.
CONF_DIR = Path(tempfile.gettempdir()) / "td2edit_dosbox"
CONF_MAX_AGE = 24 * 3600


class DosboxError(ValueError):
    """Cannot prepare a DOSBox run (e.g. game directory missing)."""


def game_cwd(game_dir) -> str:
    """DOSBox process working directory = game directory. The config mounts ``mount c "."``, so the game
    path does not end up in the config file - this also works with Polish characters (e.g. "Wyscigi"),
    which DOSBox Staging 0.80 cannot mount from a config file (verified 2026-12-11)."""
    d = Path(game_dir).resolve()
    if not d.is_dir():
        raise DosboxError(tr("brak katalogu gry: %s", "game directory not found: %s") % d)
    return str(d)


def _prune(conf_dir: Path) -> None:
    now = time.time()
    for f in conf_dir.glob("td2_*.conf"):
        try:
            if now - f.stat().st_mtime > CONF_MAX_AGE:
                f.unlink()
        except OSError:
            pass

SOUND_OFF = """[mixer]
nosound = true

[speaker]
pcspeaker = false
"""
SOUND_ON = """[sblaster]
sbtype = sb16
sbbase = 220
irq = 7
dma = 1
"""

CONF_TEMPLATE = """[sdl]
output = surface
windowresolution = 960x600
fullscreen = false

[dosbox]
machine = {machine}

[cpu]
core = normal
cycles = fixed {cycles}

{sound}
[autoexec]
mount c "."
c:
{autotype}
{exe} {args}
{after}
"""


def write_conf(game_dir: Path, keys: list[str] | None = None, wait: float = 3.0, pace: float = 0.5,
               exe: str = "TD2EGA", args: str = "", exit_after: bool = True, machine: str = "ega",
               cycles: int = 3000, sound: bool = False) -> Path:
    """Creates a DOSBox config file. keys - key names for `autotype` (e.g. "enter", "down", ",").
    machine - DOSBox graphics card (``ega``; ``svga_s3`` or ``vga`` for TD2VGA);
    cycles - fixed cycle count (3000 ~ slow 286); sound - PC speaker and Sound Blaster 16 (220h, IRQ 7,
    DMA 1, OPL) instead of silence."""
    autotype = ""
    if keys:
        autotype = "autotype -w %.2f -p %.2f %s" % (wait, pace, " ".join(keys))
    if machine not in ("ega", "vga", "vgaonly", "svga_s3"):
        raise DosboxError(tr("nieznana karta DOSBox: %r", "unknown DOSBox video card: %r") % machine)
    conf = CONF_TEMPLATE.format(autotype=autotype, exe=exe, args=args, machine=machine, cycles=int(cycles),
                                after="exit" if exit_after else "", sound=SOUND_ON if sound else SOUND_OFF)
    try:
        data = conf.encode("ascii")
    except UnicodeEncodeError as e:
        raise DosboxError(tr("konfiguracja DOSBox zawiera znaki spoza ASCII: %s",
                             "DOSBox configuration contains non-ASCII characters: %s") % e) from e
    conf_dir = Path(CONF_DIR)
    conf_dir.mkdir(parents=True, exist_ok=True)
    _prune(conf_dir)
    path = conf_dir / ("td2_%s.conf" % hashlib.sha1(data).hexdigest()[:16])
    path.write_bytes(data)
    return path


def launch(game_dir: Path, **kw) -> subprocess.Popen:
    """Starts DOSBox with the game. Returns the process (close with `stop`)."""
    cwd = game_cwd(game_dir)
    conf = write_conf(game_dir, **kw)
    return subprocess.Popen([str(DOSBOX), "-noprimaryconf", "-nolocalconf", "-conf", str(conf)],
                            cwd=cwd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def stop(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()


# --- window screenshots (Windows) --------------------------------------------------------

_user32 = ctypes.windll.user32 if os.name == "nt" else None
_gdi32 = ctypes.windll.gdi32 if os.name == "nt" else None


def _windows_of_pid(pid: int) -> list[int]:
    found: list[int] = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(hwnd, _lp):
        p = wt.DWORD()
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
        if p.value == pid and _user32.IsWindowVisible(hwnd):
            found.append(hwnd)
        return True

    _user32.EnumWindows(cb, 0)
    return found


def screenshot(proc: subprocess.Popen) -> Image.Image | None:
    """Screenshot of the DOSBox window client area (PrintWindow, PW_CLIENTONLY | PW_RENDERFULLCONTENT)."""
    hwnds = _windows_of_pid(proc.pid)
    if not hwnds:
        return None
    best = None
    for hwnd in hwnds:
        r = wt.RECT()
        _user32.GetClientRect(hwnd, ctypes.byref(r))
        area = (r.right - r.left) * (r.bottom - r.top)
        if best is None or area > best[0]:
            best = (area, hwnd, r.right - r.left, r.bottom - r.top)
    _, hwnd, w, h = best
    if w <= 0 or h <= 0:
        return None
    hdc = _user32.GetDC(hwnd)
    mdc = _gdi32.CreateCompatibleDC(hdc)
    bmp = _gdi32.CreateCompatibleBitmap(hdc, w, h)
    _gdi32.SelectObject(mdc, bmp)
    _user32.PrintWindow(hwnd, mdc, 3)

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG), ("biPlanes", wt.WORD),
                    ("biBitCount", wt.WORD), ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
                    ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG), ("biClrUsed", wt.DWORD),
                    ("biClrImportant", wt.DWORD)]

    bi = BITMAPINFOHEADER()
    bi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bi.biWidth, bi.biHeight, bi.biPlanes, bi.biBitCount = w, -h, 1, 32
    buf = ctypes.create_string_buffer(w * h * 4)
    _gdi32.GetDIBits(mdc, bmp, 0, h, buf, ctypes.byref(bi), 0)
    _gdi32.DeleteObject(bmp)
    _gdi32.DeleteDC(mdc)
    _user32.ReleaseDC(hwnd, hdc)
    return Image.frombuffer("RGB", (w, h), buf.raw, "raw", "BGRX", 0, 1)


def run_script(game_dir: Path, keys: list[str], shots: list[float], out_dir: Path, prefix: str = "shot",
               **kw) -> list[Path]:
    """Starts the game, types the keys and takes screenshots at the given seconds from start. Closes DOSBox."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    proc = launch(game_dir, keys=keys, exit_after=False, **kw)
    t0 = time.monotonic()
    saved = []
    try:
        for i, t in enumerate(sorted(shots)):
            dt = t - (time.monotonic() - t0)
            if dt > 0:
                time.sleep(dt)
            img = screenshot(proc)
            if img is not None:
                p = out_dir / ("%s_%02d_%05.1fs.png" % (prefix, i, t))
                img.save(p)
                saved.append(p)
    finally:
        stop(proc)
    return saved
