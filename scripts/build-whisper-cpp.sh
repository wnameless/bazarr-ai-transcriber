#!/usr/bin/env bash
# Build whisper.cpp's whisper-cli for this machine's GPU and put it in ~/.local/bin.
#   scripts/build-whisper-cpp.sh cuda|vulkan|hip|cpu [prefix]
# Needs git, cmake and a C++ compiler, plus the backend's SDK:
#   cuda   NVIDIA CUDA toolkit (nvcc)
#   vulkan Vulkan headers + glslc   (Debian/Ubuntu: libvulkan-dev glslc; Fedora: vulkan-headers vulkan-loader-devel glslc)
#   hip    AMD ROCm (hipcc)
set -euo pipefail
WHISPER_CPP_VERSION=${WHISPER_CPP_VERSION:-v1.9.6}
backend=${1:?usage: build-whisper-cpp.sh cuda|vulkan|hip|cpu [prefix]}
prefix=${2:-$HOME/.local}
src=${XDG_CACHE_HOME:-$HOME/.cache}/bazarr-ai-transcriber/whisper.cpp-$WHISPER_CPP_VERSION

case $backend in
  cuda)   flags=(-DGGML_CUDA=ON);   need=(nvcc) ;;
  vulkan) flags=(-DGGML_VULKAN=ON); need=(glslc) ;;
  hip)    flags=(-DGGML_HIP=ON);    need=(hipcc) ;;
  cpu)    flags=();                 need=() ;;
  *) echo "unknown backend: $backend (cuda|vulkan|hip|cpu)" >&2; exit 2 ;;
esac
missing=()
for t in git cmake c++ "${need[@]}"; do command -v "$t" >/dev/null || missing+=("$t"); done
if [ ${#missing[@]} -gt 0 ]; then
  echo "missing: ${missing[*]} -- install them first (see the header of this script)" >&2; exit 1
fi

if [ ! -d "$src/.git" ]; then
  mkdir -p "$(dirname "$src")"
  git clone --depth 1 --branch "$WHISPER_CPP_VERSION" https://github.com/ggml-org/whisper.cpp.git "$src"
fi
# static build: whisper-cli can be copied anywhere without its shared libraries
# GGML_NATIVE=ON tunes for this CPU (fastest); images built for other machines need OFF (portable)
cmake -S "$src" -B "$src/build-$backend" -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF \
      -DGGML_NATIVE="${GGML_NATIVE:-ON}" \
      -DWHISPER_BUILD_TESTS=OFF -DWHISPER_BUILD_EXAMPLES=ON ${flags[@]+"${flags[@]}"}
cmake --build "$src/build-$backend" --config Release --target whisper-cli -j "$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo 4)"
mkdir -p "$prefix/bin"
install -m 755 "$src/build-$backend/bin/whisper-cli" "$prefix/bin/whisper-cli"
echo "installed $prefix/bin/whisper-cli ($backend, whisper.cpp $WHISPER_CPP_VERSION)"
