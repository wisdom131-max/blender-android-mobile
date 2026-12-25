"""Make Install Light say something useful instead of failing on a folder.

Reported error:  Unable to copy '': [Errno 21] Is a directory: '.../files/autosave/'

Blender 5.3's PREFERENCES_OT_studiolight_install loops over the selected entries and does
shutil.copy(os.path.join(self.directory, e.name), path_studiolights). When the file
browser is sitting on a folder and hands back an entry with an empty name, that join
yields the folder itself, so the copy tries to open a directory and the operator reports
the copy error above. The folder in the report was ~/autosave, which is where this port
keeps the session autosave, so the browser had been left there by the session restore.

The fix skips anything that is not a real file and, when nothing valid was picked, says
so in words the user can act on. It does not change what a successful install does.
"""

import pathlib
import re
import sys

root = pathlib.Path(sys.argv[1])
target = root / "scripts/startup/bl_operators/userpref.py"

if not target.exists():
    print("  studiolight patch: userpref.py missing")
    raise SystemExit(0)

text = target.read_text(encoding="utf-8")

if "not a real file" in text:
    print("  studiolight patch: already applied")
    raise SystemExit(0)

old_loop = """        for e in self.files:
            filepath = os.path.join(self.directory, e.name)

            try:
                shutil.copy(filepath, path_studiolights)"""

new_loop = """        for e in self.files:
            # A browser sitting on a folder hands back an entry with an empty name, and
            # joining that to the directory yields the directory itself, so the copy
            # failed with "Is a directory" and the button looked broken. Anything that is
            # not a real file is skipped; the message below explains what to do instead.
            if not e.name:
                continue
            filepath = os.path.join(self.directory, e.name)
            if not os.path.isfile(filepath):
                continue

            try:
                shutil.copy(filepath, path_studiolights)"""

if old_loop not in text:
    print("  studiolight patch: copy loop anchor missing")
    raise SystemExit(1)
text = text.replace(old_loop, new_loop, 1)

old_cancel = """        if installed == 0:
            return {'CANCELLED'}"""

new_cancel = """        if installed == 0:
            self.report({'WARNING'},
                        "No light file selected. Open a folder and pick a .hdr, .exr, "
                        ".png or .jpg file, not the folder itself.")
            return {'CANCELLED'}"""

if old_cancel not in text:
    print("  studiolight patch: installed-check anchor missing")
    raise SystemExit(1)
text = text.replace(old_cancel, new_cancel, 1)

target.write_text(text, encoding="utf-8")

# Verify from disk, so a silent no-op cannot pass as success.
final = target.read_text(encoding="utf-8")
if "not a real file" not in final or "No light file selected" not in final:
    print("  studiolight patch: FAILED to apply")
    raise SystemExit(1)

print("  studiolight patch: empty and folder entries skipped, clear message added")
