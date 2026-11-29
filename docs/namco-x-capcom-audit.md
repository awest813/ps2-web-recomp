# Namco × Capcom (TransGen Final-A) — Windows + Web recomp audit and plan

Date: 2026-11-26  
Workspace: a checkout of this repository  
Repo snapshot: `ps2-web-recomp-main/` (upstream `snuri00/ps2-web-recomp`, plus the GT3 bring-up changes)  
Disc: `Namco x Capcom (Japan) (T-En by TransGen Final Version A).chd`

> **Status, 2026-11-27: the plan below is implemented and the game runs.**
> `chdman extractdvd` produced the 2,229,305,344-byte ISO; the translated ELF
> has CRC32 `9536E111`; 27 entry points were discovered; 65 VU1 programs were
> recorded and compiled; the native Windows build presents through WebGPU on
> an AMD Radeon with WASAPI audio; and the WebAssembly build runs in Chromium
> at 60 fps with WebGPU. The game boots through the splash screens, the
> opening movie, the title, the 3D prologue, its dialogue and the in-game
> tutorial/battle map. See `docs/nxc.md` for build and play instructions and
> for the remaining validation items (a full battle, saves, the right music
> and voices). The phases below are the pre-work plan, kept for the reasoning;
> where they say "recommended" or give estimates, the status above is what
> happened.

Assumption: “windows/wrb” means **Windows native (`ps2run.exe`) plus Web/WebAssembly (browser)** targets. If “wrb” means something else, the Windows/Web split below still applies but the packaging phase changes.

---

## 1. Executive summary

**Verdict: feasible, with no fundamental blocker found.** Namco × Capcom is a good static-recompilation candidate: it is a 2D sprite tactical RPG with 2D/2.5D battle scenes, an MPEG-2 opening movie (`PSS.Bin`), and what is very likely CRI ADX audio. The runtime already implements the pieces that matter most here: EE kernel HLE, IOP IRX execution + HLE libraries, GS 2D paths, SPU2/ADPCM, IPU MPEG-2, DMAC/VIF/SIF, and a software GS renderer.

The work is **not mainly game-specific**. The hard part is that this snapshot is a Linux/macOS project:

1. The disc is a **CHD**, which `port.sh` does not accept. Convert it to ISO first.
2. There is **no Windows build path**: the scripts are Bash, CMake links `dl pthread m` and looks for a Linux `libwgpu_native.a`, and `host/window.cpp` includes POSIX headers and has no Win32 WebGPU surface.
3. The generated code uses **`[[clang::musttail]]`**, so Windows should use **Clang** (clang-cl or MSYS2 clang64/LLVM-MinGW), not MSVC or GCC, if tail-call correctness is to be preserved.
4. The game itself will still need bring-up: unknown EE syscalls, IOP libraries, GS features, movie/audio paths, and any code the translation patch added. That is normal for a new title and is found by the exploration runs.

A realistic sequence is:

- **Phase 0–1 (0.5–1 day):** toolchain + CHD→ISO + disc inventory.
- **Phase 2 (1–2 days):** baseline port on Linux/WSL; get to the title, movie, menus, first battle.
- **Phase 3 (2–4 days):** Windows native build with the software GS renderer.
- **Phase 4 (2–4 days):** Windows WebGPU presentation (Win32 surface).
- **Phase 5 (1–2 days):** Web build and browser validation.
- **Phase 6 (1–2 days):** packaging, regression, docs.

First playable Windows build is realistically **3–5 days** if the game has no nasty IOP/syscall surprise. Full parity and polish is **1–2 weeks**.

---

## 2. What is actually in the workspace

