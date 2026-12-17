#!/bin/sh
# -----------------------------------------------------------------------
# Test Drive 2: The Duel VGA patcher, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
# TD2VGA - builds the VGA copy of Test Drive II: The Duel and runs it in DOSBox Staging (Linux, macOS).
#   ./TD2VGA.sh          run the copy (builds it first if there is none yet)
#   ./TD2VGA.sh build    build again, then run
#   ./TD2VGA.sh speaker  PC speaker only (TD2VGA /S: no Sound Blaster, no AdLib)
#   ./TD2VGA.sh ega      original TD2EGA.EXE from the same copy (for comparison)
#   ./TD2VGA.sh build --etap CCC:4 --krotki    test options (see README)
# Folders next to this file: game/  PC (DOS) game files, amiga/  Amiga disk images (.adf / .zip).
# The copy is written to work/vga/game - the files in game/ are never changed.
# Environment: DOSBOX = DOSBox Staging command, TD2_CYCLES = DOSBox cycles (default 3000).
cd "$(dirname "$0")" || exit 1

# Python: the private environment .venv/ next to this file - never the system Python's packages.
# Without it, offer to create .venv from any Python 3.11+ and install the packages there.
version_ok() { "$1" -c 'import sys; sys.exit(sys.version_info < (3, 11))' >/dev/null 2>&1; }
PY=""
if [ -x .venv/bin/python ] && version_ok .venv/bin/python && .venv/bin/python -c "import numpy, scipy, PIL" >/dev/null 2>&1; then
    PY=.venv/bin/python
fi
if [ -z "$PY" ]; then
    PYANY=""
    for p in python3.13 python3.12 python3.11 python3 python; do
        if command -v "$p" >/dev/null 2>&1 && version_ok "$p"; then PYANY=$p; break; fi
    done
    if [ -z "$PYANY" ]; then
        echo "Python 3.11+ not found. Install it (Linux: your package manager, macOS: python.org or Homebrew)."
        exit 1
    fi
    OLDVENV=""
    if [ -x .venv/bin/python ] && ! version_ok .venv/bin/python; then
        OLDVENV=1
        echo "The folder .venv next to this file was made with Python older than 3.11 or does not work."
        echo "It will be deleted and made again with: $PYANY"
    fi
    echo "The Python packages are not installed yet. They go into a private folder .venv next to this"
    echo "file (about 150 MB, needs internet); your system Python is not changed."
    printf "Create .venv and install them now [y/N]? "
    read -r answer
    case "$answer" in y|Y|yes|YES) ;; *) exit 1 ;; esac
    [ -n "$OLDVENV" ] && rm -rf .venv
    if [ ! -x .venv/bin/python ]; then
        "$PYANY" -m venv .venv || {
            echo "Could not create .venv with: $PYANY -m venv .venv"
            echo "(Debian / Ubuntu: install the python3-venv package first)"
            exit 1
        }
    fi
    .venv/bin/python -m pip install -r requirements.txt || {
        echo "Installing the packages failed - see the messages above."
        exit 1
    }
    PY=.venv/bin/python
fi

if [ -z "$DOSBOX" ]; then
    for d in dosbox-staging dosbox "/Applications/DOSBox Staging.app/Contents/MacOS/dosbox" \
             "$HOME/Applications/DOSBox Staging.app/Contents/MacOS/dosbox"; do
        if command -v "$d" >/dev/null 2>&1 || [ -x "$d" ]; then DOSBOX=$d; break; fi
    done
fi
CYCLES=${TD2_CYCLES:-3000}

MODE=$1
if [ "$MODE" = build ] || { [ "$MODE" != ega ] && [ "$MODE" != speaker ] && [ ! -f work/vga/td2vga_dosbox.conf ]; }; then
    [ "$MODE" = build ] && shift
    "$PY" -m td2edit.vga game --cycles "$CYCLES" "$@" || {
        echo
        echo "Build failed - see the messages above."
        exit 1
    }
fi

if [ ! -f work/vga/td2vga_dosbox.conf ]; then
    echo "No game copy yet - run: ./TD2VGA.sh build"
    exit 1
fi
if [ -z "$DOSBOX" ]; then
    echo
    echo "The game copy is ready in work/vga/game, but DOSBox Staging was not found."
    echo "Install it from https://www.dosbox-staging.org/ or set DOSBOX to its command,"
    echo "then run ./TD2VGA.sh again. Config file: work/vga/td2vga_dosbox.conf"
    exit 1
fi
case "$MODE" in
    ega) CONF=../td2ega_dosbox.conf ;;
    speaker) CONF=../td2vga_speaker_dosbox.conf ;;
    *) CONF=../td2vga_dosbox.conf ;;
esac
cd work/vga/game || exit 1
"$DOSBOX" -noprimaryconf -nolocalconf -conf "$CONF" >/dev/null 2>&1 &
