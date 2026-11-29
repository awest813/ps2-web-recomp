# IPU tutorial-stall handoff

> **Resolved (2026-11-28).** The stall was caused by DMAC busy-channel write
> semantics in `runtime/src/dmac.cpp`, not by the IPU decoder or missing DMA
> interrupts.
>
> - **Root cause:** The tutorial video feeds channel 4 (`toIPU`) with a 2-tag
>   DMA chain at `0x01B87280`: Tag 0 (`ref`, `qwc=0xFFF4`, `addr=0x01300000`,
>   ending at `0x013FFF40`) followed by Tag 1 (`refe`, `qwc=0xB779`,
>   `addr=0x013FFF40`). Mid-stream at `0x013FEC80`, Sony's `libmpeg`
>   `sceIpuStopDMA` (`0x0010dab0`) pauses ch4 by writing `0x00000001` to
>   `D4_CHCR` (`0x1000B400`) and then reads `D4_CHCR` back to save it for
>   `sceIpuRestartDMA` (`0x0010db98`). On PS2 hardware, writes to a busy DMA
>   channel (`STR=1`) cannot alter any fields other than clearing `STR`, so
>   `MOD=1` (chain mode) and `TAG=0x3000` (`ref`) are preserved (`0x30000005`).
>   `dmac::write` unconditionally overwrote `c.chcr = v`, clobbering `D4_CHCR`
>   to `0x00000001` (normal mode). `sceIpuRestartDMA` then resumed ch4 in
>   normal mode (`0x101`), so ch4 stopped dead at the end of Tag 0
>   (`0x013FFF40`) without ever reading Tag 1.
> - **Fix:** `runtime/src/dmac.cpp` now ignores writes to channel registers
>   while `STR=1` except clearing `STR` on `CHCR` (preserving `MOD`/`TAG` and
>   all other fields). Covered by `tests/dmac_busy_write_test.cpp`.
> - **Result:** Tutorial videos play and advance across pages (`Active Point` →
>   `Ac Order` → `AP Usage`) with 0 IPU stalls, `× Stop` exits cleanly to the
>   Tutorial Menu and Prologue 1 battle map, and Reiji & Xiaomu can move,
>   attack into the 2D action combat scene, KO an enemy, face the enemy AI's
>   counterattack, and Quick Save / Quick Load on a formatted memory card with
>   zero missing EE entry points. Six new battle/combat VU1 programs were
>   recorded and compiled (72 total).
>
> The original investigation notes are preserved below for reference.

Status as of 2026-11-28 (prior to fix). The tutorial page still does not advance. This note
records what is known, what was ruled out, and where to resume so the next
attempt does not repeat the investigation.

## Where things stand

- `79da6f3` "ipu: match hardware control and reset semantics" is on `main`
  and pushed. It makes the IPU control word match the hardware reference
  (PCSX2):
  - `IPU_CTRL` writes use the mask `0x47F30000` (format bits `IDP`, `AS`,
    `IVF`, `QST`, `MP1`, `PCT` come from the value; the low 16 bits and the
    reserved bits keep their state).
  - A soft reset (`IPU_CTRL` bit 30) preserves those format bits
    (`g_ctrl &= 0x07F33F00`) and only drops the command/FIFO state.
  - The intra VLC table 1 is selected only when `IVF` is set **and** the
    stream is MPEG-2 (`intra_vlc_format && !mpeg1`).
- `scripts/regress.sh nxc` still prints `nxc: same`, so the opening frames are
  byte-identical after those changes.
- The stall itself is unchanged. It is an input-feed / bitstream-boundary
  problem, not a control-word problem.

## Ruled out

- **Input / pad.** The SIO2 trace shows the scripted cross, start and circle
  bytes reaching pad 0 every frame. The game is not waiting for a button.
- **MPEG-1 (`MP1`).** The per-picture control writes legitimately clear `MP1`,
  so hardware also decodes this stream as MPEG-2. Forcing `MP1` on changes
  nothing.
- **Control-word and reset semantics.** Now match PCSX2 (see above) and the
  stall is identical.
- **VLC/DCT tables and block order.** Hand-checked against PCSX2's
  `CBP_7`/`CBP_9`, `DCT.tab0`, and `slice_non_intra_DCT` order; the trace agrees
  bit for bit up to the point where the buffer runs out.
- **Wrong IPU command.** `0x24020000` is a valid non-intra BDEC (`DCR=1`,
  `DT=0`, `QSC=2`), and the same decoder completes every macroblock before this
  one.

## Reproduction

The stall signature first appears around frame 4497 of the opening run:

```bash
# from the repo root
tools/movie_stall.sh 14000        # boots, presses start at 1300, then circle
```

A captured state is at `games/nxc/tutorial.state` (46,237,462 bytes, captured
at the stall). Resuming it stalls again immediately:

```bash
build/native-nxc/ps2run.exe games/nxc/disc/SLPS_255.05 \
  --disc games/nxc/disc.iso --load-state games/nxc/tutorial.state --frames 120
```

The state saves the DMA channels, so the resumed run shows the same DMA
state as the original stall.

## Stall signature

