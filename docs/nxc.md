# Namco × Capcom (TransGen Final-A) — Windows and Web port

This is the working bring-up of *Namco × Capcom* (Japan, SLPS-25505) with the
TransGen Final-A English translation, recompiled with this kit for **Windows
native** and **WebAssembly**.

The disc image and the generated C++ are game-derived. Keep them on your own
machine; do not publish them.

## What works

- Boots from the translated `SLPS_255.05` (ELF CRC32 `9536E111`).
- Namco / Monolith Soft / TransGen splash screens.
- Title screen and the full prologue (3D backgrounds, sprites, translated
  dialogue).
- The opening MPEG-2 movie through the IPU, with its subtitles and letterbox.
- The in-game tutorial (all video pages advance cleanly and `× Stop` exits back
  to the tutorial menu and battle map).
- Prologue 1 battle map and 2D action combat: unit panels, HP/MP/AP, action
  order, movement grid, attack targeting, 2D combat combos/juggles/KO, enemy
  AI turns and defense combat scenes.
- In-game memory card formatting, mid-battle Quick Save, and `QUICK LOAD` from
  a fresh boot.
- IOP reboot through `IOPRP270.IMG`, and all eleven shipped IOP modules load:
  `SIO2MAN`, `PADMAN`, `MCMAN`, `MCSERV`, `NGYCDVD`, `LIBSD`, `MODHSYN`,
  `MODMIDI`, `MODDELAY`, `NGYHSYN`, `NGYSND`.
- No unhandled EE syscalls and no missing IOP libraries in the runs so far.
- Software GS renderer on Windows, WebGPU presentation on Windows and in the
  browser.
- Web build runs in Chromium with WebGPU and streams the disc with range
  requests.

Long-run notes live in `docs/namco-x-capcom-audit.md`.

## Validation so far

- 18,000 frames (5 minutes of game time) headless with the software renderer:
  88.5 billion EE cycles, **no missing entry points**, sprites, 3D backgrounds
  and dialogue all correct.
- The prologue runs through the in-game **tutorial videos** (advancing across
  pages with 0 IPU stalls and exiting cleanly via `× Stop`), onto the **Prologue
  1 battle map** (`WIN: 1. Foes KO / LOSE: 1. Reiji & Xiaomu are KO`), through
  unit movement, **2D action combat** (multi-hit aerial combo KO, `1032` total
  damage), enemy AI movement and counterattack (defense combat screen), and
  round-trip **memory card format + Quick Save + `QUICK LOAD`** from a fresh
  boot — all with **no missing entry points** and 72 compiled VU1 programs.
- The **opening movie** plays in the windowed build with subtitles and
  letterbox (`games/nxc/movie_win/`).
- Windowed native run: `[gpu] AMD Radeon(TM) Graphics`,
  `[window] presenting through WebGPU`, 11,424 submits and 11,746 raster
  passes in 240 frames.
- Web build in Chromium: WebGPU adapter `amd rdna-3`, `videoEffectsAvailable`,
  GS primitives increasing, **60.1 fps** once the opening movie hands over to
  the title, with audio draining at ~85 ms queued. The worklet-less audio
  fallback also keeps the clock running when `AudioWorklet` cannot load.

- **Audio**: `PS2_DUMP_AUDIO` over 5,000 frames wrote 83 s of 48 kHz stereo with
  an 85% peak and ~10% RMS (80% of samples non-zero), so the music and the
  movie are really being generated, not just the output device being opened.
- `scripts/regress.sh record nxc` and a replay of it agree on this machine,
  frame digests included.

- **Prologue 1 to Prologue 3** (headless, 173,970 frames, 0 missing EE entry
  points, 0 new VU1 programs, 0 IPU stalls):
  - **Prologue 1**: all three player units' 2D combat and enemy defense scenes,
    Level Ups, Juni KO, Prologue 1 `STAGE CLEAR`, the **Intermission** (Unit
    List, Item List, Gear, Training, Data), a standard **Save** (in-game card
    format + Slot 01) and a cold-boot **`LOAD GAME`** back into Intermission.
  - **Prologue 2 (`OP 02 P Land`)**: full stage clear across all reinforcement
    waves — Stan & Rutee, Kurino & Sabine, Gilgamesh & Kai (`Lv 10`), split-screen
    ranged combat (`Fireball`), in-battle `Item` (`Riceball`) and `Evasion`
    defense skills, Special Moves (`ヒートボディ` forcing Joker retreat,
    `殺劇舞荒剣` `19 AERIAL HIT` KO), Prologue 2 `STAGE CLEAR`, and the
    post-Prologue 2 Intermission (`OP 03 G Land`).
  - **Prologue 3 (`OP 03 G Land`)**: intro IPU/cutscenes, live 3D tactical map
    (Mitsurugi vs S Bony), pre-battle defense UI, and 2D combat scene.