```
ps2-web-recomp-main/
  Namco x Capcom (Japan) (T-En by TransGen Final Version A).chd   <- 1.07 GiB compressed
  ps2-web-recomp-main/                                           <- the project snapshot
    recomp/        eerecomp, vurecomp, ELF/SNR2/template tools
    runtime/       EE kernel HLE, IOP interpreter + HLE libs, GS, SPU2, IPU, DMAC, VIF, SIF
    host/          native ps2run (main.cpp, window.cpp, profile.cpp), web ps2web (web.cpp)
    scripts/       port.sh, disc.py, serve.py, regress.sh, fetch_wgpu.sh, ...
    web/           shell.html
    docs/          gt3.md, templates.md
```

The repository is a source snapshot, not a Git checkout (no `.git`). Keep that in mind before applying upstream updates.

---

## 3. Disc audit

### 3.1 Container

Read directly from the CHD header:

| Field | Value |
|---|---|
| Magic | `MComprHD` |
| Version | 5 |
| Metadata | `DVD` |
| Logical size | **2,229,305,344 bytes** (2.076 GiB / 2126 MiB) |
| Compressed file size | 1,148,477,165 bytes (1.07 GiB) |
| Hunk size | 2048 bytes |
| Unit size | 2048 bytes |
| Codecs | lzma, zlib, huff, flac |

This is a standard **DVD CHD**. It is **not** an ISO, BIN/CUE, ZIP, or 7z, so the current pipeline will not read it.

### 3.2 Expected disc contents

Public references for the Japanese release (SLPS-25505) give:

- Boot executable: **`SLPS_255.05`**
- ELF size: **2,601,776 bytes**
- Original Japanese ELF CRC32: **`6C35DD0A`**
- Media: DVD5, ~2126 MiB, matching the CHD logical size
- Translation: **TransGen Final-A** (PPF/xdelta), requires the Japanese SLPS-25505 release
- The translated release is known to PCSX2/OPL cheat lists as `Namco X Capcom [Translated] / SLPS_255.05`

The filename says `T-En by TransGen Final Version A`, so the CHD is very likely the **already-patched** ISO. Verify after extraction by checking the ELF CRC (it should differ from `6C35DD0A` if the patch touched the executable) and by looking for English text/font data.

### 3.3 Game-specific expectations

| Area | Expectation | Why it matters |
|---|---|---|
| Genre/renderer | 2D sprite tactical RPG, 2D/2.5D battle scenes | Low VU1/3D load; GS 2D/CLUT/alpha paths are the critical ones |
| Movies | `PSS.Bin` MPEG-2 opening | Runtime has an IPU MPEG-2 decoder; validate PSS demux/audio sync |
| Audio | CRI ADX / SPU2 streaming is likely | Runtime has SPU2 + ADPCM + IOP sound drivers; verify the game's IRX modules |
| IOP modules | `LIBSD`, `SDRDRV`, `MCMAN`, `MCSERV`, `PADMAN`, `CDVDSTM`, possibly `ADX`/`SDFDRV` | Unknown modules/libraries show up as `[iop] missing <library> #<n>` |
| EE syscalls | Standard PS2SDK/libgraph/libpad set | Unknown ones show up as `[sys] unhandled syscall` |
| Translation patch | PPF/xdelta against `SLPS_255.05`; may add code caves/fonts | Code caves reached only through pointers need exploration rounds |
| Widescreen | OPL cheat exists for the translated `SLPS_255.05` (mastercode + wide/wider codes) | Optional; can be converted to a PCSX2 `.pnach` and passed with `--pnach` |

**Important:** the OPL widescreen cheat is for the translated executable, so it matches the disc you have. It is not a blocker for the base port.

---

## 4. Pipeline audit: what works and what does not

### 4.1 What already works

- `recomp/eerecomp` translates ELF32 little-endian PS2 executables, follows control flow, handles branch delay slots, tail calls, modules (SNR2/xff2), code windows/overlays, and templates.
- `runtime/` covers the EE kernel HLE, IOP R3000 interpreter + HLE libraries, GS (software + WebGPU), SPU2, IPU, DMAC, VIF, SIF, timers, memory cards.
- `port.sh` automates disc extraction → translation → exploration → VU1 recompilation → native + web builds.
- `scripts/serve.py` is pure Python and Windows-compatible (COOP/COEP, Range requests, save upload, invite rooms).
- `runtime/src/disc.cpp` already has `_WIN32` guards for 64-bit file offsets.
- `runtime/src/gs/queue.cpp` already has a non-Linux `std::mutex`/`condition_variable` fallback.

