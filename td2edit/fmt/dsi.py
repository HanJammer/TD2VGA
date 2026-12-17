# -----------------------------------------------------------------------
# Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""DSI compression (Distinctive Software): Test Drive II, Stunts.

Stream: [type][u24 unpacked size][data]. Type 1 = RLE, 2 = Huffman,
0x80|k = k passes (each pass is a full stream, decoded in turn).
Details: ref/test-drive-2-sdl3/FORMATS.md, section "Packed files", and the game decoder
in ref/test-drive-2-sdl3/port/spec/platform.md 4.19 and 5.2-5.3.

Writing (`pack`):

* ``"rle"`` - a single RLE pass (type 1, like `EC_*.PCS`), without the sequence pass (bit 7 in the
  escape code count). Escapes: #1 ``n v`` (run up to 255), #2 ``v`` (single byte = literal byte
  with the escape's value), #3 ``lo hi v`` (run up to 0x7FFF), #k >= 4 ``v`` (run k-1, i.e. 3..10).
  The rarest bytes (ideally unused) become escapes, the escape count (1..11) is chosen so that
  the output is shortest; runs are split optimally (dynamic programming).
* ``"huff+rle"`` - a 0x82 file like the original: a Huffman pass (canonical, codes <= 16 bits, bits
  LSB-first) that expands into an RLE stream as above.

The encoder does not use the sequence pass (``esc2 bytes... esc2 n``): the game decoder has no literal
esc2 byte in that pass, and n = 0/1 means 256/257 repeats there - small gain, big risk.

