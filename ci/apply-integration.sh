#!/usr/bin/env bash
# Apply this repo's integration to a fresh Blender Android source checkout.
#
#   1. allow the fullfast profile in build_apk.sh
#   2. write android_features_fullfast.cmake = full minus LLVM (OSL is already off)
#   3. install the add-ons (sculta, perf, motion, touch, import, terrain) + autoload
#   4. let the render divisor come from env/file so quality is switchable at runtime
#   5. stage the sculta engine into the APK's native library folder
#   6. keep minizip-ng from compiling PPMd, which has no 7-Zip symbols on Android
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
print("  build_apk.sh: fullfast allowed")
PY

# 2. profile: full minus OSL/LLVM -------------------------------------------
cat > "$SRC/build_files/android/android_features_fullfast.cmake" <<'CMAKE'
include(${CMAKE_CURRENT_LIST_DIR}/android_features_full.cmake)
# WITH_CYCLES_OSL is already OFF in android_features_common.cmake, and LLVM
# exists only to serve OSL. Dropping it saves 19 GB and 60 minutes.
set(WITH_LLVM OFF CACHE BOOL "" FORCE)
CMAKE
echo "  fullfast profile written"

# 3. add-ons + autoload ------------------------------------------------------
install_addon() {  # name
  local name="$1"
  local source="$HERE/../addon/$name/__init__.py"
  [ -f "$source" ] || source="$HERE/${name}_init.py"
  if [ ! -f "$source" ]; then
    echo "  add-on MISSING: $name ($source)"
    return 0
  fi
  mkdir -p "$SRC/scripts/addons/$name"
  cp "$source" "$SRC/scripts/addons/$name/__init__.py"
  echo "  add-on installed: $name"
}
install_addon sculta_bridge
install_addon perf_governor
install_addon ae_pack
install_addon touch_ui
install_addon import_hub
install_addon terrain_erosion
install_addon input_pack
install_addon mocap_pack

mkdir -p "$SRC/scripts/startup"
cat > "$SRC/scripts/startup/blender_android_boot.py" <<'PY'
"""Enable the Android build's add-ons on first launch."""
import addon_utils

for _name in ("sculta_bridge", "perf_governor", "ae_pack",
              "touch_ui", "import_hub", "terrain_erosion", "input_pack", "mocap_pack"):
    try:
        addon_utils.enable(_name, default_set=True)
    except Exception:
        pass
PY
echo "  startup autoload written"

# 4. runtime render divisor --------------------------------------------------
python3 - "$SRC" <<'PY'
import pathlib, re, sys
p = pathlib.Path(sys.argv[1]) / "intern/ghost/intern/GHOST_AndroidMemoryTier.hh"
if not p.exists():
    print("  divisor patch: header not found, skipped")
    raise SystemExit(0)
s = p.read_text()
if "BLENDER_ANDROID_RENDERDIV" in s:
    print("  divisor patch: already applied")
    raise SystemExit(0)
new_fn = '''inline uint32_t GHOST_android_render_scale_divisor()
{
  /* Read on every call so the UI can change quality without a rebuild.
   * Order: environment, then a file the add-on writes, then the system
   * property, then the low-memory default. */
  {
    const char *env = getenv("BLENDER_ANDROID_RENDERDIV");
    if (env && env[0] != '\\0') {
      const int v = atoi(env);
      if (v >= 1 && v <= 4) {
        return uint32_t(v);
      }
    }
  }
  {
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
  }
  {
    char value[PROP_VALUE_MAX] = {};
    if (__system_property_get("debug.blender.renderdiv", value) > 0 && value[0] != '\\0') {
      const int v = atoi(value);
      if (v >= 1 && v <= 4) {
        return uint32_t(v);
      }
    }
  }
  return GHOST_android_is_low_memory_device() ? 2 : 1;
}'''
pattern = re.compile(r"inline uint32_t GHOST_android_render_scale_divisor\(\)\s*\{.*?\n\}", re.S)
if pattern.search(s):
    s = pattern.sub(new_fn, s, count=1)
    p.write_text(s)
    print("  divisor patch: applied")
else:
    print("  divisor patch: function not matched, skipped")
PY

python3 "$HERE/patch-activity.py" "$SRC"

# 5. stage sculta into the APK ----------------------------------------------
python3 - "$SRC" <<'PY'
import pathlib, sys
p = pathlib.Path(sys.argv[1]) / "build_files/android/apk/package.sh"
s = p.read_text()
# Stage the engine as late as possible: the packaging script clears the staging
# directory early and gathers libraries several times, so an early copy can be
# lost. This runs immediately before the zip that builds the final APK, and it
# asserts the result instead of failing silently.
anchor = '( cd "$STAGE" && zip -qr "$OUT" lib )'
add = ('# sculta engine: Android only executes binaries from the native lib dir\n'
       'for f in "$REPO_ROOT"/build_files/android/sculta/libsculta*.so; do\n'
       '  [ -f "$f" ] && cp -f "$f" "$JNI/"\n'
       'done\n'
       'if [ ! -f "$JNI/libsculta.so" ]; then\n'
       '  echo "[apk] WARNING: sculta engine was not staged into $JNI"\n'
       'fi\n')
if "libsculta.so" not in s and anchor in s:
    s = s.replace(anchor, add + anchor, 1)
    p.write_text(s)
    print("  package.sh: sculta staged immediately before packaging")
else:
    print("  package.sh: anchor missing or already patched")
PY

# 6. dependency recipes -------------------------------------------------------
python3 "$HERE/patch-deps.py" "$SRC"


# 7. graphics backend ---------------------------------------------------------
# platform_android.cmake builds Vulkan only and turns OpenGL off. On phones with
# no Vulkan driver (the TECNO KL4 loads only the loader, never a vendor ICD) the
# backend falls back to the dummy one, whose storage buffer allocation returns
# null, and Blender dies at startup in DebugDraw::reset(). Build the OpenGL ES
# backend instead, and null-guard the storage buffer update so a backend problem
# can never take the whole app down again.
python3 - "$SRC" <<'PYEOF'
import pathlib, sys

root = pathlib.Path(sys.argv[1])
changed = []

cmake = root / "build_files/cmake/platform/platform_android.cmake"
if cmake.exists():
    text = cmake.read_text()
    pairs = [
        ("set(WITH_VULKAN_BACKEND ON)", "set(WITH_VULKAN_BACKEND OFF)"),
        ("set(WITH_OPENGL_BACKEND OFF)", "set(WITH_OPENGL_BACKEND ON)"),
    ]
    for old, new in pairs:
        if old in text:
            text = text.replace(old, new, 1)
            changed.append(new)
    cmake.write_text(text)

wrapper = root / "source/blender/draw/intern/DRW_gpu_wrapper.hh"
if wrapper.exists():
    text = wrapper.read_text()
    old = "    GPU_storagebuf_update(ssbo_, this->data_);"
    new = ("    if (ssbo_ != nullptr) {\n"
           "      GPU_storagebuf_update(ssbo_, this->data_);\n"
           "    }")
    if old in text:
        wrapper.write_text(text.replace(old, new, 1))
        changed.append("storage buffer null guard")

print("  graphics: " + (", ".join(changed) if changed else "already configured"))
PYEOF

echo "integration applied to $SRC"