### 4.2 Blockers / gaps, in priority order

| # | Area | Finding | File(s) |
|---|---|---|---|
| 1 | Disc input | `.chd` is not handled; it falls through to `ln -s` and then `disc.py` fails with “not an ISO 9660 image” | `scripts/port.sh:78-82`, `scripts/disc.py:141-173` |
| 2 | Build scripts | Bash-only; uses `realpath`, `compgen`, `mktemp`, `ln -s`, `source`, `uname`, `sed`, `awk`, `tr`, `7z`, `gzip` | `scripts/*.sh` |
| 3 | CMake native link | Non-Emscripten GPU path links `dl pthread m` and expects `${PS2_WGPU_DIR}/lib/libwgpu_native.a`; Windows ships `.lib` (MSVC) or `.a` (GNU) plus a DLL | `CMakeLists.txt:74-96` |
| 4 | wgpu fetch | `uname -s` yields `MINGW64_NT-…` / `MSYS_NT-…`; no `windows` mapping and no msvc/gnu choice | `scripts/fetch_wgpu.sh:7` |
| 5 | setup | Checks only `libwgpu_native.a`; assumes `emsdk_env.sh` | `scripts/setup.sh:17`, `scripts/port.sh:70`, `scripts/build_web.sh:18` |
| 6 | Native window | Unconditional `<sys/resource.h>`, `<unistd.h>`, `getrusage`, `sysconf`, `/proc/self/statm` | `host/window.cpp:7-8, 290-309` |
| 7 | GPU surface | `WindowTarget`/`SurfaceTarget` only know `X11`, `Wayland`, `Canvas`, `Metal`; no Win32 HWND | `runtime/include/ps2/system.hpp:106-113`, `runtime/src/gs/gpu/gpu.hpp:17-24`, `runtime/src/gs/gpu/gpu.cpp:1701-1726` |
| 8 | Compiler | Generated/runtime code uses `[[clang::musttail]]`; use Clang on Windows | `recomp/codegen.cpp`, `runtime/src/dispatch.cpp`, `runtime/src/interp.cpp` |
| 9 | Script environment | `python3` may be the Microsoft Store stub on Windows; `ln -s` may require Developer Mode; `nice` may be missing | `scripts/port.sh`, `scripts/regress.sh` |
| 10 | Web build | `build_web.sh` sources `emsdk_env.sh`; Windows emsdk uses `.bat`/`.ps1` | `scripts/build_web.sh:18` |
| 11 | Packaging | MSYS2 clang64 binaries may depend on `libc++.dll`, `libunwind.dll`, `libwinpthread-1.dll` unless statically linked | CMake / packaging |

### 4.3 The good news

- None of these requires changing the recompiler or the emulator core.
- The software renderer path works without WebGPU. A Windows build can be brought up **before** the Win32 surface exists: `attach_gpu()` returns false, `create_renderer()` uses SDL, and `display_frame()` hands back the software GS framebuffer. For a 2D game this may already be playable at native resolution.
- The Web build is largely independent of the Windows-native work: Emscripten + `emdawnwebgpu` already targets the browser, and `serve.py` runs on Windows.

---

## 5. Game-specific risks

These are normal bring-up risks, not reasons to avoid the port. Ranked by likelihood of costing time:

