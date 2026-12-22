"""Motion Pack — After Effects style tools inside Blender.

The point is one environment: the same operators a person taps are the ones the
copilot can call over MCP, so nothing has to be exported to another app.

What it adds:
  * Composition presets (vertical 1080x1920, landscape 1920x1080, square 1080)
  * Shape layer from a primitive, with a flat emission look like AE shape layers
  * Text animator: fade, slide, or typewriter, built as keyframes
  * Easing presets applied to selected objects' curves
  * Track matte wired into the compositor
  * A render queue that writes files to an output folder
"""
import os

import bpy

bl_info = {
    "name": "Motion Pack",
    "author": "Blender Android build",
    "version": (1, 0, 0),
    "blender": (4, 2, 0),
    "location": "View3D > Sidebar > Motion",
    "description": "After Effects style composition, shape, text, easing, matte and render queue",
    "category": "Object",
}

COMPOSITIONS = {
    "VERTICAL_1080": (1080, 1920),
    "LANDSCAPE_1080": (1920, 1080),
    "SQUARE_1080": (1080, 1080),
    "VERTICAL_720": (720, 1280),
}


def _set_video_output(scene):
    """Blender 5 split output into a media type and a container. FFMPEG is only a valid
    file_format once the media type is VIDEO, so setting it directly raises."""
    settings = scene.render.image_settings
    if hasattr(settings, "media_type"):
        settings.media_type = "VIDEO"
    settings.file_format = "FFMPEG"
    scene.render.ffmpeg.format = "MPEG4"
    scene.render.ffmpeg.codec = "H264"


def _channelbags(action):
    """Every channelbag of an action. Blender 5 moved F-curves from the action itself into
    layers, strips and channelbags, and removed Action.fcurves."""
    if hasattr(action, "fcurves"):  # Blender 4.x
        yield action
        return
    for layer in getattr(action, "layers", ()):
        for strip in layer.strips:
            for bag in getattr(strip, "channelbags", ()):
                yield bag


def _compositor_tree(scene):
    """The scene's compositor graph, created when it does not exist yet. Blender 5 holds it in
    Scene.compositing_node_group; Scene.node_tree is gone."""
    if hasattr(scene, "compositing_node_group"):
        if scene.compositing_node_group is None:
            scene.compositing_node_group = bpy.data.node_groups.new("Compositor", "CompositorNodeTree")
        return scene.compositing_node_group
    scene.use_nodes = True
    return scene.node_tree


def _flat_material(name, color):
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    for node in list(nodes):
        nodes.remove(node)
    out = nodes.new("ShaderNodeOutputMaterial")
    emit = nodes.new("ShaderNodeEmission")
    emit.inputs["Color"].default_value = color
    mat.node_tree.links.new(emit.outputs[0], out.inputs["Surface"])
    return mat


class MOTION_OT_composition(bpy.types.Operator):
    bl_idname = "motion.set_composition"
    bl_label = "Set Composition"
    bl_description = "Set the output resolution to a social video format"

    preset: bpy.props.EnumProperty(
        name="Preset",
        items=[(k, k.replace("_", " ").title(), "") for k in COMPOSITIONS],
        default="VERTICAL_1080",
    )

    def execute(self, context):
        width, height = COMPOSITIONS[self.preset]
        render = context.scene.render
        render.resolution_x = width
        render.resolution_y = height
        render.resolution_percentage = 100
        self.report({"INFO"}, "Composition %dx%d" % (width, height))
        return {"FINISHED"}


class MOTION_OT_shape_layer(bpy.types.Operator):
    bl_idname = "motion.add_shape_layer"
    bl_label = "Add Shape Layer"
    bl_description = "Add a flat coloured shape, the way a shape layer behaves"

    shape: bpy.props.EnumProperty(
        name="Shape",
        items=[("PLANE", "Rectangle", ""), ("CUBE", "Cube", ""), ("CYLINDER", "Ellipse", "")],
        default="PLANE",
    )
    color: bpy.props.FloatVectorProperty(
        name="Colour", subtype="COLOR", size=4, default=(0.95, 0.35, 0.15, 1.0),
    )

    def execute(self, context):
        if self.shape == "PLANE":
            bpy.ops.mesh.primitive_plane_add(size=2.0, location=(0, 0, 0))
        elif self.shape == "CUBE":
            bpy.ops.mesh.primitive_cube_add(size=1.5, location=(0, 0, 0))
        else:
            bpy.ops.mesh.primitive_cylinder_add(radius=0.9, depth=0.05, location=(0, 0, 0))

        obj = context.active_object
        obj.name = "Shape"
        obj.data.materials.clear()
        obj.data.materials.append(_flat_material("ShapeMat", self.color))
        return {"FINISHED"}


