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
install_addon mcp_bridge

mkdir -p "$SRC/scripts/startup"
cp "$HERE/blender_android_boot.py" "$SRC/scripts/startup/blender_android_boot.py"
# A complete Mozilla root bundle. Python ships without one and Android 14 moved
# the system roots into the Conscrypt APEX, so the boot script could find no
# certificates at all and every HTTPS request failed to verify.
cp "$HERE/cacert.pem" "$SRC/scripts/startup/cacert.pem"
echo "  CA bundle staged"
echo "  add-on boot script installed (timer, logged, owns autosave)"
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
  /* Computed once per process, then frozen.
   *
   * This value scales BOTH the reported window size and every touch coordinate
   * (ghost_android_scale_input divides by it). It used to be re-read on every call so
   * the add-on could change quality without a rebuild, but changing it mid-session
   * rescaled incoming touches while the interface stayed laid out as drawn, so taps
   * landed on the wrong control: touch A, and B activates. Caching it keeps input and
   * layout in the same space for the whole session; a change applies next launch.
   *
   * Order: environment, then a file the add-on writes, then the system property,
   * then the low-memory default. */
  static const uint32_t divisor = []() -> uint32_t {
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
          const int ok = fscanf(fp, "%d", &v);
          fclose(fp);
          if (ok == 1 && v >= 1 && v <= 4) {
            return uint32_t(v);
          }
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
  }();
  return divisor;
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
       'echo "[apk] sculta sources: $(ls "$REPO_ROOT"/build_files/android/sculta/libsculta*.so 2>/dev/null | wc -l)"\n'
       'for f in "$REPO_ROOT"/build_files/android/sculta/libsculta*.so; do\n'
       '  [ -f "$f" ] && cp -f "$f" "$JNI/" && echo "[apk] staged $(basename "$f")"\n'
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
# Blender 5.3 needs Vulkan on Android: its GL backend refuses anything below
# desktop OpenGL 4.3, which no GLES driver can provide, so flipping to OpenGL
# only moves the failure into GHOST_Context.cc. Keep Vulkan, and instead make
# the app (a) survive a null storage buffer instead of dying on launch and
# (b) report the backend decision to logcat, which a bugreport always captures.
python3 - "$SRC" <<'PYEOF'
import pathlib, sys

root = pathlib.Path(sys.argv[1])
changed = []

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

