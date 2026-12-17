# -----------------------------------------------------------------------
# Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""Editor FastAPI server: project (game directory), static UI and API routers.

`create_app(game_path=None, settings_path=None)` - the current project is in `app.state.project`
(`td2edit.app.project.Project`: `.game` = `GameDir`, `.require()`, `.require_writable()`,
`.backup(label)`). Routers from other agents (`gfx_api.py` - E, `preview_api.py` - F) are included
if the modules exist; they use `request.app.state.project` just like the routers of this package.

Protection against cross-site requests (CSRF) and DNS rebinding - middleware for the whole app:
- the `Host` header must be `127.0.0.1`, `localhost` or `[::1]` (with the server port) - or
  `testserver` (TestClient); otherwise 403;
- every method other than GET/HEAD requires the `X-TD2Edit: 1` header (a form from a foreign site cannot send it,
  and `fetch` with it requires a CORS preflight, which the server does not handle) and - if `Origin` is present -
  an origin matching `Host`. GET endpoints change nothing.
The frontend adds the header in one place: the `window.fetch` wrapper at the start of `static/js/main.js`.

`ValueError`/`struct.error`/`OverflowError` exceptions from the format layer are turned into 400
with a message in the request language (`{"detail": "..."}`, like `HTTPException`).
"""
from __future__ import annotations

import logging
import mimetypes
import os
import re
import string
import struct
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from td2edit import i18n
from td2edit.i18n import tr
from td2edit.pack import INSTALLED_DIR

from . import routes_car, routes_packs, routes_sprites, routes_stage, sound_api
from . import sprites_adapter as sa
from .project import BACKUP_DIR, EXPORT_DIR, Project, local_path, reject_unc

STATIC = Path(__file__).with_name("static")
log = logging.getLogger("td2edit")

# ES modules need the correct MIME type (on Windows it can be overridden by the registry)
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")


def _optional_router(app: FastAPI, module: str) -> bool:
    try:
        mod = __import__("td2edit.app." + module, fromlist=["router"])
    except ImportError as e:
        if e.name and e.name.endswith(module):
            return False
        log.warning("moduł %s nie wczytał się: %s", module, e)
        return False
    router = getattr(mod, "router", None)
    if router is None:
        return False
    app.include_router(router)
    return True


CSRF_HEADER = "X-TD2Edit"
LANG_HEADER = "X-TD2Edit-Lang"
SAFE_METHODS = ("GET", "HEAD")
LOOPBACK = ("127.0.0.1", "localhost", "[::1]")
TEST_HOST = "testserver"                       # Host in fastapi.testclient.TestClient
_HOST_RE = re.compile(r"^(127\.0\.0\.1|localhost|\[::1\])(?::(\d{1,5}))?$")


def _deny(msg: str) -> JSONResponse:
    return JSONResponse({"detail": msg}, status_code=403)


def host_allowed(host: str, server) -> bool:
    """Local `Host`: 127.0.0.1/localhost/[::1] (port = server port when the server listens on
    loopback) or `testserver`."""
    host = (host or "").strip().lower()
    if host == TEST_HOST:
        return True
    m = _HOST_RE.fullmatch(host)
    if not m:
        return False
    if server and len(server) >= 2 and server[0] in ("127.0.0.1", "::1", "localhost") and server[1]:
        port = int(m.group(2)) if m.group(2) else 80
        return port == int(server[1])
    return True


async def lang_middleware(request: Request, call_next):
    """Message language of the request: the `X-TD2Edit-Lang` header (the UI sends it with every fetch), else
    the language saved in the settings (links and images), else Polish. See `td2edit.i18n`."""
    code = request.headers.get(LANG_HEADER) or getattr(request.app.state, "lang", None)
    tok = i18n.set_lang(code)
    try:
        return await call_next(request)
    finally:
        i18n.reset_lang(tok)


async def security_middleware(request: Request, call_next):
    """Rejects (403) requests from outside localhost (DNS rebinding) and state changes without the X-TD2Edit header
    or from a foreign Origin (CSRF). Covers all routers and static files."""
    host = request.headers.get("host", "")
    if not host_allowed(host, request.scope.get("server")):
        return _deny(tr("niedozwolony nagłówek Host %r - edytor przyjmuje tylko 127.0.0.1/localhost",
                         "Host header %r not allowed - the editor accepts only 127.0.0.1/localhost") % host)
    if request.method not in SAFE_METHODS:
        if request.headers.get(CSRF_HEADER) != "1":
            return _deny(tr("brak nagłówka %s: 1 - żądanie zmieniające stan odrzucone",
                             "missing header %s: 1 - state-changing request rejected") % CSRF_HEADER)
        origin = request.headers.get("origin")
        if origin is not None and origin.strip().lower() != "http://" + host.strip().lower():
            return _deny(tr("niedozwolony Origin %r", "Origin %r not allowed") % origin)
    return await call_next(request)


def _bad_data(request: Request, exc: Exception) -> JSONResponse:
    log.warning("%s %s: %s", request.method, request.url.path, exc, exc_info=exc)
    if isinstance(exc, struct.error):
        msg = tr("wartość poza zakresem pola pliku gry (%s)", "value out of range of a game file field (%s)") % exc
    elif isinstance(exc, OverflowError):
        msg = tr("liczba poza zakresem (%s)", "number out of range (%s)") % exc
    else:
        msg = tr("niepoprawne dane: %s", "invalid data: %s") % exc
    return JSONResponse({"detail": msg}, status_code=400)


def create_app(game_path=None, settings_path=None) -> FastAPI:
    app = FastAPI(title="TD2 Editor", docs_url="/api/docs", openapi_url="/api/openapi.json")
    app.middleware("http")(security_middleware)
    app.middleware("http")(lang_middleware)         # added last = outermost: also covers 403 from security
    for exc in (ValueError, struct.error, OverflowError):
        app.add_exception_handler(exc, _bad_data)
    app.state.project = Project(game_path, settings_path)
    app.state.lang = i18n.norm(app.state.project.settings().get("lang"))
    for r in (routes_stage, routes_car, routes_sprites, routes_packs, sound_api):
        app.include_router(r.router)
    features = {"gfx_api": _optional_router(app, "gfx_api"),
                "preview_api": _optional_router(app, "preview_api")}

    @app.get("/api/config")
    def config():
        return dict(features, preview_js=(STATIC / "preview.js").is_file(), sprites=sa.CAPS, lang=app.state.lang)

    @app.put("/api/settings/lang")
    def set_lang(request: Request, body: dict = Body(...)):
        """UI language chosen in the editor; remembered in the settings file (the window port changes
        between runs, so the browser storage alone would forget it)."""
        code = i18n.norm(body.get("lang"))
        if code is None:
            raise HTTPException(400, tr("język: pl albo en", "language: pl or en"))
        request.app.state.lang = code
        request.app.state.project.set_setting("lang", code)
        return {"lang": code}

    @app.get("/api/project")
    def project_info(request: Request):
        proj = request.app.state.project
        info = proj.info()
        if proj.game is not None:
            try:
                info["cars"] = [{"code": c, "name": n} for c, n in proj.game.cars()]
                info["sceneries"] = [{"code": s, "name": n, "stages": k} for s, n, k in proj.game.sceneries()]
            except (OSError, ValueError) as e:
                info["error"] = str(e)
        return info

    @app.post("/api/project")
    def project_open(request: Request, body: dict = Body(...)):
        path = body.get("path")
        if not path or not isinstance(path, str):
            raise HTTPException(400, tr("podaj ścieżkę katalogu gry", "enter the game directory path"))
        request.app.state.project.open(local_path(path))
        return project_info(request)

    @app.post("/api/project/workcopy")
    def project_workcopy(request: Request, body: dict = Body(...)):
        dest = body.get("dest")
        if not dest or not isinstance(dest, str):
            raise HTTPException(400, tr("podaj katalog kopii roboczej", "enter the working copy directory"))
        request.app.state.project.make_workcopy(local_path(dest))
        return project_info(request)

    @app.post("/api/project/mark-workcopy")
    def project_mark(request: Request):
        request.app.state.project.mark_workcopy()
        return project_info(request)

    @app.get("/api/project/backups")
    def project_backups(request: Request):
        return {"backups": request.app.state.project.backups()}

    @app.get("/api/fs/dirs")
    def fs_dirs(path: str | None = None):
        """Subdirectories (for choosing the game directory in browser mode)."""
        if not path:
            if os.name == "nt":
                drives = ["%s:\\" % d for d in string.ascii_uppercase if Path("%s:\\" % d).exists()]
                return {"path": "", "parent": None, "dirs": drives, "is_game": False}
            path = "/"
        p = local_path(path)                  # UNC paths rejected before touching the disk
        if not p.is_dir():
            raise HTTPException(404, tr("brak katalogu %s", "directory not found: %s") % p)
        hidden = (BACKUP_DIR, EXPORT_DIR, INSTALLED_DIR)
        try:
            dirs = sorted((x.name for x in p.iterdir() if x.is_dir() and x.name not in hidden),
                          key=str.upper)
            is_game = any(x.name.upper() == "CARS.DAT" for x in p.iterdir() if x.is_file())
        except OSError as e:
            raise HTTPException(403, str(e))
        parent = str(p.parent) if p.parent != p else ""
        return {"path": str(p), "parent": parent, "dirs": dirs, "is_game": is_game}

    @app.get("/")
    def index():
        # the saved language goes into the page, so the UI picks it before the first render
        html = (STATIC / "index.html").read_text(encoding="utf-8")
        if app.state.lang:
            html = html.replace("<html", '<html data-saved-lang="%s"' % app.state.lang, 1)
        return HTMLResponse(html, headers={"Cache-Control": "no-store"})

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