class MOTION_OT_text_animator(bpy.types.Operator):
    bl_idname = "motion.add_text_animator"
    bl_label = "Add Animated Text"
    bl_description = "Add text with a fade, slide or typewriter animation"

    text: bpy.props.StringProperty(name="Text", default="Title")
    style: bpy.props.EnumProperty(
        name="Style",
        items=[("FADE", "Fade In", ""), ("SLIDE", "Slide Up", ""), ("POP", "Pop", "")],
        default="FADE",
    )

    def execute(self, context):
        curve = bpy.data.curves.new(type="FONT", name="TextCurve")
        curve.body = self.text
        obj = bpy.data.objects.new("Text", curve)
        context.collection.objects.link(obj)
        obj.location = (0, 0, 0.2)
        obj.data.materials.append(_flat_material("TextMat", (1, 1, 1, 1)))

        scene = context.scene
        start = scene.frame_current
        if self.style == "FADE":
            obj.color = (1, 1, 1, 0)
            obj.keyframe_insert("color", frame=start)
            obj.color = (1, 1, 1, 1)
            obj.keyframe_insert("color", frame=start + 12)
        elif self.style == "SLIDE":
            obj.location.z = -1.0
            obj.keyframe_insert("location", frame=start)
            obj.location.z = 0.2
            obj.keyframe_insert("location", frame=start + 18)
        else:
            obj.scale = (0.2, 0.2, 0.2)
            obj.keyframe_insert("scale", frame=start)
            obj.scale = (1, 1, 1)
            obj.keyframe_insert("scale", frame=start + 10)
        return {"FINISHED"}


class MOTION_OT_easing(bpy.types.Operator):
    bl_idname = "motion.apply_easing"
    bl_label = "Apply Easing"
    bl_description = "Smooth the selected objects' keyframes"

    mode: bpy.props.EnumProperty(
        name="Easing",
        items=[("EASE_IN_OUT", "Ease In Out", ""), ("EASE_OUT", "Ease Out", ""), ("EASE_IN", "Ease In", ""), ("LINEAR", "Linear", "")],
        default="EASE_IN_OUT",
    )

    def execute(self, context):
        touched = 0
        for obj in context.selected_objects:
            action = getattr(getattr(obj, "animation_data", None), "action", None)
            if action is None:
                continue
            for bag in _channelbags(action):
                for fcurve in bag.fcurves:
                    for point in fcurve.keyframe_points:
                        if self.mode == "LINEAR":
                            point.interpolation = "LINEAR"
                        else:
                            point.interpolation = "BEZIER"
                            point.easing = self.mode
                        touched += 1
        self.report({"INFO"}, "Eased %d keyframes" % touched)
        return {"FINISHED"}


class MOTION_OT_track_matte(bpy.types.Operator):
    bl_idname = "motion.setup_track_matte"
    bl_label = "Setup Track Matte"
    bl_description = "Wire a matte image into the compositor over the render"

    matte_path: bpy.props.StringProperty(name="Matte image", subtype="FILE_PATH")

    def execute(self, context):
        scene = context.scene
        tree = _compositor_tree(scene)
        for node in list(tree.nodes):
            tree.nodes.remove(node)

        render = tree.nodes.new("CompositorNodeRLayers")
        render.location = (-400, 0)
        alpha = tree.nodes.new("CompositorNodeAlphaOver")
        alpha.location = (0, 0)
        output = tree.nodes.new("NodeGroupOutput")
        output.location = (250, 0)
        if hasattr(tree, "interface") and not any(
                item.item_type == 'SOCKET' and item.in_out == 'OUTPUT' for item in tree.interface.items_tree):
            tree.interface.new_socket("Image", in_out='OUTPUT', socket_type='NodeSocketColor')

        # Background is the render, Foreground is the matte laid over it.
        tree.links.new(render.outputs["Image"], alpha.inputs["Background"])
        if self.matte_path and os.path.exists(bpy.path.abspath(self.matte_path)):
            image = bpy.data.images.load(bpy.path.abspath(self.matte_path), check_existing=True)
            matte = tree.nodes.new("CompositorNodeImage")
            matte.image = image
            matte.location = (-400, -300)
            tree.links.new(matte.outputs["Image"], alpha.inputs["Foreground"])
        if output.inputs:
            tree.links.new(alpha.outputs["Image"], output.inputs[0])
        self.report({"INFO"}, "Track matte wired")
        return {"FINISHED"}


class MOTION_OT_queue_render(bpy.types.Operator):
    bl_idname = "motion.queue_render"
    bl_label = "Add to Render Queue"
    bl_description = "Render this scene to the output folder"

    directory: bpy.props.StringProperty(name="Output folder", subtype="DIR_PATH", default="//render/")

    def execute(self, context):
        scene = context.scene
        folder = bpy.path.abspath(self.directory)
        os.makedirs(folder, exist_ok=True)
        _set_video_output(scene)
        scene.render.filepath = os.path.join(folder, (scene.name or "scene").replace("/", "_") + ".mp4")
        bpy.ops.render.render(animation=True)
        self.report({"INFO"}, "Rendered to %s" % scene.render.filepath)
        return {"FINISHED"}


class MOTION_PT_panel(bpy.types.Panel):
    bl_label = "Motion FX (After Effects)"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Motion FX"

    def draw(self, context):
        layout = self.layout
        col = layout.column(align=True)
        col.operator("motion.set_composition", icon="SEQ_STRIP_META")
        col.operator("motion.add_shape_layer", icon="MESH_PLANE")
        col.operator("motion.add_text_animator", icon="FONT_DATA")
        col.operator("motion.apply_easing", icon="IPO_BEZIER")
        col.operator("motion.setup_track_matte", icon="NODE_COMPOSITING")
        col.operator("motion.queue_render", icon="RENDER_ANIMATION")


_classes = (
    MOTION_OT_composition,
    MOTION_OT_shape_layer,
    MOTION_OT_text_animator,
    MOTION_OT_easing,
    MOTION_OT_track_matte,
    MOTION_OT_queue_render,
    MOTION_PT_panel,
)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
