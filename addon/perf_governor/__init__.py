"""Perf Governor — toggleable automatic quality for Blender on Android.

Auto quality watches the frame rate and spends detail where the phone can afford
it: it raises or lowers viewport samples, simplify subdivision, and the render
resolution divisor. It can be switched off entirely, and the current values are
shown in the sidebar so nothing happens invisibly.

The resolution divisor is read by the Android port from, in order:
  1. env BLENDER_ANDROID_RENDERDIV
  2. $HOME/.config/blender/renderdiv   (written here, no root needed)
  3. android property debug.blender.renderdiv
  4. the low-memory default
A divisor change takes effect on the next launch, because the native surface is
sized when the window is created. The add-on says so in the panel instead of
pretending otherwise.
"""
import os
import time

import bpy

bl_info = {
    "name": "Perf Governor",
    "author": "Blender Android build",
    "version": (1, 0, 0),
    "blender": (4, 2, 0),
    "location": "View3D > Sidebar > Perf",
    "description": "Toggleable automatic quality governor for Android",
    "category": "System",
}

_state = {"last": time.time(), "fps": 0.0, "ticks": 0}


def _divisor_file():
    home = os.environ.get("HOME") or os.path.expanduser("~")
    return os.path.join(home, ".config", "blender", "renderdiv")


def _write_divisor(value):
    """Persist the divisor for the next launch, best effort."""
    try:
        path = _divisor_file()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(str(int(value)))
        os.environ["BLENDER_ANDROID_RENDERDIV"] = str(int(value))
        return True
    except OSError:
        return False


def _apply_quality(scene, divisor, target_fps):
    """Spend or save detail. Everything here is safe to call every second."""
    divisor = max(1, min(4, int(divisor)))
    scene.render.fps = int(target_fps)
    scene.render.use_simplify = divisor > 1
    scene.render.simplify_subdivision = 2 if divisor > 1 else 6

    viewport_aa = {1: "8", 2: "4", 3: "2", 4: "0"}.get(divisor, "4")
    try:
        scene.display.render_aa = viewport_aa
    except (AttributeError, TypeError):
        pass

    eevee = getattr(scene, "eevee", None)
    if eevee is not None and hasattr(eevee, "taa_render_samples"):
        eevee.taa_render_samples = {1: 64, 2: 32, 3: 16, 4: 8}.get(divisor, 32)


def _tick():
    scene = bpy.context.scene
    if scene is None:
        return 1.0

    now = time.time()
    delta = now - _state["last"]
    _state["last"] = now
    if delta > 0:
        _state["fps"] = (1.0 / delta) if delta < 1.0 else _state["fps"]

    if not getattr(scene, "perf_auto", False):
        scene.perf_status = "off"
        return 1.0

    target = scene.perf_target_fps
    divisor = scene.perf_divisor
    if _state["fps"] and _state["fps"] < target * 0.75 and divisor < 4:
        divisor += 1
        scene.perf_divisor = divisor
        _write_divisor(divisor)
    elif _state["fps"] > target * 1.25 and divisor > 1:
        divisor -= 1
        scene.perf_divisor = divisor
        _write_divisor(divisor)

    _apply_quality(scene, divisor, target)
    scene.perf_status = "%d fps, divisor %d" % (int(_state["fps"]), divisor)
    return 1.0


class PERF_OT_toggle(bpy.types.Operator):
    bl_idname = "perf.toggle_auto_quality"
    bl_label = "Toggle Auto Quality"
    bl_description = "Switch automatic quality on or off"

    def execute(self, context):
        scene = context.scene
        scene.perf_auto = not scene.perf_auto
        if scene.perf_auto:
            _apply_quality(scene, scene.perf_divisor, scene.perf_target_fps)
        return {"FINISHED"}


class PERF_OT_set_divisor(bpy.types.Operator):
    bl_idname = "perf.set_divisor"
    bl_label = "Set Resolution Divisor"
    bl_description = "1 is full resolution, 2 is half, higher is lighter"

    divisor: bpy.props.IntProperty(name="Divisor", default=1, min=1, max=4)

    def execute(self, context):
        context.scene.perf_divisor = self.divisor
        ok = _write_divisor(self.divisor)
        if not ok:
            self.report({"WARNING"}, "Could not save the divisor file")
        self.report({"INFO"}, "Divisor %d applies after restart" % self.divisor)
        return {"FINISHED"}


class PERF_PT_panel(bpy.types.Panel):
    bl_label = "Performance"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Perf"

    def draw(self, context):
        scene = context.scene
        col = self.layout.column(align=True)
        col.prop(scene, "perf_auto", text="Auto quality")
        col.prop(scene, "perf_target_fps", text="Target FPS")
        col.prop(scene, "perf_divisor", text="Resolution divisor")
        col.label(text="Now: %s" % (scene.perf_status or "off"))
        col.operator("perf.toggle_auto_quality", icon="PLAY" if not scene.perf_auto else "PAUSE")
        if scene.perf_divisor > 1:
            col.label(text="Divisor applies after restart", icon="INFO")


_classes = (PERF_OT_toggle, PERF_OT_set_divisor, PERF_PT_panel)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)
    bpy.types.Scene.perf_auto = bpy.props.BoolProperty(
        name="Auto quality",
        description="Adjust detail automatically to hold the target frame rate",
        default=True,
    )
    bpy.types.Scene.perf_target_fps = bpy.props.IntProperty(
        name="Target FPS", default=30, min=10, max=60,
    )
    bpy.types.Scene.perf_divisor = bpy.props.IntProperty(
        name="Resolution divisor", default=1, min=1, max=4,
    )
    bpy.types.Scene.perf_status = bpy.props.StringProperty(default="off")
    bpy.app.timers.register(_tick, first_interval=1.0, persistent=True)


def unregister():
    if bpy.app.timers.is_registered(_tick):
        bpy.app.timers.unregister(_tick)
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
    for prop in ("perf_auto", "perf_target_fps", "perf_divisor", "perf_status"):
        if hasattr(bpy.types.Scene, prop):
            delattr(bpy.types.Scene, prop)