- A black-screen hang after a KO (battle BGM never stopped) was an IOP kernel
  bug: `TerminateThread` left the thread in sema/mbx/fpl/vpl wait queues, and a
  later `SignalSema` woke the dead thread instead of restoring the count, so
  NGYSND's stop mutex leaked. Fixed in `runtime/src/iop/libs.cpp`, covered by
  `tests/iop_terminate_waiter_test.cpp`.
- A long-session (~107k frames) black-screen hang after Joker's battle fade-out
  was an SPU2 exponential envelope bug: `Envelope::step` in
  `runtime/src/iop/spu2.cpp` used truncating division (`delta * level / 0x8000`)
  instead of arithmetic right shift (`(delta * level) >> 15`), causing release
  envelopes with `shift >= 11` to stall at `ENVX = 4095` forever and leak all 48
  SPU2 voices in `NGYHSYN`. Fixed in `runtime/src/iop/spu2.cpp`, covered by
  `tests/spu2_envelope_test.cpp`.

Still to check by playing, not by tooling: the rest of the campaign, and
whether the music, voices and streaming are the right ones.

## Prerequisites (Windows)

- **MSYS2 CLANG64** with `clang`, `cmake`, `ninja`, `SDL2`, `python`, `unzip`.
  A portable copy in `tools/msys64` works; the scripts also accept `C:\msys64`.
  ```sh
  pacman -S --needed mingw-w64-clang-x86_64-clang mingw-w64-clang-x86_64-cmake \
      mingw-w64-clang-x86_64-ninja mingw-w64-clang-x86_64-SDL2 \
      mingw-w64-clang-x86_64-zlib python unzip pkgconf make diffutils
  ```
  `diffutils` is for `scripts/regress.sh`, which compares runs with `diff`.
- **chdman** from the MAME tools. `scripts/port.sh` looks for
  `tools/mame/chdman.exe` next to the repository, then `chdman` on `PATH`, so
  set `CHDMAN` if yours is elsewhere.
- **Emscripten 6.0.11** for the web build. `scripts/setup.sh` installs it into
  `tools/emsdk` on first use.
- **wgpu-native 29.0.1.1** for Windows; `scripts/fetch_wgpu.sh` downloads the
  GNU-ABI build into `third_party/wgpu-native`.
- **Python 3 with tkinter** for the launcher; the python.org installer includes
  it.

## Launcher

`scripts\launcher.cmd` (or `python scripts\launcher.py`) opens a small window
that lists the ports in `games/`, shows which have a native and a browser
build, and takes a new disc through the same `port.sh` flow.

- **Add disc...** picks an ISO, CHD, BIN/CUE, ZIP or 7z, previews its size and
  `SYSTEM.CNF` `BOOT2` ID when readable, and suggests a port name.
- **Optional patch add-on (.pnach / .txt)** attaches an optional PCSX2 `.pnach`
  or runtime patch list (with automatic `[Section]` detection and enable/clear
  controls). Enabled patches are forwarded to `port.sh` (`--pnach` /
  `--pnach-section`) when building, and compiled to runtime patches for
  **Play native** without needing a rebuild.
- **Port / Build** runs the pipeline in the window and streams its output
  (**Cancel** stops an active build). Clear "Also build the browser page" to
  pass `--native-only`.
- **Play native** starts `ps2run.exe` with the disc, memory card, optional
  patches, and `--window`; its log lands in `games/<name>/native.log`.
- **Play in browser** starts `serve.py` on a free port, forwards the launcher's
  resolution/aspect/renderer settings to the browser URL, and **Stop server**
  shuts it down. Clicking it while the same game is already served reopens the
  browser URL.
- **Web Hub** starts `serve.py --launcher` to browse and launch all built web
  ports from one browser page.
- **Tools → Settings...** (or Ctrl+,) sets fullscreen, widescreen 16:9 (with
  `patches.txt` when the port has one), internal resolution 1x-3x, window
  scale, edge smoothing, the software renderer, mute, single-threaded play
  (debugging), the browser port, auto-open, and quick `-O1` builds. The
  choices are kept in `games/.launcher.json`, along with the last disc folder
  and the launcher's own window size.

`python scripts\launcher.py --list` prints the ports and their build state
without opening a window, and `--settings` starts with the settings dialog
open.

## Build

From the repository root:

```bat
scripts\port-windows.cmd nxc "C:\path\to\Namco x Capcom (Japan) (T-En by TransGen Final Version A).chd"
```

Options are the ones `scripts/port.sh` documents; the useful ones here:

