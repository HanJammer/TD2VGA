#!/bin/sh
# -----------------------------------------------------------------------
# Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
# TD2 Editor - tracks, scenery and cars for Test Drive II: The Duel (Linux, macOS).
#   ./TD2Edit.sh              open the editor (app window via pywebview, or the web browser without it)
#   ./TD2Edit.sh --browser    open it in the web browser
# Work on a copy of the game (for example work/vga/game made by TD2VGA.sh), not on the original.
cd "$(dirname "$0")" || exit 1

# Python: the private environment .venv/ next to this file - never the system Python's packages.
# Without it, offer to create .venv from any Python 3.11+ and install the packages there.
version_ok() { "$1" -c 'import sys; sys.exit(sys.version_info < (3, 11))' >/dev/null 2>&1; }
PY=""
if [ -x .venv/bin/python ] && version_ok .venv/bin/python && .venv/bin/python -c "import numpy, scipy, PIL, fastapi, uvicorn" >/dev/null 2>&1; then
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

exec "$PY" -m td2edit "$@"