vk = root / "source/blender/gpu/vulkan/vk_backend.cc"
if vk.exists():
    text = vk.read_text()
    # <android/log.h> is only pulled in when WITH_ADRENOTOOLS is defined, so the
    # logcat calls below need their own guarded include.
    inc_old = "#include <string>\n\n#ifdef WITH_ADRENOTOOLS"
    inc_new = ("#include <string>\n\n"
               "#ifdef __ANDROID__\n"
               "#  include <android/log.h>\n"
               "#endif\n\n"
               "#ifdef WITH_ADRENOTOOLS")
    if inc_old in text and "#ifdef __ANDROID__\n#  include <android/log.h>" not in text:
        text = text.replace(inc_old, inc_new, 1)
        changed.append("android log include")
    # A place to write the reason: logcat inside a bug report is capped to a few
    # thousand lines, so the app's own lines get dropped. The Java side exports
    # BLENDER_ANDROID_DIAG_DIR (the app's external files dir) and we append here.
    diag_anchor = "#ifdef WITH_ADRENOTOOLS\n#  include <adrenotools/driver.h>"
    diag_code = (
        "#ifdef __ANDROID__\n"
        "#  include <android/log.h>\n"
        "#  include <cstdarg>\n"
        "#  include <cstdio>\n"
        "#  include <cstdlib>\n"
        "static void vk_diag(const char *fmt, ...)\n"
        "{\n"
        "  char line[512];\n"
        "  va_list ap;\n"
        "  va_start(ap, fmt);\n"
        "  vsnprintf(line, sizeof(line), fmt, ap);\n"
        "  va_end(ap);\n"
        "  __android_log_print(ANDROID_LOG_ERROR, \"blender\", \"[vk] %s\", line);\n"
        "  const char *dir = getenv(\"BLENDER_ANDROID_DIAG_DIR\");\n"
        "  if (dir != nullptr && dir[0] != '\\0') {\n"
        "    char path[512];\n"
        "    snprintf(path, sizeof(path), \"%s/vkdiag.txt\", dir);\n"
        "    FILE *f = fopen(path, \"a\");\n"
        "    if (f != nullptr) {\n"
        "      fprintf(f, \"%s\\n\", line);\n"
        "      fclose(f);\n"
        "    }\n"
        "  }\n"
        "}\n"
        "#endif\n\n"
    )
    if "static void vk_diag" not in text and diag_anchor in text:
        text = text.replace(diag_anchor, diag_code + diag_anchor, 1)
        changed.append("vk diag writer")

    # Route the existing logcat calls through the writer.
    for old, new in (
        ('__android_log_print(ANDROID_LOG_INFO, "blender", "[vk] using %s",\n                          vk_properties.deviceName);',
         'vk_diag("using %s", vk_properties.deviceName);'),
        ('__android_log_print(ANDROID_LOG_ERROR, "blender", "[vk] %s", ss.str().c_str());',
         'vk_diag("%s", ss.str().c_str());'),
        ('__android_log_print(ANDROID_LOG_ERROR, "blender",\n                      "[vk] no usable device among %u", physical_devices_count);',
         'vk_diag("no usable device among %u", physical_devices_count);'),
    ):
        if old in text:
            text = text.replace(old, new, 1)
            changed.append("vk diag call")

    # Mali has no geometry shaders. Requiring them rejected the only device, left
    # the dummy backend in place, and killed startup in shader warm-up.
    geo_old = "#ifndef __APPLE__\n  /* Features currently not supported by Mesa KosmicKrisp. */"
    geo_new = ("#if !defined(__APPLE__) && !defined(__ANDROID__)\n"
               "  /* Not supported by Mesa KosmicKrisp, and optional on mobile GPUs:\n"
               "   * Mali reports geometryShader false. */")
    if geo_old in text:
        text = text.replace(geo_old, geo_new, 1)
        changed.append("geometry shader relaxed")

    # Never leave the dummy backend in place when a real device exists.
    fb_old = "  /* No device found meeting the minimum requirements. */"
    fb_new = ("#ifdef __ANDROID__\n"
              "  if (physical_devices_count > 0) {\n"
              "    vk_diag(\"accepting first of %u devices despite missing capabilities\",\n"
              "            physical_devices_count);\n"
              "    vkDestroyInstance(vk_instance, nullptr);\n"
              "    return true;\n"
              "  }\n"
              "#endif\n"
              "  /* No device found meeting the minimum requirements. */")
    if fb_old in text and "accepting first of" not in text:
        text = text.replace(fb_old, fb_new, 1)
        changed.append("device fallback")
    # Per-device rejection reason, in logcat.
    old = '    CLOG_WARN(&LOG, "%s", ss.str().c_str());'
    new = ('    CLOG_WARN(&LOG, "%s", ss.str().c_str());\n'
           '#ifdef __ANDROID__\n'
           '    vk_diag("%s", ss.str().c_str());\n'
           '#endif')
    if old in text:
        text = text.replace(old, new, 1)
        changed.append("vk rejection log")
    # Nothing usable at all.
    old2 = "  vkDestroyInstance(vk_instance, nullptr);\n  CLOG_ERROR(&LOG,\n             \"No Vulkan device found that meets the minimum requirements. \""
    new2 = ('#ifdef __ANDROID__\n'
            '  vk_diag("no usable device among %u", physical_devices_count);\n'
            '#endif\n'
            "  vkDestroyInstance(vk_instance, nullptr);\n  CLOG_ERROR(&LOG,\n             \"No Vulkan device found that meets the minimum requirements. \"")
    if old2 in text:
        text = text.replace(old2, new2, 1)
        changed.append("vk no-device log")
    # A device was accepted.
    old3 = "      vkDestroyInstance(vk_instance, nullptr);\n      return true;"
    new3 = ('#ifdef __ANDROID__\n'
            '      vk_diag("using %s", vk_properties.deviceName);\n'
            '#endif\n'
            "      vkDestroyInstance(vk_instance, nullptr);\n      return true;")
    if old3 in text:
        text = text.replace(old3, new3, 1)
        changed.append("vk accept log")

    # Core-promotion: a Vulkan 1.2 device may expose timeline semaphores, buffer device address
    # and separate depth/stencil layouts as core only, without listing the promoted extension.
    # Mobile drivers do this routinely, and the strict extension check then rejected a capable
    # GPU, leaving the dummy backend in place and killing Blender at startup.
    old_caps = (
        "  if (!extensions.contains(VK_KHR_TIMELINE_SEMAPHORE_EXTENSION_NAME)) {\n"
        "    missing_capabilities.append(VK_KHR_TIMELINE_SEMAPHORE_EXTENSION_NAME);\n"
        "  }\n"
        "  if (!extensions.contains(VK_KHR_BUFFER_DEVICE_ADDRESS_EXTENSION_NAME)) {\n"
        "    missing_capabilities.append(VK_KHR_BUFFER_DEVICE_ADDRESS_EXTENSION_NAME);\n"
        "  }\n"
        "  if (!extensions.contains(VK_KHR_SEPARATE_DEPTH_STENCIL_LAYOUTS_EXTENSION_NAME)) {\n"
        "    missing_capabilities.append(VK_KHR_SEPARATE_DEPTH_STENCIL_LAYOUTS_EXTENSION_NAME);\n"
        "  }"
    )
    new_caps = (
        "  VkPhysicalDeviceProperties vk_core_props = {};\n"
        "  vkGetPhysicalDeviceProperties(vk_physical_device, &vk_core_props);\n"
        "  const bool core_1_2 = vk_core_props.apiVersion >= VK_API_VERSION_1_2;\n"
        "  if (!extensions.contains(VK_KHR_TIMELINE_SEMAPHORE_EXTENSION_NAME) && !core_1_2) {\n"
        "    missing_capabilities.append(VK_KHR_TIMELINE_SEMAPHORE_EXTENSION_NAME);\n"
        "  }\n"
        "  if (!extensions.contains(VK_KHR_BUFFER_DEVICE_ADDRESS_EXTENSION_NAME) && !core_1_2) {\n"
        "    missing_capabilities.append(VK_KHR_BUFFER_DEVICE_ADDRESS_EXTENSION_NAME);\n"
        "  }\n"
        "  if (!extensions.contains(VK_KHR_SEPARATE_DEPTH_STENCIL_LAYOUTS_EXTENSION_NAME) && !core_1_2) {\n"
        "    missing_capabilities.append(VK_KHR_SEPARATE_DEPTH_STENCIL_LAYOUTS_EXTENSION_NAME);\n"
        "  }"
    )
    if old_caps in text:
        text = text.replace(old_caps, new_caps, 1)
        changed.append("vulkan core promotion")
    vk.write_text(text)

