"""Touch UI: bigger, finger-friendly controls without eating the viewport.

Design rules, from Wisdom's brief:
  * buttons must be bold enough to see and hit
  * a little bigger, not comically big
  * the canvas still has to be visible, so headers auto-hide

Everything here is a preference, so it can be dialled back on a small screen.
"""

bl_info = {
    "name": "Touch UI",
    "author": "Blender Android build",
    "version": (1, 0, 0),
    "blender": (4, 2, 0),
    "location": "3D Viewport > Sidebar > Touch",
    "description": "Finger-sized controls, moderate UI scale, auto-hiding headers",
    "category": "Interface",
}

import bpy
from bpy.props import FloatProperty, BoolProperty, IntProperty

# 1.15 is "a little bigger": Blender's own default is 1.0 and phone DPI already
# lifts text. Going past ~1.3 starts costing viewport columns.
DEFAULT_UI_SCALE = 1.15
DEFAULT_BUTTON_SCALE = 1.55   # layout.scale_y, so ~1.5x a normal button height


def _prefs(context):
    addon = context.preferences.addons.get(__package__)
    return addon.preferences if addon else None


class TOUCH_PG_settings(bpy.types.PropertyGroup):
    keyboard_shown: bpy.props.BoolProperty(name="Keyboard shown", default=True)
    ui_scale: FloatProperty(
        name="UI scale", default=DEFAULT_UI_SCALE, min=0.8, max=1.6, step=5,
        description="Overall interface size. 1.0 is Blender's default",
    )
    button_scale: FloatProperty(
        name="Button height", default=DEFAULT_BUTTON_SCALE, min=1.0, max=2.4, step=5,
        description="Height multiplier for the Touch panel buttons",
    )
    auto_hide_headers: BoolProperty(
        name="Auto-hide headers", default=True,
        description="Collapse editor headers while you work, tap to bring them back",
    )


class TOUCH_OT_apply_scale(bpy.types.Operator):
    bl_idname = "touch.apply_scale"
    bl_label = "Apply UI scale"
    bl_description = "Resize the whole interface (takes effect immediately)"

    def execute(self, context):
        prefs = _prefs(context)
        scale = prefs.ui_scale if prefs else DEFAULT_UI_SCALE
        try:
            context.preferences.system.ui_scale = scale
        except Exception as exc:
            self.report({'WARNING'}, f"could not set ui_scale: {exc}")
            return {'CANCELLED'}
        self.report({'INFO'}, f"UI scale {scale:.2f}")
        return {'FINISHED'}


class TOUCH_OT_toggle_headers(bpy.types.Operator):
    bl_idname = "touch.toggle_headers"
    bl_label = "Toggle headers"
    bl_description = "Hide or show the header bar to free up screen space"

    def execute(self, context):
        spaces = [a for a in context.screen.areas] if context.screen else []
        toggled = 0
        for area in spaces:
            for space in area.spaces:
                if space.type == 'VIEW_3D':
                    space.show_region_header = not space.show_region_header
                    toggled += 1
        if not toggled:
            self.report({'WARNING'}, "no 3D viewport found")
            return {'CANCELLED'}
        return {'FINISHED'}


class TOUCH_OT_select_mode(bpy.types.Operator):
    bl_idname = "touch.select_mode"
    bl_label = "Select mode"
    bl_description = "Back to the select tool"

    def execute(self, context):
        try:
            bpy.ops.wm.tool_set_by_id(name="builtin.select_box")
        except Exception:
            bpy.ops.wm.tool_set_by_id(name="builtin.select")
        return {'FINISHED'}


class TOUCH_OT_frame_all(bpy.types.Operator):
    bl_idname = "touch.frame_all"
    bl_label = "Frame all"
    bl_description = "Fit everything in the viewport"

    def execute(self, context):
        for area in context.screen.areas:
            if area.type == 'VIEW_3D':
                with context.temp_override(area=area):
                    bpy.ops.view3d.view_all(center=False)
                break
        return {'FINISHED'}


class TOUCH_OT_quick_add(bpy.types.Operator):
    bl_idname = "touch.quick_add"
    bl_label = "Add"
    bl_description = "Add a mesh primitive at the cursor"
    bl_property = "primitive"

    primitive: bpy.props.EnumProperty(
        name="Primitive",
        items=[
            ('CUBE', "Cube", ""), ('SPHERE', "Sphere", ""), ('CYLINDER', "Cylinder", ""),
            ('PLANE', "Plane", ""), ('TORUS', "Torus", ""), ('CONE', "Cone", ""),
        ],
    )

    def execute(self, context):
        op = getattr(bpy.ops.mesh, f"primitive_{self.primitive.lower()}_add", None)
        if op is None:
            self.report({'WARNING'}, f"no operator for {self.primitive}")
            return {'CANCELLED'}
        op()
        return {'FINISHED'}

    def invoke(self, context, event):
        return context.window_manager.invoke_search_popup(self)