1. **IOP library/module gaps.** The game will load its own IRX modules. If it calls a library the runtime does not HLE, the log shows `[iop] missing <library> #<n>`. Fix in `runtime/src/iop/libs.cpp` (and possibly `runtime/src/iop/*.cpp`).
2. **EE syscalls.** `[sys] unhandled syscall 0x..` in `runtime/src/kernel.cpp`. Usually small, but each one needs the right semantics.
3. **GS 2D edge cases.** Large sprite sheets, CLUT formats, alpha/destination-alpha, and texture cache behavior. Compare software vs WebGPU output; the GS shader is the reference for the GPU path.
4. **Movies.** `PSS.Bin` MPEG-2 demux, audio/video sync, and IPU behavior. The runtime has an IPU, but PSS-specific framing may need work.
5. **Audio streaming.** ADX/SPU2 streaming and looping. The runtime has SPU2 + IOP sound drivers; validate the game's driver module.
6. **Translation patch.** PPF/xdelta may add code caves or change the font/text path. Static analysis may miss pointer-only code; exploration rounds (`--frames`, `--press`) and `misses.txt` handle it.
7. **Overlays/code windows.** If the ELF declares an executable segment with no file contents, the pipeline captures each image. This is already supported, but it multiplies exploration work.
8. **Performance.** 2D should be fine; the software renderer may be enough for Windows. WebGPU on Windows needs the Win32 surface work; on Web it is already there.

---

## 6. Plan

### Phase 0 — Choose the target and install the toolchain (0.5–1 day)

**Recommended Windows-native toolchain**

- **MSYS2 CLANG64** (Clang + libc++ + Ninja + CMake + Python + SDL2), or **LLVM-MinGW**. Clang is required for reliable `[[clang::musttail]]`.
- **CMake ≥ 3.20**, **Ninja**, **Python 3.11+**, **7-Zip**, **Git**.
- **chdman** from MAME tools (for CHD → ISO).
- **wgpu-native v29.0.1.1** Windows x86_64:
  - `wgpu-windows-x86_64-gnu-release.zip` for MSYS2/LLVM-MinGW
  - `wgpu-windows-x86_64-msvc-release.zip` for clang-cl/MSVC
- **SDL2** development package for the chosen toolchain (MSYS2 `mingw-w64-clang-x86_64-SDL2` or the official SDL2 MinGW/VC package).
- **Emscripten 6.0.11** for the Web build (`emsdk`).

**Fallback:** WSL2 Ubuntu for the baseline port (the upstream-supported path). This is the fastest way to prove the game works before fighting Windows tooling. Note: on this machine the WSL probe did not respond within two minutes, so verify/repair WSL first if you choose this route.

**Acceptance:** `clang++ --version`, `cmake --version`, `ninja --version`, `python --version`, `chdman -h`, and `sdl2-config --version` (or the CMake package) all succeed.

---

### Phase 1 — Disc preparation and inventory (0.5 day)

```bash
# 1. CHD -> ISO (DVD CHD)
chdman extractdvd -i "Namco x Capcom (Japan) (T-En by TransGen Final Version A).chd" \
                  -o games/nxc/disc.iso

# 2. Verify ISO 9660 and read SYSTEM.CNF
python scripts/disc.py info games/nxc/disc.iso

# 3. Full listing, save it for inventory
python scripts/disc.py list games/nxc/disc.iso > games/nxc/files.txt

# 4. Extract SYSTEM.CNF + boot ELF
python scripts/disc.py extract games/nxc/disc.iso games/nxc/disc SYSTEM.CNF SLPS_255.05

# 5. CRC and translation sanity check
python scripts/pnach.py crc games/nxc/disc/SLPS_255.05
#   original Japanese SLPS_255.05 = 6C35DD0A; translated should differ.
#   also grep the ELF/data for English strings/fonts.
```

**Inventory checklist**

- `SYSTEM.CNF` `BOOT2` line (expect `cdrom0:\SLPS_255.05;1`).
- ELF size (expect ~2,601,776 bytes) and CRC.
- `.IRX` modules present; list them.
- `.PSS`/`.SFD` movies; `.ADX`/audio files; `.DAT`/sprite/script archives.
- Executable segments with no file contents (code windows): `python scripts/windows.py list games/nxc/disc/SLPS_255.05`.
- Optional: convert the OPL widescreen CHT to a PCSX2 `.pnach` and pass it later with `--pnach`.