From the IPU section of `games/nxc/tutorial.state` (tag at `0x200fccc`):

| field | value |
| --- | --- |
| `g_in` size | 32 bytes |
| `g_bit` | 115 |
| `g_ctrl` | `0x02600000` (PCT=2/P, `IVF=1`, `QST=1`, `MP1=0`, `AS=0`, `IDP=0`) |
| `g_command` | `0x24020000` (BDEC, MBI=0 non-intra, DCR=1, DT=0, QSC=2) |
| `g_result` | `0x00020002` |
| busy / decoding / starved | 1 / 1 / 1 |

Input bytes:

```
ee 01 17 81 00 0b c6 70 01 48 54 d2 7a 6a a6 00
10 21 1c 72 60 07 44 21 a4 80 56 ff e8 32 22 a8
```

The same 32 bytes live in EE RAM at `0x013FFF20`–`0x013FFF3F`; the save state
maps RAM at file offset `0x5b4` (verified: state offset `0x14004d4` =
`0x5b4 + 0x013FFF20`).

The stream continues right after that buffer at `0x013FFF40`:

```
013fff40: f0 69 ff e8 b3 60 8a 98 56 03 e0 3d 70 01 91 02
013fff50: 30 3e 00 1d a9 20 3c 0e 9a 00 16 4d 57 8f 1f d8
...
```

So the macroblock data is not missing from the disc; the game simply stopped
feeding two qwords before the macroblock ended.

## DMA state at the stall

