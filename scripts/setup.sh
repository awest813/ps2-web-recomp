#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
EMSDK="${EMSDK:-$ROOT/tools/emsdk}"
EMSDK_VERSION="6.0.11"
web=1
[ "${1:-}" = "--native-only" ] && web=0

emcc_here() { [ -f "$EMSDK/upstream/emscripten/emcc" ] || [ -f "$EMSDK/upstream/emscripten/emcc.exe" ]; }

if [ "$web" = 1 ] && ! emcc_here; then
  echo "== installing the Emscripten SDK $EMSDK_VERSION into $EMSDK"
  mkdir -p "$(dirname "$EMSDK")"
  [ -d "$EMSDK/.git" ] || git clone https://github.com/emscripten-core/emsdk.git "$EMSDK"
  case "$(uname -s)" in
    MINGW*|MSYS*|CYGWIN*)
      python "$EMSDK/emsdk.py" install "$EMSDK_VERSION"
      python "$EMSDK/emsdk.py" activate "$EMSDK_VERSION"
      ;;
    *)
      "$EMSDK/emsdk" install "$EMSDK_VERSION"
      "$EMSDK/emsdk" activate "$EMSDK_VERSION"
      ;;
  esac
fi

if [ ! -f "$ROOT/third_party/wgpu-native/lib/libwgpu_native.a" ] &&
   [ ! -f "$ROOT/third_party/wgpu-native/lib/libwgpu_native.dll.a" ] &&
   [ ! -f "$ROOT/third_party/wgpu-native/lib/wgpu_native.lib" ]; then
  echo "== fetching wgpu-native for the native runner"
  "$ROOT/scripts/fetch_wgpu.sh"
fi

. "$ROOT/scripts/cxx.sh"
cmake -S "$ROOT" -B "$ROOT/build/tools" -G Ninja -DCMAKE_BUILD_TYPE=Release "${cxx_flags[@]}" > /dev/null
ninja -C "$ROOT/build/tools" eerecomp vurecomp
echo "== ready"
