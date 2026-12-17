# TD2VGA – Test Drive II: The Duel in 256 colours with Sound Blaster support, plus a track and car editor

**TD2VGA** is a fan patch for the DOS version of *Test Drive II: The Duel* (Accolade / Distinctive
Software, 1989). The PC game only knows 16-colour EGA. TD2VGA switches it to VGA mode 13h (320×200,
256 colours) and draws it with the graphics of the **Amiga version**:

* the same screens, layout and animations as on the PC, but in VGA colours and without EGA dithering;
* the Amiga dashboards, showroom and rear-view screens, intro and ending, road scenery and traffic but maintains menu colors and other elements from the PC version making it pretty much the ultimate Test Drive 2: The Duel version;
* digitised Amiga sounds through a Sound Blaster: engine, tyre squeal, crash, siren, radar detector,
  the starter in the showroom and the "Accolade presents" and "Test Drive II" voices;
* music on AdLib / OPL2: the title tune from a MIDI arrangement included with the patch (or your own
  MIDI, `--midi`), the other tunes from the PC version;
* without a Sound Blaster or AdLib, everything sounds as before (PC speaker);
* runs on a real vintage hardware (not "modern" SDL3 port).

The repository also contains **TD2 Editor**, a tool for making new tracks, scenery and cars for the
game. It writes them as the original car and scenery disks, so the plain game loads them too.