print("  graphics: " + (", ".join(changed) if changed else "already patched"))
PYEOF


# 8. GHOST Vulkan device selection -------------------------------------------
# GHOST has its own device selection with its own strict checks, separate from the
# GPU backend. It rejected every real mobile GPU twice over: a by-name extension
# check that fails once those extensions are core, and the geometry shader
# requirement Mali cannot meet. When it rejected everything it handed the backend a
# null physical device, which crashes inside libvulkan the first time it is used.
python3 - "$SRC" <<'PYEOF'
import pathlib, sys

ctx = pathlib.Path(sys.argv[1]) / "intern/ghost/intern/GHOST_ContextVK.cc"
if not ctx.exists():
    print("  ghost vk: file missing")
    raise SystemExit(0)

text = ctx.read_text()
changed = []

ext_old = """      if (!device_vk.extensions.is_supported(required_extensions)) {
        continue;
      }"""
ext_new = """#ifdef __ANDROID__
      /* Mobile drivers stop advertising extensions once they are core, so a strict
       * by-name check rejects every real GPU. Swapchain is never core and is the only
       * one the surface needs; the rest are enabled when the driver offers them. */
      if (!device_vk.extensions.is_supported(VK_KHR_SWAPCHAIN_EXTENSION_NAME)) {
        continue;
      }
#else
      if (!device_vk.extensions.is_supported(required_extensions)) {
        continue;
      }
#endif"""
if ext_old in text:
    text = text.replace(ext_old, ext_new, 1)
    changed.append("relaxed extension check")

geo_old = """      if (
#ifndef __APPLE__
          !device_vk.features.features.geometryShader ||
#endif"""
geo_new = """      if (
#if !defined(__APPLE__) && !defined(__ANDROID__)
          !device_vk.features.features.geometryShader ||
#endif"""
if geo_old in text:
    text = text.replace(geo_old, geo_new, 1)
    changed.append("geometry shader relaxed")

fb_old = """    if (fallback_physical_device == VK_NULL_HANDLE) {
      CLOG_ERROR(&LOG, "No suitable Vulkan Device found!");
      return GHOST_kFailure;
    }"""
