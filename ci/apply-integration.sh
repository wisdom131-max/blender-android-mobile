#!/usr/bin/env bash
# Apply this repo's integration to a fresh Blender Android source checkout.
#
#   1. allow the fullfast profile in build_apk.sh
#   2. write android_features_fullfast.cmake = full minus LLVM (OSL is already off)
#   3. install the add-ons (sculta bridge, perf governor, motion pack) + autoload
#   4. let the render divisor come from env/file so quality is switchable at runtime
#   5. stage the sculta engine into the APK's native library folder
set -euo pipefail

SRC="${1:?usage: apply-integration.sh <blender-source-root>}"
HERE="$(cd "$(dirname "$0")" && pwd)"

# 1. profile guard -----------------------------------------------------------
python3 - "$SRC" <<'PY'
import pathlib, sys
p = pathlib.Path(sys.argv[1]) / "build_files/android/build_apk.sh"
s = p.read_text()
s = s.replace('case "$CONFIG" in lite|full)', 'case "$CONFIG" in lite|full|fullfast)')
p.write_text(s)
print("profile guard:", "fullfast" in s)
PY

# 2. fullfast profile --------------------------------------------------------
cat > "$SRC/build_files/android/android_features_fullfast.cmake" <<'CMAKE'
include(${CMAKE_CURRENT_LIST_DIR}/android_features_full.cmake)
# android_features_common.cmake already sets WITH_CYCLES_OSL OFF, and LLVM exists
# only to serve OSL. Turning it off removes 19 GB and 60 minutes of build time
# without removing a single feature that can be reached.
set(WITH_LLVM OFF CACHE BOOL "" FORCE)
CMAKE

# 3. add-ons -----------------------------------------------------------------
mkdir -p "$SRC/scripts/addons/sculta_bridge" \
         "$SRC/scripts/addons/perf_governor" \
         "$SRC/scripts/addons/ae_pack" \
         "$SRC/scripts/startup"
cp "$HERE/sculta_bridge_init.py" "$SRC/scripts/addons/sculta_bridge/__init__.py"
cp "$HERE/perf_governor_init.py" "$SRC/scripts/addons/perf_governor/__init__.py"
cp "$HERE/ae_pack_init.py"      "$SRC/scripts/addons/ae_pack/__init__.py"

cat > "$SRC/scripts/startup/mobile_boot.py" <<'PY'
"""Enable the mobile add-ons on first launch so nothing hides in preferences."""
import addon_utils

for name in ("sculta_bridge", "perf_governor", "ae_pack"):
    try:
        addon_utils.enable(name, default_set=True)
    except Exception:
        pass
PY

# 4. runtime-switchable render divisor ---------------------------------------
python3 - "$SRC" <<'PY'
import pathlib, re, sys
p = pathlib.Path(sys.argv[1]) / "intern/ghost/intern/GHOST_AndroidMemoryTier.hh"
if not p.exists():
    print("divisor patch: file missing, skipped")
    raise SystemExit(0)
s = p.read_text()
new = '''inline uint32_t GHOST_android_render_scale_divisor()
{
  /* Read fresh each call so a toggle takes effect without a rebuild. Order:
   * env var, then $HOME/.config/blender/renderdiv written by the perf add-on,
   * then the android property, then the low-memory default. */
  const char *env = getenv("BLENDER_ANDROID_RENDERDIV");
  if (env && env[0] != '\\0') {
    const int v = atoi(env);
    if (v >= 1 && v <= 4) {
      return uint32_t(v);
    }
  }
  const char *home = getenv("HOME");
  if (home && home[0] != '\\0') {
    char path[512];
    snprintf(path, sizeof(path), "%s/.config/blender/renderdiv", home);
    FILE *fp = fopen(path, "r");
    if (fp) {
      int v = 0;
      if (fscanf(fp, "%d", &v) == 1 && v >= 1 && v <= 4) {
        fclose(fp);
        return uint32_t(v);
      }
      fclose(fp);
    }
  }
  char value[PROP_VALUE_MAX] = {};
  if (__system_property_get("debug.blender.renderdiv", value) > 0 && value[0] != '\\0') {
    const int v = atoi(value);
    if (v >= 1 && v <= 4) {
      return uint32_t(v);
    }
  }
  return GHOST_android_is_low_memory_device() ? 2 : 1;
}'''
pattern = re.compile(r"inline uint32_t GHOST_android_render_scale_divisor\(\)\s*\{.*?\n\}", re.S)
if pattern.search(s):
    s = pattern.sub(new, s, count=1)
    p.write_text(s)
    print("divisor patch: applied")
else:
    print("divisor patch: signature not found, skipped")
PY

# 5. stage the engine into the APK ------------------------------------------
python3 - "$SRC" <<'PY'
import pathlib, sys
p = pathlib.Path(sys.argv[1]) / "build_files/android/apk/package.sh"
s = p.read_text()
anchor = 'cp "$ANDROID_SYSROOT/usr/lib/aarch64-linux-android/libc++_shared.so" "$JNI/"'
add = ('\n# sculta engine: Android only executes binaries from the native lib dir.\n'
       'for f in "$REPO_ROOT"/build_files/android/sculta/lib*.so; do\n'
       '  [ -f "$f" ] && cp "$f" "$JNI/"\n'
       'done')
if "libsculta" not in s and anchor in s:
    s = s.replace(anchor, anchor + add, 1)
    p.write_text(s)
    print("engine staging: patched")
else:
    print("engine staging: already present or anchor missing")
PY

echo "integration applied to $SRC"