[![TD2VGA on video: DOSBox and a real 286 with a Sound Blaster 2.0](https://img.youtube.com/vi/ph2SWm-8KxQ/maxresdefault.jpg)](https://youtu.be/ph2SWm-8KxQ)

**[Watch the video on YouTube](https://youtu.be/ph2SWm-8KxQ)** – the patch in DOSBox and on a real 286.

![Title screen: EGA and TD2VGA](docs/img/vga_tytul_ega_vs_vga.png)
![DSI screen: EGA and TD2VGA](docs/img/vga_dsi_ega_vs_vga.png)
![Driving: EGA and TD2VGA](docs/img/vga_race_ega_vs_vga.png)
![TD2VGA: menu, skill level, showroom and the Corvette dashboard](docs/img/vga_screens.png)

**No game data is included.** The patch reads your own copy of the PC game and the Amiga disk
images, and builds a patched copy of the game on your computer. Your original files are never changed.

## What you need

1. **The PC (DOS) version of Test Drive II: The Duel**, with the car and scenery disks installed into
   the game folder if you have them (the PC game knows *The Super Cars*, *The Muscle Cars*,
   *California Challenge* and *European Challenge*).
   The patch knows two releases of `TD2EGA.EXE` and stops with a message for any other:
   * the hard-disk release, e.g. the one on MyAbandonware (both the plain and the Quaders package);
   * the original 1989 floppy release (as in the disk images on archive.org). Its key-disk check
     stays in the patched game: keep the original game disk in the floppy drive when you start it.
     Without the disk only the title loop runs (also in DOSBox started from a folder). This path is
     not tested with a real key disk yet - reports are welcome.
2. **The Amiga disk images** (`.adf`, or `.zip` files with an `.adf` inside), all five:
   the game disk, both scenery disks and both car disks. You can find them on
   [archive.org](https://archive.org) (search for *Test Drive II The Duel Amiga*, for example in the
   TOSEC collections). Some dumps are damaged or modified by crackers (one even has a cracker group's
   phone number painted over the rear-view screens), so the patch checks every file it uses against
   a list of checksums. These TOSEC variants are known to be good:

   | Disk | Good TOSEC variants |
   |---|---|
   | Test Drive II - The Duel (1989)(Accolade) | `[a]`, `[cr Black Monks]`, `[cr BS1 - Cybertech - VF]`, `[cr ESI]`, `[cr ESI][h TFS]`, `[cr Threat]` |
   | … Scenery Disk - California Challenge (1989)(Accolade) | `[data disk]`, `[a][data disk]`, `[a2][data disk]`, `[a highscores][data disk]`, `[h][data disk]`, `[h2][data disk]` |
   | … Scenery Disk - European Challenge (1989)(Accolade) | `[data disk]`, `[a][data disk]`, `[h][data disk]` |
   | … Car Disk - The Super Cars (1989)(Accolade) | `[data disk]`, `[a][data disk]`, `[a2][data disk]`, `[a3][data disk]`, `[a4][data disk]`, `[a info][data disk]`, `[b crc error][data disk]` |
   | … Car Disk - The Muscle Cars (1989)(Accolade) | `[h2][data disk]`, `[h3][data disk]` |

   The plain game disk without any tag, `[a2]` and some cracked versions have a broken title
   screen. You may put several variants of a disk into the folder: the patch takes the good copy of
   each file.
3. Real DOS vintage machine or **[DOSBox Staging](https://www.dosbox-staging.org/)** to play. The patch writes a DOSBox config
   with VGA, Sound Blaster 16 and AdLib.

## Quick start (Windows)

1. Install **Python 3.11 or newer** from [python.org](https://www.python.org/downloads/) (tick
   *Add python.exe to PATH*) and DOSBox Staging.
2. Download this repository (the green **Code** button, then **Download ZIP**, or `git clone`) and
   unzip it anywhere.
3. Copy the PC game files into `game\` and the Amiga disk images into `amiga\`.
4. Double-click **`TD2VGA.bat`**. The first time it offers to create a private Python environment
   (`.venv` next to it) and to install the packages there (needs the internet, a minute or two); your
   system Python is not changed. Then it builds the patched copy in `work\vga\game` (a few seconds)
   and starts it in DOSBox Staging.

`TD2VGA.bat` runs the existing copy, `TD2VGA.bat build` builds it again, `TD2VGA.bat speaker` runs
it with the PC speaker only, `TD2VGA.bat ega` runs the original EGA game from the same copy, for
comparison.

When it starts, the patched game shows its version and the sound hardware it found (Sound Blaster
at 220h, DMA 1 and the IRQ it detected, for the Amiga sounds; AdLib / OPL2 for the music); without them it uses the PC
speaker like the original. `TD2VGA /S` turns both off and forces the PC speaker. If DOSBox Staging is installed somewhere other
than the default place, set the `DOSBOX` environment variable to the path of `dosbox.exe`. The CPU
speed is `TD2_CYCLES` (3000 cycles by default, close to the PCs of 1989).

High scores are saved in the copy (`work\vga\game`). `TD2VGA.bat build` replaces them with the ones
from `game\`, so copy them back first if you want to keep them.

## Running on real hardware

TD2VGA is a plain DOS program, so the patched copy runs on a real PC from the era:

* **CPU:** a 286 or better (the patch uses 286 instructions; an 8088 / 8086 PC/XT won't run it).
* **Graphics:** a VGA card (mode 13h, 320×200 in 256 colours); EGA is not enough.
* **Memory:** about 420 KB of free conventional memory or more (measured in DOSBox with the default
  car and scenery; leave some reserve for the bigger dashboards). Without enough of it the game stops
  with "OUT OF MEMORY".
* **Sound (optional):** a Sound Blaster or compatible at **port 220h, DMA 1** for the Amiga sounds
  (port and DMA are fixed, the `BLASTER` variable is not read). The IRQ is detected at start with a
  short silent transfer: 2 (9), 3, 5, 7 or 10. If no interrupt comes, the Amiga sounds stay off and
  the game does not wait for them. An AdLib / OPL2 (port 388h) for the music. The start screen shows
  what was found, e.g. `Sound Blaster (220h, IRQ 5, DMA 1): found`; `TD2VGA /S` forces the PC
  speaker.

To install it:

1. Build the copy on a modern PC as described above (`TD2VGA.bat build`).
2. Copy the whole folder `work\vga\game` to the DOS machine (CF card, floppies, null-modem cable,
   network...), for example to `C:\TD2VGA`.
3. Run `TD2VGA` (or `TD2VGA /S`) in that folder. `TD2EGA` in the same folder is the original game,
   for comparison.

Tested in DOSBox Staging and on a real 286 with a Sound Blaster 2.0 (CT1350B): the graphics, the
Amiga sounds and the OPL2 music all work there, at the same speed as the original EGA game. Reports
from other machines are very welcome.

## Linux, macOS and running by hand

You need Python 3.11 or newer. The scripts keep its packages in a private folder `.venv` next to
them: when the packages are missing, they offer to create `.venv` and install them there, so your
system Python is not changed. Any Python 3.11+ will do for that (`python`, `python3` or the Windows
`py` launcher - the scripts look for all of them); afterwards everything runs from `.venv`.

* **Windows:** `TD2VGA.bat` and `TD2Edit.bat`, as above.
* **Linux and macOS:** `./TD2VGA.sh` and `./TD2Edit.sh` with the same options (`build`, `speaker`,
  `ega`, `--browser`). DOSBox Staging is looked up as `dosbox-staging` or `dosbox` in `PATH` and, on
  macOS, as `DOSBox Staging.app` in `/Applications`; otherwise set `DOSBOX`. On Debian / Ubuntu
  creating `.venv` needs the `python3-venv` package. The editor opens in the web browser when
  pywebview has no window toolkit (GTK or Qt) to use.

By hand, on any system:

```sh
python -m venv .venv
.venv/bin/python -m pip install -r requirements.txt      # Windows: .venv\Scripts\python
.venv/bin/python -m td2edit.vga game        # game/ and amiga/ -> work/vga/game + DOSBox configs
.venv/bin/python -m td2edit.vga game PC_DIR OUT_DIR --ports AMIGA_DIR --midi title.mid
```

The build lists what it found: the `TD2EGA.EXE` release, sceneries and cars of the PC game, and for
each Amiga disk how many images it found, which one it uses and which ones it skipped as damaged or
modified. Then start DOSBox Staging with the generated config:
`dosbox -conf ../td2vga_dosbox.conf` (run it from `work/vga/game`).

## Testing any stage

Two options for the game copy, so you don't have to drive all stages in order:

```sh
TD2VGA.bat build --etap CCC:4 --krotki
python -m td2edit.vga game --etap EC_:2 --krotki 150
```

* `--etap SCENERY:N` – the game starts at stage N (counted from 0, "Section N+1" in the game) of the
  scenery `TDS2` (Master Scenery, stages 0–5), `CCC` (California Challenge, 0–6) or `EC_` (European
  Challenge, 0–5). The scenery is selected in the menu already.
* `--krotki [J]` – short stages: the gas station comes J road units after the start (100 by
  default, 420 units = 1 mile).

A build without these options restores the normal game.

## TD2 Editor

```sh
TD2Edit.bat                    # Windows: app window (pywebview, WebView2)
./TD2Edit.sh                   # Linux / macOS
python -m td2edit              # from source; --browser opens it in the web browser instead
```

* **Track**: top view, height profile, curves, hills, tunnels, cliffs, the wide road, the 128 road
  records, roadside objects, traffic, colours, billboards, and a preview from behind the windscreen
  (a port of the game's renderer).
* **Car**: gears, ratios, rpm, grip, engine power, a draggable torque curve, the computer opponent
  and the showroom animation.
* **Graphics**: sprite archives (`.PES` / `.PCS`), a pixel editor (EGA 16 / CGA 4 colours), image
  import with dithering and masks, optional AI image generation (OpenAI-compatible API or a local
  ComfyUI).
* **Packs**: clone a car or a scenery under a new code, export a zip, install it into the game and
  run it in DOSBox (in a TD2VGA copy also `TD2VGA`, with Sound Blaster and AdLib).
* **Sounds**: listen to the music (PC speaker, Tandy 1000 and, in a TD2VGA copy, an approximate
  OPL2 rendering), the TD2VGA samples from the Amiga version and the PC speaker race effects
  (engine, siren, tyre squeal, crash).

The editor also opens a TD2VGA copy (`work/vga/game`): the `.VSH` archives with the Amiga graphics
are shown in their colours (preview only - `TD2VGA.bat build` makes them from the PC files and the
Amiga disks), and saving a track keeps the VGA colours of the stage in place.

![TD2 Editor: track](docs/img/editor_track.png)
![TD2 Editor: car](docs/img/editor_car.png)

Always work on a copy of the game: the editor won't write into a folder that it didn't mark as a
working copy, and it backs up every file before overwriting it. The user interface is in English
and Polish: switch with the PL / EN buttons in the top bar (the choice is remembered; the first start
follows the system language).

## For developers

* `td2edit/fmt` – the game file formats (every format round-trips byte for byte on the original files);
  `td2edit/vga` – the patch: `td2vga.asm` (NASM, assembled into `td2vga.bin`, which is in the
  repository, so NASM is only needed when you change the assembly: `python -m td2edit.vga asm`), the
  conversion of the Amiga graphics and sounds; `td2edit/music` – the PC music player and the OPL2
  converter; `td2edit/app` – the editor (FastAPI + static HTML/JS).

## Credits and licence
HanJammer, Rusty Bits. Created with alot of help from Claude Code.

OPL2/OPL3 music rendition of the Test Drive 2 theme by Kris Hatlelid - HanJammer.

The file format knowledge builds on
[kylofon/test-drive-2-sdl3](https://github.com/kylofon/test-drive-2-sdl3) (MIT), a reverse-engineered
port of the game with excellent format documentation.

TD2VGA and TD2 Editor are free software under the GNU General Public License v3.0 or later, see
[LICENSE](LICENSE).

*Test Drive* is a trademark of its owners. This is a non-commercial fan project, not affiliated with
or endorsed by Accolade, Distinctive Software or the current rights holders. You need your own copy
of the game.