- `--native-only` skips the web build.
- `--quick` builds the translated game code with `-O1` (faster builds, slower
  game).
- `--frames N` and `--press F:BUTTON` change the exploration run. A fresh
  checkout has no `games/nxc/press.txt`; when one exists and no `--press` is
  given, it is used instead of the default press script. This game confirms
  with **circle**, not cross, so a working run looks like
  `--press 1300:start --press 1700:circle --press 2000:circle ...`.
- `--pnach FILE` applies a PCSX2 patch file (for example the widescreen cheat
  for `SLPS_255.05`).

The pipeline writes:

```
generated/nxc/          translated EE units and compiled VU1 programs
build/native-nxc/       ps2run.exe, SDL2.dll, wgpu_native.dll
build/web-nxc/          ps2web.html, .js, .wasm, .data
games/nxc/              disc.iso, disc/SLPS_255.05, press.txt, entries.txt, vu1/
```

`games/`, `generated/`, `build/`, `tools/` and `third_party/wgpu-native/` are
gitignored: they hold the disc image and game-derived output. The per-game
config in `games/nxc` (`entries.txt`, `press.txt`, `widescreen.pnach`) is
written on your machine too. `entries.txt` is what the exploring runs learn;
keep it between runs or the port re-derives it.

## Play natively

```bat
scripts\play.bat
```

or directly:

```bat
build\native-nxc\ps2run.exe games\nxc\disc\SLPS_255.05 ^
  --disc games\nxc\disc.iso --memcard games\nxc\card.ps2 --window
```

`--memcard` both keeps saves and stops the "Memory Card is not inserted"
prompt from appearing on every new-game start.

The log should contain `[window] presenting through WebGPU` and the GPU name.
Set `PS2_SDL_RENDERER=1` to force the software renderer.

Keys: arrows = d-pad, `Z` = cross, `X` = circle, `A` = square, `S` = triangle,
`Q`/`W` = L1/R1, `1`/`2` = L2/R2, `Enter` = start, `Backspace` = select.
Controllers and rumble work through SDL.

## Play in the browser

Single-game server:

```bat
python scripts\serve.py build/web-nxc games/nxc/disc.iso --game games/nxc
```

Or launch the multi-game **Web Launcher Hub** (lists every `build/web-*` port):

```bat
python scripts\serve.py --launcher
```

Open <http://localhost:8620/> in a Chromium browser with WebGPU. On the Start
panel you can also **Choose ISO…** (or drag-and-drop a local `.iso`) to play
directly from a local disc image, and optionally attach a **`.pnach` / `.txt`
patch add-on** (with section filtering) before clicking **Start**. Add `?copy=1`
to force the 2D canvas presentation path, or `?nocard=1` to hide the memory
card. The page needs `serve.py`'s COOP/COEP headers for `SharedArrayBuffer`.

## Known issues

- **Video**: the opening movie and the tutorial video play in the windowed
  build. A headless frame capture (`--frames-dir`) is unreliable for them: the
  movie comes out black and the tutorial repeats one frame, so use the window
  to judge motion. The IPU logs `[ipu] bad code in command 0x28010000` once
  early on and recovers.
- **Audio** goes through Namco's own `NGYHSYN`/`NGYSND` modules on top of
  `LIBSD`. The native build opens the output through WASAPI at 48 kHz stereo;
  the modules load and run, and the movie's audio/video sync is right. Judge
  music, voices and streaming by ear.
- **Browser audio** prefers `AudioWorklet` and falls back to a
  `ScriptProcessorNode` when the worklet cannot load, so a browser without a
  usable worklet still runs at the right speed instead of stalling on the audio
  ring.
- **Input timing**: the title waits for a button press; the exploration press
  script starts at frame 1300. If a run stops on the title screen, pass later
  frames with `--press F:start` / `--press F:circle`.
- Widescreen is not applied by default. The two projection patches for
  `SLPS_255.05` are:
  ```
  patch=1,EE,0048e604,word,3f400000
  patch=1,EE,0048fbe4,word,3f400000
  ```
  Save them as a `.pnach` and pass it with `--pnach FILE` together with
  `--widescreen`.

## Graphics

The native runner takes a few options for picture quality; the launcher's
**Tools → Settings...** sets the same ones.

- `--scale 1|2|3` renders the GS at that multiple of 640x448 (3D and sprites
  alike); `PS2_SCALE` does the same for scripted runs.
- `--window-scale 1|2|3` opens the window at that multiple of 640x480 (4:3) or
  640x360 (16:9). The default is 2x, shrunk until it fits 95% of the screen;
  an explicit value is used as given.
- `--aa` enables the presentation edge anti-aliasing that the browser page
  offers; it smooths 3D edges at the cost of a softer bitmap font.
