# -----------------------------------------------------------------------
# Test Drive 2: The Duel VGA patcher, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""Digital sound from the Amiga version for TD2VGA (Sound Blaster, patch `s_snd` in td2vga.asm).

The samples go as resources into the `.VSH` archives, which the game loads anyway at the moment the sound is
due to play - the patch loads nothing by itself:

* `ACCOLADE.VSH` / `sacc` - "Accolade Presents" (`sfx/accolade`, 8SVX 16 726 Hz), when the bar starts moving;
* `TESTDRV2.VSH` / `sttl` - "The Duel" + "Test Drive II" (`sfx/the_duel`, `sfx/test_drive_ii`,
  8SVX 8363 Hz, a short silence between them), when the title is revealed;
* `<AUTO>ST.VSH` / `sstr` - starter and revving (`sfx/starter`, 8SVX 4999 Hz, 5.2 s), before the car
  drives out of the showroom (intro and car selection). As on the Amiga (`duel`: `%s.anim.shp` + `sfx/Starter` in both
  places): the patch waits for the end of the sample, only then the window and drive-out start; a key interrupts.

In the race (section `s_race`, software mixing at 10 kHz - `MIX_RATE`):

* `<AUTO>DASH.VSH` / `seng` - loop `cars/<auto>engine` (`engine()`); the patch computes the pitch from RPM
  like the Amiga, so the resource frequency is informational only;
* `ROAD.VSH` - effects (`race_effects()`): `sfcr` crash (`sfx/shortcrash` - the variant `duel`
  loads instead of `sfx/crash` with flag -$4472(a4); 1 s like the PC crash noise, 5 KB instead of 16 KB),
  `sfbu` bump (`sfx/bump`), `sfgo` game over (`sfx/gameover`), `sfra` radar detector (`sfx/radar`),
  `sfsi` siren (`sfx/siren`, loop of 8 samples per period), `sfsq` tire squeal (`sfx/squeal`, loop, Amiga
  period 0x166 = 9908 Hz).

The mixer adds two voices without clipping, so the samples are pre-attenuated (engine to +/-`ENGINE_PEAK`,
effects to +/-`FX_PEAK`), and effects have at most `FX_MAX_HZ` (read step < 1 - asm: `adc bp, 0`).

