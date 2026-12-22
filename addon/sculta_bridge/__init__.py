# SPDX-License-Identifier: GPL-2.0-or-later
"""Sculta bridge: build watertight parts with the sculta engine, import them into Blender.

The sculta binary ships inside the APK as libsculta.so (Android only allows exec
from the native library directory). On desktop, any `sculta` on PATH works.
"""
bl_info = {
    "name": "Sculta Bridge",
    "author": "blender-android-mobile",
    "version": (0, 1, 0),
    "blender": (4, 2, 0),
    "location": "View3D > Sidebar > Sculta",
    "description": "Evaluate Sculta-Pipe scripts and import the result",
    "category": "Object",
}

import glob
import os
import shutil
import subprocess
import tempfile

import bpy
from bpy.props import StringProperty
from bpy.types import Operator, Panel, PropertyGroup


def _native_lib_dirs():
    """Directories Android will let us exec from, found without hardcoding a package."""
    dirs = []
    try:
        with open("/proc/self/maps", "r", encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                if "libblender.so" in line or "/lib/arm64" in line:
                    path = line.split()[-1]
                    d = os.path.dirname(path)
                    if d and d not in dirs:
                        dirs.append(d)
    except OSError:
        pass
    return dirs


def find_sculta():
    try:
        override = bpy.context.preferences.addons[__package__].preferences.binary_path
    except KeyError:  # preferences not created yet on a cold start
        override = ""
    candidates = [override, os.environ.get("SCULTA_BIN", "")]
    for d in _native_lib_dirs():
        candidates += [os.path.join(d, "libsculta.so"), os.path.join(d, "sculta")]
    for cand in candidates:
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return shutil.which("sculta") or ""


def _run(binary, args, timeout=120):
    env = dict(os.environ)
    env.setdefault("TMPDIR", tempfile.gettempdir())
    return subprocess.run(
        [binary] + args, capture_output=True, text=True, timeout=timeout, env=env
    )


class SCULTA_AddonPreferences(bpy.types.AddonPreferences):
    bl_idname = __package__

    binary_path: StringProperty(
        name="sculta binary",
        description="Leave empty to auto-detect (libsculta.so inside the APK, or sculta on PATH)",
        subtype="FILE_PATH",
        default="",
    )

    def draw(self, context):
        col = self.layout.column()
        col.prop(self, "binary_path")
        found = find_sculta()
        col.label(text="Detected: " + (found or "not found"), icon="CHECKMARK" if found else "ERROR")


class SCULTA_OT_build(Operator):
    bl_idname = "sculta.build"
    bl_label = "Build with sculta"
    bl_description = "Evaluate the Sculta-Pipe script and import the resulting mesh"

    def execute(self, context):
        prefs = context.scene.sculta
        binary = find_sculta()
        if not binary:
            self.report({"ERROR"}, "sculta binary not found. Set it in the add-on preferences.")
            return {"CANCELLED"}
        if not prefs.script.strip():
            self.report({"ERROR"}, "Script is empty.")
            return {"CANCELLED"}

        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "part.sculta")
            glb = os.path.join(tmp, "part.glb")
            with open(src, "w", encoding="utf-8") as fh:
                fh.write(prefs.script)
            args = ["eval", src, "-o", glb, "--scene", "-u", prefs.unit]
            if prefs.strict:
                args.append("--strict")
            proc = _run(binary, args)
            if proc.returncode != 0 or not os.path.isfile(glb):
                self.report({"ERROR"}, (proc.stderr or proc.stdout or "sculta failed")[-500:])
                return {"CANCELLED"}
            bpy.ops.import_scene.gltf(filepath=glb)
            self.report({"INFO"}, (proc.stdout or "built").strip().splitlines()[0][:200])
        return {"FINISHED"}


class SCULTA_OT_check(Operator):
    bl_idname = "sculta.check"
    bl_label = "Check"
    bl_description = "Lint the script without importing anything"

    def execute(self, context):
        prefs = context.scene.sculta
        binary = find_sculta()
        if not binary:
            self.report({"ERROR"}, "sculta binary not found.")
            return {"CANCELLED"}
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "part.sculta")
            with open(src, "w", encoding="utf-8") as fh:
                fh.write(prefs.script)
            proc = _run(binary, ["lint", src, "--json", "-u", prefs.unit])
        if proc.returncode != 0:
            self.report({"ERROR"}, (proc.stderr or proc.stdout or "check failed")[-500:])
            return {"CANCELLED"}
        self.report({"INFO"}, "sculta: " + (proc.stdout or "ok").strip()[:400])
        return {"FINISHED"}


class SCULTA_OT_load_example(Operator):
    bl_idname = "sculta.load_example"
    bl_label = "Load example"
    bl_description = "Fill the editor with a small, known-good script"

    def execute(self, context):
        context.scene.sculta.script = (
            'units("mm")\n'
            "flange = cyl(40, 8, segs=64) | cut(cyl(16, 12) | move(0,0,-2))\n"
            "flange = flange | cut(cyl(4,12) | move(28,0,-2)) | cut(cyl(4,12) | move(-28,0,-2))\n"
            "flange = flange | bevel(top_rim, 0.8, 3)\n"
            "flange\n"
        )
        return {"FINISHED"}


class SCULTA_PG_settings(PropertyGroup):
    script: StringProperty(name="Script", default='box(20,20,10)\n', options={"TEXTEDIT_UPDATE"})
    unit: StringProperty(name="Unit", default="mm")
    strict: bpy.props.BoolProperty(name="Strict", default=True)


class SCULTA_PT_panel(Panel):
    bl_label = "Sculta 3D Parts"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Sculta"

    def draw(self, context):
        layout = self.layout
        settings = context.scene.sculta
        found = find_sculta()
        layout.label(
            text="engine: " + (os.path.basename(found) if found else "not found"),
            icon="CHECKMARK" if found else "ERROR",
        )
        layout.prop(settings, "script", text="")
        row = layout.row(align=True)
        row.prop(settings, "unit", text="")
        row.prop(settings, "strict", text="Strict")
        row = layout.row(align=True)
        row.operator("sculta.build", icon="MESH_UVSPHERE")
        row.operator("sculta.check", icon="CHECKMARK")
        layout.operator("sculta.load_example", icon="FILE_REFRESH")


CLASSES = (
    SCULTA_AddonPreferences,
    SCULTA_OT_build,
    SCULTA_OT_check,
    SCULTA_OT_load_example,
    SCULTA_PG_settings,
    SCULTA_PT_panel,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.sculta = bpy.props.PointerProperty(type=SCULTA_PG_settings)


def unregister():
    del bpy.types.Scene.sculta
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    register()