`game_unpack` emulates the game decoder (06c9:6d50) together with the memory block layout and its traps
(32-bit counters, overwriting unread input, array limits) and raises ValueError where
the game would crash - used to check files before writing.
"""
from __future__ import annotations

import heapq
from collections import Counter
from functools import lru_cache

from ..i18n import tr

__all__ = [
    "unpack", "pack", "is_packed", "unpack_huffman", "unpack_rle", "pack_rle", "pack_huffman",
    "game_unpack",
]

RLE_MAX_ESCAPES = 11       # the game copies a 16 B header: u32, ec, 11 escapes
RLE_MAX_RUN3 = 0x7FFF      # esc3: a longer run may wrap DI (platform.md 5.3 #15)
HUFF_MAX_LEVELS = 16       # the huff_off/huff_lim arrays have 16 entries


def _u24(b: bytes, o: int) -> int:
    return b[o] | (b[o + 1] << 8) | (b[o + 2] << 16)


def _p24(v: int) -> bytes:
    if not 0 <= v < 1 << 24:
        raise ValueError(tr("rozmiar %d nie mieści się w u24", "size %d does not fit in u24") % v)
    return bytes((v & 0xFF, (v >> 8) & 0xFF, (v >> 16) & 0xFF))


def is_packed(raw: bytes) -> bool:
    return len(raw) >= 4 and (raw[0] in (1, 2) or (raw[0] & 0x80 and (raw[0] & 0x7F) in (1, 2, 3)))


# --------------------------------------------------------------------------------------------
# decoding (lenient, driven by output size - like td2res.py in kylofon/test-drive-2-sdl3)
# --------------------------------------------------------------------------------------------

def unpack_huffman(src: bytes) -> tuple[bytes, int]:
    """Decodes a Huffman stream (src[0] == 2). Returns (data, number of bytes consumed)."""
    if src[0] != 2:
        raise ValueError(tr("to nie jest strumień Huffmana", "not a Huffman stream"))
    size = _u24(src, 1)
    p = 4
    levels = src[p]
    p += 1
    delta = bool(levels & 0x80)
    levels &= 0x7F
    counts = list(src[p:p + levels])
    p += levels
    nsym = sum(counts)
    alphabet = src[p:p + nsym]
    p += nsym
    # canonical codes: shortest first, ascending, shift on lengthening
    table: dict[tuple[int, int], int] = {}
    code = 0
    k = 0
    for lvl, n in enumerate(counts, start=1):
        for _ in range(n):
            table[(lvl, code)] = alphabet[k]
            k += 1
            code += 1
        code <<= 1
    out = bytearray()
    cur = ln = 0
    bitpos = p * 8
    total_bits = len(src) * 8
    while len(out) < size:
        if bitpos >= total_bits:
            raise ValueError(tr("strumień Huffmana urwany", "Huffman stream cut off"))
        bit = (src[bitpos >> 3] >> (bitpos & 7)) & 1  # LSB-first
        bitpos += 1
        cur = (cur << 1) | bit
        ln += 1
        v = table.get((ln, cur))
        if v is not None:
            out.append(v)
            cur = ln = 0
        elif ln > levels:
            raise ValueError(tr("błędny kod Huffmana na bicie %d", "bad Huffman code at bit %d") % bitpos)
    if delta:
        acc = 0
        for i in range(len(out)):
            acc = (acc + out[i]) & 0xFF
            out[i] = acc
    return bytes(out), (bitpos + 7) // 8


def unpack_rle(src: bytes) -> bytes:
    """Decodes an RLE stream (src[0] == 1)."""
    if src[0] != 1:
        raise ValueError(tr("to nie jest strumień RLE", "not an RLE stream"))
    size = _u24(src, 1)
    plen = src[4] | (src[5] << 8) | (src[6] << 16) | (src[7] << 24)
    esc_byte = src[8]
    nesc = esc_byte & 0x7F
    esc = src[9:9 + nesc]
    p = 9 + nesc
    data = src[p:p + plen]
    lookup = {b: i + 1 for i, b in enumerate(esc)}
    if not (esc_byte & 0x80):
        data = _rle_seq(data, esc[1])
    out = bytearray()
    i = 0
    n_data = len(data)
    while len(out) < size and i < n_data:
        b = data[i]
        i += 1
        code = lookup.get(b)
        if code is None:
            out.append(b)
        elif code == 1:
            n, v = data[i], data[i + 1]
            i += 2
            out += bytes((v,)) * n
        elif code == 3:
            n = data[i] | (data[i + 1] << 8)
            v = data[i + 2]
            i += 3
            out += bytes((v,)) * n
        else:
            out += bytes((data[i],)) * (code - 1)
            i += 1
    if len(out) != size:
        raise ValueError(tr("RLE: %d B zamiast %d", "RLE: %d B instead of %d") % (len(out), size))
    return bytes(out)


def _rle_seq(data: bytes, seq_esc: int) -> bytes:
    out = bytearray()
    i = 0
    while i < len(data):
        b = data[i]
        i += 1
        if b == seq_esc:
            start = i
            while data[i] != seq_esc:
                i += 1
            seq = data[start:i]
            n = data[i + 1]
            i += 2
            out += seq * n
        else:
            out.append(b)
    return bytes(out)


def unpack(raw: bytes) -> bytes:
    """Unpacks a DSI file (single- or multi-pass). A file that is not packed is returned unchanged."""
    if not is_packed(raw):
        return bytes(raw)
    if raw[0] & 0x80:
        passes = raw[0] & 0x7F
        data = bytes(raw[4:])
        for _ in range(passes):
            if data[0] == 2:
                data = unpack_huffman(data)[0]
            elif data[0] == 1:
                data = unpack_rle(data)
            else:
                raise ValueError(tr("nieznany typ przebiegu %d", "unknown pass type %d") % data[0])
        if len(data) != _u24(raw, 1):
            raise ValueError(tr("rozmiar po rozpakowaniu się nie zgadza", "unpacked size does not match"))
        return data
    if raw[0] == 2:
        return unpack_huffman(raw)[0]
    return unpack_rle(raw)


# --------------------------------------------------------------------------------------------
# RLE encoder
# --------------------------------------------------------------------------------------------

def _runs(data: bytes) -> list[tuple[int, int]]:
    """List of runs (value, length)."""
    runs: list[tuple[int, int]] = []
    n = len(data)
    i = 0
    while i < n:
        v = data[i]
        j = i + 1
        while j < n and data[j] == v:
            j += 1
        runs.append((v, j - i))
        i = j
    return runs


_DP_MAX = 255


@lru_cache(maxsize=None)
def _run_tables(m: int) -> tuple[list[int], list[list[tuple]], list[int], list[list[tuple]]]:
    """Costs of optimally encoding runs of length 0..255 with m escapes.

    Returns (cost_plain, path_plain, cost_escape, path_escape): for a byte that is not
    an escape (literals allowed), and for a byte that is an escape (literal impossible).
    A path is a list of tokens: ("lit", 1) | ("k", k) (esc_k, run k-1) | ("1", n) (esc1 n v).
    """
    short = [k for k in range(2, m + 1) if k != 3]          # esc_k: run k-1 for 2 B (esc2 = 1)
    res = []
    for literal_ok in (True, False):
        INF = 1 << 30
        cost = [INF] * (_DP_MAX + 1)
        prev: list = [None] * (_DP_MAX + 1)
        cost[0] = 0
        for r in range(1, _DP_MAX + 1):
            best, tok = INF, None
            if literal_ok and cost[r - 1] + 1 < best:
                best, tok = cost[r - 1] + 1, ("lit", 1)
            for k in short:
                ln = k - 1
                if ln <= r and cost[r - ln] + 2 < best:
                    best, tok = cost[r - ln] + 2, ("k", k)
            # esc1 n v: one token for the whole (rest of the) run; the rest encoded optimally
            for rest in range(0, min(r, 12)):
                if cost[rest] + 3 < best:
                    best, tok = cost[rest] + 3, ("1", r - rest)
            cost[r] = best
            prev[r] = tok
        paths: list[list[tuple]] = [[] for _ in range(_DP_MAX + 1)]
        for r in range(1, _DP_MAX + 1):
            tok = prev[r]
            used = 1 if tok[0] == "lit" else (tok[1] - 1 if tok[0] == "k" else tok[1])
            paths[r] = paths[r - used] + [tok]
        res += [cost, paths]
    return res[0], res[1], res[2], res[3]


def _long_run_tokens(r: int, m: int, tables, is_esc: bool) -> list[tuple]:
    """Tokens for a run of any length: long esc3 chunks (or esc1 of 255), the rest from DP."""
    path = tables[3] if is_esc else tables[1]
    toks: list[tuple] = []
    while r > _DP_MAX:
        n = min(r, RLE_MAX_RUN3) if m >= 3 else _DP_MAX
        toks.append(("3", n) if m >= 3 else ("1", n))
        r -= n
    return toks + path[r]


def _tok_size(tok: tuple) -> int:
    kind = tok[0]
    return {"lit": 1, "k": 2, "1": 3, "3": 4}[kind]


def _rle_cost(runs: Counter, esc_set: set[int], m: int, tables) -> int:
    cost_n, _, cost_e, _ = tables
    total = 9 + m
    for (v, r), cnt in runs.items():
        if r <= _DP_MAX:
            c = cost_e[r] if v in esc_set else cost_n[r]
        else:
            c = sum(_tok_size(t) for t in _long_run_tokens(r, m, tables, v in esc_set))
        total += c * cnt
    return total


def _fix_counter_quirk(toks: list[tuple[tuple, int]]) -> None:
    """Workaround for the game's 32-bit RLE pass counter bug (platform.md 4.19, 5.3 #12).

    A literal, when the low word drops to 0, treats L = 0 as 0x10000 (borrows from H too
    early), while an escape token counts exactly. If a token leaves a remainder R = k*0x10000
    (k >= 1), the next token must be of the same class (literal after literal, escape after escape),
    otherwise the counter drifts by 0x10000. The initial counter state (u32) behaves as
    after an escape token. Fix without cascading: literal before an escape -> token ``esc1 1 v``;
    escape before a literal -> that literal is replaced with ``esc1 1 v`` (the remainder grows by 2).
    """
    def is_lit(i: int) -> bool:
        return toks[i][0][0] == "lit"

    rem = 0
    i = len(toks) - 1
    while i >= 0:
        if rem and rem % 0x10000 == 0 and i + 1 < len(toks) and is_lit(i) != is_lit(i + 1):
            if is_lit(i):
                toks[i] = (("1", 1), toks[i][1])
            else:
                toks[i + 1] = (("1", 1), toks[i + 1][1])
                rem += 2
        rem += _tok_size(toks[i][0])
        i -= 1
    if toks and rem % 0x10000 == 0 and is_lit(0):
        toks[0] = (("1", 1), toks[0][1])


def pack_rle(data: bytes) -> bytes:
    """RLE encoder: a single pass (no sequences), 1-11 escapes, type 1 file.

    The output is compatible with the game decoder (platform.md 4.19): ec = 0x80|m, u32 = exact length
    of the stream after the escape table, esc3 runs <= 0x7FFF, workaround for the 32-bit counter bug
    (a literal leaving a remainder that is a multiple of 0x10000 is written as a token).
    """
    data = bytes(data)
    n = len(data)
    counts = Counter(data)
    order = sorted(range(256), key=lambda b: (counts.get(b, 0), b))
    runs = _runs(data)
    run_hist = Counter(runs)
    best = None
    for m in range(1, RLE_MAX_ESCAPES + 1):
        tables = _run_tables(m)
        esc = order[:m]
        c = _rle_cost(run_hist, set(esc), m, tables)
        if best is None or c < best[0]:
            best = (c, m, esc, tables)
    _, m, esc, tables = best
    esc_set = set(esc)
    toks: list[tuple[tuple, int]] = []
    for v, r in runs:
        for t in _long_run_tokens(r, m, tables, v in esc_set):
            toks.append((t, v))
    _fix_counter_quirk(toks)
    body = bytearray()
    for t, v in toks:
        kind = t[0]
        if kind == "lit":
            body.append(v)
        elif kind == "k":
            body += bytes((esc[t[1] - 1], v))
        elif kind == "1":
            body += bytes((esc[0], t[1], v))
        else:
            body += bytes((esc[2], t[1] & 0xFF, t[1] >> 8, v))
    hdr = bytes((1,)) + _p24(n) + len(body).to_bytes(4, "little") + bytes((0x80 | m,)) + bytes(esc)
    return hdr + bytes(body)


# --------------------------------------------------------------------------------------------
# Huffman encoder
# --------------------------------------------------------------------------------------------

def _code_lengths(freq: dict[int, int], limit: int = HUFF_MAX_LEVELS) -> dict[int, int]:
    """Huffman code lengths limited to `limit` bits (frequency flattening)."""
    syms = sorted(freq)
    if len(syms) == 1:
        return {syms[0]: 1}
    f = {s: freq[s] for s in syms}
    while True:
        heap = [(f[s], i, (s,)) for i, s in enumerate(syms)]
        heapq.heapify(heap)
        lengths = {s: 0 for s in syms}
        uid = len(syms)
        while len(heap) > 1:
            fa, _, a = heapq.heappop(heap)
            fb, _, b = heapq.heappop(heap)
            for s in a + b:
                lengths[s] += 1
            heapq.heappush(heap, (fa + fb, uid, a + b))
            uid += 1
        if max(lengths.values()) <= limit:
            return lengths
        f = {s: max(1, v >> 1) for s, v in f.items()}


def pack_huffman(data: bytes) -> bytes:
    """Huffman stream (type 2): canonical, codes <= 16 bits, bits LSB-first, no delta mode.

    Single-symbol alphabet: one code of length 1 (bit 0). Empty data: alphabet {0}, zero bits.
    """
    data = bytes(data)
    freq = Counter(data) or Counter({0: 1})
    lengths = _code_lengths(dict(freq))
    if len(lengths) == 256 and set(lengths.values()) == {8}:
        # 256 codes of one length do not fit in a u8 counter: most frequent symbol -> 7 bits,
        # two rarest -> 9 bits (Kraft sum unchanged)
        by_freq = sorted(lengths, key=lambda s: (freq[s], s))
        lengths[by_freq[-1]] = 7
        lengths[by_freq[0]] = lengths[by_freq[1]] = 9
    levels = max(lengths.values())
    syms = sorted(lengths, key=lambda s: (lengths[s], s))
    counts = [0] * levels
    for s in syms:
        counts[lengths[s] - 1] += 1
    codes: dict[int, tuple[int, int]] = {}
    code = 0
    k = 0
    for lvl in range(1, levels + 1):
        for _ in range(counts[lvl - 1]):
            codes[syms[k]] = (code, lvl)
            k += 1
            code += 1
        code <<= 1
    out = bytearray()
    acc = 0
    nbits = 0
    for b in data:
        c, ln = codes[b]
        for i in range(ln - 1, -1, -1):      # code MSB first, packed from the byte's LSB
            acc |= ((c >> i) & 1) << nbits
            nbits += 1
            if nbits == 8:
                out.append(acc)
                acc = nbits = 0
    if nbits:
        out.append(acc)
    return bytes((2,)) + _p24(len(data)) + bytes((levels,)) + bytes(counts) + bytes(syms) + bytes(out)


def pack(data: bytes, method: str = "rle") -> bytes:
    """Packs data. method: "rle" (single RLE pass) | "huff+rle" (0x82, like the original)."""
    data = bytes(data)
    if method == "rle":
        return pack_rle(data)
    if method == "huff+rle":
        rle = pack_rle(data)
        if len(rle) & 0xFFFF == 0:
            # with a size whose low word is zero the game decodes 0x10000 symbols too many (5.3 #4);
            # the RLE pass counts input bytes from the u32 field, so the trailing byte is ignored
            rle += b"\0"
        return bytes((0x82,)) + _p24(len(data)) + pack_huffman(rle)
    raise ValueError(tr("nieznana metoda %r (dozwolone: 'rle', 'huff+rle')",
                        "unknown method %r (allowed: 'rle', 'huff+rle')") % method)


# --------------------------------------------------------------------------------------------
# game decoder emulation (06c9:6d50) - file validation before writing
# --------------------------------------------------------------------------------------------

def _paras(n: int) -> int:
    return (n + 15) >> 4


class _Mem:
    """Memory block with a check against overwriting not-yet-read input."""

    def __init__(self, size: int):
        self.b = bytearray(size)
        self.in_lo = self.in_hi = 0      # [in_lo, in_hi) = unread input of the current pass

    def write(self, o: int, data: bytes) -> None:
        end = o + len(data)
        if end > len(self.b):
            raise ValueError(tr("wyjście poza blokiem pamięci", "output outside the memory block"))
        if o < self.in_hi and end > self.in_lo:
            raise ValueError(tr("wyjście nadpisuje nieprzeczytane wejście (offset %d)",
                                "output overwrites unread input (offset %d)") % o)
        self.b[o:end] = data


def _game_huff(mem: _Mem, p: int, end: int) -> int:
    b = mem.b
    lo = b[p + 1] | b[p + 2] << 8
    hi = b[p + 3]
    result = hi << 16 | lo
    nb = b[p + 4]
    if nb & 0x80:
        raise ValueError(tr("Huffman: tryb delta (nieużywany przez grę)", "Huffman: delta mode (not used by the game)"))
    n = nb & 0x7F
    if n > HUFF_MAX_LEVELS:
        raise ValueError(tr("Huffman: %d poziomów, gra ma tablice na 16",
                            "Huffman: %d levels, the game has tables for 16") % n)
    if lo == 0:
        raise ValueError(tr("Huffman: rozmiar z zerowym młodszym słowem (gra dekoduje 0x10000 za dużo)",
                            "Huffman: size with a zero low word (the game decodes 0x10000 too much)"))
    p += 5
    off = [0] * 16
    lim = [0] * 16
    idx = code = last = 0
    for i in range(n):
        code = (code << 1) & 0xFFFF
        off[i] = (idx - code) & 0xFFFF
        c = b[p]
        p += 1
        code = (code + c) & 0xFFFF
        idx += c
        if c:
            last = code
        lim[i] = last
    if idx > 256:
        raise ValueError(tr("Huffman: alfabet > 256", "Huffman: alphabet > 256"))
    alpha = bytes(b[p:p + idx])
    p += idx
    out = 0
    bits = 1
    cur = 0
    for _ in range(result):
        v = 0
        ln = 0
        while True:
            bits -= 1
            if bits == 0:
                if p >= end:
                    raise ValueError(tr("Huffman: czytanie poza plikiem", "Huffman: reading past the file"))
                cur = b[p]
                p += 1
                bits = 8
                mem.in_lo = p
            v = ((v << 1) | (cur & 1)) & 0xFFFF
            cur >>= 1
            if v < lim[ln]:
                break
            ln += 1
            if ln >= n:
                raise ValueError(tr("Huffman: błędny kod", "Huffman: bad code"))
        k = (v + off[ln]) & 0xFFFF
        if k >= idx:
            raise ValueError(tr("Huffman: indeks poza alfabetem", "Huffman: index outside the alphabet"))
        mem.write(out, alpha[k:k + 1])
        out += 1
    return result


def _game_seq(mem: _Mem, src: int, count: int, seq: int) -> int:
    b = mem.b
    L, H = count & 0xFFFF, count >> 16
    out = 0
    while True:
        c = b[src]
        src += 1
        mem.in_lo = src
        if c != seq:
            mem.write(out, bytes((c,)))
            out += 1
            L = (L - 1) & 0xFFFF
            if L != 0:
                continue
            if H == 0:
                break
            H -= 1
            continue
        body = out
        while True:
            c = b[src]
            src += 1
            mem.in_lo = src
            if c == seq:
                break
            mem.write(out, bytes((c,)))
            out += 1
            L = (L - 1) & 0xFFFF
            if L == 0:
                H -= 1
                if H < 0:
                    raise ValueError(tr("RLE/sekwencje: licznik ujemny", "RLE/sequences: negative counter"))
        n = b[src]
        src += 1
        mem.in_lo = src
        ln = out - body
        k = (n - 1) & 0xFF
        while True:
            mem.write(out, bytes(b[body:body + ln]))
            out += ln
            k = (k - 1) & 0xFF
            if k == 0:
                break
        c32 = (H << 16 | L) - 3
        if c32 < 0:
            raise ValueError(tr("RLE/sekwencje: licznik przekroczony (gra czytałaby dalej)",
                                "RLE/sequences: counter exceeded (the game would read on)"))
        H, L = c32 >> 16, c32 & 0xFFFF
        if c32 == 0:
            break
    return out


def _game_rle_full(mem: _Mem, p: int, end: int, total_bytes: int) -> int:
    """Game RLE pass (6b02): optionally sequences, then runs. Returns the output length."""
    b = mem.b
    hdr = bytes(b[p + 4:p + 20])
    count = int.from_bytes(hdr[0:4], "little")
    ec = hdr[4]
    nesc = ec & 0x7F
    if nesc > RLE_MAX_ESCAPES:
        raise ValueError(tr("RLE: %d escape'ów (gra obsługuje 11)", "RLE: %d escapes (the game supports 11)") % nesc)
    src = p + 9 + nesc
    if src + count > end and ec > 0x80:
        raise ValueError(tr("RLE: pole u32 dłuższe niż strumień", "RLE: u32 field longer than the stream"))
    if ec <= 0x80:
        if ec == 1:
            raise ValueError(tr("RLE: przebieg sekwencji z jednym escape'em (błąd gry)",
                                "RLE: sequence pass with a single escape (game bug)"))
        mem.in_lo, mem.in_hi = src, end
        count = _game_seq(mem, src, count, hdr[6])
        n = _paras(count)
        nseg = total_bytes - 16 * n
        if nseg < 0:
            raise ValueError(tr("RLE: wynik przebiegu sekwencji większy niż blok",
                                "RLE: sequence pass result larger than the block"))
        b[nseg:nseg + 16 * n] = bytes(b[0:16 * n])
        src = nseg
        end = nseg + count
    tab = [0] * 256
    for i in range(nesc):
        tab[hdr[5 + i]] = i + 1
    mem.in_lo, mem.in_hi = src, end
    L, H = count & 0xFFFF, count >> 16
    out = 0
    while True:
        if src >= end:
            raise ValueError(tr("RLE: czytanie poza strumieniem", "RLE: reading past the stream"))
        c = b[src]
        src += 1
        mem.in_lo = src
        k = tab[c]
        if k == 0:
            mem.write(out, bytes((c,)))
            out += 1
            L = (L - 1) & 0xFFFF
            if L != 0:
                continue
            if H == 0:
                return out
            H -= 1
            continue
        if k == 1:
            n, v = b[src], b[src + 1]
            src += 2
            used = 3
        elif k == 3:
            n, v = b[src] | b[src + 1] << 8, b[src + 2]
            src += 3
            used = 4
            if n > RLE_MAX_RUN3:
                raise ValueError(tr("RLE: seria esc3 > 0x7FFF", "RLE: esc3 run > 0x7FFF"))
        else:
            n, v = k - 1, b[src]
            src += 1
            used = 2
        if src > end:
            raise ValueError(tr("RLE: czytanie poza strumieniem", "RLE: reading past the stream"))
        mem.in_lo = src
        mem.write(out, bytes((v,)) * n)
        out += n
        c32 = (H << 16 | L) - used
        if c32 < 0:
            raise ValueError(tr("RLE: licznik przekroczony (gra czytałaby dalej)",
                                "RLE: counter exceeded (the game would read on)"))
        H, L = c32 >> 16, c32 & 0xFFFF
        if c32 == 0:
            return out


def game_unpack(raw: bytes) -> bytes:
    """Unpacks a file like the game (06c9:6d50) and raises ValueError where the game would fail.

    The game memory block is emulated: paras(size)+1 paragraphs, file loaded at the end of the block,
    output from the start (overwriting unread input = error), each pass result moved to the
    end of the block before the next one. 32-bit RLE counters and end conditions as in the game. Returns
    `size` bytes of the result; the RLE output length must match the file header.
    """
    raw = bytes(raw)
    if len(raw) < 4:
        raise ValueError(tr("za krótki plik", "file too short"))
    size = _u24(raw, 1)
    total = _paras(size) + 1
    tb = total * 16
    fparas = _paras(len(raw))
    if fparas > total:
        raise ValueError(tr("spakowany plik (%d B) większy niż blok gry (%d B)",
                            "packed file (%d B) larger than the game block (%d B)") % (len(raw), tb))
    mem = _Mem(tb)
    start = tb - fparas * 16
    mem.b[start:start + len(raw)] = raw
    end = start + len(raw)
    p = start
    passes = 1
    if raw[0] & 0x80:
        passes = raw[0] & 0x7F
        p += 4
    while True:
        t = mem.b[p]
        if t not in (1, 2):
            raise ValueError("INVALID PACK TYPE %d" % t)
        mem.in_lo, mem.in_hi = p, end
        if t == 1:
            r = _game_rle_full(mem, p, end, tb)
        else:
            r = _game_huff(mem, p, end)
        passes -= 1
        if passes <= 0:
            if t != 1:
                raise ValueError(tr("ostatni przebieg musi być RLE (gra zwraca rozmiar zamiast wskaźnika)",
                                    "the last pass must be RLE (the game returns the size instead of a pointer)"))
            if r != size:
                raise ValueError(tr("RLE dał %d B zamiast %d", "RLE produced %d B instead of %d") % (r, size))
            return bytes(mem.b[:size])
        if t != 2:
            raise ValueError(tr("przebieg przed ostatnim musi być Huffmanem",
                                "the pass before the last must be Huffman"))
        n = _paras(r)
        nseg = tb - 16 * n
        if nseg < 0:
            raise ValueError(tr("wynik przebiegu większy niż blok", "pass result larger than the block"))
        mem.b[nseg:nseg + 16 * n] = bytes(mem.b[0:16 * n])
        p = nseg
        end = nseg + r
