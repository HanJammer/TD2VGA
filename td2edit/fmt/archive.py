# -----------------------------------------------------------------------
# Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""TD2 resource archive (`.PES` / `.PCS` after DSI unpacking).

Layout (FORMATS.md, "Resource archive")::

    u32  total_size           (= length of the whole archive)
    u16  count
    count x char[4]  names    (the game pads the searched name with spaces; NUL in the table matches a space)
    count x u32      offsets  (relative to the end of the table; NOT in name order)
    ...  resource data

Model: `entries` - list of (name, data) in name-table order; `order` - names in data order
(ascending offsets). A resource extends to the start of the next one in data order, so any
"spare" bytes at the end of a resource (e.g. `EC_4.PCS mtn2`, 2 B) stay in its data. `preamble` - bytes
before the first resource that no offset points to (8420 B in `GOATDASH.PCS` and
`GT50DASH.PCS`). Names are stored exactly (4 latin-1 chars, NUL included), so writing is
byte-for-byte identical.
"""
from __future__ import annotations

import struct
from os import PathLike
from pathlib import Path

from . import dsi
from ..i18n import tr

__all__ = ["Archive", "norm_name"]


def norm_name(name: str) -> str:
    """Resource name as the game compares it: 4 chars, NUL and missing char = space."""
    if len(name) > 4:
        raise ValueError(tr("nazwa zasobu ma maks. 4 znaki: %r", "resource name has at most 4 characters: %r") % name)
    return name.replace("\0", " ").ljust(4)


class Archive:
    """Resource archive. `to_bytes()` reproduces the original byte for byte."""

    def __init__(self, entries: list[tuple[str, bytes]] | None = None,
                 order: list[str] | None = None, preamble: bytes = b""):
        self.entries: list[tuple[str, bytes]] = list(entries or [])
        self.order: list[str] = list(order) if order is not None else [n for n, _ in self.entries]
        self.preamble: bytes = bytes(preamble)

    # -- load / save ----------------------------------------------------------------------------

    @classmethod
    def load(cls, unpacked: bytes) -> "Archive":
        b = bytes(unpacked)
        if len(b) < 6:
            raise ValueError(tr("za krótkie archiwum", "archive too short"))
        total, count = struct.unpack_from("<IH", b, 0)
        if total != len(b):
            raise ValueError(tr("pole rozmiaru %d != długość %d", "size field %d != length %d") % (total, len(b)))
        base = 6 + 8 * count
        if base > len(b):
            raise ValueError(tr("tabela zasobów dłuższa niż archiwum", "resource table longer than the archive"))
        names = [b[6 + 4 * k:10 + 4 * k].decode("latin-1") for k in range(count)]
        offs = struct.unpack_from("<%dI" % count, b, 6 + 4 * count)
        if len(set(offs)) != count:
            raise ValueError(tr("powtórzone offsety zasobów (nieobsługiwane)",
                                "duplicate resource offsets (unsupported)"))
        if len(set(names)) != count:
            raise ValueError(tr("powtórzone nazwy zasobów (nieobsługiwane)", "duplicate resource names (unsupported)"))
        idx = sorted(range(count), key=lambda k: offs[k])
        data_len = len(b) - base
        if count and offs[idx[-1]] > data_len:
            raise ValueError(tr("offset poza archiwum", "offset outside the archive"))
        ends = {}
        for j, k in enumerate(idx):
            ends[k] = offs[idx[j + 1]] if j + 1 < count else data_len
        entries = [(names[k], b[base + offs[k]:base + ends[k]]) for k in range(count)]
        first = offs[idx[0]] if count else data_len
        arc = cls(entries, [names[k] for k in idx], b[base:base + first])
        return arc

    def to_bytes(self) -> bytes:
        """Uncompressed archive (data in `order` order)."""
        self._check()
        count = len(self.entries)
        data = bytearray(self.preamble)
        offs: dict[str, int] = {}
        by_name = dict(self.entries)
        for name in self.order:
            offs[name] = len(data)
            data += by_name[name]
        base = 6 + 8 * count
        total = base + len(data)
        out = bytearray(struct.pack("<IH", total, count))
        for name, _ in self.entries:
            out += name.encode("latin-1")
        for name, _ in self.entries:
            out += struct.pack("<I", offs[name])
        return bytes(out + data)

    @classmethod
    def read_file(cls, path: str | PathLike) -> "Archive":
        return cls.load(dsi.unpack(Path(path).read_bytes()))

    def write_file(self, path: str | PathLike, method: str = "rle") -> None:
        """Packs and writes; before writing checks that the game will unpack the file (`dsi.game_unpack`)."""
        raw = self.to_bytes()
        packed = dsi.pack(raw, method)
        if dsi.game_unpack(packed) != raw:      # raises ValueError describing the problem
            raise ValueError(tr("gra rozpakowałaby plik inaczej", "the game would unpack the file differently"))
        Path(path).write_bytes(packed)

    # -- access and editing -----------------------------------------------------------------------

    def _check(self) -> None:
        names = [n for n, _ in self.entries]
        if len(set(names)) != len(names):
            raise ValueError(tr("powtórzone nazwy zasobów", "duplicate resource names"))
        if sorted(names) != sorted(self.order):
            raise ValueError(tr("`order` nie odpowiada `entries`", "`order` does not match `entries`"))
        for n in names:
            if len(n.encode("latin-1")) != 4:
                raise ValueError(tr("nazwa zasobu musi mieć 4 znaki: %r",
                                    "resource name must have 4 characters: %r") % n)

    def names(self) -> list[str]:
        return [n for n, _ in self.entries]

    def find(self, name: str) -> int:
        """Resource index as in the game (res_find): compared after space padding, first one wins.

        Returns -1 if there is no such resource.
        """
        key = norm_name(name)
        for i, (n, _) in enumerate(self.entries):
            if norm_name(n) == key:
                return i
        return -1

    def __contains__(self, name: str) -> bool:
        return self.find(name) >= 0

    def __len__(self) -> int:
        return len(self.entries)

    def __iter__(self):
        return iter(self.entries)

    def get(self, name: str) -> bytes:
        i = self.find(name)
        if i < 0:
            raise KeyError(name)
        return self.entries[i][1]

    __getitem__ = get

    def set(self, name: str, data: bytes) -> None:
        """Replaces the data of an existing resource (position in table and order unchanged) or adds
        a new one at the end of the table and the end of the data."""
        i = self.find(name)
        if i >= 0:
            self.entries[i] = (self.entries[i][0], bytes(data))
        else:
            self.add(name, data)

    __setitem__ = set

    def add(self, name: str, data: bytes, index: int | None = None) -> None:
        """Adds a new resource (name space-padded to 4 chars) at table position `index`
        (default: at the end); data always at the end."""
        if self.find(name) >= 0:
            raise KeyError(tr("zasób %r już istnieje", "resource %r already exists") % name)
        raw_name = name.ljust(4)
        if len(raw_name.encode("latin-1")) != 4:
            raise ValueError(tr("nazwa zasobu ma maks. 4 znaki: %r",
                                "resource name has at most 4 characters: %r") % name)
        entry = (raw_name, bytes(data))
        if index is None:
            self.entries.append(entry)
        else:
            self.entries.insert(index, entry)
        self.order.append(raw_name)

    def remove(self, name: str) -> None:
        i = self.find(name)
        if i < 0:
            raise KeyError(name)
        raw_name = self.entries.pop(i)[0]
        self.order.remove(raw_name)

    def rename(self, old: str, new: str) -> None:
        i = self.find(old)
        if i < 0:
            raise KeyError(old)
        if self.find(new) >= 0 and self.find(new) != i:
            raise KeyError(tr("zasób %r już istnieje", "resource %r already exists") % new)
        raw_old = self.entries[i][0]
        raw_new = new.ljust(4)
        if len(raw_new.encode("latin-1")) != 4:
            raise ValueError(tr("nazwa zasobu ma maks. 4 znaki: %r",
                                "resource name has at most 4 characters: %r") % new)
        self.entries[i] = (raw_new, self.entries[i][1])
        self.order[self.order.index(raw_old)] = raw_new

    def offsets(self) -> dict[str, int]:
        """Resource offsets (relative to the end of the table) in the layout `to_bytes()` will produce."""
        by_name = dict(self.entries)
        pos = len(self.preamble)
        out = {}
        for n in self.order:
            out[n] = pos
            pos += len(by_name[n])
        return out

    def __repr__(self) -> str:
        return "Archive(%d zasobów: %s)" % (len(self.entries), " ".join(n for n, _ in self.entries))
