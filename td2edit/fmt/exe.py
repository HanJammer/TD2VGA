# -----------------------------------------------------------------------
# Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""DOS program (MZ) load image, including Microsoft EXEPACK-packed ones (TD2*.EXE are packed that way).

``load_image`` - the image alone (reading data: note table, default instrument).
``Mz.read`` / ``Mz.to_bytes`` - full program with relocations: EXEPACK unpacked into a plain MZ
that can be run and patched (TD2VGA patch).
EXEPACK algorithm as in ``ref/test-drive-2-sdl3/td2port/src/mem.c`` (decompression from the end); EXEPACK
relocation table: after the "Packed file is corrupt" message, 16 lists (count, offsets) for segments
0000h, 1000h, ... F000h.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field
from pathlib import Path

_MSG = b"Packed file is corrupt"


@dataclass
class Mz:
    """MZ program: image (without header), relocations (seg, off), start registers, memory."""

    image: bytearray
    relocs: list[tuple[int, int]] = field(default_factory=list)
    cs: int = 0
    ip: int = 0
    ss: int = 0
    sp: int = 0
    minalloc: int = 0
    maxalloc: int = 0xFFFF

    @classmethod
    def read(cls, data: bytes | Path | str) -> "Mz":
        if not isinstance(data, (bytes, bytearray)):
            data = Path(data).read_bytes()
        if len(data) < 0x1C or data[:2] not in (b"MZ", b"ZM"):
            raise ValueError("to nie jest program DOS (brak nagłówka MZ)")
        (cblp, cp, crlc, cparhdr, minalloc, maxalloc, ss, sp, _csum, ip, cs,
         lfarlc, _ovno) = struct.unpack_from("<13H", data, 2)
        mz_len = min(len(data), cp * 512 - (512 - cblp if cblp else 0))
        body = bytes(data[cparhdr * 16:mz_len])
        ep = cs * 16
        if not (ep + 18 <= len(body) and b"RB" in (body[ep + 14:ep + 16], body[ep + 16:ep + 18])):
            relocs = [struct.unpack_from("<HH", data, lfarlc + 4 * i)[::-1] for i in range(crlc)]
            return cls(bytearray(body), relocs, cs, ip, ss, sp, minalloc, maxalloc)
        sig = ep + 16 if body[ep + 16:ep + 18] == b"RB" else ep + 14
        f = struct.unpack_from("<%dH" % ((sig - ep) // 2), body, ep)
        real_ip, real_cs, _mem, exepack_size, real_sp, real_ss = f[:6]
        stub = body[ep:ep + exepack_size]
        p = stub.index(_MSG) + len(_MSG)
        relocs = []
        for seg in range(16):
            (n,) = struct.unpack_from("<H", stub, p)
            p += 2
            for _ in range(n):
                (off,) = struct.unpack_from("<H", stub, p)
                p += 2
                relocs.append((seg * 0x1000, off))
        image = _exepack(body, ep)
        # memory: as much as the packed version got (image + minalloc), and at least up to the stack
        need = len(body) + minalloc * 16
        need = max(need, real_ss * 16 + real_sp)
        extra = max(0, -(-(need - len(image)) // 16))
        return cls(bytearray(image), relocs, real_cs, real_ip, real_ss, real_sp, extra, 0xFFFF)

    def to_bytes(self) -> bytes:
        hdr_size = 0x1C + 4 * len(self.relocs)
        hdr_size = (hdr_size + 511) // 512 * 512
        total = hdr_size + len(self.image)
        hdr = struct.pack("<14H", 0x5A4D, total % 512, (total + 511) // 512, len(self.relocs),
                          hdr_size // 16, self.minalloc, self.maxalloc, self.ss, self.sp,
                          0, self.ip, self.cs, 0x1C, 0)
        hdr += b"".join(struct.pack("<HH", off, seg) for seg, off in self.relocs)
        return hdr.ljust(hdr_size, b"\0") + bytes(self.image)

    def reloc_offsets(self) -> set[int]:
        """Offsets in the image of words fixed up by DOS on load."""
        return {seg * 16 + off for seg, off in self.relocs}


def load_image(data: bytes | Path | str) -> bytes:
    """Program image after loading (without MZ header, unpacked if EXEPACK)."""
    if not isinstance(data, (bytes, bytearray)):
        data = Path(data).read_bytes()
    if len(data) < 0x1C or data[:2] not in (b"MZ", b"ZM"):
        raise ValueError("to nie jest program DOS (brak nagłówka MZ)")
    cblp, cp, _crlc, cparhdr = struct.unpack_from("<4H", data, 2)
    cs = struct.unpack_from("<H", data, 0x16)[0]
    mz_len = min(len(data), cp * 512 - (512 - cblp if cblp else 0))
    body = bytes(data[cparhdr * 16:mz_len])
    ep = cs * 16
    if ep + 18 <= len(body) and b"RB" in (body[ep + 14:ep + 16], body[ep + 16:ep + 18]):
        return _exepack(body, ep)
    return body


def _exepack(body: bytes, ep: int) -> bytes:
    long_hdr = body[ep + 16:ep + 18] == b"RB"
    dest_len = struct.unpack_from("<H", body, ep + 12)[0]
    skip_len = struct.unpack_from("<H", body, ep + 14)[0] if long_hdr else 1
    if _MSG not in body[ep:]:
        raise ValueError("EXEPACK: nie znaleziono tabeli relokacji")
    packed_len = ep - (skip_len - 1) * 16
    unpacked_len = dest_len * 16
    buf = bytearray(max(packed_len, unpacked_len))
    buf[:packed_len] = body[:packed_len]
    src, dst = packed_len, unpacked_len
    while src > 0 and buf[src - 1] == 0xFF:
        src -= 1
    while True:
        if src < 3:
            raise ValueError("EXEPACK: uszkodzone dane")
        cmd = buf[src - 1]
        n = buf[src - 2] << 8 | buf[src - 3]
        src -= 3
        if cmd & 0xFE == 0xB0:
            fill = buf[src - 1]
            src -= 1
            dst -= n
            buf[dst:dst + n] = bytes([fill]) * n
        elif cmd & 0xFE == 0xB2:
            src -= n
            dst -= n
            buf[dst:dst + n] = buf[src:src + n]
        else:
            raise ValueError("EXEPACK: nieznane polecenie %02X" % cmd)
        if src < 0 or dst < 0:
            raise ValueError("EXEPACK: uszkodzone dane")
        if cmd & 1:
            break
    return bytes(buf[:unpacked_len])
