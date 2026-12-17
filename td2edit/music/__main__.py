# -----------------------------------------------------------------------
# Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""Test Drive II music player (SONGS.BIN + VOICES.BIN) for Windows.

    python -m td2edit.music play  [DIR] [-n SONG] [--synth speaker|tandy] [--voices heap|exe]
    python -m td2edit.music wav   [DIR] -o file.wav [...]
    python -m td2edit.music list  [DIR]
    python -m td2edit.music diff  DIR_A DIR_B

DIR - game or version directory (SONGS.BIN, VOICES.BIN, optionally TD2*.EXE); default TD2/.
Files can also be given separately: --songs, --voices-file, --exe.

--voices heap  - like the game: an instrument outside VOICES.BIN reads bytes of SONGS.BIN (default);
--voices exe   - an instrument outside the file = the default instrument from the EXE.
--synth tandy  - Tandy 1000 / PCjr SN76489 chip; --bass octave|noise - what to do with notes below 109 Hz.
"""
from __future__ import annotations

import argparse
import difflib
import os
import sys
import tempfile
import time
from pathlib import Path

from .player import Render, run
from .songs import TICK_HZ, ExeMusic, Songs, Voice, VoiceMemory, div_hz, note_name
from .synth import render, tandy_plan, to_wav

DEFAULT_DIR = Path(__file__).resolve().parents[2] / "TD2"


class Version:
    """One music version: SONGS.BIN, VOICES.BIN and data from the EXE."""

    def __init__(self, folder: Path | None, songs=None, voices=None, exe=None):
        folder = Path(folder) if folder else None
        self.songs_path = Path(songs) if songs else _find(folder, "SONGS.BIN")
        self.voices_path = Path(voices) if voices else _find(folder, "VOICES.BIN")
        if self.songs_path is None:
            raise SystemExit("brak SONGS.BIN w %s" % folder)
        self.name = str(folder or self.songs_path.parent)
        self.songs = Songs.read_file(self.songs_path)
        self.voices = self.voices_path.read_bytes() if self.voices_path else b""
        exe_path = Path(exe) if exe else _find_exe(folder or self.songs_path.parent)
        self.exe = ExeMusic.default()
        if exe_path:
            try:
                self.exe = ExeMusic.from_exe(exe_path)
            except ValueError as e:
                print("uwaga: %s - używam wbudowanej tabeli nut" % e, file=sys.stderr)

    def memory(self, mode: str) -> VoiceMemory:
        return VoiceMemory(self.voices, self.songs.data, mode, self.exe.voice)

    def run(self, n: int, mode: str, loops: int = 1) -> Render:
        return run(self.songs, self.memory(mode), n, self.exe, loops)


def _find(folder: Path | None, name: str) -> Path | None:
    if folder is None or not folder.is_dir():
        return None
    for p in folder.iterdir():
        if p.is_file() and p.name.upper() == name:
            return p
    return None


def _find_exe(folder: Path) -> Path | None:
    if not folder.is_dir():
        return None
    exes = sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.upper() == ".EXE"
                  and p.name.upper().startswith("TD2"))
    pref = [p for p in exes if p.name.upper() == "TD2EGA.EXE"]
    return (pref or exes or [None])[0]


def _t(tick: int) -> str:
    s = tick / TICK_HZ
    return "%d:%05.2f" % (s // 60, s % 60)


def _songs_arg(v: Version, n: int | None) -> list[int]:
    if n is None:
        return v.songs.playable
    if n not in v.songs.playable:
        raise SystemExit("utwór %d nie istnieje (są: %s)" % (n, v.songs.playable))
    return [n]


# ------------------------------------------------------------------ commands
def cmd_list(a) -> None:
    v = _version(a)
    print("SONGS.BIN: %s (%d B)" % (v.songs_path, len(v.songs.data)))
    print("VOICES.BIN: %s (%d B, instrumentów w pliku: %d)" % (
        v.voices_path, len(v.voices), len(v.voices) // 32))
    print("tabela nut: %s" % v.exe.source)
    for n in v.songs.playable:
        r = v.run(n, a.voices)
        song = v.songs.songs[n]
        print("\n== utwór %d (lista 0x%X): %d tik. = %.2f s, %s" % (
            n, song.list_off, len(r.ticks), r.seconds, "zapętlony" if r.loop_tick is not None else "kończy się"))
        used = sorted({x for _, x in r.voice_changes})
        for vi in used:
            mem = v.memory(a.voices)
            where = "z VOICES.BIN" if mem.in_file(vi) else (
                "spoza pliku - bajty SONGS.BIN" if a.voices == "heap" else "spoza pliku - domyślny z EXE")
            print("   instrument %d (%s): %s" % (vi, where, Voice.from_bytes(mem.get(vi)).describe()))
        if a.events:
            for e in r.events:
                if e.note is None:
                    desc = "pauza"
                else:
                    desc = "%-4s (%3d, %7.1f Hz)%s" % (note_name(e.note), e.note,
                                                       div_hz(v.exe.divs[e.note]) if e.note < len(v.exe.divs) else 0,
                                                       " legato" if e.arg & 0x80 else "")
                print("   %s  @%04X wz.%04X  %-40s %d tik." % (_t(e.tick), e.off, e.pattern, desc, e.length))
        bends = _bends(r, v)
        for tick, note, cents in bends[:6]:
            print("   ! %s nuta %s zmienia wysokość w trakcie o %+.0f centów (efekt instrumentu)" % (
                _t(tick), note_name(note), cents))
        if len(bends) > 6:
            print("   ... i jeszcze %d takich nut" % (len(bends) - 6))


def _bends(r: Render, v: Version) -> list[tuple[int, int, float]]:
    """Places where the pitch of the playing note drifts from the written note (vibrato/"out of tune")."""
    import math
    ev = [e for e in r.events if e.note is not None]
    j = 0
    worst: dict[int, tuple[int, int, float]] = {}
    for i, t in enumerate(r.ticks):
        while j + 1 < len(ev) and ev[j + 1].tick <= i:
            j += 1
        if not t.on or not ev or ev[j].tick > i:
            continue
        e = ev[j]
        base = v.exe.divs[e.note] if e.note < len(v.exe.divs) else 0
        if not base or not t.div:
            continue
        cents = 1200 * math.log2(base / t.div)
        if abs(cents) > 50 and (e.tick not in worst or abs(cents) > abs(worst[e.tick][2])):
            worst[e.tick] = (i, e.note, cents)
    out = sorted(worst.values())
    return out


def cmd_render(a, play: bool) -> None:
    v = _version(a)
    pcm_parts = []
    import numpy as np
    for n in _songs_arg(v, a.n):
        r = v.run(n, a.voices, a.loops)
        print("utwór %d: %.2f s (%s, instrumenty: %s)" % (n, r.seconds, a.synth, a.voices))
        if a.synth == "tandy":
            low = {e.note for e in r.events if e.note is not None
                   and tandy_plan(v.exe.divs[e.note], a.bass)[0] > div_hz(v.exe.divs[e.note]) * 1.4}
            if low:
                print("   Tandy: nuty poniżej 109 Hz (%s) - %s" % (
                    ", ".join(note_name(x) for x in sorted(low)),
                    "szum okresowy" if a.bass == "noise" else "o oktawę wyżej"))
        pcm_parts.append(render(r.ticks, a.synth, a.volume, a.bass))
        pcm_parts.append(np.zeros(int(0.7 * 44100), dtype=np.float32))
    pcm = np.concatenate(pcm_parts[:-1]) if pcm_parts else np.zeros(0, dtype=np.float32)
    data = to_wav(pcm)
    if not play:
        Path(a.out).write_bytes(data)
        print("zapisano %s" % a.out)
        return
    _play(data, len(pcm) / 44100)


def _play(data: bytes, seconds: float) -> None:
    if os.name != "nt":
        raise SystemExit("odtwarzanie tylko pod Windows - użyj polecenia wav")
    import winsound
    fd, tmp = tempfile.mkstemp(suffix=".wav", prefix="td2music_")
    os.write(fd, data)
    os.close(fd)
    try:
        winsound.PlaySound(tmp, winsound.SND_FILENAME | winsound.SND_ASYNC)
        print("gram... (Ctrl+C - stop)")
        try:
            time.sleep(seconds + 0.3)
        except KeyboardInterrupt:
            print("stop")
        winsound.PlaySound(None, 0)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def cmd_diff(a) -> None:
    va = Version(Path(a.a))
    vb = Version(Path(a.b))
    print("A = %s\nB = %s\n" % (va.name, vb.name))
    for label, x, y in (("SONGS.BIN", va.songs.data, vb.songs.data), ("VOICES.BIN", va.voices, vb.voices)):
        if bytes(x) == bytes(y):
            print("%s: identyczne (%d B)" % (label, len(x)))
        else:
            diffs = [i for i in range(min(len(x), len(y))) if x[i] != y[i]]
            print("%s: różne (%d B / %d B, różnych bajtów: %d%s)" % (
                label, len(x), len(y), len(diffs) + abs(len(x) - len(y)),
                ", pierwszy @%04X" % diffs[0] if diffs else ""))
    if va.exe.divs != vb.exe.divs:
        print("tabela nut w EXE: różna")
    for n in sorted(set(va.songs.playable) | set(vb.songs.playable)):
        print("\n== utwór %d" % n)
        if n not in va.songs.playable or n not in vb.songs.playable:
            print("   jest tylko w %s" % ("A" if n in va.songs.playable else "B"))
            continue
        ra, rb = va.run(n, a.voices), vb.run(n, a.voices)
        sa = [(e.note, e.length, bool(e.arg & 0x80)) for e in ra.events]
        sb = [(e.note, e.length, bool(e.arg & 0x80)) for e in rb.events]
        sm = difflib.SequenceMatcher(a=sa, b=sb, autojunk=False)
        same = True
        for op, i1, i2, j1, j2 in sm.get_opcodes():
            if op == "equal":
                continue
            same = False
            ea, eb = ra.events[i1:i2], rb.events[j1:j2]
            t = (ea or eb)[0].tick
            print("   %s %s: A %s  ->  B %s" % (_t(t), {"replace": "zmiana", "delete": "brak w B",
                                                     "insert": "nowe w B"}[op], _fmt(ea), _fmt(eb)))
        if same:
            print("   nuty identyczne (%d zdarzeń)" % len(sa))
        # audible difference (instruments, note table): tick-by-tick comparison
        diff_ticks = [i for i in range(min(len(ra.ticks), len(rb.ticks)))
                      if (ra.ticks[i].on, ra.ticks[i].div if ra.ticks[i].on else 0)
                      != (rb.ticks[i].on, rb.ticks[i].div if rb.ticks[i].on else 0)]
        if len(ra.ticks) != len(rb.ticks):
            print("   długość: A %.2f s, B %.2f s" % (ra.seconds, rb.seconds))
        rngs = _ranges(diff_ticks, gap=25)
        for s0, s1 in rngs[:12]:
            print("   słychać różnicę %s-%s: %s" % (_t(s0), _t(s1 + 1), _describe(ra, rb, s0, s1)))
        if len(rngs) > 12:
            print("   ... i jeszcze %d miejsc" % (len(rngs) - 12))


def _describe(ra: Render, rb: Render, s0: int, s1: int) -> str:
    import math
    worst, silent = 0.0, 0
    for i in range(s0, s1 + 1):
        ta, tb = ra.ticks[i], rb.ticks[i]
        if ta.on and tb.on and ta.div and tb.div:
            worst = max(worst, abs(1200 * math.log2(ta.div / tb.div)))
        elif ta.on != tb.on:
            silent += 1
    parts = []
    if worst:
        parts.append("wysokość do %.0f centów" % worst)
    if silent:
        parts.append("artykulacja (%d tik. dźwięk/cisza)" % silent)
    return ", ".join(parts) or "drobne"


def _fmt(evs) -> str:
    if not evs:
        return "-"
    parts = []
    for e in evs[:6]:
        parts.append("pauza %d" % e.length if e.note is None else "%sx%d" % (note_name(e.note), e.length))
    return " ".join(parts) + (" ..." if len(evs) > 6 else "")


def _ranges(xs: list[int], gap: int = 1) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for x in xs:
        if out and x <= out[-1][1] + gap:
            out[-1] = (out[-1][0], x)
        else:
            out.append((x, x))
    return out


def _version(a) -> Version:
    return Version(Path(a.dir) if a.dir else (None if a.songs else DEFAULT_DIR),
                   a.songs, a.voices_file, a.exe)


def main(argv=None) -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(prog="python -m td2edit.music", description="Odtwarzacz muzyki Test Drive II")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p, render_opts=True):
        p.add_argument("dir", nargs="?", help="katalog z SONGS.BIN/VOICES.BIN (domyślnie TD2/)")
        p.add_argument("--songs", help="plik SONGS.BIN")
        p.add_argument("--voices-file", help="plik VOICES.BIN")
        p.add_argument("--exe", help="EXE gry (tabela nut, domyślny instrument)")
        p.add_argument("--voices", choices=["heap", "exe"], default="heap",
                       help="instrument spoza VOICES.BIN: heap = jak gra (bajty SONGS.BIN), exe = domyślny z EXE")
        if render_opts:
            p.add_argument("-n", type=int, help="numer utworu (domyślnie wszystkie)")
            p.add_argument("--synth", choices=["speaker", "tandy"], default="speaker")
            p.add_argument("--bass", choices=["octave", "noise"], default="octave",
                           help="Tandy: nuty poniżej 109 Hz o oktawę wyżej albo szumem okresowym")
            p.add_argument("--loops", type=int, default=1, help="ile przebiegów utworu")
            p.add_argument("--volume", type=float, default=0.25)

    p = sub.add_parser("play", help="zagraj")
    common(p)
    p = sub.add_parser("wav", help="zapisz WAV")
    common(p)
    p.add_argument("-o", "--out", required=True)
    p = sub.add_parser("list", help="wypisz utwory, instrumenty, nuty")
    common(p, render_opts=False)
    p.add_argument("--events", action="store_true", help="także wszystkie nuty")
    p = sub.add_parser("diff", help="porównaj dwie wersje")
    p.add_argument("a")
    p.add_argument("b")
    p.add_argument("--voices", choices=["heap", "exe"], default="heap")
    a = ap.parse_args(argv)
    if a.cmd == "list":
        cmd_list(a)
    elif a.cmd == "diff":
        cmd_diff(a)
    else:
        cmd_render(a, play=a.cmd == "play")


if __name__ == "__main__":
    main()