**Acceptance:** ISO mounts/lists correctly; `SLPS_255.05` is present; the disc is confirmed to be the translated release; the module/movie/audio inventory is written down.

---

### Phase 2 — Baseline port on Linux/WSL (1–2 days)

Run the upstream-supported path first. This separates game issues from Windows tooling issues.

```bash
# Long enough for the intro movie + title + menus; skip with presses as needed.
scripts/port.sh nxc games/nxc/disc.iso --native-only --frames 7200 \
  --press 300:start --press 900:start \
  --press 1200:cross --press 1500:cross --press 1800:cross
```

Then:

- Inspect `games/nxc/explore.log` for `[sys] unhandled syscall`, `[iop] missing`, and `[ee] halted:`.
- Inspect `games/nxc/shots/` to see how far the run got.
- Add missing entries from `games/nxc/misses.txt` and re-run `port.sh` until no new entry points appear.
- Recompile recorded VU1 programs (`games/nxc/vu1`) and rebuild.
- Run the native window build:

```bash
build/native-nxc/ps2run games/nxc/disc/SLPS_255.05 \
  --disc games/nxc/disc.iso --window --memcard nxc.ps2
```

**Acceptance**

- Boot → publisher/logo → opening movie (video + audio) → title → menu → first battle.
- No unexpected `unhandled syscall` / `missing library` in a normal run.
- `misses.txt` is empty after two exploration rounds; VU1 programs compiled.
- Save and load work on the memory card.

If Phase 2 stalls on a game-specific issue, fix it here before touching Windows.

---

### Phase 3 — Windows native build, software renderer (2–4 days)

Goal: a working `ps2run.exe` that boots the game **before** adding Win32 WebGPU. This de-risks the toolchain and the window/input/audio path.

**3.1 Build-script port**

Choose one:

- **Option A (least code):** run the Bash scripts under **MSYS2 CLANG64**. Add small portability fixes:
  - `python3` → `python` fallback.
  - `ln -s` → copy/hardlink fallback for the ISO.
  - `nice` → optional in `regress.sh`.
- **Option B (native feel):** add `scripts/port.ps1` and `scripts/build_web.ps1` that mirror `port.sh`/`build_web.sh` using PowerShell. Keep the Bash scripts for Linux/macOS.

**3.2 CMake Windows support**

In `CMakeLists.txt`:

- Replace the unconditional `dl pthread m` link with:

```cmake
if(WIN32)
    target_link_libraries(ps2runtime PUBLIC "${PS2_WGPU_DIR}/lib/wgpu_native.lib")  # or libwgpu_native.a
    add_custom_command(TARGET ps2run POST_BUILD
        COMMAND ${CMAKE_COMMAND} -E copy_if_different
                "${PS2_WGPU_DIR}/bin/wgpu_native.dll" "$<TARGET_FILE_DIR:ps2run>")
else()
    target_link_libraries(ps2runtime PUBLIC "${PS2_WGPU_DIR}/lib/libwgpu_native.a" dl pthread m)
endif()
```

- Detect the Windows wgpu library name (`.lib` vs `.a`) and set `PS2_GPU`.
- Keep the `PS2_GPU` block optional: if wgpu is absent, build the software-renderer runner.

**3.3 `host/window.cpp` portability**

- Guard `<sys/resource.h>` and `<unistd.h>` with `#ifndef _WIN32`.
- Implement Windows `process_cpu_seconds()` with `GetProcessTimes` and `resident_mb()` with `GetProcessMemoryInfo` (or return 0 under `PS2_NO_STATS`).
- Add `SDL_SYSWM_WINDOWS` to `attach_gpu()` only in Phase 4; for Phase 3, let it return false and use the SDL software renderer.
- Keep `SDL_GetWindowSizeInPixels`, `SDL_GameControllerRumble`, etc. (SDL 2.26+).

