# -----------------------------------------------------------------------
# Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""`python -m td2edit [--game KATALOG] [--browser] [--no-open] [--port N]` - TD2 editor.

The FastAPI server (uvicorn) runs in a thread; by default a pywebview window "TD2 Editor" opens,
with `--browser` - a regular browser (`--no-open`: server only, nothing is opened).
The last opened game directory is remembered in `~/.td2edit/settings.json`.
"""
from __future__ import annotations

import argparse
import socket
import sys
import threading
import time
from pathlib import Path

import uvicorn

from td2edit.app import create_app
from td2edit.i18n import tr, using

SETTINGS = Path.home() / ".td2edit" / "settings.json"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class JsApi:
    """Functions available in the pywebview window as `window.pywebview.api.*`."""

    def __init__(self):
        self._window = None     # private: pywebview does not expose attributes starting with an underscore

    def pick_folder(self, start: str = ""):
        import webview
        res = self._window.create_file_dialog(webview.FileDialog.FOLDER, directory=start or "")
        return res[0] if res else None

    def pick_file(self, start: str = "", lang: str = "pl"):
        import webview
        with using(lang):
            types = (tr("Paczki TD2 (*.zip)", "TD2 packs (*.zip)"), tr("Wszystkie pliki (*.*)", "All files (*.*)"))
        res = self._window.create_file_dialog(webview.FileDialog.OPEN, directory=start or "", file_types=types)
        return res[0] if res else None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m td2edit", description="TD2 Editor - trasy, scenerie i auta "
                                 "do Test Drive II: The Duel")
    ap.add_argument("--game", help="katalog gry (najlepiej kopia robocza)")
    ap.add_argument("--browser", action="store_true", help="otwórz w zwykłej przeglądarce zamiast okna")
    ap.add_argument("--no-open", action="store_true", help="tylko serwer, bez otwierania okna/przeglądarki")
    ap.add_argument("--port", type=int, default=0, help="port serwera (domyślnie wolny)")
    args = ap.parse_args(argv)

    app = create_app(args.game, SETTINGS)
    port = args.port or _free_port()
    url = "http://127.0.0.1:%d/" % port
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    for _ in range(200):
        if server.started or not th.is_alive():
            break
        time.sleep(0.05)
    if not server.started:
        print("serwer nie wystartował (port %d zajęty?)" % port, file=sys.stderr)
        return 1
    print("TD2 Editor: %s" % url, flush=True)

    try:
        if args.browser or args.no_open:
            if not args.no_open:
                import webbrowser
                webbrowser.open(url)
            while th.is_alive():
                th.join(0.5)
        else:
            try:
                import webview
                api = JsApi()
                webview.settings["ALLOW_DOWNLOADS"] = True   # "Download zip" in the window
                api._window = webview.create_window("TD2 Editor", url, js_api=api, width=1440, height=900,
                                                   min_size=(1024, 640), background_color="#07070c")
                webview.start()
            except Exception as e:          # no pywebview / WebView2 / .NET - fall back to the browser
                print("okno pywebview niedostępne (%s) - otwieram przeglądarkę / no app window, opening "
                      "the browser" % e, file=sys.stderr, flush=True)
                import webbrowser
                webbrowser.open(url)
                while th.is_alive():
                    th.join(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.should_exit = True
        th.join(5)
    return 0


if __name__ == "__main__":
    sys.exit(main())
