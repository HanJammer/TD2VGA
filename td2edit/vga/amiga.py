# -----------------------------------------------------------------------
# Test Drive 2: The Duel VGA patcher, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""Graphics from the Amiga version of TD2 (Accolade/DSI 1989) - reading and conversion to TD2VGA archives (`.VSH`).

Formats (research: docs/ANALIZA.md, "Amiga and Atari ST versions"):

* ADF - floppy disk image (OFS/FFS); the main game disk lies in `Ports/` as a zip with an ADF, the car and
  scenery disks also as unpacked directories;
* `Rpck` - ``"Rpck"``, u32 BE size, RLE from offset 8: n < 128 -> n+1 repeats of a byte, n >= 128 ->
  256-n literal bytes (decoder in `duel`);
* `PPkc` - resource archive: u16 BE count, 4-char names, u32 BE offsets from the end of the table;
* sprite - 20 B: ``u16 wb, u16 h, s16 hot_x, hot_y, x, y`` (BE) + 8 B plane map (zeroed planes,
  set planes, list of blocks with plane masks 0-4 terminated by zero), blocks of ``wb x h`` row by row;
* IFF ILBM (full screens), CMAP in `*.p` files - 32-color palettes.

Palette of cars on the road: the stage palette (32 colors from `scen/*_roaddata<n>`, in VGA DAC 96-127) - the Amiga
draws the whole road view with it, the rival included. `<auto>.rear.p` is the palette of the car rear screen (rival
selection), not of the `rcr*`/`fcr*` sprites (with it the Ruf came out orange, the 959 salmon, the Countach navy).
Files from `Ports/` are only read; the output goes to the working game directory (e.g. `work/vga/game`).

CLI::

    python -m td2edit.vga.amiga road CAR PC_DIR OUTPUT.VSH [--ports Ports]
