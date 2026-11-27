# PS2 Web Recomp

[![build](https://github.com/awest813/ps2-web-recomp/actions/workflows/build.yml/badge.svg)](https://github.com/awest813/ps2-web-recomp/actions/workflows/build.yml)
<a href="https://news.ycombinator.com/item?id=50052251"><img src="https://hackergit.org/badge/snuri00/ps2-web-recomp.svg" alt="Hacker News" height="20"></a>

PlayStation 2 games running in the browser and natively on Windows, through
static recompilation. The game's Emotion Engine machine code is translated ahead
of time into C++ and compiled to WebAssembly or a native executable, so the main
CPU is never interpreted. The rest of the console — its operating system, the
I/O processor, both vector units, the Graphics Synthesizer, the SPU2 and the IPU
— is emulated by a runtime that draws with WebGPU.

This is the fork that adds the **Windows native runner**, the **launcher and
disc picker**, and the first bring-up made with them: **Namco × Capcom** with the
TransGen Final-A English translation. The upstream project and its Gran Turismo 4
and God of War II bring-ups are kept here too.

No game data is included. You bring a disc image of a game you own, and the
scripts turn it into a page and a native build on your machine.

<p align="center">
  <img src="docs/media/demo.webp" alt="Gran Turismo 4 running in a browser" width="720">
  <br>
  <a href="docs/media/demo.mp4">Watch the full recording (1:24)</a>
</p>

## Contents

- [Status](#status)
- [Quick start](#quick-start)
- [The launcher](#the-launcher)
- [Porting a game](#porting-a-game)
- [Playing natively](#playing-natively)
- [Playing in the browser](#playing-in-the-browser)
- [Controls](#controls)
- [How it works](#how-it-works)
- [Performance notes](#performance-notes)
- [Bring-up notes](#bring-up-notes)
- [Limitations](#limitations)
- [Legal](#legal)
- [Credits](#credits)
- [License](#license)

## Status

| Bring-up | Where | State |
|---|---|---|
| Gran Turismo 4 | upstream | Boot through the opening movie, menus and races, with music and saves; 50 fps PAL at 2x resolution on an integrated GPU |
| God of War II | upstream | Menus through cutscenes into combat; 60 fps in heavy combat at native resolution, 48–60 at 2x |
| **Namco × Capcom** (TransGen Final-A) | this fork | Windows: splash screens, opening movie, title, 3D prologue and dialogue, in-game tutorial and battle map. Web: boot, movie and title at 60 fps. The tutorial page does not advance yet |

All three go through the same pipeline; the native runner and the page are built
from the same translated code. Only Namco × Capcom was exercised on Windows
here — the Gran Turismo 4 and God of War II notes describe the upstream
bring-ups.

## Quick start

### Windows

You need **MSYS2 CLANG64** with clang, CMake, Ninja, SDL2, Python and `unzip`,
the **MAME tools** for `chdman` if your image is a `.chd`, and **Python 3 with
tkinter** for the launcher (the python.org installer includes it). Install the
packages in an MSYS2 CLANG64 terminal:

```bat
pacman -S --needed mingw-w64-clang-x86_64-clang mingw-w64-clang-x86_64-cmake ^
    mingw-w64-clang-x86_64-ninja mingw-w64-clang-x86_64-SDL2 ^
    mingw-w64-clang-x86_64-zlib python unzip pkgconf make diffutils
```

Then:

```bat
git clone https://github.com/awest813/ps2-web-recomp.git
cd ps2-web-recomp
scripts\launcher.cmd
```

Pick a disc image, name the port, press **Port / Build**, then **Play native** or
**Play in browser**. The first build installs Emscripten into `tools/emsdk` and
downloads wgpu-native; a game takes a few minutes.

### Command line

```bat
scripts\port-windows.cmd mygame "My Game.chd"
scripts\play.bat
```

```bash
# Linux and macOS
git clone https://github.com/awest813/ps2-web-recomp.git
cd ps2-web-recomp
scripts/port.sh mygame "My Game.iso"
python3 scripts/serve.py build/web-mygame games/mygame/disc.iso   # http://localhost:8620/
```

`--native-only` skips the browser build (and never installs the Emscripten SDK).
Expect about 300 MB per game for generated code and builds; an ISO is linked,
not copied.

Requirements in short: git, CMake, Ninja, a C++20 compiler (clang preferred and
picked up automatically), Python 3, and 7-Zip for `.7z` images. On macOS the
scripts need a newer bash than the system 3.2 (`brew install bash cmake ninja
sevenzip`) and Metal support in wgpu-native.

## The launcher

`scripts\launcher.cmd` (or `python3 scripts/launcher.py`) is a small window that
lists the ports in `games/` and shows which have a native and a browser build.

- **Add disc...** takes an ISO, `.chd`, BIN/CUE, ZIP or 7z and suggests a port
  name you can edit.
- **Port / Build** runs the same `port.sh` pipeline in the window, streams its
  output and shows a progress bar. Clear "Also build the browser page" for
  `--native-only`.
- **Play native** starts `ps2run` with the disc, memory card and window; the log
  goes to `games/<name>/native.log` (**Tools → Open game log**).
- **Play in browser** starts `serve.py` on a free port, opens the page, and
  **Stop server** shuts it down.

**Tools → Settings...** (Ctrl+,) sets fullscreen, widescreen 16:9, internal
resolution 1x–3x, window scale, edge smoothing, the software renderer, mute,
single-threaded play, the browser port, auto-open and quick `-O1` builds.
Choices are saved in `games/.launcher.json` next to the last disc folder and the
launcher's own window size.

Headless helpers:

```bat
python scripts\launcher.py --list      :: ports and build state
python scripts\launcher.py --settings  :: start with settings open
```

## Porting a game

`port.sh` (or `port-windows.cmd` on Windows) takes an ISO, a `.chd`, a BIN/CUE
pair, or a ZIP/7z holding one, and does the whole job:

1. **Disc.** Reads `SYSTEM.CNF`, extracts the boot program, and prints the CRC32
   that PCSX2 uses in its patch file names. A `.chd` is unpacked with `chdman`;
   2352-byte sectors are converted on the way.
2. **Translate.** `eerecomp` follows the executable's control flow and emits C++
   in units of 16 KiB of guest code, then builds a native runner and, unless
   `--native-only`, a page.
3. **Explore.** Runs the game headless a few times. Static analysis cannot see
   functions reached only through pointers, so each run records the addresses it
   could not find; they are added as entry points and translated again until a
   run gets through without new ones.
4. **Vector unit.** The exploring runs record the VU1 microprograms the game
   uploads, and `vurecomp` compiles them ahead of time.
5. **Build.** `build/native-<name>/` and `build/web-<name>/`.

The exploring runs press start and then cross every five seconds, which gets
most games through title screens, and put a memory card in slot 1 the way the
page does. `--press 900:cross` replaces that with your own inputs, `--frames`
sets how long each run lasts, and frames from the last run land in
`games/<name>/shots`. A per-game `games/<name>/press.txt` can hold the script
instead of passing `--press` each time.

Playing finds what those runs missed: code the translation lacks runs in an
interpreter instead of stopping the game, and VU1 programs the build lacks are
compiled on the fly. Both are written down for the next build — `serve.py …
--game games/<name>` keeps what the page meets, the native runner does the same
with `--window`, and `port.sh <name> <image> --no-explore` translates them.

PCSX2 patch files work too. `--pnach game.pnach --pnach-section "Widescreen 16:9"`
applies the lines outside any section plus the sections you name. Patches that
land in the executable are written before translation; the rest are written into
memory at boot or every frame.

Some games rewrite their own code: an executable segment with no file contents
is filled with different images at runtime, the way Kingdom Hearts II swaps the
module running its boot and menus. The exploring runs capture each image,
translate one per distinct code, and the runtime picks the image actually in
place by checking its words.

`scripts/regress.sh record <game>` keeps the cycle count and frame digests of a
headless run; `scripts/regress.sh` replays the recordings and names the ones
that differ.

## Playing natively

The native runner is `build/native-<name>/ps2run` (`ps2run.exe` on Windows). It
draws through wgpu-native and plays sound through SDL.

```bash
build/native-mygame/ps2run games/mygame/disc/SLUS_123.45 \
  --disc games/mygame/disc.iso --window --memcard mygame.ps2
```

- `--fullscreen` starts fullscreen; F11 switches.
- `--widescreen` is the 16:9 setting. Pair it with a projection patch (for
  Namco × Capcom, two lines are in `docs/nxc.md`).
- `--scale 2|3` renders at 2x/3x the internal resolution; `PS2_SCALE` does the
  same for scripted runs.
- `--window-scale 2|3` sets the window size. The default is 2x, shrunk to fit the
  screen.
- `--aa` enables the presentation edge anti-aliasing the page offers.
- `--patches games/mygame/patches.txt` writes the patches `port.sh` collected.

The window is DPI-aware on Windows, so a scaled desktop does not stretch it, and
the blit samples whole pixels at integer scales, which keeps the game's bitmap
font crisp. Emulation, VU1 and the GS run on their own threads;
`PS2_ONE_THREAD=1` puts everything on one. Memory cards use the same layout as
the page's exported cards.

## Playing in the browser

Keyboard: arrows are the D-pad, `Z`/`X`/`A`/`S` are cross/circle/square/triangle,
`Q`/`W` are L1/R1, `1`/`2` are L2/R2, `Enter` is start and `Backspace` select;
`I J K L` are the left stick. Gamepads work through the Gamepad API with
pressure-sensitive triggers and vibration. Phones get on-screen controls, and `F`
toggles fullscreen.

The page needs WebGPU. Chrome and Edge have it on Windows and macOS. On Linux it
is off by default: enable `chrome://flags/#enable-unsafe-webgpu` and
`chrome://flags/#enable-vulkan`. Without WebGPU the software renderer takes over,
which is fine for menus and far too slow for 3D. On dual-GPU laptops the page
tries both adapters and falls back to copying frames through a 2D canvas.

The resolution and 4:3/16:9 selectors reload the page. Saves live in browser
storage; **Export card** and **Import card** move a `.ps2` card to and from
PCSX2, and `?nocard` starts with the slot empty.

**Invite** makes a room and copies a link: a friend sees and hears the game over
WebRTC, and their controls become player 2 without downloading anything.

`serve.py` exists because the page needs `Cross-Origin-Opener-Policy` and
`Cross-Origin-Embedder-Policy` for `SharedArrayBuffer`, plus Range requests for
disc streaming. Anyone who can reach the server can load the game, so keep it to
yourself.

## Controls

- **Keyboard:** arrows are the D-pad, `Z`/`X`/`A`/`S` are
  cross/circle/square/triangle, `Q`/`W` are L1/R1, `1`/`2` are L2/R2, `Enter` is
  start, `Backspace` is select, and `I J K L` are the left stick. Natively,
  `F11` or `Alt+Enter` toggles fullscreen; the page uses `F`. Keyboard input is
  dropped when the window loses focus so a held key cannot stay down, and the
  page releases keys and touches on blur.
- **Gamepad:** SDL controllers natively and Gamepad API controllers in the page.
  Face buttons and the D-pad map to the PS2 pad, the shoulders to L1/R1, the
  analog triggers to pressure-sensitive L2/R2, and both sticks pass through with
  a 12% deadzone. Motors vibrate when the game asks. A second pad is player 2,
  and the page's menu chooses which pad is player 1.
- **Touch:** on a coarse pointer (or `?touch`) the page shows a D-pad, a stick,
  the face buttons and Select/Start.
- **Scripts:** `--press frame:button[:frames]` takes `select l3 r3 start up right
  down left l2 r2 l1 r1 triangle circle cross square`, joined with `+` for
  chords, and `lup ldown lleft lright` for the stick; `games/<name>/press.txt`
  lists them for `port.sh`.

## How it works

**Recompilation.** `eerecomp` reads the executable, follows its control flow to
find functions and emits C++ in units of 16 KiB of guest code. The output keeps
the R5900's quirks: 128-bit registers and the multimedia instructions, branch
delay slots, the PS2's floating point unit (no infinities or denormals, and
different rounding from IEEE), and VU0 used as a coprocessor. Jumps between units
become tail calls, and a thread switch unwinds the host stack and resumes at the
guest address, so generated code needs no stack per guest thread.

**A small PS2 kernel.** The EE side of the operating system is high-level
emulated: threads, semaphores, DMA and VBlank interrupt handlers, alarms, and the
SIF channel to the I/O processor. The IOP runs the game's own IRX modules — sound
driver, disc streaming, controller and memory card — on an interpreter of its
R3000, while the IOP kernel and the libraries those modules call are
reimplemented in C++. The disc is read over HTTP Range requests, so only the
executable is downloaded up front.

**Vector units.** Most 3D work happens in VU1 microprograms. They run with the
pipeline delays of the MAC, status and clip flags modelled, because games
schedule around them, and with the PS2's float rules. Microprograms seen during a
test run are compiled ahead of time into SIMD C++; any the page meets for the
first time are translated into a WebAssembly module on the spot.

**Graphics.** The GS's 4 MB of video memory lives on the GPU in its native
swizzled layouts, and drawing is done by WebGPU compute shaders: triangles are
binned into tiles and rasterized with the GS's rules for texturing, palettes,
alpha blending, depth and destination alpha. Effects that render into a texture
or reinterpret a framebuffer as a palette work as on the console. Internal
resolution can be 1x, 2x or 3x; a software rasterizer of the same GS remains as
the reference the GPU output is compared against.

**Threads.** Emulation runs in a worker, VU1 has its own worker, and GS commands
go through a ring buffer to the page thread, which owns the WebGPU device.

**Sound and movies.** The SPU2 is reimplemented with 48 ADPCM voices, ADSR
envelopes and streaming DMA; output goes to an AudioWorklet through shared
memory. Movies are decoded by an implementation of the IPU, the PS2's MPEG-2
decoder.

## Performance notes

The first race ran at 3 fps natively with a software rasterizer and an
interpreter for VU1. Moving the GS to WebGPU compute shaders and compiling the
vector unit programs brought it to about 70.

The first GPU renderer submitted around 650 compute dispatches per frame because
every texture upload and palette load split the triangle batch. Hoisting uploads
ahead of triangles that do not depend on them, without changing output, brought
that to about 80.

Gran Turismo 4 uploads the same 3 MB of textures every frame. A 16 MB cache of
recently uploaded contents lets most of them be served without crossing from
WebAssembly to the GPU again, cutting the data sent per frame by about 60%.

At 3x resolution the frame rate fell to 23. Uniform per-triangle setup and
writing each frame's data in one piece brought it to 48–50 on the same
integrated GPU. On the browser side, nested `setTimeout` is clamped to 4 ms, so
the loop yields through a `MessageChannel`, and moving emulation to a worker
steadied a race that had wandered between 40 and 50 fps at a constant 50.

## Bring-up notes

- [Namco × Capcom](docs/nxc.md) — the Windows and web port made in this fork:
  build/play instructions, the Win32 WebGPU surface, WASAPI, `.chd` input,
  graphics options and the remaining validation items.
- [Audit and plan](docs/namco-x-capcom-audit.md) — the pre-work audit of the
  disc, the pipeline gaps and the phased plan.
- [GT3 bring-up](docs/gt3.md) — focused runtime/tooling changes, synthetic and
  game-backed checks, snapshot compatibility and validation limits.
- [Templates](docs/templates.md) — code the game links to another address in each
  image of an area.

## Limitations

- A game nobody has tried may stop at an unimplemented system call or IOP library
  (`[sys] unhandled syscall`, `[iop] missing <library> #<n>`) or a GS feature the
  renderer does not handle.
- Namco × Capcom reaches the in-game tutorial, whose video page does not advance
  under scripted input yet; see `docs/nxc.md`.
- Headless frame captures (`--frames-dir`) are unreliable for video scenes; use
  the window to judge motion.
- Widescreen needs a game-specific projection patch or an in-game option.
- The web page needs WebGPU; the software fallback is for menus, not 3D.

## Legal

This repository contains only original code and third-party code under its own
license. It contains no game code or data. The generated C++ and built
WebAssembly are translations of a game's executable and belong to its owners:
keep them on your own machine and do not publish them. Use disc images of games
you own. Gran Turismo, God of War and PlayStation are trademarks of Sony
Interactive Entertainment; Namco, Capcom and Monolith Soft are trademarks of
their respective owners. This project is not affiliated with or endorsed by Sony,
Polyphony Digital, Santa Monica Studio, Namco, Capcom, Monolith Soft or any game
publisher.

## Credits

The project was started by [snuri00](https://github.com/snuri00/ps2-web-recomp);
this fork keeps its code and history. The VLC tables of the MPEG decoder are
adapted from [Play!](https://github.com/jpd002/Play-) (BSD 2-clause, notice in
`runtime/src/ipu/NOTICE`). PCSX2, Play! and the ps2sdk headers were references
for much of the hardware and system behaviour. wgpu-native and Dawn provide
WebGPU natively and in the browser, and Emscripten builds the WebAssembly.

## License

The code in this repository is available under the MIT License, see
[LICENSE](LICENSE). `runtime/src/ipu/tables.hpp` keeps the BSD 2-clause notice of
Play!.