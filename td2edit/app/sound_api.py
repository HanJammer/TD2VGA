# -----------------------------------------------------------------------
# Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""Sound preview API: music (PC speaker, Tandy, OPL2 of TD2VGA), TD2VGA samples and PC speaker effects.

* `GET /api/sounds` - what the game directory has: songs of `SONGS.BIN` (with `opl` when it is the extended
  TD2VGA file), samples from the `.VSH` archives of a TD2VGA copy (`td2edit.vga.sound`), speaker effects
  (`td2edit.music.sfx`, from the data of `TD2*.EXE`);
* `GET /api/sound/music/{n}.wav?synth=speaker|tandy|opl`;
* `GET /api/sound/sample/{archive}/{name}.wav` - sample at its own rate (the game resamples on the fly),
  a looped one repeated to at least `LOOP_SECONDS`;
* `GET /api/sound/effect/{name}.wav`.

Nothing is written; WAV files are cached in memory by (file, size, mtime).
"""
from __future__ import annotations

import io
import re
import struct
import wave
from collections import OrderedDict
from pathlib import Path

import numpy as np
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from td2edit.fmt.archive import Archive
from td2edit.i18n import tr

router = APIRouter(prefix="/api")

SND_HDR = 0x20
# resource names of TD2VGA samples (td2edit.vga.sound) in display order
SAMPLE_NAMES = ("sacc", "sttl", "sstr", "seng", "sfcr", "sfbu", "sfgo", "sfra", "sfsi", "sfsq")
SYNTHS = ("speaker", "tandy", "opl")
LOOP_SECONDS = 3.0
_ARCH = re.compile(r"^[A-Za-z0-9_$~!#%&\-{}()@'`^]{1,8}\.VSH$", re.I)
_CACHE: OrderedDict = OrderedDict()
_CACHE_MAX = 24


def _cached(key, make):
    if key in _CACHE:
        _CACHE.move_to_end(key)
        return _CACHE[key]
    val = make()
    _CACHE[key] = val
    while len(_CACHE) > _CACHE_MAX:
        _CACHE.popitem(last=False)
    return val


def _stamp(*paths: Path | None) -> tuple:
    return tuple((str(p), p.stat().st_size, p.stat().st_mtime_ns) if p else None for p in paths)


def _wav(pcm: np.ndarray, rate: int = 44100) -> bytes:
    data = (np.clip(pcm, -1, 1) * 32767).astype("<i2").tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(data)
    return buf.getvalue()


def _resp(data: bytes) -> Response:
    return Response(data, media_type="audio/wav", headers={"Cache-Control": "no-store"})


def _game(request: Request):
    return request.app.state.project.require()


def _exe(game) -> Path | None:
    """EXE with the effect and note tables: TD2EGA first (TD2VGA keeps the same data)."""
    for name in ("TD2EGA.EXE", "TD2VGA.EXE", "TD2CGA.EXE", "TD2TDY.EXE"):
        p = game.find(name)
        if p is not None:
            return p
    return None


# ------------------------------------------------------------------ samples (.VSH)
def sample_info(res: bytes) -> tuple[int, int, bool] | None:
    """(length, Hz, loop) of a TD2VGA sample resource or None."""
    if len(res) < SND_HDR + 6:
        return None
    n, rate, loop = struct.unpack_from("<HHH", res, SND_HDR)
    if n == 0 or rate == 0 or SND_HDR + 6 + n > len(res) or loop > 1:
        return None
    return n, rate, bool(loop)


def _vsh_files(game) -> list[Path]:
    return sorted((p for p in game.path.iterdir() if p.is_file() and p.suffix.upper() == ".VSH"),
                  key=lambda p: p.name.upper())


def list_samples(game) -> list[dict]:
    out = []
    for p in _vsh_files(game):
        try:
            arc = Archive.load(p.read_bytes())
        except (ValueError, IndexError, struct.error):
            continue
        for name, res in arc.entries:
            if name not in SAMPLE_NAMES:
                continue
            info = sample_info(res)
            if info is None:
                continue
            n, rate, loop = info
            out.append({"archive": p.name, "name": name, "rate": rate, "loop": loop,
                        "seconds": round(n / rate, 2), "bytes": n})
    order = {n: i for i, n in enumerate(SAMPLE_NAMES)}
    out.sort(key=lambda s: (order[s["name"]], s["archive"].upper()))
    return out


def sample_wav(path: Path, name: str, loops: int = 1) -> bytes:
    arc = Archive.load(path.read_bytes())
    if name not in arc:
        raise KeyError(name)
    res = arc.get(name)
    info = sample_info(res)
    if info is None:
        raise ValueError(name)
    n, rate, loop = info
    pcm = (np.frombuffer(res, np.uint8, n, SND_HDR + 6).astype(np.float32) - 128.0) / 128.0
    if loop:                           # loops (engine, siren, squeal) are short - repeat to LOOP_SECONDS too
        pcm = np.tile(pcm, max(loops, -(-int(LOOP_SECONDS * rate) // n)))
    peak = float(np.abs(pcm).max()) if len(pcm) else 0.0
    if peak > 0:                       # effects are stored attenuated for the mixer
        pcm = pcm * (0.8 / peak)
    return _wav(pcm, rate)


# ------------------------------------------------------------------ music
def _music_files(game):
    songs = game.find("SONGS.BIN")
    voices = game.find("VOICES.BIN")
    return songs, voices


def list_music(game) -> dict:
    from td2edit.music import opl
    from td2edit.music.songs import Songs
    songs, _ = _music_files(game)
    if songs is None:
        return {"songs": [], "opl": False}
    data = songs.read_bytes()
    try:
        playable = Songs(data).playable
    except (ValueError, IndexError, struct.error):
        playable = []
    has_opl = bool(opl.read_songs(data))
    return {"songs": playable, "opl": has_opl}


def music_wav(game, n: int, synth: str) -> bytes:
    from td2edit.music.player import run
    from td2edit.music.songs import ExeMusic, Songs, VoiceMemory
    from td2edit.music.synth import render
    songs_p, voices_p = _music_files(game)
    if songs_p is None:
        raise FileNotFoundError("SONGS.BIN")
    data = songs_p.read_bytes()
    if synth == "opl":
        from td2edit.music import opl, oplsynth
        streams = opl.read_songs(data)
        if n not in streams:
            raise KeyError(n)
        return _wav(oplsynth.render_stream(data, n, loops=0))      # one pass (song 1: ~64 s)
    songs = Songs(data)
    if n not in songs.playable:
        raise KeyError(n)
    exe_p = _exe(game)
    exe = ExeMusic.default()
    if exe_p is not None:
        try:
            exe = ExeMusic.from_exe(exe_p)
        except ValueError:
            pass
    voices = voices_p.read_bytes() if voices_p else b""
    r = run(songs, VoiceMemory(voices, data, "heap", exe.voice), n, exe)
    return _wav(render(r.ticks, synth))


# ------------------------------------------------------------------ PC speaker effects
def effect_wav(exe: Path, name: str) -> bytes:
    from td2edit.music.sfx import SfxData, effect_ticks
    from td2edit.music.synth import render
    return _wav(render(effect_ticks(SfxData.from_exe(exe), name), "speaker"))


# ------------------------------------------------------------------ routes
@router.get("/sounds")
def sounds(request: Request):
    from td2edit.music.sfx import EFFECTS
    game = _game(request)
    exe = _exe(game)
    return {"music": list_music(game), "samples": list_samples(game),
            "effects": list(EFFECTS) if exe is not None else [],
            "vga": game.find("TD2VGA.EXE") is not None}


@router.get("/sound/music/{n}.wav")
def music(n: int, request: Request, synth: str = "speaker"):
    if synth not in SYNTHS:
        raise HTTPException(400, tr("syntezator: speaker, tandy albo opl", "synthesizer: speaker, tandy or opl"))
    game = _game(request)
    songs_p, voices_p = _music_files(game)
    try:
        data = _cached(("music", n, synth) + _stamp(songs_p, voices_p, _exe(game)),
                       lambda: music_wav(game, n, synth))
    except FileNotFoundError:
        raise HTTPException(404, tr("brak SONGS.BIN", "missing SONGS.BIN"))
    except KeyError:
        raise HTTPException(404, tr("brak utworu %d", "no song %d") % n)
    except ImportError:
        raise HTTPException(501, tr("brak syntezatora OPL2", "no OPL2 synthesizer"))
    return _resp(data)


@router.get("/sound/sample/{archive}/{name}.wav")
def sample(archive: str, name: str, request: Request, loops: int = 1):
    if not _ARCH.fullmatch(archive) or name not in SAMPLE_NAMES:
        raise HTTPException(400, tr("niepoprawna nazwa próbki", "invalid sample name"))
    game = _game(request)
    p = game.find(archive)
    if p is None:
        raise HTTPException(404, tr("brak archiwum %s", "missing archive %s") % archive)
    loops = max(1, min(int(loops), 20))
    try:
        data = _cached(("sample", name, loops) + _stamp(p), lambda: sample_wav(p, name, loops))
    except (KeyError, ValueError, IndexError, struct.error):
        raise HTTPException(404, tr("brak próbki %s w %s", "no sample %s in %s") % (name, archive))
    return _resp(data)


@router.get("/sound/effect/{name}.wav")
def effect(name: str, request: Request):
    from td2edit.music.sfx import EFFECTS
    if name not in EFFECTS:
        raise HTTPException(404, tr("nieznany efekt %s", "unknown effect %s") % name)
    game = _game(request)
    exe = _exe(game)
    if exe is None:
        raise HTTPException(404, tr("brak TD2EGA.EXE", "missing TD2EGA.EXE"))
    try:
        data = _cached(("effect", name) + _stamp(exe), lambda: effect_wav(exe, name))
    except ValueError as e:
        raise HTTPException(422, str(e))
    return _resp(data)