"""
from __future__ import annotations

import hashlib
import json
import struct
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from td2edit.fmt.archive import Archive
from td2edit.fmt.sprite import Sprite, find_mask_pairs
from td2edit.vga.vshapes import MPSprite, build_archive

__all__ = ["unrpck", "load", "ppkc", "AmigaSprite", "read_sprite", "ilbm", "cmap", "AmigaDisks",
           "CAR_NAMES", "road_archive"]

# car name in the Amiga version -> PC file prefix
CAR_NAMES = {"coun": "COUN", "lotu": "LOTU", "ross": "ROSS", "ruf": "RUF", "vett": "VETT",
             "camo": "CAMA", "dodge": "DODG", "gt500": "GT50", "gto": "GOAT", "stingray": "STNG",
             "f40": "F40", "p959": "P959"}


# -- compression and containers ------------------------------------------------------------------------

def unrpck(data: bytes) -> bytes:
    if data[:4] != b"Rpck":
        raise ValueError("to nie Rpck")
    n = struct.unpack_from(">I", data, 4)[0]
    src, out, i = data[8:], bytearray(), 0
    while i < len(src) and len(out) < n:
        c = src[i]
        i += 1
        if c < 128:
            out += bytes((src[i],)) * (c + 1)
            i += 1
        else:
            k = 256 - c
            out += src[i:i + k]
            i += k
    if len(out) != n or len(src) - i > 2:          # up to 2 B of padding at the end (rock_vectorsigns0)
        raise ValueError("Rpck: %d B zamiast %d (zostało %d B wejścia)" % (len(out), n, len(src) - i))
    return bytes(out)


def load(data: bytes) -> bytes:
    """File data after unpacking (if it was packed)."""
    return unrpck(data) if data[:4] == b"Rpck" else data


def ppkc(data: bytes) -> dict[str, bytes]:
    """`PPkc` archive -> {name: data} in table order."""
    if data[:4] != b"PPkc":
        raise ValueError("to nie PPkc")
    n = struct.unpack_from(">H", data, 4)[0]
    names = [data[6 + 4 * i:10 + 4 * i].decode("latin-1") for i in range(n)]
    offs = struct.unpack_from(">%dI" % n, data, 6 + 4 * n)
    base = 6 + 8 * n
    return {names[i]: data[base + offs[i]:base + e] for i, e in enumerate(_ends(offs, len(data) - base))}


def _ends(offs, total: int) -> list[int]:
    """End of each entry's data = the nearest LARGER offset (entries with the same offset are the same
    data under two names - previously they got empty content)."""
    uniq = sorted(set(offs))
    nxt = {o: (uniq[k + 1] if k + 1 < len(uniq) else total) for k, o in enumerate(uniq)}
    return [nxt[o] for o in offs]


# -- sprites and images ----------------------------------------------------------------------------

@dataclass
class AmigaSprite:
    name: str
    pixels: np.ndarray          # (h, 8*wb), indices 0..31
    hot_x: int
    hot_y: int
    x: int
    y: int


def read_sprite(name: str, data: bytes) -> AmigaSprite:
    wb, h, hx, hy, x, y = struct.unpack_from(">HHhhhh", data, 0)
    pm = data[12:20]
    px = np.full((h, wb * 8), pm[1], np.uint8)
    p = 20
    for m in pm[2:]:
        if not m:
            break
        blk = np.frombuffer(data, np.uint8, count=wb * h, offset=p).reshape(h, wb)
        p += wb * h
        px |= np.unpackbits(blk, axis=1) * np.uint8(m)
    return AmigaSprite(name, px, hx, hy, x, y)


def _byterun1(src: bytes, n: int) -> bytes:
    out, i = bytearray(), 0
    while len(out) < n:
        c = src[i]
        i += 1
        if c < 128:
            out += src[i:i + c + 1]
            i += c + 1
        elif c > 128:
            out += bytes((src[i],)) * (257 - c)
            i += 1
    return bytes(out)


def _chunks(data: bytes) -> dict[str, bytes]:
    if data[:4] != b"FORM":
        raise ValueError("to nie IFF FORM")
    p, out = 12, {}
    while p + 8 <= len(data):
        t = data[p:p + 4].decode("latin-1")
        n = struct.unpack_from(">I", data, p + 4)[0]
        out[t] = data[p + 8:p + 8 + n]
        p += 8 + n + (n & 1)
    return out


def _rgb(c: bytes, n: int) -> list[tuple[int, int, int]]:
    """n RGB colors from CMAP. Amiga OCS has 4 bits per component, and the files keep them in the upper nibble
    (F0h = full brightness); we expand them to 8 bits (n*17: F0h -> FFh) so that white in VGA is 63, not 60."""
    vals = c[:3 * n]
    if not any(v & 0x0F for v in vals):
        vals = bytes(v | v >> 4 for v in vals)
    return [tuple(vals[3 * k:3 * k + 3]) for k in range(n)]


def cmap(data: bytes) -> list[tuple[int, int, int]]:
    """Palette from a `*.p` / ILBM file: CMAP chunk (inside FORM or bare ``"CMAP"`` + u32 + RGB)."""
    data = load(data)
    if data[:4] == b"FORM":
        c = _chunks(data)["CMAP"]
    else:
        i = data.index(b"CMAP")
        c = data[i + 8:]
    return _rgb(c, min(len(c) // 3, 32))


def ilbm(data: bytes) -> tuple[np.ndarray, list[tuple[int, int, int]]]:
    """IFF ILBM image -> (h x w indices, palette)."""
    ch = _chunks(load(data))
    w, h, _x, _y, npl, _mask, comp = struct.unpack_from(">HHhhBBB", ch["BMHD"], 0)
    rb = ((w + 15) // 16) * 2
    raw = _byterun1(ch["BODY"], rb * npl * h) if comp == 1 else ch["BODY"]
    px = np.zeros((h, rb * 8), np.uint8)
    for r in range(h):
        for k in range(npl):
            o = (r * npl + k) * rb
            px[r] |= np.unpackbits(np.frombuffer(raw, np.uint8, count=rb, offset=o)) << k
    c = ch.get("CMAP", b"")
    return px[:, :w], _rgb(c, len(c) // 3)


# -- disks ----------------------------------------------------------------------------------------

def _adf_files(img: bytes) -> dict[str, bytes]:
    """Files of an ADF image (OFS/FFS) -> {lowercase path: data}."""
    bs = 512
    ffs = img[3] & 1

    def blk(n):
        return img[n * bs:(n + 1) * bs]

    def be(b, o):
        return struct.unpack_from(">I", b, o)[0]

    out: dict[str, bytes] = {}

    def walk(bn, path):
        b = blk(bn)
        for i in range(72):
            h = be(b, 24 + 4 * i)
            while h:
                e = blk(h)
                name = e[bs - 79:bs - 79 + e[bs - 80]].decode("latin-1")
                sec = struct.unpack_from(">i", e, bs - 4)[0]
                p = (path + "/" + name) if path else name
                if sec == 2:
                    walk(h, p)
                elif sec == -3:
                    size, data, hdr = be(e, bs - 188), bytearray(), e
                    while True:
                        ptrs = [be(hdr, 24 + 4 * k) for k in range(72)][::-1][:be(hdr, 8)]
                        for q in ptrs:
                            db = blk(q)
                            data += db if ffs else db[24:24 + be(db, 12)]
                        ext = be(hdr, bs - 8)
                        if not ext:
                            break
                        hdr = blk(ext)
                    out[p.lower()] = bytes(data[:size])
                h = be(e, bs - 16)

    walk(880, "")
    return out


TABLE = Path(__file__).with_name("amiga_pliki.json")
"""Amiga files used by the patch: {path: [disk, sha1 after Rpck unpacking]} and the good TOSEC variants
of each disk. Among several copies the one with a matching checksum wins - damaged
and modified images (e.g. with cracker group texts on the screens) do not pass."""

DISK_NAMES = {
    "game": "Test Drive II - The Duel (1989)(Accolade)",
    "california": "Test Drive II - The Duel - Scenery Disk - California Challenge (1989)(Accolade)",
    "european": "Test Drive II - The Duel - Scenery Disk - European Challenge (1989)(Accolade)",
    "supercars": "Test Drive II - The Duel - Car Disk - The Super Cars (1989)(Accolade)",
    "muscle": "Test Drive II - The Duel - Car Disk - The Muscle Cars (1989)(Accolade)",
}


class AmigaError(FileNotFoundError):
    """Missing Amiga disk or only damaged / modified copies of a file."""


_table_cache: dict | None = None


def table() -> dict:
    global _table_cache
    if _table_cache is None:
        _table_cache = json.loads(TABLE.read_text("utf-8")) if TABLE.exists() else {"files": {}, "good": {}}
    return _table_cache


def _sha1(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()


def _disk_hint(disk: str) -> str:
    """Disk name and good TOSEC variants (just the tags in parentheses)."""
    name = DISK_NAMES.get(disk, disk)
    tags = [g[len(name):] or "(no tags)" for g in table()["good"].get(disk, []) if g.startswith(name)]
    return "%s\n    good TOSEC variants: %s" % (name, ", ".join(tags) or "?")


class _Cands(dict):
    """{path: data} picked lazily from a list of copies: the one matching the `TABLE`, and for files not in
    the table the most common valid one."""

    def __init__(self, cands: dict[str, list[bytes]]):
        super().__init__()
        self._c = cands

    def _pick(self, k: str) -> bytes:
        known = table()["files"].get(k)
        if known:
            for d in self._c[k]:
                try:
                    if _sha1(load(d)) == known[1]:
                        return d
                except ValueError:
                    pass
            raise AmigaError("damaged or modified disk image (%s): %s"
                             % (k, _disk_hint(known[0])))
        good = []
        for d in self._c[k]:
            try:
                load(d)
                good.append(d)
            except ValueError:
                pass
        pool = good or self._c[k]
        return max(pool, key=pool.count)            # max returns the first one with the highest count

    def __getitem__(self, k):
        if not dict.__contains__(self, k):
            dict.__setitem__(self, k, self._pick(k))
        return dict.__getitem__(self, k)

    def __contains__(self, k):
        return k in self._c

    def __iter__(self):
        return iter(self._c)

    def __len__(self):
        return len(self._c)

    def keys(self):
        return self._c.keys()

    def items(self):
        return ((k, self[k]) for k in self._c)

    def values(self):
        return (self[k] for k in self._c)

    def get(self, k, default=None):
        return self[k] if k in self._c else default


def _tops(ports) -> list[Path]:
    """Directories with images: `amiga-*` (the `Ports/` layout in the repository) or the directory itself (e.g.
    `amiga/` in the release - zips, ADFs and unpacked disks loose)."""
    ports = Path(ports)
    if not ports.is_dir():
        return []
    tops = sorted(p for p in ports.glob("amiga-*") if p.is_dir())
    return tops or [ports]


def has_disks(ports) -> bool:
    """Whether `ports` holds anything from the Amiga (ADF, zip or unpacked disk)."""
    for top in _tops(ports):
        for v in top.iterdir():
            if v.is_dir() or v.suffix.lower() in (".adf", ".zip"):
                return True
    return False


class AmigaDisks:
    """Files of all Amiga disks from the `Ports` directory (zips with ADF, ADF, unpacked directories).

    Lookup by relative path, e.g. ``cars/coun.rear.p``. Copies from different disks may be
    damaged (e.g. `pics/dsititle.shp` on the first ADF image), so the most common copy among those
    that unpack wins; on a tie the first one (directories and variants sorted).
    """

    def __init__(self, ports: str | Path):
        cands: dict[str, list[bytes]] = {}
        srcs: dict[str, list[str]] = {}         # same layout as cands: image (zip, ADF, directory) of each copy
        self.files: dict[str, bytes] = _Cands(cands)
        self._cands, self._srcs = cands, srcs

        def add(k: str, d: bytes, src: str) -> None:
            cands.setdefault(k, []).append(d)
            srcs.setdefault(k, []).append(src)

        for top in _tops(ports):
            for v in sorted(top.iterdir()):
                if v.is_dir():
                    for f in sorted(v.rglob("*")):
                        if f.is_file():
                            add(f.relative_to(v).as_posix().lower(), f.read_bytes(), v.name + "/")
                elif v.suffix.lower() == ".zip":
                    with zipfile.ZipFile(v) as z:
                        for n in z.namelist():
                            if n.lower().endswith(".adf"):
                                for k, d in _adf_files(z.read(n)).items():
                                    add(k, d, v.name)
                elif v.suffix.lower() == ".adf":
                    for k, d in _adf_files(v.read_bytes()).items():
                        add(k, d, v.name)

    def sources(self) -> dict[str, dict[str, list[str]]]:
        """For each disk of the `TABLE` (call after `check`): {"used": images the patch takes files from,
        "bad": images with a damaged or modified copy of some file, "found": all images with the disk's files}."""
        out: dict[str, dict[str, list[str]]] = {}
        for k, (disk, sha) in table()["files"].items():
            r = out.setdefault(disk, {"used": [], "bad": [], "found": []})
            if k not in self._cands:
                continue
            chosen = self.files[k] if dict.__contains__(self.files, k) else None
            for d, src in zip(self._cands[k], self._srcs[k]):
                if src not in r["found"]:
                    r["found"].append(src)
                if d is chosen and src not in r["used"]:
                    r["used"].append(src)
                try:
                    ok = _sha1(load(d)) == sha
                except ValueError:
                    ok = False
                if not ok and src not in r["bad"]:
                    r["bad"].append(src)
        return out

    def check(self) -> list[str]:
        """Disk problems against the `TABLE` (one per disk): missing disk or only
        damaged / modified copies of some file. Empty list = all ready."""
        out, seen = [], set()
        for k, (disk, _sha) in table()["files"].items():
            if disk in seen:
                continue
            try:
                self.get(k)
            except AmigaError as e:
                out.append(str(e))
                seen.add(disk)
        return out

    def get(self, path: str) -> bytes:
        try:
            return load(self.files[path.lower()])
        except KeyError:
            known = table()["files"].get(path.lower())
            if known:
                raise AmigaError("missing Amiga disk (%s): %s"
                                 % (path, _disk_hint(known[0]))) from None
            raise FileNotFoundError("brak pliku Amigi: %s" % path) from None


# -- conversion ------------------------------------------------------------------------------------

def _row_major(name: str, data: bytes) -> bytes:
    """PC sprite written row by row (the `.VSH` archive does not go through UNFLIP)."""
    pm = data[12:16]
    if not pm[2] >> 4 or pm[3] >> 4:
        return data
    s = Sprite.from_resource(name, data, "ega")
    s.planemap = bytes((pm[0], pm[1], pm[2] & 0x0F, pm[3]))
    return s.to_resource()


def _mask_for(name: str, img: np.ndarray, hot_x: int, hot_y: int, x: int, y: int) -> bytes:
    """AND mask (1 block for 4 planes, row by row): 15 outside the shape, 0 under the image."""
    px = np.where(img != 0, 0, 15).astype(np.uint8)
    return Sprite(name, px, "ega", hot_x, hot_y, x, y, bytes((0x0F, 0, 0, 0))).to_resource()


HOT_FIX_PX = 8      # deviation of the image frame relative to the hot spot (Amiga vs PC) from which we realign


def _box(nz: np.ndarray, hx: int, hy: int):
    ys, xs = np.nonzero(nz)
    if not len(xs):
        return None
    return xs.min() - hx, xs.max() - hx, ys.min() - hy, ys.max() - hy


def _fixed_hot(a: AmigaSprite, pc_shape: np.ndarray, pc: Sprite) -> tuple[int, int]:
    """Hot spot of the Amiga image; with a deviation > HOT_FIX_PX from PC (data error, e.g. Dodge `fcr4`:
    95 px) shifted so that the horizontal center and frame bottom match the PC."""
    ba, bp = _box(a.pixels != 0, a.hot_x, a.hot_y), _box(pc_shape, pc.hot_x, pc.hot_y)
    if ba is None or bp is None:
        return a.hot_x, a.hot_y
    dx = round(((ba[0] + ba[1]) - (bp[0] + bp[1])) / 2)
    dy = ba[3] - bp[3]
    if abs(dx) > HOT_FIX_PX or abs(dy) > HOT_FIX_PX:
        return a.hot_x + dx, a.hot_y + dy
    return a.hot_x, a.hot_y


def road_archive(disks: AmigaDisks, car: str, pc_road: Archive) -> Archive:
    """`<AUTO>ROAD.VSH`: Amiga sprites of the car on the road (index k -> DAC race.BASE + k, stage palette)
    + masks from them; archive without its own palette, like traffic.

    Resources and their order as in the PC archive. The Amiga image replaces the PC sprite with the same name
    (hot spot from the Amiga - fixed on a large deviation, `_fixed_hot` - x/y position from PC); the mask
    of an image-mask pair is made from the new image.
    Sprites without an Amiga counterpart stay from PC (written row by row).
    """
    from td2edit.vga.race import BASE
    am = {n: read_sprite(n, d) for n, d in ppkc(disks.get("cars/%sroad.shp" % car)).items()}
    pcs = {n: Sprite.from_resource(n, d, "ega") for n, d in pc_road.entries}
    masks = {m: img for img, m in find_mask_pairs(pcs).items()}
    lut = np.array([0] + [BASE + i for i in range(1, 32)], np.uint8)
    mask_of_img = {img: m for m, img in masks.items()}
    hots: dict[str, tuple[int, int]] = {}
    for name, a in am.items():
        if name in pcs:
            m = mask_of_img.get(name)
            shape = pcs[m].pixels != 15 if m else pcs[name].pixels != 0
            hots[name] = _fixed_hot(a, shape, pcs[name])
    items: list[tuple[str, bytes | MPSprite]] = []
    for name, data in pc_road.entries:
        a = am.get(name)
        img_name = masks.get(name)
        if a is not None:
            pc = pcs[name]
            # the game XORs the brake lights onto the car without a mask: in VGA we overlay them (keyed flag)
            items.append((name, MPSprite(name, lut[a.pixels], *hots[name], pc.x, pc.y,
                                         keyed=name.startswith("brk"))))
        elif img_name is not None and img_name in am:
            a = am[img_name]
            pc = pcs[img_name]
            items.append((name, _mask_for(name, a.pixels, *hots[img_name], pc.x, pc.y)))
        else:
            items.append((name, _row_major(name, data)))
    return build_archive(items)


def _main(argv: list[str]) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m td2edit.vga.amiga")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("road", help="archiwum drogi auta (.VSH) z grafiki Amigi")
    r.add_argument("car", help="nazwa auta w wersji Amiga (np. coun, f40, dodge)")
    r.add_argument("pc_dir", help="katalog gry PC (np. TD2)")
    r.add_argument("out", help="plik wynikowy .VSH")
    r.add_argument("--ports", default="Ports")
    a = ap.parse_args(argv)
    disks = AmigaDisks(a.ports)
    pc = Archive.read_file(Path(a.pc_dir) / ("%sROAD.PES" % CAR_NAMES[a.car]))
    arc = road_archive(disks, a.car, pc)
    Path(a.out).write_bytes(arc.to_bytes())
    print("%s: %d zasobów, %d B" % (a.out, len(arc.entries), len(arc.to_bytes())))
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
