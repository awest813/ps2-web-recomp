#!/bin/sh
# Downloads the wgpu-native release matching this machine into third_party/wgpu-native.
set -e
version=${1:-v29.0.1.1}
here=$(cd "$(dirname "$0")/.." && pwd)
target="$here/third_party/wgpu-native"
mkdir -p "$target"
os=$(uname -s)
arch=$(uname -m)
case "$os" in
  Darwin) os_name=macos ;;
  Linux) os_name=linux ;;
  MINGW*|MSYS*|CYGWIN*) os_name=windows ;;
  *) echo "fetch_wgpu: unknown operating system $os" >&2; exit 1 ;;
esac
case "$arch" in
  arm64|aarch64) arch_name=aarch64 ;;
  x86_64|amd64) arch_name=x86_64 ;;
  i686|i386) arch_name=i686 ;;
  *) echo "fetch_wgpu: unknown architecture $arch" >&2; exit 1 ;;
esac
flavour=""
if [ "$os_name" = windows ]; then
  # MSYS2 and LLVM-MinGW link the GNU ABI build; clang-cl and MSVC need the MSVC one.
  case "${MSYSTEM:-}" in
    CLANG64|CLANGARM64|MINGW64|MINGW32|UCRT64) flavour="-gnu" ;;
    *) flavour="-msvc" ;;
  esac
fi
url="https://github.com/gfx-rs/wgpu-native/releases/download/$version/wgpu-$os_name-$arch_name$flavour-release.zip"
echo "fetch_wgpu: $url"
curl -fL -o "$target/wgpu.zip" "$url"
unzip -o -q "$target/wgpu.zip" -d "$target"
rm "$target/wgpu.zip"
echo "wgpu-native $version in $target"
