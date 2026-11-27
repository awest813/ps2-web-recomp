#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
here="$ROOT/scripts"
case "$(uname -s)" in
  MINGW*|MSYS*|CYGWIN*) EXE=.exe ;;
  *) EXE= ;;
esac
if [ -z "${PYTHON:-}" ]; then
  for c in python3 python; do
    if command -v "$c" > /dev/null 2>&1; then PYTHON=$c; break; fi
  done
fi
[ -n "${PYTHON:-}" ] || { echo "no python3 or python on PATH" >&2; exit 1; }
abspath() { realpath "$1" 2> /dev/null || printf '%s' "$1"; }

usage() {
  cat <<'EOF'
usage: scripts/port.sh <name> <game.iso | game.bin | game.cue | game.chd | game.zip | game.7z> [options]

Turns a PS2 disc image you own into a browser build in build/web-<name> and a
native one in build/native-<name>. It reads the boot program named in
SYSTEM.CNF, translates its machine code to C++, runs it headless to find code
the static pass missed (adding those entry points and translating again),
compiles the vector unit programs those runs recorded and builds both.

options:
  --frames N         frames per exploring run (default 3600)
  --press F:BUTTON   input for the exploring runs, repeatable; without it,
                     games/<name>/press.txt is used when it exists, otherwise
                     start at frame 300 and cross every 300 frames
  --rounds N         exploring runs at most (default 8)
  --no-explore       translate and build without running the game
  --native-only      skip the browser build and the Emscripten SDK it needs
  --quick            compile the native runner's game code with -O1: it builds
                     in about two thirds of the time and runs about a sixth
                     slower, for work on a port rather than for playing
  --pnach FILE       apply a PCSX2 patch file, repeatable; patches that land in
                     the executable are translated with it, the rest are
                     written into memory at boot or every frame
  --pnach-section S  also apply the patches under [S] in those files, the way
                     enabling them in PCSX2 does; lines outside any section
                     always apply
  --state FILE       start the exploring runs from this machine snapshot (a
                     state file, .gz is fine) instead of from boot, with the
                     memory card <name>.ps2 beside it if there is one; --frames
                     and --press frames count on from the snapshot's frame
EOF
}

[ $# -ge 2 ] || { usage; exit 2; }
name="$1"; source_path="$2"; shift 2
frames=3600; rounds=8; explore=1; web=1; presses=(); pnach=(); state=""; game_flags=""
while [ $# -gt 0 ]; do
  case "$1" in
    --frames) frames="$2"; shift ;;
    --press) presses+=(--press "$2"); shift ;;
    --rounds) rounds="$2"; shift ;;
    --no-explore) explore=0 ;;
    --native-only) web=0 ;;
    --quick) game_flags="-O1" ;;
    --pnach) pnach+=("$(abspath "$2")"); shift ;;
    --pnach-section) pnach=(--section "$2" "${pnach[@]}"); shift ;;
    --state) state="$(abspath "$2")"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown option $1" >&2; exit 2 ;;
  esac
  shift
done
game="$ROOT/games/$name"
if [ ${#presses[@]} -eq 0 ] && [ -f "$game/press.txt" ]; then
  while IFS= read -r line; do
    line="${line%%#*}"
    line="$(printf '%s' "$line" | tr -d '[:space:]')"
    if [ -n "$line" ]; then presses+=(--press "$line"); fi
  done < "$game/press.txt"
fi
if [ ${#presses[@]} -eq 0 ]; then
  presses=(--press 300:start)
  for ((f = 600; f < frames; f += 300)); do presses+=(--press "$f:cross"); done
fi

generated="$ROOT/generated/$name"
native="$ROOT/build/native-$name"
tools="$ROOT/build/tools"
export EMSDK="${EMSDK:-$ROOT/tools/emsdk}"
setup=()
[ "$web" = 1 ] || setup=(--native-only)
if { [ "$web" = 1 ] && [ ! -f "$EMSDK/upstream/emscripten/emcc" ] && [ ! -f "$EMSDK/upstream/emscripten/emcc.exe" ]; } || [ ! -x "$tools/eerecomp$EXE" ] || [ ! -x "$tools/vurecomp$EXE" ]; then "$here/setup.sh" "${setup[@]}"; fi
mkdir -p "$game/disc" "$game/vu1" "$game/shots" "$generated"

echo "== [1/6] disc"
iso="$game/disc.iso"
if [ -e "$iso" ]; then
  echo "already in place"
else
  case "${source_path,,}" in
    *.zip|*.bin|*.cue|*.img) "$PYTHON" -I "$here/disc.py" iso "$source_path" "$iso" ;;
    *.7z) 7z e -so -r "$source_path" '*.iso' > "$iso" ;;
    *.chd)
      chdman="${CHDMAN:-}"
      if [ -z "$chdman" ]; then
        for c in chdman "$ROOT/../tools/mame/chdman.exe" "$ROOT/tools/mame/chdman.exe"; do
          if [ -x "$c" ] || command -v "$c" > /dev/null 2>&1; then chdman="$c"; break; fi
        done
      fi
      [ -n "$chdman" ] || { echo "a .chd needs chdman from the MAME tools; set CHDMAN to it" >&2; exit 1; }
      "$chdman" extractdvd -f -i "$(abspath "$source_path")" -o "$iso" > /dev/null
      ;;
    *) ln -s "$(abspath "$source_path")" "$iso" 2> /dev/null || cp "$source_path" "$iso" ;;
  esac