**3.4 Build and run**

```bash
cmake -S . -B build/native-nxc -G Ninja \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CXX_COMPILER=clang++ \
  -DPS2_GENERATED=generated/nxc
ninja -C build/native-nxc ps2run
build/native-nxc/ps2run games/nxc/disc/SLPS_255.05 \
  --disc games/nxc/disc.iso --window --memcard nxc.ps2
```

**Acceptance**

- `ps2run.exe` runs from a normal folder with `SDL2.dll` (and any MSYS2 runtime DLLs) beside it.
- Same milestones as Phase 2.
- `[window] presenting through SDL` is expected at this stage.
- Performance at native resolution is playable for a 2D game; if not, proceed to Phase 4.

---

### Phase 4 — Windows WebGPU presentation (2–4 days)

Goal: `[window] presenting through WebGPU` on Windows, matching the Linux/Web rendering path.

**4.1 Add a Win32 surface target**

- `runtime/include/ps2/system.hpp`:

```cpp
enum Kind { X11, Wayland, Canvas, Metal, Win32 } kind = X11;
```

- `runtime/src/gs/gpu/gpu.hpp`:

```cpp
enum Kind { X11, Wayland, Canvas, Metal, Win32 } kind;
```

- `runtime/src/gs/gpu/gpu.cpp` (in `attach_surface`):

```cpp
#ifdef _WIN32
    WGPUSurfaceSourceWindowsHWND win32 = WGPU_SURFACE_SOURCE_WINDOWS_HWND_INIT;
    win32.hinstance = target.display;   // HINSTANCE
    win32.hwnd = reinterpret_cast<HWND>(target.window);
    sd.nextInChain = &win32.chain;
#endif
```

- `host/window.cpp` (`attach_gpu`):

```cpp
#if defined(SDL_VIDEO_DRIVER_WINDOWS) || defined(_WIN32)
    case SDL_SYSWM_WINDOWS:
        target.kind = ps2::WindowTarget::Win32;
        target.display = info.info.win.hinstance;
        target.window = reinterpret_cast<std::uint64_t>(info.info.win.window);
        break;
#endif
```

- Ensure `gpu.cpp` sees `HWND`/`HINSTANCE` (include `<windows.h>` under `_WIN32`, or use `void*` casts consistently with the wgpu header).

**4.2 CMake + wgpu-native**

- Update `scripts/fetch_wgpu.sh` to map:

```
MINGW*|MSYS*|CYGWIN*  -> windows
x86_64|amd64          -> x86_64
```

and choose `gnu` for MSYS2/LLVM-MinGW, `msvc` for clang-cl/MSVC.

- Update `scripts/setup.sh` to check for both `lib/libwgpu_native.a` and `lib/wgpu_native.lib`.
- Copy `wgpu_native.dll` beside `ps2run.exe` in a `POST_BUILD` step.

**4.3 Validate**

- `[window] presenting through WebGPU` in the log.
- Compare frames with the software renderer (`PS2_SDL_RENDERER=1`) and with PCSX2 screenshots.
- Check 1x and 2x internal resolution (`PS2_SCALE=2`).
- Check fullscreen/resize and `--widescreen`.

**Acceptance**

- WebGPU path boots and renders the same scenes as the software path.
- No surface/device validation errors in the log.
- 60 fps at native resolution on the target Windows machine.

---

### Phase 5 — Web build and browser validation (1–2 days)

The Web build is already designed for this; the Windows-specific work is mostly running the Emscripten toolchain.

```bash
# Under MSYS2 CLANG64, with emsdk 6.0.11 installed:
scripts/build_web.sh nxc "$PWD/tools/emsdk"

# Or, if emsdk_env.sh is not usable on Windows, add build_web.ps1:
#   cmd /c tools\emsdk\emsdk_env.bat
#   emcmake cmake -S . -B build/web-nxc -G Ninja ...
#   ninja -C build/web-nxc ps2web

python scripts/serve.py build/web-nxc games/nxc/disc.iso --game games/nxc
# open http://localhost:8620/ in Chrome/Edge with WebGPU
```

