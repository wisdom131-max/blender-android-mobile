#!/usr/bin/env bash
# Fold the sculta integration into a Blender-for-Android source tree.
#
# Everything here is a source-tree edit, so the upstream fork stays untouched
# and the patch is reviewable in one file.
#
#   1. allow the "fullfast" profile name in build_apk.sh
#   2. add android_features_fullfast.cmake  (full, minus OSL/LLVM)
#   3. install the Sculta Bridge add-on and auto-enable it at startup
#   4. copy libsculta.so / libsculta_mcp.so into the APK's native lib dir
set -euo pipefail

SRC="${1:?usage: apply-integration.sh <blender-source-root>}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
[ -d "$SRC/build_files/android" ] || { echo "not a blender-android tree: $SRC" >&2; exit 1; }

# 1. profile name
python3 - "$SRC" <<'PY'
import pathlib, sys
p = pathlib.Path(sys.argv[1]) / "build_files/android/build_apk.sh"
s = p.read_text()
old = 'case "$CONFIG" in lite|full)'
new = 'case "$CONFIG" in lite|full|fullfast)'
if old in s:
    p.write_text(s.replace(old, new, 1))
    print("build_apk.sh: fullfast accepted")
elif new in s:
    print("build_apk.sh: already patched")
else:
    raise SystemExit("build_apk.sh: profile guard not found, patch manually")
PY

# 2. profile: full minus LLVM. android_features_common.cmake already sets
#    WITH_CYCLES_OSL OFF, and LLVM exists only to serve OSL.
cat > "$SRC/build_files/android/android_features_fullfast.cmake" <<'CMAKE'
# Full feature set without OSL/LLVM: OSL is already OFF in android_features_common.cmake
# and LLVM only serves OSL, so it costs 19 GB and an hour for nothing.
include(${CMAKE_CURRENT_LIST_DIR}/android_features_full.cmake)
set(WITH_LLVM OFF CACHE BOOL "" FORCE)
CMAKE
echo "profile: android_features_fullfast.cmake written"

# 3. add-on + autoload
mkdir -p "$SRC/scripts/addons/sculta_bridge" "$SRC/scripts/startup"
cp "$HERE/sculta_bridge_init.py" "$SRC/scripts/addons/sculta_bridge/__init__.py"
cat > "$SRC/scripts/startup/sculta_bridge_boot.py" <<'PY'
# Auto-enable the Sculta Bridge add-on so the sidebar panel exists on first launch.
import addon_utils

try:
    addon_utils.enable("sculta_bridge", default_set=True)
except Exception:  # never let a bridge failure block Blender startup
    pass
PY
echo "addon: sculta_bridge installed and auto-enabled"

# 4. package the engine next to libblender.so
python3 - "$SRC" <<'PY'
import pathlib, sys
p = pathlib.Path(sys.argv[1]) / "build_files/android/apk/package.sh"
s = p.read_text()
anchor = 'cp "$ANDROID_SYSROOT/usr/lib/aarch64-linux-android/libc++_shared.so" "$JNI/"'
block = (
    '\n# sculta engine: Android only allows exec from the native library dir.\n'
    'for f in "$REPO_ROOT"/build_files/android/sculta/lib*.so; do\n'
    '  [ -f "$f" ] && cp "$f" "$JNI/"\n'
    'done\n'
)
if "libsculta" in s:
    print("package.sh: already patched")
elif anchor in s:
    p.write_text(s.replace(anchor, anchor + block, 1))
    print("package.sh: sculta libs staged into the APK")
else:
    raise SystemExit("package.sh: anchor not found, patch manually")
PY

echo "--- integration applied to $SRC"
grep -n "fullfast" "$SRC/build_files/android/build_apk.sh" | head -2
ls -l "$SRC/scripts/addons/sculta_bridge/" "$SRC/build_files/android/sculta/" 2>/dev/null || true