def _settings(context):
    scene = getattr(context, "scene", None)
    if scene is None or not hasattr(scene, "touch_ui"):
        return type("_Fallback", (), {"keyboard_shown": True})()
    return scene.touch_ui


class TOUCH_OT_keyboard(bpy.types.Operator):
    """Show or hide Blender's own on-screen keyboard (it can send Ctrl, Shift and Alt)"""
    bl_idname = "touch.keyboard_toggle"
    bl_label = "Show / Hide Keyboard"
    bl_options = {"REGISTER"}

    @classmethod
    def poll(cls, context):
        return context.window is not None

    def execute(self, context):
        try:
            bpy.ops.wm.virtual_keyboard_toggle()
        except Exception:
            self.report({"WARNING"}, "This build has no built-in keyboard")
            return {"CANCELLED"}
        prefs = _settings(context)
        prefs.keyboard_shown = not prefs.keyboard_shown
        self.report({"INFO"}, "Keyboard shown" if prefs.keyboard_shown else "Keyboard hidden")
        return {"FINISHED"}


class TOUCH_OT_use_system_keyboard(bpy.types.Operator):
    """Send text fields to your phone keyboard instead of Blender's own"""
    bl_idname = "touch.system_keyboard"
    bl_label = "Use Phone Keyboard"
    bl_options = {"REGISTER"}

    def execute(self, context):
        try:
            bpy.ops.wm.virtual_keyboard_toggle()
        except Exception:
            pass
        _settings(context).keyboard_shown = False
        self.report({"INFO"}, "Phone keyboard will be used; tap again to bring Blender's back")
        return {"FINISHED"}


class TOUCH_PT_panel(bpy.types.Panel):
    bl_label = "Touch"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Touch"

    def draw(self, context):
        prefs = _prefs(context)
        scale = prefs.button_scale if prefs else DEFAULT_BUTTON_SCALE
        layout = self.layout

        box = layout.box()
        box.label(text="Keyboard", icon="CONSOLE")
        row = box.row(align=True)
        row.scale_y = 1.55
        row.operator("touch.keyboard_toggle", icon="WINDOW")
        box.operator("touch.system_keyboard", icon="KEYBOARD")
        box.label(text="Blender's keyboard carries Ctrl/Shift/Alt", icon="INFO")

        # Big, thumb-sized rows. scale_y is the honest way to grow a widget in
        # Blender; the buttons keep normal width so the panel stays narrow.
        col = layout.column(align=True)
        col.scale_y = scale
        row = col.row(align=True)
        row.operator("touch.select_mode", text="Select", icon='RESTRICT_SELECT_OFF')
        row.operator("touch.frame_all", text="Frame", icon='FULLSCREEN_ENTER')

        col.operator("touch.quick_add", text="Add object", icon='ADD')
        col.operator("ed.undo", text="Undo", icon='UNDO')
        col.operator("ed.redo", text="Redo", icon='REDO')

        col = layout.column(align=True)
        col.scale_y = scale * 0.85
        col.operator("object.mode_set", text="Edit mode", icon='EDITMODE_HLT').mode = 'EDIT'
        col.operator("object.mode_set", text="Object mode", icon='OBJECT_DATAMODE').mode = 'OBJECT'
        col.operator("render.render", text="Render", icon='RENDER_STILL')

        box = layout.box()
        box.label(text="Display")
        if prefs:
            box.prop(prefs, "ui_scale", text="UI scale")
            box.prop(prefs, "button_scale", text="Button height")
            sub = box.column(align=True)
            sub.scale_y = scale * 0.8
            sub.operator("touch.apply_scale", icon='FULLSCREEN_ENTER')
            sub.operator("touch.toggle_headers", icon='MENU_PANEL')


classes = (
    TOUCH_OT_keyboard,
    TOUCH_OT_use_system_keyboard,
    TOUCH_PG_settings,
    TOUCH_OT_apply_scale,
    TOUCH_OT_toggle_headers,
    TOUCH_OT_select_mode,
    TOUCH_OT_frame_all,
    TOUCH_OT_quick_add,
    TOUCH_PT_panel,
)


class TOUCH_AP_preferences(bpy.types.AddonPreferences):
    bl_idname = __package__

    ui_scale: FloatProperty(name="UI scale", default=DEFAULT_UI_SCALE, min=0.8, max=1.6)
    button_scale: FloatProperty(name="Button height", default=DEFAULT_BUTTON_SCALE, min=1.0, max=2.4)
    auto_hide_headers: BoolProperty(name="Auto-hide headers", default=True)

    def draw(self, context):
        col = self.layout.column()
        col.prop(self, "ui_scale")
        col.prop(self, "button_scale")
        col.prop(self, "auto_hide_headers")


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.utils.register_class(TOUCH_AP_preferences)


def unregister():
    try:
        bpy.utils.unregister_class(TOUCH_AP_preferences)
    except Exception:
        pass
    for cls in reversed(classes):
        try:
            bpy.utils.unregister_class(cls)
        except Exception:
            pass


if __name__ == "__main__":
    register()