Resource: header of an empty multiplane sprite (20h B, like `hdov` - the loader does not touch the data), then
u16 length, u16 frequency (Hz), u16 loop (0/1) and unsigned 8-bit samples (as in the Sound Blaster).
"""
from __future__ import annotations

import struct

import numpy as np

from td2edit.fmt.archive import Archive
from td2edit.vga.amiga import AmigaDisks
from td2edit.vga.vshapes import MPSprite

SND_HDR = 0x20
ACCOLADE = "sacc"
TITLE = "sttl"
ENGINE = "seng"
STARTER = "sstr"
TITLE_GAP = 0.2                 # s of silence between "The Duel" and "Test Drive II"


def svx(data: bytes) -> tuple[bytes, int]:
    """IFF 8SVX -> (signed samples, frequency). Uncompressed only, one octave."""
    if data[:4] != b"FORM" or data[8:12] != b"8SVX":
        raise ValueError("to nie jest 8SVX")
    pos, rate, body = 12, None, None
    while pos + 8 <= len(data):
        cid, n = data[pos:pos + 4], struct.unpack(">I", data[pos + 4:pos + 8])[0]
        chunk = data[pos + 8:pos + 8 + n]
        if cid == b"VHDR":
            one, _rep, _hi, rate, _oct, comp = struct.unpack(">IIIHBB", chunk[:16])
            if comp:
                raise ValueError("8SVX z kompresją")
        elif cid == b"BODY":
            body = chunk
        pos += 8 + n + (n & 1)
    if rate is None or body is None:
        raise ValueError("8SVX bez VHDR/BODY")
    return body, rate


def raw_sample(data: bytes) -> tuple[bytes, int]:
    """Amiga engine / effect sample: u32 length, u16 frequency, signed samples."""
    n, rate = struct.unpack(">IH", data[:6])
    return data[6:6 + n], rate


SMOOTH_MAX_HZ = 11000            # samples sparser than this: doubled with a filter (less "frying")


def upsample2(signed: bytes) -> bytes:
    """2x denser with a low-pass filter (Hann-windowed sinc, 31 taps, cutoff 0.45 of the new
    frequency). The Sound Blaster holds a sample until the next one (steps), so at 5-8 kHz you hear
    spectral images above the band - the "frying" that the Amiga partly damps with its filter."""
    x = np.frombuffer(signed, np.int8).astype(np.float64)
    up = np.zeros(2 * len(x))
    up[::2] = x
    n = np.arange(-15, 16)
    h = 0.9 * np.sinc(0.9 * n / 2) * (0.5 + 0.5 * np.cos(np.pi * n / 16))
    h *= 2 / h.sum()
    y = np.convolve(up, h, mode="same")
    return np.clip(np.round(y), -128, 127).astype(np.int8).tobytes()


def smooth(signed: bytes, rate: int) -> tuple[bytes, int]:
    return (upsample2(signed), 2 * rate) if rate < SMOOTH_MAX_HZ else (signed, rate)


def unsigned(signed: bytes) -> bytes:
    return (np.frombuffer(signed, np.uint8) ^ 0x80).astype(np.uint8).tobytes()


def resource(signed: bytes, rate: int, loop: bool = False) -> bytes:
    if not 0 < len(signed) < 0x10000:
        raise ValueError("próbka 1..65535 bajtów")
    head = MPSprite("snd_", np.zeros((1, 8), np.uint8)).to_resource()
    assert len(head) == SND_HDR
    return head + struct.pack("<HHH", len(signed), rate, int(loop)) + unsigned(signed)


def accolade(disks: AmigaDisks) -> bytes:
    return resource(*svx(disks.get("sfx/accolade")))


def title(disks: AmigaDisks) -> bytes:
    a, ra = svx(disks.get("sfx/the_duel"))
    b, rb = svx(disks.get("sfx/test_drive_ii"))
    if ra != rb:
        raise ValueError("różne częstotliwości the_duel / test_drive_ii")
    return resource(*smooth(a + bytes(int(ra * TITLE_GAP)) + b, ra))


MIX_RATE = 10000                # mixer output Hz in the race
FX_MAX_HZ = MIX_RATE * 255 // 256
ENGINE_PEAK, FX_PEAK = 63, 64
CRASH, BUMP, GAMEOVER, RADAR, SIREN, SQUEAL = "sfcr", "sfbu", "sfgo", "sfra", "sfsi", "sfsq"
GAMEOVER_HZ = 8000              # `sfx/gameover` (11 082 Hz) reduced - race memory
SQUEAL_HZ = 3546895 // 0x166    # the Amiga plays the squeal with period 0x166 (`duel` d24e)


def scale_peak(signed: bytes, peak: int) -> bytes:
    """Attenuation (or amplification) to a peak of +/-peak."""
    x = np.frombuffer(signed, np.int8).astype(np.float64)
    m = np.abs(x).max()
    if m == 0:
        return signed
    return np.clip(np.round(x * peak / m), -peak, peak).astype(np.int8).tobytes()


def resample(signed: bytes, rate: int, new_rate: int) -> bytes:
    """Frequency change with a filter (scipy.signal.resample_poly)."""
    from fractions import Fraction

    from scipy.signal import resample_poly
    f = Fraction(new_rate, rate).limit_denominator(1000)
    y = resample_poly(np.frombuffer(signed, np.int8).astype(np.float64), f.numerator, f.denominator)
    return np.clip(np.round(y), -128, 127).astype(np.int8).tobytes()


def engine(disks: AmigaDisks, car: str) -> bytes:
    pcm, rate = raw_sample(disks.get("cars/%sengine" % car))
    return resource(scale_peak(pcm, ENGINE_PEAK), rate, loop=True)


def _fx(pcm: bytes, rate: int, loop: bool = False, play_rate: int | None = None) -> bytes:
    if rate > FX_MAX_HZ:
        pcm, rate = resample(pcm, rate, FX_MAX_HZ), FX_MAX_HZ
    return resource(scale_peak(pcm, FX_PEAK), play_rate or rate, loop)


def race_effects(disks: AmigaDisks) -> list[tuple[str, bytes]]:
    """Race effects for `ROAD.VSH` (described in the module docstring)."""
    go, go_rate = svx(disks.get("sfx/gameover"))
    sq, _ = raw_sample(disks.get("sfx/squeal"))
    return [
        (CRASH, _fx(*raw_sample(disks.get("sfx/shortcrash")))),
        (BUMP, _fx(*raw_sample(disks.get("sfx/bump")))),
        (GAMEOVER, _fx(resample(go, go_rate, GAMEOVER_HZ), GAMEOVER_HZ)),
        (RADAR, _fx(*raw_sample(disks.get("sfx/radar")))),
        (SIREN, _fx(*raw_sample(disks.get("sfx/siren")), loop=True)),
        (SQUEAL, _fx(sq, SQUEAL_HZ, loop=True)),
    ]


def add(arc: Archive, name: str, res: bytes) -> Archive:
    """Resource at the end of the archive (sprite -> palette distances stay, since the earlier data is unchanged)."""
    if any(n == name for n, _ in arc.entries):
        raise ValueError("%s już jest w archiwum" % name)
    return Archive(arc.entries + [(name, res)])


def starter(disks: AmigaDisks) -> bytes:
    return resource(*smooth(*svx(disks.get("sfx/starter"))))