**Acceptance**

- Boot → movie → title → menu → battle in Chrome and Edge.
- Audio, gamepad, touch controls, save export/import.
- `serve.py` sends COOP/COEP and Range requests; `SharedArrayBuffer` works.
- After a `--game` run, new VU1 programs/entry points are recorded; rebuild and confirm the page no longer falls back to interpreted code in hot paths.

---

### Phase 6 — Polish, regression, packaging (1–2 days)

- Add `games/nxc/` configuration: `entries.txt`, `vu1/`, optional `patches.txt`, widescreen `.pnach`, launch scripts.
- Add `docs/nxc.md` with build/run instructions and known issues.
- Record a regression baseline: `scripts/regress.sh record nxc`.
- Package Windows:

```
nxc/
  ps2run.exe
  SDL2.dll
  wgpu_native.dll
  libc++.dll / libunwind.dll / libwinpthread-1.dll   (unless statically linked)
  disc.iso
  SLPS_255.05
  play.bat
```

- Package Web: `build/web-nxc/` + `serve.py` + `disc.iso`.
- Legal: do **not** distribute the generated C++, WebAssembly, disc image, or any game-derived data. Keep those local, as the upstream README requires.

---

## 7. Concrete change list

| File | Change |
|---|---|
| `scripts/port.sh` | Add `.chd` branch (`chdman extractdvd`); `python3`→`python` fallback; `ln -s` fallback to copy/hardlink |
| `scripts/disc.py` | Optional: accept `.chd` by invoking `chdman` before `Image` (or keep conversion in `port.sh`) |
| `scripts/fetch_wgpu.sh` | Detect `MINGW*|MSYS*|CYGWIN*`; map to `windows`; choose `gnu`/`msvc`; select x86_64 |
| `scripts/setup.sh` | Check `.a` or `.lib`; handle Windows emsdk env |
| `scripts/build_web.sh` | Handle `emsdk_env.bat`/PowerShell; or add `scripts/build_web.ps1` |
| `scripts/cxx.sh` | Works under MSYS2/Git Bash; document `CXX=clang++`; no change required if using clang64 |
| `scripts/regress.sh` | Make `nice` optional; `mktemp`/`sha256sum` are available in MSYS2 |
| `CMakeLists.txt` | Conditional `dl pthread m`; Windows wgpu lib/DLL; `PS2_GPU` detection for `.lib`/`.a`; optional static libc++ |
| `host/window.cpp` | Guard POSIX includes; Windows `process_cpu_seconds`/`resident_mb`; add `SDL_SYSWM_WINDOWS` (Phase 4) |
| `runtime/include/ps2/system.hpp` | Add `WindowTarget::Win32` |
| `runtime/src/gs/gpu/gpu.hpp` | Add `SurfaceTarget::Win32` |
| `runtime/src/gs/gpu/gpu.cpp` | Add `WGPUSurfaceSourceWindowsHWND` |
| `runtime/src/system.cpp` | No structural change; kind is passed through |
| `docs/nxc.md` | New: build/run/known issues/legal |
| `games/nxc/` | Entries, VU1, optional patches, launch scripts |

---

## 8. Validation checklist

**Disc / translation**

- [ ] ISO 9660 PVD at sector 16; `SYSTEM.CNF` names `SLPS_255.05`.
- [ ] ELF size ~2,601,776 bytes; CRC recorded (translated CRC differs from `6C35DD0A`).
- [ ] English text/font confirmed in the translated executable/data.

**Boot / gameplay**

- [ ] Publisher/logo screens.
- [ ] Opening movie (`PSS.Bin`) with video + audio.
- [ ] Title screen and main menu.
- [ ] First battle / map movement / attack.
- [ ] Save, load, and memory-card format.
- [ ] Options, sound test, widescreen toggle (if patched).