The runtime maps channel 4 to IPU input (`dmac::ipu_pull` reads memory at the
channel's `madr`) and channel 3 to IPU output (`dmac::ipu_push` writes memory).
That is PCSX2's split as well: `ipu1ch` feeds the IPU, `ipu0ch` drains it.

At the stall:

```
ch4 chcr 0x00000001  madr 0x013FFF40  qwc 0  tadr 0x01B87290
```

`chcr` has no `STR` bit and `qwc` is 0: the input DMA finished exactly at the
end of the 32-byte chunk. Nothing restarts it, so `pull()` keeps returning
false and the BDEC stays starved forever.

## Game-side wait loop

The game's IPU helpers in `SLPS_255.05`:

- `0x00108e68`: writes/reads `IPU_CMD`; returns when `IPU_CMD.BUSY` (bit 31 of
  the high word) is clear or `IPU_CTRL.ECD` (bit 14) is set.
- `0x00108dc0`: same test as `(ctrl & 0x80004000) == 0x80000000`.
- Both bump a counter; after 5001 iterations they call `0x0010c840`, which
  goes through `0x0010c7f0` (a virtual call on the object at `*(s2+0x858)`).
  That is a timeout/error path, not a data feeder, so the loop spins forever.
- Per-picture control writes at `0x00108330` / `0x00108388` are
  `0x01600008`, `0x02600008`, `0x03600008` (I/P/B). These clear `MP1`, which
  is also what hardware does because `ctrl.write` takes the format bits from
  the written value. `MP1=0` is therefore correct, and the stream is decoded
  as MPEG-2 by the real hardware too.

## Bit-level evidence that the decode itself is right

Instrumenting `decode_macroblock` / `decode_block` and resuming the state gives:

```
mb   intra=0 field=0 dc_reset=1 bit=115 avail=141
cbp  0x3F bit=121 avail=135
blk  ch0 bit=121
  coef run=0  level=40  bit=137
  coef run=0  level=2   bit=142
  coef run=0  level=2   bit=147
  coef run=0  level=-1  bit=150
  coef run=5  level=1   bit=157
  coef run=0  level=-2  bit=162
blk  ch0 bit=164
  ... (block 1 ends at 230, block 2 at 240)
blk  ch0 bit=240
  coef run=12 level=-1  bit=249
  coef run=2  level=1   bit=254
  (needs more than the 2 bits left)
```

Checks against the reference tables:

- The six bits at 115 are `001100`; PCSX2 decodes `CBP_7[8] = {0x3f, 6}`, i.e.
  `cbp=63`, six bits. Our `kCodedBlockPattern` agrees.
- Block 0's first AC is run 0 / level 40: `kDctTable0` code `0x10`, length 15,
  plus sign = 16 bits, matching 121→137.
- Block 3's `(12,-1)` is code `0x22`, length 8, plus sign = 9 bits, matching
  240→249.
- VDEC results are packed as `(length << 16) | value` by `tables.hpp`; e.g.
  `0x00010001` means length 1, MBAI 1. They are not garbage.

So block 3 needs at least three more bits than the buffer holds (the lookup
rejected the next code with two bits left, so its length is at least 3). The
decoder is not over-reading; the feed stops at least one bit short.

## Most likely cause

The IPU input DMA is demand-driven on hardware: the channel stays armed and
the IPU pulls qwords as it consumes them. In this runtime the channel is
consumed eagerly by `pull()` and `finish(4)` clears `STR` as soon as `qwc`
reaches zero. If the game arms the channel once and relies on the IPU/DMAC
handshake (or on a DMA-completion interrupt to re-arm it), that handshake is
missing here. The saved state shows exactly the "armed channel already
finished" condition.

Secondary possibility: the game re-arms the channel from a DMA completion
interrupt handler, and that interrupt is not delivered (or the handler does
not run) while the main thread spins in the `IPU_CMD.BUSY` loop.

## Suggested next steps

0. **Fix the short-read lookup while you are here.** `peek_soft()` indexes the
   VLC table with `bits_at(g_bit, n)` where `n` is the number of bits actually
   available, not the table width. When fewer than `l.bits` bits remain the
   index is those bits followed by zeros rather than the real code prefix, so a
   starved decode can pick a wrong entry (here it happened to throw `NeedData`,
   which is why the trace is clean). The fix is to shift: look up
   `bits_at(g_bit, avail) << (l.bits - avail)`, or simply throw `NeedData` when
   `avail < l.bits`. Normal runs are unaffected because `avail >= l.bits` there.
1. **Prove the feed hypothesis cheaply.** Temporarily append the bytes at
   `0x013FFF40` to `g_in` when the BDEC starves, or patch the save state to
   make `g_in` 48 bytes (set the vec count to 48 and append the continuation
   bytes). If the BDEC completes and the tutorial page advances, the decoder
   is fine and the bug is the feed/handshake. If it completes with garbage,
   look at the block parse again.
2. **Trace the feed cadence.** With `PS2_TRACE_IPU_DMA` (see the patch in the
   git history of this investigation, reverted) log every ch4 `start`,
   `pull`, and `finish` with the frame number. Compare the qwc of the chunks
   just before the stall: the game may be feeding fixed 2-qword chunks.
3. **Check DMA interrupt delivery.** Log `hw::dmac_raise(4)` and whether the
   EE takes the DMAC interrupt while the IPU wait loop runs. If the game
   re-arms ch4 from that handler, the handler is the missing piece.
4. **Compare with PCSX2's demand model.** `IPUdma.cpp` keeps
   `IPU1Status.DMAFinished` / `InProgress` and calls `IPU_INT_PROCESS` as the
   FIFO drains; the IPU core sets `WaitingOnIPUTo` and re-triggers the
   channel. Implementing an equivalent "IPU wants input" request (and not
   finishing ch4 just because `qwc` hit zero while the command is active) is
   the principled fix.
5. **Re-check `IPU_CTRL.IFC` reporting.** `read32(0x10002010)` returns
   `IFC = g_in.size()/16` (and 0 when `g_starved`). The game may use IFC to
   decide when to feed. Hardware counts qwords in the input FIFO (0–15) and
   keeps reporting while the command is active.
6. **Separate issue:** long traced headless runs can abort in wgpu-native with
   `Not enough memory left` (`src/lib.rs:605`). A 5000-frame traced boot hit
   it after decoding an I-picture; the plain `movie_stall.sh` run reached
   14000 frames. Treat it as a headless-GPU leak, not an IPU bug.

## Tooling

Local, gitignored helpers (kept under `../tools/` in the checkout):

- `nxc_ipu_dis.py` — capstone disassembly of `SLPS_255.05`. Use MIPS64 mode;
  MIPS32 mode stops at the first `ld`/`sd`.
- `trace_stall.sh` — boot to the tutorial stall with `PS2_TRACE_IPU=1` and
  `PS2_TRACE_BDEC=1`.
- `analyze_ipu_dump.py` — find picture headers near a stalled bit position.
- `patch_state_mp1.py`, `test_mp1_state.sh` — earlier MP1 experiment (kept
  for reference; MP1 was ruled out).
- `tutorial_fix.sh`, `ppm2png.py` — frame capture helpers.

These are not tracked: the scripts hardcode this checkout's paths and one of them
reads the disc directly. Keep them local.

## Stop point

- The diagnostic instrumentation used for the bit-level trace (`PS2_TRACE_BDEC`,
  `PS2_TRACE_IPU_DMA`, `ipu::tick()`) was reverted; `runtime/` is back to
  `79da6f3` with no working-tree changes.
- This document and the `docs/nxc.md` / `docs/namco-x-capcom-audit.md` updates
  are the only additions.
- Nothing in the runtime needs a rebuild to pick up where this stopped.

## Files

- `runtime/src/ipu/ipu.cpp` — decoder, `run_command`, `decode_macroblock`,
  `decode_block`, `write32` (control/reset), `state`.
- `runtime/src/ipu/tables.hpp` — VLC/DCT tables (`kMbAddressIncrement`,
  `kMbTypeP`, `kMotionCode`, `kCodedBlockPattern`, `kDctTable0/1`).
- `runtime/src/dmac.cpp` — `ipu_pull` (ch4, input), `ipu_push` (ch3, output),
  `finish`, `state`.
- `runtime/src/system.cpp` — `dmac::state` / `ipu::state` order in the save
  state.
- `games/nxc/tutorial.state` — stall state (local, gitignored).
- `games/nxc/disc/DATA/STRM.BIN`, `PSS.BIN` — extracted streams (local,
  gitignored); `PSS.BIN` opens as `mpeg2video`, `STRM.BIN` as `mpeg1video`.
- `docs/nxc.md` — user-facing known issues.
