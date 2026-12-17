# -----------------------------------------------------------------------
# Test Drive 2: The Duel VGA patcher, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""Real-mode emulator (unicorn) for testing the TD2VGA patch.

Loads a program image (original or patched) at segment ``LOAD``, applies relocations and allows
calling game routines (``call_far`` / ``call_near``). This makes the original graphics library
an oracle: the same arguments on a planar buffer (original) and an 8-bit buffer (patch) must give the same
pixels. EGA screen paths (card registers) are not emulated - we compare the RAM paths.
"""
from __future__ import annotations

import struct

from unicorn import UC_ARCH_X86, UC_HOOK_INSN, UC_HOOK_INTR, UC_MODE_16, Uc
from unicorn.x86_const import (UC_X86_INS_IN, UC_X86_INS_OUT, UC_X86_REG_AX, UC_X86_REG_BP,
                               UC_X86_REG_BX, UC_X86_REG_CS, UC_X86_REG_CX, UC_X86_REG_DI,
                               UC_X86_REG_DS, UC_X86_REG_DX, UC_X86_REG_ES, UC_X86_REG_FLAGS,
                               UC_X86_REG_SI, UC_X86_REG_SP, UC_X86_REG_SS)

from td2edit.fmt.exe import Mz

LOAD = 0x1000            # image load segment
GFX = 0x06C9             # library segment (addresses as in ref/: 06c9:xxxx)
DGROUP = 0x178F
STACK_SEG = 0x9000
RET_SEG, RET_OFF = 0x0000, 0x0500   # return address = end of emulation
FREE_SEG = 0x4000        # from here up (to STACK_SEG) free memory for test buffers

REGS = {"ax": UC_X86_REG_AX, "bx": UC_X86_REG_BX, "cx": UC_X86_REG_CX, "dx": UC_X86_REG_DX,
        "si": UC_X86_REG_SI, "di": UC_X86_REG_DI, "bp": UC_X86_REG_BP, "es": UC_X86_REG_ES,
        "ds": UC_X86_REG_DS, "flags": UC_X86_REG_FLAGS}


class Emu:
    def __init__(self, mz: Mz):
        self.mz = mz
        self.uc = Uc(UC_ARCH_X86, UC_MODE_16)
        self.uc.mem_map(0, 0x110000)
        img = bytearray(mz.image)
        for seg, off in mz.relocs:
            p = seg * 16 + off
            (v,) = struct.unpack_from("<H", img, p)
            struct.pack_into("<H", img, p, (v + LOAD) & 0xFFFF)
        self.uc.mem_write(LOAD * 16, bytes(img))
        self.ports: list[tuple[int, int, int]] = []   # (port, value, size) OUT writes
        self.ints: list[tuple[int, int]] = []          # (number, AX) software interrupts
        self.uc.hook_add(UC_HOOK_INSN, self._out, None, 1, 0, UC_X86_INS_OUT)
        self.uc.hook_add(UC_HOOK_INSN, self._in, None, 1, 0, UC_X86_INS_IN)
        self.uc.hook_add(UC_HOOK_INTR, self._intr)
        self.int_handler = None
        self.in_handler = None                          # port -> IN value (default 0)
        self.out_handler = None                         # (port, value) -> None, after logging
        self.free = FREE_SEG

    # --- ports and interrupts ---
    def _out(self, uc, port, size, value, _ud):
        self.ports.append((port, value, size))
        if self.out_handler:
            self.out_handler(port, value)

    def _in(self, uc, port, size, _ud):
        return self.in_handler(port) if self.in_handler else 0

    def _intr(self, uc, intno, _ud):
        ax = uc.reg_read(UC_X86_REG_AX)
        self.ints.append((intno, ax))
        if intno == 0x21:
            self._dos(ax >> 8)
        if self.int_handler:
            self.int_handler(self, intno)

    def _dos(self, ah: int) -> None:
        """Minimal DOS for the game's memory manager (06c9:6f1e): 48h allocate, 4Ah resize block."""
        uc = self.uc
        fl = uc.reg_read(UC_X86_REG_FLAGS) & ~1
        if ah == 0x48:
            uc.reg_write(UC_X86_REG_AX, FREE_SEG)
        elif ah == 0x4A:
            es = uc.reg_read(UC_X86_REG_ES)
            bx = uc.reg_read(UC_X86_REG_BX)
            uc.reg_write(UC_X86_REG_BX, min(bx, STACK_SEG - es))
        uc.reg_write(UC_X86_REG_FLAGS, fl)

    def mem_init(self) -> None:
        """Initializes the game's memory manager (heap FREE_SEG..STACK_SEG)."""
        self.call_far(GFX, 0x6F86)
        self.free = STACK_SEG   # alloc() no longer available: the game manages memory

    # --- memory ---
    @staticmethod
    def lin(seg: int, off: int) -> int:
        return (seg * 16 + off) & 0xFFFFF

    def seg(self, s: int) -> int:
        """Program segment (as in the file) -> segment in the emulator."""
        return s + LOAD

    def rd(self, seg: int, off: int, n: int) -> bytes:
        return bytes(self.uc.mem_read(self.lin(seg, off), n))

    def wr(self, seg: int, off: int, data: bytes) -> None:
        self.uc.mem_write(self.lin(seg, off), bytes(data))

    def rd16(self, seg: int, off: int) -> int:
        return struct.unpack("<H", self.rd(seg, off, 2))[0]

    def wr16(self, seg: int, off: int, v: int) -> None:
        self.wr(seg, off, struct.pack("<H", v & 0xFFFF))

    def ds(self, off: int, n: int) -> bytes:
        return self.rd(self.seg(DGROUP), off, n)

    def cs16(self, off: int) -> int:
        return self.rd16(self.seg(GFX), off)

    def alloc(self, nbytes: int) -> int:
        """Allocates a block (segment, offset 0) in free test memory."""
        s = self.free
        self.free += (nbytes + 15) // 16 + 1
        if self.free >= STACK_SEG:
            raise MemoryError("brak pamięci testowej")
        self.wr(s, 0, bytes(nbytes))
        return s

    # --- calls ---
    def _run(self, cs: int, ip: int, sp: int, regs: dict[str, int] | None, count: int) -> None:
        uc = self.uc
        uc.reg_write(UC_X86_REG_SS, STACK_SEG)
        uc.reg_write(UC_X86_REG_SP, sp)
        uc.reg_write(UC_X86_REG_DS, self.seg(DGROUP))
        uc.reg_write(UC_X86_REG_ES, self.seg(DGROUP))
        for k, v in (regs or {}).items():
            uc.reg_write(REGS[k], v & 0xFFFF)
        uc.reg_write(UC_X86_REG_CS, cs)
        uc.emu_start(self.lin(cs, ip), self.lin(RET_SEG, RET_OFF), count=count)
        if (uc.reg_read(UC_X86_REG_CS), self._ip()) != (RET_SEG, RET_OFF):
            raise RuntimeError("procedura nie wróciła (CS:IP=%04x:%04x)"
                               % (uc.reg_read(UC_X86_REG_CS), self._ip()))

    def _ip(self) -> int:
        from unicorn.x86_const import UC_X86_REG_IP
        return self.uc.reg_read(UC_X86_REG_IP)

    def call_far(self, seg: int, off: int, *args: int, regs: dict[str, int] | None = None,
                 count: int = 20_000_000) -> int:
        """Calls a far routine (C convention: arguments from the last), returns AX."""
        sp = 0xFFF0
        for a in reversed(args):
            sp -= 2
            self.wr16(STACK_SEG, sp, a)
        sp -= 4
        self.wr16(STACK_SEG, sp, RET_OFF)
        self.wr16(STACK_SEG, sp + 2, RET_SEG)
        self._run(self.seg(seg), off, sp, regs, count)
        return self.uc.reg_read(UC_X86_REG_AX)

    def call_near(self, seg: int, off: int, regs: dict[str, int] | None = None, ret_off: int | None = None,
                  count: int = 20_000_000) -> dict[str, int]:
        """Calls a near routine of segment ``seg``: return to ``ret_off`` in that segment
        (a byte we replace with a far jump to the end address)."""
        if ret_off is None:
            raise ValueError("call_near wymaga ret_off (wolne miejsce w segmencie)")
        cs = self.seg(seg)
        saved = self.rd(cs, ret_off, 5)
        self.wr(cs, ret_off, bytes([0xEA]) + struct.pack("<HH", RET_OFF, RET_SEG))   # jmp far
        try:
            sp = 0xFFF0 - 2
            self.wr16(STACK_SEG, sp, ret_off)
            self._run(cs, off, sp, regs, count)
        finally:
            self.wr(cs, ret_off, saved)
        return {k: self.uc.reg_read(v) for k, v in REGS.items()}
