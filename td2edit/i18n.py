# -----------------------------------------------------------------------
# Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""Message language for the editor (Polish / English).

Messages are written in place as pairs: ``tr("brak pliku %s", "missing file %s") % name``. The language is
a context variable: the editor server sets it per request from the ``X-TD2Edit-Lang`` header
(``td2edit.app.server``), everything else (CLI, tests) keeps the default - Polish, as before.

Markers that code parses ("BLAD: " / "UWAGA: " prefixes of validation messages) are not translated.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar

LANGS = ("pl", "en")
DEFAULT = "pl"

_lang: ContextVar[str] = ContextVar("td2edit_lang", default=DEFAULT)


def norm(code) -> str | None:
    """Language code from a header / setting value ("en-US" -> "en"); None for anything unknown."""
    if not isinstance(code, str):
        return None
    c = code.strip().lower()[:2]
    return c if c in LANGS else None


def lang() -> str:
    return _lang.get()


def set_lang(code):
    """Sets the language of the current context; returns a token for ``reset_lang``."""
    return _lang.set(norm(code) or DEFAULT)


def reset_lang(token) -> None:
    _lang.reset(token)


@contextmanager
def using(code):
    """``with using("en"): ...`` - messages in the given language inside the block."""
    tok = set_lang(code)
    try:
        yield
    finally:
        reset_lang(tok)


def tr(pl: str, en: str) -> str:
    """The message in the current language."""
    return en if _lang.get() == "en" else pl