fb_new = """    if (fallback_physical_device == VK_NULL_HANDLE) {
#ifdef __ANDROID__
      /* Never hand the caller a null handle: that crashes inside libvulkan the moment
       * the backend asks the device anything. Take the first enumerated device. */
      if (device_count > 0) {
        vk_physical_device = physical_devices[0];
        CLOG_WARN(&LOG, "No Vulkan device met every requirement, using the first one.");
        return GHOST_kSuccess;
      }
#endif
      CLOG_ERROR(&LOG, "No suitable Vulkan Device found!");
      return GHOST_kFailure;
    }"""
if fb_old in text:
    text = text.replace(fb_old, fb_new, 1)
    changed.append("null-handle fallback")

ctx.write_text(text)
print("  ghost vk: " + (", ".join(changed) if changed else "already patched"))
PYEOF


# 9. stable signing key -------------------------------------------------------
# The keystore lived in $BUILD_BASE, which is recreated on every run, so every
# build was signed with a brand new key. Android refuses to update an installed app
# whose signature changed, so "update" always failed with "App not installed".
python3 - "$SRC" <<'PYEOF'
import pathlib, sys

pkg = pathlib.Path(sys.argv[1]) / "build_files/android/apk/package.sh"
if not pkg.exists():
    print("  signing: package.sh missing")
    raise SystemExit(0)

text = pkg.read_text()
old = 'KS="$BUILD_BASE/android-debug.keystore"  # persistent: stable signature across runs'
new = ('KS="${BLENDER_ANDROID_KEYSTORE:-$BUILD_BASE/android-debug.keystore}"'
       '  # committed key: stable signature across runs')
if old in text:
    pkg.write_text(text.replace(old, new, 1))
    print("  signing: committed keystore honoured")
elif "BLENDER_ANDROID_KEYSTORE" in text:
    print("  signing: already patched")
else:
    print("  signing: anchor missing")
PYEOF


# 10. ccache ----------------------------------------------------------------
# Every run recompiled all ~7,300 objects because the build tree lives in the
# workspace. ccache keys on the preprocessed source, so a run that only changes a
# handful of files reuses almost everything and turns 75 minutes into minutes.
python3 - "$SRC" <<'PYEOF'
import pathlib, sys

p = pathlib.Path(sys.argv[1]) / "build_files/android/build_apk.sh"
if not p.exists():
    print("  ccache: build_apk.sh missing")
    raise SystemExit(0)

text = p.read_text()
changed = []

anchor = 'cd "$REPO_ROOT"'
setup = ('cd "$REPO_ROOT"\n\n'
         '# Reuse compiled objects between CI runs when ccache is installed.\n'
         'CCACHE_LAUNCHER=""\n'
         'if command -v ccache >/dev/null 2>&1; then\n'
         '  CCACHE_LAUNCHER="-DCMAKE_C_COMPILER_LAUNCHER=ccache -DCMAKE_CXX_COMPILER_LAUNCHER=ccache"\n'
         'fi')
if "CCACHE_LAUNCHER" not in text and anchor in text:
    text = text.replace(anchor, setup, 1)
    changed.append("launcher setup")

host_old = 'cmake -S . -B "$HOST" -G Ninja -C "$FEATURES" -DWITH_CROSSCOMPILED_TOOLS=OFF \\'
host_new = 'cmake -S . -B "$HOST" -G Ninja -C "$FEATURES" -DWITH_CROSSCOMPILED_TOOLS=OFF $CCACHE_LAUNCHER \\'
if host_old in text:
    text = text.replace(host_old, host_new, 1)
    changed.append("host build")

tgt_old = '  -DBLENDER_ANDROID_CONFIG="$CONFIG"'
tgt_new = '  -DBLENDER_ANDROID_CONFIG="$CONFIG" $CCACHE_LAUNCHER'
if tgt_old in text:
    text = text.replace(tgt_old, tgt_new, 1)
    changed.append("target build")

p.write_text(text)
print("  ccache: " + (", ".join(changed) if changed else "already patched"))
PYEOF


# 11. phone ergonomics: rotation, interface size, session autosave -------------
python3 - "$SRC" <<'PYEOF'
import pathlib, sys

root = pathlib.Path(sys.argv[1])
changed = []

# --- rotation: locked to landscape, in one place only -------------------------
# This block used to rewrite screenOrientation to "fullSensor" here. That is what let
# the app rotate to portrait: ci/patch-orientation.py runs later, still looked for the
# literal value "user", found nothing because of this rewrite, printed "anchor
# missing" and carried on, and the build stayed green with fullSensor in the APK.
# Orientation is now set only by ci/patch-orientation.py, which normalises whatever
# value is present and then verifies the manifest on disk before the build continues.