**Logs**

- [ ] No unexpected `[sys] unhandled syscall`.
- [ ] No unexpected `[iop] missing <library> #<n>`.
- [ ] No unexpected `[ee] halted:` reason.
- [ ] `misses.txt` empty after two exploration rounds.
- [ ] VU1 programs compiled; no hot-path `vu1 interpreted` fallback.

**Rendering**

- [ ] Sprites, backgrounds, CLUTs, alpha/destination-alpha, text.
- [ ] Movies and in-game cutscenes.
- [ ] Software vs WebGPU frame comparison.
- [ ] 1x and 2x internal resolution.
- [ ] Widescreen patch (optional).

**Audio / input**

- [ ] BGM, SFX, voices.
- [ ] Keyboard and gamepad; pressure triggers; vibration.
- [ ] Touch controls on Web.

**Platform**

- [ ] Windows `ps2run.exe` runs from a clean folder with required DLLs.
- [ ] Web page works in Chrome/Edge with COOP/COEP and WebGPU.
- [ ] Save export/import between native and Web (same `.ps2` layout).

**Performance**

- [ ] 60 fps native at 1x.
- [ ] 60 fps Web at 1x (or documented GPU limit).
- [ ] No audio underruns/overruns.

---

## 9. Key commands

```bash
# CHD -> ISO
chdman extractdvd -i "Namco x Capcom (Japan) (T-En by TransGen Final Version A).chd" -o games/nxc/disc.iso

# Disc info / inventory
python scripts/disc.py info games/nxc/disc.iso
python scripts/disc.py list games/nxc/disc.iso > games/nxc/files.txt

# Baseline port (Linux/WSL)
scripts/port.sh nxc games/nxc/disc.iso --native-only --frames 7200 \
  --press 300:start --press 900:start --press 1200:cross

# Native run
build/native-nxc/ps2run games/nxc/disc/SLPS_255.05 --disc games/nxc/disc.iso --window --memcard nxc.ps2

# Web build / serve
scripts/build_web.sh nxc "$PWD/tools/emsdk"
python scripts/serve.py build/web-nxc games/nxc/disc.iso --game games/nxc

# Regression
scripts/regress.sh record nxc
scripts/regress.sh nxc
```

---

## 10. Legal

The repository contains only original/third-party code. The disc image, generated C++, WebAssembly, snapshots, and captures are game-derived. Keep them on your own machine; do not publish them. Use a disc image you own.

---

## 11. Open questions / decisions

Settled during bring-up:

1. **Target:** Windows native + Web, both built from this kit with clang.
2. **Disc:** the patched TransGen Final-A image (`SLPS_255.05`, ELF CRC32
   `9536E111`, 2,229,305,344-byte ISO).
3. **Toolchain:** MSYS2 CLANG64, Emscripten 6.0.11, wgpu-native 29.0.1.1 (GNU).

Still open:

4. **Tutorial page / IPU feed (resolved 2026-11-28).** Fixed busy-channel DMAC
   write semantics in `runtime/src/dmac.cpp` so `sceIpuStopDMA`'s write of `1`
   to `D4_CHCR` clears only `STR` without clobbering `MOD=1` (chain mode) or
   `TAG=0x3000` (`ref`). Covered by `tests/dmac_busy_write_test.cpp`. The
   tutorial videos now play and advance with 0 stalls, and `× Stop` exits
   cleanly into Prologue 1. See `docs/ipu-tutorial-handoff.md`.
5. **Main-game validation (updated 2026-11-28).** Prologue 1 tactical map
   movement, 2D action combat (combos, aerial juggle, enemy KO), enemy AI
   counterattack, and round-trip memory-card format + Quick Save + `QUICK LOAD`
   all work with zero missing entry points and 72 compiled VU1 programs.
   Remaining play-through validation: full multi-stage progression,
   intermission screens / standard saves, and verifying music, voices, and
   streaming audio by ear.
