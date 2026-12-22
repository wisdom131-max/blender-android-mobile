"""Keep the app in landscape.

The activity declared screenOrientation="user", which follows the device's own
rotation setting. Held upright, that turned the app portrait, and Blender's
editors do not survive a portrait window on a phone: the panels reflow into a
column too narrow to use, which is what made rotation feel broken. Landscape is
already a good fit in both directions, so the app now stays there.

"sensorLandscape" rather than "landscape": sensorLandscape follows the device
between the two landscape orientations, so turning the phone 180 degrees is
seamless, while "landscape" would pin one direction and leave the other one
upside down. Portrait never happens either way.

Orientation and screenSize stay in configChanges, so a turn still resizes the
surface under the activity instead of recreating it: GHOST rebuilds the Vulkan
swapchain from APP_CMD_WINDOW_RESIZED.
"""

import pathlib
import sys

root = pathlib.Path(sys.argv[1])
manifest = root / "build_files/android/apk/app/src/main/AndroidManifest.xml"
activity = root / "build_files/android/apk/app/src/main/java/org/blender/blender/BlenderActivity.java"

if not manifest.exists():
    print("  orientation: AndroidManifest.xml missing")
    raise SystemExit(0)

text = manifest.read_text(encoding="utf-8")
changed = []

# 1. The attribute itself.
if 'android:screenOrientation="sensorLandscape"' in text:
    changed.append("already landscape")
elif 'android:screenOrientation="user"' in text:
    text = text.replace('android:screenOrientation="user"',
                        'android:screenOrientation="sensorLandscape"', 1)
    changed.append("screenOrientation user -> sensorLandscape")
else:
    print("  orientation: screenOrientation anchor missing")

# 2. The comment that explains it, so the file does not claim the old behaviour.
old_note = """             screenOrientation="user" follows the device's own rotation setting,
             so the app turns when the user lets it and stays put when they have
             rotation locked."""
new_note = """             screenOrientation="sensorLandscape" keeps the app in landscape while
             still following the device between the two landscape orientations, so
             turning the phone 180 degrees is seamless and portrait never happens.
             Blender's editors need the width: a portrait window forces the panels
             into a column too narrow to use, which is what made rotation feel
             broken."""
if old_note in text:
    text = text.replace(old_note, new_note, 1)
    changed.append("manifest note")
elif "sensorLandscape\" keeps the app in landscape" in text:
    changed.append("note already updated")

manifest.write_text(text, encoding="utf-8")

# 3. The activity's own note, so it points at the truth too.
if activity.exists():
    src = activity.read_text(encoding="utf-8")
    old = " * and bridges soft-keyboard IME text to native. Orientation follows the\n" \
          " * device: see screenOrientation in the manifest."
    new = " * and bridges soft-keyboard IME text to native. Landscape only: see\n" \
          " * screenOrientation in the manifest."
    if old in src:
        activity.write_text(src.replace(old, new, 1), encoding="utf-8")
        changed.append("activity note")
    elif new in src:
        changed.append("activity note already updated")

print("  orientation: " + (", ".join(changed) if changed else "nothing to do"))
