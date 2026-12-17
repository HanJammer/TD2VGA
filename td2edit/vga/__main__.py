# -----------------------------------------------------------------------
# Test Drive 2: The Duel VGA patcher, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""python -m td2edit.vga - build TD2VGA.EXE from the user's TD2EGA.EXE.

  python -m td2edit.vga patch TD2/TD2EGA.EXE work/vga/game/TD2VGA.EXE
  python -m td2edit.vga asm          # re-assemble td2vga.asm (requires NASM)
  python -m td2edit.vga game TD2 work/vga/game   # full copy of the game for playing (see game.py)
  python -m td2edit.vga game                     # same: game/ or TD2/, amiga/ or Ports/
  python -m td2edit.vga game TD2 work/vga/game --etap TDS2:3 --krotki   # tests: stage 3, short stages
  python -m td2edit.vga logo-export work/logo/acc_.png   # Accolade logo for manual touch-up
  python -m td2edit.vga logo-import work/logo/acc_.png   # fixes -> td2edit/vga/acc_poprawki.json
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import build
from .proby import SHORT_UNITS


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m td2edit.vga", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("patch", help="łata TD2EGA.EXE do TD2VGA.EXE (tryb 13h, 256 kolorów)")
    p.add_argument("src", type=Path)
    p.add_argument("dst", type=Path)
    p.add_argument("--force", action="store_true", help="nie sprawdzaj skrótu oryginału")
    sub.add_parser("asm", help="asembluje td2vga.asm do td2vga.bin (NASM)")
    g = sub.add_parser("game", help="kopia gry z TD2VGA, grafiką i muzyką + konfiguracja DOSBoksa")
    g.add_argument("pc_dir", type=Path, nargs="?", help="katalog gry PC (domyślnie game/ albo TD2/)")
    g.add_argument("out_dir", type=Path, nargs="?", help="katalog kopii (domyślnie work/vga/game)")
    g.add_argument("--ports", type=Path, help="obrazy dysków Amigi (domyślnie amiga/ albo Ports/)")
    g.add_argument("--midi", type=Path, help="utwór menu (domyślnie td2edit/vga/The_Duel.mid)")
    g.add_argument("--cycles", type=int, default=3000, help="cykle DOSBoksa (domyślnie 3000)")
    g.add_argument("--etap", metavar="SCN:N",
                   help="testy: gra zaczyna od etapu N scenerii SCN (N jak w pliku <SCN>N.DAT, od 0; "
                        "sceneria ustawiona w SELECT.DAT), np. TDS2:3")
    g.add_argument("--krotki", metavar="J", type=int, nargs="?", const=SHORT_UNITS,
                   help="testy: krótkie etapy - stacja J jednostek drogi po starcie (domyślnie %d, "
                        "420 jednostek = mila)" % SHORT_UNITS)
    for name, hlp in (("logo-export", "logo Accolade jako PNG z paletą (+ podgląd x8 i paleta)"),
                      ("logo-import", "różnice poprawionego PNG -> td2edit/vga/acc_poprawki.json")):
        lp = sub.add_parser(name, help=hlp)
        lp.add_argument("png", type=Path)
        lp.add_argument("--pc-dir", type=Path, default=Path("TD2"))
        lp.add_argument("--ports", type=Path, default=Path(__file__).resolve().parents[2] / "Ports")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "logo-export":
            from .logofix import export
            for f in export(a.png, a.pc_dir, a.ports):
                print(f)
        elif a.cmd == "logo-import":
            from .logofix import FIXES, import_png
            print("%s: %d pikseli" % (FIXES, import_png(a.png, a.pc_dir, a.ports)))
        elif a.cmd == "game":
            from td2edit import __version__
            print("-" * 80)
            print("Test Drive 2: The Duel VGA patcher v.%s by HanJammer, Rusty Bits 2026" % __version__)
            print("-" * 80, flush=True)
            from .game import build_game, default_dirs
            from .proby import OptionError, parse_stage_arg
            try:
                stage = parse_stage_arg(a.etap) if a.etap else None
                pc_dir, ports, out_dir = default_dirs()
                build_game(a.pc_dir or pc_dir, a.out_dir or out_dir, a.ports or ports, a.midi, a.cycles,
                           stage=stage, short=a.krotki)
            except OptionError as e:
                print("error:", e, file=sys.stderr)
                return 2
        elif a.cmd == "asm":
            secs = build.rebuild_artifacts()
            print("td2vga.bin: %d sekcji, %d B kodu i danych"
                  % (len(secs), sum(n for _s, n in secs.values())))
        else:
            if a.src.resolve() == a.dst.resolve():
                print("plik docelowy musi być inny niż źródło", file=sys.stderr)
                return 2
            mz, rep = build.patch(a.src.read_bytes(), check_hash=not a.force)
            a.dst.parent.mkdir(parents=True, exist_ok=True)
            a.dst.write_bytes(mz.to_bytes())
            print("%s: %d sekcji, %d B, usunięte relokacje: %s"
                  % (a.dst, rep["sections"], rep["bytes"], ", ".join(rep["dropped_relocs"]) or "brak"))
    except build.BuildError as e:
        print("error:", e, file=sys.stderr)
        return 1
    except FileNotFoundError as e:          # e.g. AmigaError: missing Amiga disk / damaged image
        print("error:", e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