- `--widescreen` with the projection `.pnach` gives 16:9.

The window is DPI-aware on Windows, so a scaled desktop no longer stretches
the picture, and the blit samples whole pixels where the scale is an integer,
which keeps the game's bitmap font crisp.

## Full English add-on patch (`scripts/nxc_en/`)

TransGen Final-A translates story dialogue, tactical menus, and opening
subtitles, but leaves 2D battle VS nameplates, battle attack/Special Move names,
and 7 HUD graphics (`必殺`, `気絶`, `順番`, `行動`, `行動順`, `MP回復`, `HP回復`,
`必殺ゲージFULL`) in Japanese. `scripts/nxc_en/` finishes translating all of
them in-place (same ISO size, zero pointer shifts) with automatic byte-level
backup and restore:

```bat
python scripts\nxc_en\apply_patch.py            # apply to games/nxc/disc.iso
python scripts\nxc_en\apply_patch.py --restore  # revert bit-for-bit
```

- **Battle text (`DATA/BATTLE.BIN`)**: all **2,641** fixed 48-byte slots across
  all **303** unit tables (**935** unique unit names, attacks, and Special
  Moves) from `scripts/nxc_en/battle_strings.json`.
- **HUD textures (`DATA/STATIC.FAC` + `DATA/BATTLE.BIN`)**: all **7** remaining
  Japanese 4-bpp `P2IG` HUD textures redrawn in each texture's own CLUT palette
  by `scripts/nxc_en/hud_textures.py`.
- **ELF string (`SLPS_255.05`)**: fixes the remaining half-translated gold-steal
  string (`@さらに%dGStole!` → `@Stole %dG more!`).
- **English dialogue, menu & description polish (`scripts/nxc_en/polish_text.py`)**:
  applies **81** length-safe fixes across `SLPS_255.05` (7), `DATA/STATIC.FAC`
  (26), and `DATA/LOGICBIN.FAC` (48) — fixing typos (`Sucess!`, `Na,e:Aret All`,
  `strenght`, `goverment`, `agaisnt`, `dissapeared`, `sowrd`, `Dust Wrold`,
  `millenium`), duplicate words (`the the`, `is is`, `we we`, `to to`, `of of`),
  and awkward menu/skill phrasing (`faint attack` → `stun attack`, `The data
  selected will load.` → `Load the selected save data?`).

- **Multi-option OG Japanese ISO & PPF3 Patch Builder (`scripts/nxc_en/patch_iso.py`, `ppf3.py`)**:
  supports both the original unpatched Japanese ISO (`SLPS_255.05`, CRC
  `75C01A04`) and TransGen Final-A (`9536E111`), letting you mix and match
  `--base-ppf`, `--battle-en`, `--hud-en`, `--polish-en`, and `--widescreen` to
  build a new patched ISO (`--out-iso`) or export a standalone PPF 3.0 patch
  (`--export-ppf`). Also available in the desktop launcher under
  **Tools → NxC ISO & PPF Patch Builder...**. `python scripts/nxc_en/test_ppf3.py`
  self-tests the PPF3 reader/writer, including patch-layer ordering.

## Development notes

`PS2_BUILD_TESTS=ON` builds the synthetic runtime tests on Windows and the seven C++ tests pass.
`gt3_core` shells out to `bash`, which resolves to WSL's bash on
Windows and hangs; run the tests on Linux, or put MSYS2's bash first on
`PATH`. The `build` workflow builds `eerecomp`, `vurecomp` and `ps2runtime` on
Linux and Windows and does not run the tests.

`scripts/regress.sh` works on MSYS2 once `diffutils` is installed; it records
cycle counts and frame digests for a headless run and compares later runs with
them.

## Layout of the port

- `runtime/src/gs/gpu/gpu.cpp` — Win32 `WGPUSurfaceSourceWindowsHWND` surface.
- `runtime/include/ps2/system.hpp`, `runtime/src/gs/gpu/gpu.hpp` — `Win32`
  window/surface kinds.
- `host/window.cpp` — SDL SysWM to HWND, Windows CPU/memory stats.
- `CMakeLists.txt` — Windows wgpu import library, DLL and SDL2 copies, `psapi`.
- `scripts/port.sh`, `scripts/setup.sh`, `scripts/build_web.sh`,
  `scripts/fetch_wgpu.sh` — Windows paths, `.chd` input, emsdk without a POSIX
  shell environment, `press.txt`.
- `scripts/port-windows.cmd`, `scripts/play.bat` — one-command build and play.
- `scripts/launcher.py`, `scripts/launcher.cmd` — the launcher and disc picker:
  list ports, build, play natively, or serve the page.