# --- interface size + autosave ------------------------------------------------
# The add-on was installed into the Blender tree by step 3; patch that copy.
touch = root / "scripts/addons/touch_ui/__init__.py"
if touch.exists():
    text = touch.read_text()

    text = text.replace("DEFAULT_UI_SCALE = 1.15", "DEFAULT_UI_SCALE = 0.85", 1)
    text = text.replace("DEFAULT_BUTTON_SCALE = 1.55   # layout.scale_y, so ~1.5x a normal button height",
                        "DEFAULT_BUTTON_SCALE = 1.25   # layout.scale_y: bigger than a desktop row, not double", 1)

    if "_android_autosave_tick" not in text and "TOUCH_OT_region_toggle" not in text:
        text += """

# --- session persistence ------------------------------------------------------
# Android kills the app without letting Blender save on exit, so a session that
# was never saved vanished. A timer writes a copy every minute and the next launch
# picks it up, which is what makes "my changes were still there" true.

_AUTOSAVE_SECONDS = 60
_restore_done = False


def _autosave_dir():
    import os
    return os.path.join(os.path.expanduser("~"), "autosave")


def _android_autosave_tick():
    import os
    try:
        folder = _autosave_dir()
        os.makedirs(folder, exist_ok=True)
        target = bpy.data.filepath or os.path.join(folder, "session.blend")
        if bpy.data.is_dirty:
            bpy.ops.wm.save_as_mainfile(filepath=target, copy=True, check_existing=False)
        bpy.ops.wm.save_userpref()
    except Exception:
        pass
    return _AUTOSAVE_SECONDS


def _android_startup_tick():
    # Apply the interface size once, then reopen the last session.
    global _restore_done
    # preferences.system.ui_scale is read-only in 5.x, so this write used to raise and
    # was swallowed. _set_ui_scale picks the writable preference.
    try:
        _set_ui_scale(DEFAULT_UI_SCALE)
    except Exception:
        pass
    if not _restore_done:
        _restore_done = True
        try:
            import os
            path = os.path.join(_autosave_dir(), "session.blend")
            if os.path.exists(path) and not bpy.data.filepath:
                bpy.ops.wm.open_mainfile(filepath=path)
        except Exception:
            pass
    return None
"""
    if "bpy.app.timers.register(_android_autosave_tick" not in text:
        text = text.replace(
            """def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.utils.register_class(TOUCH_AP_preferences)""",
            """def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.utils.register_class(TOUCH_AP_preferences)
    try:
        bpy.app.timers.register(_android_startup_tick, first_interval=3.0)
        bpy.app.timers.register(_android_autosave_tick, first_interval=60.0, persistent=True)
    except Exception:
        pass""", 1)

    # --- a way out of a maximised panel -------------------------------------
    # Dragging an area border to the screen edge maximises that area. With gesture
    # navigation the edge swipe belongs to the system, so dragging it back is not
    # possible and the layout looks stuck. One button restores it.
    if "TOUCH_OT_restore_layout" not in text:
        op = """
class TOUCH_OT_restore_layout(bpy.types.Operator):
    bl_idname = "touch.restore_layout"
    bl_label = "Fix layout"
    bl_description = "Undo a panel that snapped to full screen"

    def execute(self, context):
        screen = getattr(context, "screen", None)
        if screen is None or len(screen.areas) != 1:
            self.report({"INFO"}, "Layout is already normal")
            return {"CANCELLED"}
        try:
            bpy.ops.screen.screen_full_area(use_hide_panels=False)
        except Exception as exc:
            self.report({"WARNING"}, f"could not restore: {exc}")
            return {"CANCELLED"}
        self.report({"INFO"}, "Layout restored")
        return {"FINISHED"}


"""
        text = text.replace("classes = (", op + "classes = (", 1)
        text = text.replace("    TOUCH_PT_panel,\n)", "    TOUCH_PT_panel,\n    TOUCH_OT_restore_layout,\n)", 1)
        text = text.replace('        col.operator("ed.redo", text="Redo", icon=\'REDO\')',
                            '        col.operator("ed.redo", text="Redo", icon=\'REDO\')\n'
                            '        col.operator("touch.restore_layout", text="Fix layout", icon=\'WINDOW\')', 1)
        changed.append("layout restore button")

    touch.write_text(text)
    changed.append("interface size and autosave")

print("  ergonomics: " + (", ".join(changed) if changed else "already patched"))
PYEOF


