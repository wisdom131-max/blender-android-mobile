"""Big Input: number and colour entry that a thumb can actually use.

Prisma3D solved this with custom keyboards: instead of tapping a 12 px field and
fighting the caret, you get a pad of large keys and a row of colour swatches.
This brings the same idea to Blender, without touching the native keyboard.

Three things here:
  * a nudge pad, so you move things by a step instead of typing numbers
  * a set-value dialog with one big field, for when you know the number
  * a colour row that applies a preset to the selected objects
"""

bl_info = {
    "name": "Big Input",
    "author": "Blender Android build",
    "version": (1, 0, 0),
    "blender": (4, 2, 0),
    "location": "3D Viewport > Sidebar > Keys",
    "description": "Large number pad, value dialog and colour swatches",
    "category": "Object",
}

import bpy
from bpy.props import FloatProperty, FloatVectorProperty, EnumProperty

PALETTE = (
    ("Red", (0.85, 0.18, 0.15, 1.0)),
    ("Orange", (0.95, 0.45, 0.10, 1.0)),
    ("Yellow", (0.98, 0.82, 0.12, 1.0)),
    ("Green", (0.20, 0.72, 0.32, 1.0)),
    ("Teal", (0.10, 0.65, 0.65, 1.0)),
    ("Blue", (0.18, 0.42, 0.90, 1.0)),
    ("Purple", (0.55, 0.28, 0.85, 1.0)),
    ("Pink", (0.92, 0.35, 0.62, 1.0)),
    ("White", (0.95, 0.95, 0.95, 1.0)),
    ("Grey", (0.45, 0.45, 0.48, 1.0)),
    ("Black", (0.03, 0.03, 0.03, 1.0)),
    ("Skin", (0.86, 0.68, 0.55, 1.0)),
)


def _active_objects(context):
    objs = [o for o in context.selected_objects if o.type == 'MESH']
    if not objs and context.active_object and context.active_object.type == 'MESH':
        objs = [context.active_object]
    return objs


def _apply_colour(obj, rgba):
    mat = obj.data.materials[0] if obj.data.materials else None
    if mat is None:
        mat = bpy.data.materials.new(name=f"{obj.name}_mat")
        obj.data.materials.append(mat)
    mat.use_nodes = True
    principled = next((n for n in mat.node_tree.nodes if n.type == 'BSDF_PRINCIPLED'), None)
    if principled is not None:
        principled.inputs['Base Color'].default_value = rgba
        try:
            principled.inputs['Roughness'].default_value = 0.55
        except KeyError:
            pass
    else:
        mat.diffuse_color = rgba


class KEYS_OT_colour(bpy.types.Operator):
    bl_idname = "keys.colour"
    bl_label = "Colour"
    bl_description = "Apply this colour to the selected objects"

    rgba: FloatVectorProperty(name="Colour", subtype="COLOR", size=4, default=(0.8, 0.8, 0.8, 1.0))

    def execute(self, context):
        objs = _active_objects(context)
        if not objs:
            self.report({'WARNING'}, "select a mesh first")
            return {'CANCELLED'}
        for obj in objs:
            _apply_colour(obj, tuple(self.rgba))
        return {'FINISHED'}


class KEYS_OT_nudge(bpy.types.Operator):
    bl_idname = "keys.nudge"
    bl_label = "Nudge"
    bl_description = "Move the selection one step along an axis"

    axis: EnumProperty(name="Axis", items=[('X', "X", ""), ('Y', "Y", ""), ('Z', "Z", "")], default='Z')
    sign: FloatProperty(name="Direction", default=1.0)

    def execute(self, context):
        step = context.scene.keys_step * self.sign
        moved = 0
        for obj in context.selected_objects:
            setattr(obj.location, self.axis.lower(),
                    getattr(obj.location, self.axis.lower()) + step)
            moved += 1
        if not moved:
            self.report({'WARNING'}, "nothing selected")
            return {'CANCELLED'}
        return {'FINISHED'}


class KEYS_OT_set_value(bpy.types.Operator):
    bl_idname = "keys.set_value"
    bl_label = "Set exact value"
    bl_description = "Type one number with a large field"

    field: EnumProperty(
        name="Field",
        items=[('LOC_Z', "Height Z", ""), ('SCALE', "Scale", ""), ('ROT_Z', "Rotate Z", "")],
        default='LOC_Z',
    )
    value: FloatProperty(name="Value", default=0.0)

    def invoke(self, context, event):
        obj = context.active_object
        if obj:
            if self.field == 'LOC_Z':
                self.value = obj.location.z
            elif self.field == 'SCALE':
                self.value = obj.scale.x
            else:
                import math
                self.value = math.degrees(obj.rotation_euler.z)
        return context.window_manager.invoke_props_dialog(self, width=420)

    def draw(self, context):
        layout = self.layout
        layout.scale_y = 2.0
        layout.prop(self, "value", text="")

    def execute(self, context):
        obj = context.active_object
        if obj is None:
            return {'CANCELLED'}
        import math
        if self.field == 'LOC_Z':
            obj.location.z = self.value
        elif self.field == 'SCALE':
            obj.scale = (self.value, self.value, self.value)
        else:
            obj.rotation_euler.z = math.radians(self.value)
        return {'FINISHED'}


class KEYS_PT_panel(bpy.types.Panel):
    bl_label = "Big Keys"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Big Keys"

    def draw(self, context):
        scene = context.scene
        touch = context.preferences.addons.get("touch_ui")
        scale = touch.preferences.button_scale if touch else 1.55
        layout = self.layout

        layout.label(text="Colour", icon='COLOR')
        grid = layout.grid_flow(columns=4, even_columns=True, even_rows=True, align=True)
        for name, rgba in PALETTE:
            op = grid.operator("keys.colour", text=name)
            op.rgba = rgba

        box = layout.box()
        box.label(text="Nudge", icon='ARROW_LEFTRIGHT')
        box.prop(scene, "keys_step", text="Step")
        row = box.row(align=True)
        row.scale_y = scale
        for axis in ('X', 'Y', 'Z'):
            sub = row.column(align=True)
            down = sub.operator("keys.nudge", text=f"{axis}-")
            down.axis = axis
            down.sign = -1.0
            up = sub.operator("keys.nudge", text=f"{axis}+")
            up.axis = axis
            up.sign = 1.0

        col = layout.column(align=True)
        col.scale_y = scale
        col.operator("keys.set_value", text="Set exact value", icon='PROPERTIES')


classes = (KEYS_OT_colour, KEYS_OT_nudge, KEYS_OT_set_value, KEYS_PT_panel)


def register():
    bpy.types.Scene.keys_step = FloatProperty(name="Step", default=0.1, min=0.001, max=10.0, precision=3)
    for cls in classes:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(classes):
        try:
            bpy.utils.unregister_class(cls)
        except Exception:
            pass
    if hasattr(bpy.types.Scene, "keys_step"):
        del bpy.types.Scene.keys_step


if __name__ == "__main__":
    register()
