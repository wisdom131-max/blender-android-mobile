#!/usr/bin/env bash
# Cross-compile the sculta engine (CLI + MCP server) for Android arm64 and drop
# the binaries where the APK packaging step expects them.
#
# Android refuses to exec a binary from the app's data directory, but it does
# allow exec from the native library directory. Hence libsculta.so.
set -euo pipefail

SCULTA_SRC="${1:?usage: build-sculta-android.sh <sculta-checkout> <output-dir>}"
OUT_DIR="${2:?usage: build-sculta-android.sh <sculta-checkout> <output-dir>}"
# The script cd's into the sculta checkout below, so a relative output dir would
# land inside that checkout instead of the Blender tree. Pin it to the caller's
# working directory first.
case "$OUT_DIR" in
  /*) ;;
  *) OUT_DIR="$PWD/$OUT_DIR" ;;
esac

API="${ANDROID_API:-31}"
NDK="${ANDROID_NDK_HOME:-${ANDROID_HOME:?ANDROID_HOME unset}/ndk/${ANDROID_NDK_VERSION:?ANDROID_NDK_VERSION unset}}"
TOOLCHAIN="$NDK/toolchains/llvm/prebuilt/linux-x86_64"
CLANG="$TOOLCHAIN/bin/aarch64-linux-android${API}-clang"

[ -x "$CLANG" ] || { echo "no NDK clang at $CLANG" >&2; exit 1; }

export CARGO_TARGET_AARCH64_LINUX_ANDROID_LINKER="$CLANG"
export CC_aarch64_linux_android="$CLANG"
export CXX_aarch64_linux_android="${CLANG}++"
export AR_aarch64_linux_android="$TOOLCHAIN/bin/llvm-ar"
export RANLIB_aarch64_linux_android="$TOOLCHAIN/bin/llvm-ranlib"

rustup target add aarch64-linux-android >/dev/null 2>&1 || true

cd "$SCULTA_SRC"
cargo build --release --target aarch64-linux-android -p sculta-cli -p sculta-mcp

mkdir -p "$OUT_DIR"
install -m 0755 target/aarch64-linux-android/release/sculta "$OUT_DIR/libsculta.so"
install -m 0755 target/aarch64-linux-android/release/sculta-mcp "$OUT_DIR/libsculta_mcp.so"

file "$OUT_DIR"/libsculta*.so
ls -lh "$OUT_DIR"/libsculta*.so
"$TOOLCHAIN/bin/llvm-strip" "$OUT_DIR"/libsculta.so "$OUT_DIR"/libsculta_mcp.so || true
ls -lh "$OUT_DIR"/libsculta*.so