# 12. Prisma3D navigation + wake lock permission ------------------------------
python3 - "$SRC" <<'PYEOF'
import pathlib, sys

root = pathlib.Path(sys.argv[1])
changed = []

# --- permission for the wake lock --------------------------------------------
manifest = root / "build_files/android/apk/app/src/main/AndroidManifest.xml"
if manifest.exists():
    text = manifest.read_text()
    if "android.permission.WAKE_LOCK" not in text:
        anchor = '<uses-permission android:name="android.permission.ACCESS_NETWORK_STATE" />'
        if anchor in text:
            text = text.replace(
                anchor,
                anchor + '\n    <uses-permission android:name="android.permission.WAKE_LOCK" />'
                + '\n    <uses-permission android:name="android.permission.CHANGE_WIFI_STATE" />'
                + '\n    <uses-permission android:name="android.permission.ACCESS_WIFI_STATE" />',
                1)
            manifest.write_text(text)
            changed.append("wake lock permission")

# --- Prisma3D gesture model ---------------------------------------------------
touch = root / "scripts/addons/touch_ui/__init__.py"
if touch.exists():
    text = touch.read_text()

    nav_fn = """
def _apply_prisma_navigation():
    # Tap selects, drag orbits: the Prisma3D model, applied to the viewport only.
    #
    # Blender binds selection to a press, so a drag that starts on a menu row also
    # selects it. Moving selection to CLICK and orbit to CLICK_DRAG means a finger
    # that travels is navigating, and only a tap picks something.
    try:
        kc = bpy.context.window_manager.keyconfigs.active
        km = kc.keymaps.get("3D View")
        if km is None:
            return
        for item in km.keymap_items:
            if item.type != 'LEFTMOUSE':
                continue
            if item.any or item.ctrl or item.shift or item.alt or item.oskey:
                continue
            if item.idname in {"view3d.select", "view3d.select_box"}:
                try:
                    item.value = 'CLICK'
                except Exception:
                    pass
        if not any(i.idname == "view3d.rotate" and i.type == 'LEFTMOUSE'
                   for i in km.keymap_items):
            try:
                km.keymap_items.new("view3d.rotate", 'LEFTMOUSE', 'CLICK_DRAG')
            except Exception:
                pass
    except Exception:
        pass


"""
    if "_apply_prisma_navigation" not in text:
        text = text.replace("def _android_startup_tick():", nav_fn + "def _android_startup_tick():", 1)
        text = text.replace(
            "    if not _restore_done:",
            "    try:\n"
            "        prefs = bpy.context.preferences.addons[__package__].preferences\n"
            "        if prefs.prisma_navigation:\n"
            "            _apply_prisma_navigation()\n"
            "    except Exception:\n"
            "        pass\n"
            "    if not _restore_done:", 1)
        text = text.replace(
            '    auto_hide_headers: BoolProperty(name="Auto-hide headers", default=True)',
            '    auto_hide_headers: BoolProperty(name="Auto-hide headers", default=True)\n'
            '    prisma_navigation: BoolProperty(name="Prisma3D navigation", default=True,\n'
            '                                    description="Tap selects, drag orbits the view")', 1)
        text = text.replace(
            '        col.prop(self, "auto_hide_headers")',
            '        col.prop(self, "auto_hide_headers")\n'
            '        col.prop(self, "prisma_navigation")', 1)
        changed.append("Prisma3D navigation")
    touch.write_text(text)

print("  nav: " + (", ".join(changed) if changed else "already patched"))
PYEOF

# Guard the draw-debug storage buffer. Startup called DebugDraw::reset() from
# GPU_context_create() before the buffer existed and dereferenced null, which is the
# SIGSEGV in the phone's bug report. Must run before the build, order among the other
# patchers does not matter.
python3 "$HERE/patch-draw-debug.py" "$SRC"

# One-finger orbit lives in the Android touch layer, so it is decided from the
# finger count and never competes with the two and three finger gestures.
python3 "$HERE/patch-touch-orbit.py" "$SRC"

# Landscape only: a portrait window reflows every panel into an unusable column.
python3 "$HERE/patch-orientation.py" "$SRC"
# Install Light reported "Unable to copy '': Is a directory" when the file browser
# sat on a folder; this skips entries that are not real files.
python3 "$HERE/patch-studiolight.py" "$SRC"

# Prisma3D navigation, scroll gesture and the render wake service. Runs last so the
# add-on it edits already carries the earlier patches.
python3 "$HERE/patch-navigation.py" "$SRC"

echo "integration applied to $SRC"