fi
"$PYTHON" -I "$here/disc.py" extract "$iso" "$game/disc" SYSTEM.CNF > /dev/null
boot=$(sed -n 's/^BOOT2 *= *//p' "$game/disc/SYSTEM.CNF" | tr -d '\r')
program=${boot#*\\}
program=${program%;*}
[ -n "$program" ] || { echo "SYSTEM.CNF names no BOOT2 program" >&2; exit 1; }
"$PYTHON" -I "$here/disc.py" extract "$iso" "$game/disc" "$program" > /dev/null
echo "boots $boot"
echo "PCSX2 patch files for it end in _$("$PYTHON" -I "$here/pnach.py" crc "$game/disc/$program").pnach"

echo "== [2/6] executable"
elf="$game/disc/$program"
if [ -f "$game/core.elf" ]; then
  elf="$game/core.elf"
else
  core=$("$PYTHON" -I "$here/disc.py" list "$iso" | awk '($4 == "CORE.GT3" || $4 == "CORE.GT4") && !core { core = $4 } END { if (core) print core }')
  if [ -n "$core" ]; then
    "$PYTHON" -I "$here/disc.py" extract "$iso" "$game/disc" "$core" > /dev/null
    "$PYTHON" -I "$here/gt4_core.py" "$game/disc/$core" "$game/core.elf" > /dev/null
    elf="$game/core.elf"
  fi
fi
rm -rf "$game/patched" "$game/patches.txt"
if [ ${#pnach[@]} -gt 0 ]; then
  mkdir -p "$game/patched"
  "$PYTHON" -I "$here/pnach.py" apply "$elf" "$game/patched/$(basename "$elf")" "$game/patches.txt" "${pnach[@]}"
  elf="$game/patched/$(basename "$elf")"
fi
echo "${elf#$ROOT/}"
modules=()
if grep -qE 'SNR2|xff2' "$elf"; then
  "$PYTHON" -I "$here/disc.py" modules "$iso" "$game/modules"
  modules=(--modules "$game/modules")
fi
overlays=()
# games/<name>/windows.txt lists code areas a loader fills past the executable
extra_windows=()
[ -f "$game/windows.txt" ] && extra_windows=(--extra "$game/windows.txt")
if windows=$("$PYTHON" -I "$here/windows.py" list "$elf" "${extra_windows[@]}") && [ -n "$windows" ]; then
  mkdir -p "$game/overlays"
  overlays=(--overlays "$game/overlays")
  echo "code windows the game rewrites: $(echo "$windows" | tr '\n' ' ')"
  "$PYTHON" -I "$here/windows.py" disc "$elf" "$iso" "$game/overlays"
fi

# games/<name>/templates: code the game links to another address in each image
# of an area (MGS3's stages), built from those images by the template builder
templates=()
[ -d "$game/templates" ] && templates=(--templates "$game/templates")

translate() { "$tools/eerecomp$EXE" "$elf" --entries "$game/entries.txt" "${modules[@]}" "${overlays[@]}" "${templates[@]}" --out "$generated" | tail -1; }

echo "== [3/6] machine code to C++"
touch "$game/entries.txt"
translate

build_native() {
  if [ ! -f "$native/build.ninja" ]; then
    . "$here/cxx.sh"
    cmake -S "$ROOT" -B "$native" -G Ninja -DCMAKE_BUILD_TYPE=Release "${cxx_flags[@]}" -DPS2_GENERATED="$generated" -DPS2_GAME_FLAGS="$game_flags" > /dev/null
  elif [ "$(sed -n 's/^PS2_GAME_FLAGS:STRING=//p' "$native/CMakeCache.txt")" != "$game_flags" ]; then
    cmake -S "$ROOT" -B "$native" -DPS2_GAME_FLAGS="$game_flags" > /dev/null
  fi
  ninja -C "$native" ps2run > "$native/ninja.log" 2>&1 || { tail -30 "$native/ninja.log"; exit 1; }
}

echo "== [4/6] exploring"
if [ "$explore" = 1 ]; then
  start=()
  if [ -n "$state" ]; then
    # a snapshot holds no memory card, the page uploads the card beside it as <name>.ps2
    case "$state" in
      *.gz) gzip -dc "$state" > "$game/explore-start.state" ;;
      *) cp "$state" "$game/explore-start.state" ;;
    esac
    start=(--load-state "$game/explore-start.state")
  fi
  card="${state%.gz}"; card="${card%.state}.ps2"
  for ((round = 1; round <= rounds; round++)); do
    build_native
    rm -f "$game/misses.txt" "$game/explore.ps2" "$game/explore_ram.bin"
    if [ -n "$state" ] && [ -f "$card" ]; then cp "$card" "$game/explore.ps2"; fi
    PS2_DUMP="$game/explore_ram.bin" PS2_GPU_LOW_POWER=1 PS2_VU_RECORD="$game/vu1" "$native/ps2run$EXE" "$elf" --disc "$iso" --misses "$game/misses.txt" --memcard "$game/explore.ps2" \
      "${start[@]}" --frames "$frames" "${presses[@]}" --frames-dir "$game/shots" --frame-every 300 > "$game/explore.log" 2>&1 || true
    captured=0
    if [ ${#overlays[@]} -gt 0 ] && [ -f "$game/explore_ram.bin" ]; then
      # games/<name>/seed_pointers: handlers called mid-function through pointers (MGS3) cost a run each
      if [ -f "$game/seed_pointers" ] && [ -f "$game/windows.txt" ] && grep -q 'missing code' "$game/explore.log"; then
        "$PYTHON" -I "$here/seed_pointers.py" "$game/explore_ram.bin" "$game/windows.txt" "$game/misses.txt" --extra "$game/seed_pointers" > /dev/null
      fi
      captured=$("$PYTHON" -I "$here/windows.py" capture "$elf" "$game/explore_ram.bin" "${extra_windows[@]}" "$game/overlays" "$game/misses.txt" | grep -c '^captured' || true)
      # functions of a new image reached only through pointers would cost a run each
      [ "$captured" -gt 0 ] && "$PYTHON" -I "$here/seed_windows.py" "$game/overlays" "$game/entries.txt" > /dev/null
    fi
    reason=$(sed -n 's/^\[ee\] halted: //p' "$game/explore.log" | head -1)
    added=$("$PYTHON" -I - "$game/entries.txt" "$game/misses.txt" <<'EOF'
import os, sys
entries, misses = sys.argv[1], sys.argv[2]
def token(t):
    name, _, at = t.rpartition(':')
    return (name + ':' if name else '') + '%x' % int(at, 16)
known = {token(t) for t in open(entries).read().split()}
found = [token(t) for t in open(misses).read().split()] if os.path.exists(misses) else []
new = sorted({t for t in found if t not in known})
with open(entries, 'a') as out:
    for t in new:
        out.write(t + '\n')
print(len(new))
EOF
)
    echo "round $round: ${reason:-ran to the end}, $added new entry points, $captured new window images"
    [ "$added" -gt 0 ] || [ "$captured" -gt 0 ] || break
    translate
  done
  echo "frames of the last run are in games/$name/shots, its log in games/$name/explore.log"
else
  echo "skipped"
fi

echo "== [5/6] vector unit programs"
if compgen -G "$game/vu1/*.bin" > /dev/null; then
  "$tools/vurecomp$EXE" "$game/vu1" "$generated" | tail -1
else
  echo "none recorded, the native runner interprets them and the page compiles them on the fly"
fi

echo "== [6/6] builds"
build_native
if [ "$web" = 1 ]; then
  "$here/build_web.sh" "$name" "$EMSDK"
fi
echo
if [ "$web" = 1 ]; then
  printf 'Done. Serve it with:  %s scripts/serve.py %q %q --game %q\n' "$PYTHON" "build/web-$name" "games/$name/disc.iso" "games/$name"
  echo "and open http://localhost:8620/"
  echo "--game keeps the code and VU1 programs the page meets untranslated; run port.sh again to translate them"
fi
play=$(printf '%q %q --disc %q --window' "build/native-$name/ps2run$EXE" "${elf#$ROOT/}" "games/$name/disc.iso")
[ -f "$game/patches.txt" ] && play="$play --patches $(printf '%q' "games/$name/patches.txt")"
echo "Play it natively:  $play"
