"""Keep the app in landscape, and prove it.

History of this bug, so it does not come back a third time: the activity first
declared screenOrientation="user", which follows the device's rotation setting and
turned the app portrait when the phone was held upright. An earlier patch rewrote
that to "fullSensor" (follow the sensor in every direction), and this script, which
ran later, still looked for the literal string "user". It found nothing, printed
"screenOrientation anchor missing", and carried on. The build stayed green, the APK
shipped with fullSensor, and the app kept rotating to portrait. Nothing failed, so
nothing was noticed.

So this version does not depend on one exact value: it normalises whatever the
manifest says to sensorLandscape, inserts the attribute if it is absent, and then
re-reads the file and refuses to let the build continue if the result is not
landscape. A silent regression is not possible any more.

"sensorLandscape" rather than "landscape": sensorLandscape follows the device
between the two landscape orientations, so turning the phone 180 degrees is
seamless, while "landscape" would pin one direction and leave the other upside down.
Portrait never happens either way.

Orientation and screenSize stay in configChanges, so a turn still resizes the surface
under the activity instead of recreating it: GHOST rebuilds the Vulkan swapchain from
APP_CMD_WINDOW_RESIZED.
"""

import pathlib
import re
import sys

WANTED = 'android:screenOrientation="sensorLandscape"'

root = pathlib.Path(sys.argv[1])
manifest = root / "build_files/android/apk/app/src/main/AndroidManifest.xml"
activity = root / "build_files/android/apk/app/src/main/java/org/blender/blender/BlenderActivity.java"

if not manifest.exists():
    print("  orientation: AndroidManifest.xml missing")
    raise SystemExit(1)

text = manifest.read_text(encoding="utf-8")
changed = []

# 1. Normalise whatever value is there. Any orientation the manifest can hold is
#    wrong for this app, so there is no anchor to match and nothing to miss.
text, replaced = re.subn(r'android:screenOrientation="[A-Za-z]+"', WANTED, text, count=1)
if replaced:
    changed.append("screenOrientation -> sensorLandscape")
elif WANTED in text:
    changed.append("already landscape")
else:
    # No attribute at all: put it on the activity tag, which is where Android reads it.
    text, inserted = re.subn(r"(<activity\b)", r"\1\n            " + WANTED, text, count=1)
    if inserted:
        changed.append("screenOrientation inserted")
    else:
        print("  orientation: no <activity> tag in the manifest, cannot set landscape")
        raise SystemExit(1)

# 2. Keep the comment honest, so the file stops claiming the old behaviour.
text = re.sub(
    r"screenOrientation=\"user\" follows the device's own rotation setting,\s*\n"
    r"\s*so the app turns when the user lets it and stays put when they have\s*\n"
    r"\s*rotation locked\.",
    "screenOrientation=\"sensorLandscape\" keeps the app in landscape while still\n"
    "             following the device between the two landscape orientations, so turning\n"
    "             the phone 180 degrees is seamless and portrait never happens.",
    text,
    count=1,
)

manifest.write_text(text, encoding="utf-8")

# 3. Verify from the file on disk, not from what we think we did.
final = manifest.read_text(encoding="utf-8")
if WANTED not in final:
    print("  orientation: FAILED, manifest does not declare landscape")
    raise SystemExit(1)
stragglers = re.findall(r'android:screenOrientation="([A-Za-z]+)"', final)
if any(value != "sensorLandscape" for value in stragglers):
    print("  orientation: FAILED, manifest still declares %s" % stragglers)
    raise SystemExit(1)

# 4. The activity's own note, so it points at the truth too.
if activity.exists():
    src = activity.read_text(encoding="utf-8")
    src = src.replace(
        " * device: see screenOrientation in the manifest.",
        " * landscape only: see screenOrientation in the manifest.",
        1,
    )
    activity.write_text(src, encoding="utf-8")

print("  orientation: " + ", ".join(changed) + " (verified in the manifest)")
