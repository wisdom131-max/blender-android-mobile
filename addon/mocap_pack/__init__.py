"""Mocap: turn a phone video into camera motion and animated points, offline.

Blender already owns a full motion tracker; this add-on wires the steps together
so they are one tap each instead of a hunt through the Movie Clip editor.

Workflow it sets up:
  1. pick a video from your phone
  2. auto-detect trackable features
  3. track them through the clip
  4. solve the camera, so the scene matches the real camera move
  5. optionally drive an empty from a marker, which is the motion-capture part

Live camera capture (ARCore or pose estimation from the front camera) needs a
Java camera bridge, which is the same batch as the share sheet. Everything here
works on recorded video with no network at all.
"""

bl_info = {
    "name": "Mocap",
    "author": "Blender Android build",
    "version": (1, 0, 0),
    "blender": (4, 2, 0),
    "location": "3D Viewport > Sidebar > Mocap",
    "description": "One-tap video tracking, camera solve and marker-driven motion",
    "category": "Animation",
}

import os

import bpy
from bpy.props import StringProperty, IntProperty, BoolProperty
from bpy_extras.io_utils import ImportHelper

VIDEO_EXT = ("*.mp4", "*.mov", "*.mkv", "*.avi", "*.webm", "*.m4v")


def _clip_area(context):
    for area in context.screen.areas:
        if area.type == 'CLIP_EDITOR':
            return area
    return None


def _ensure_clip(context):
    scene = context.scene
    clip = scene.active_clip
    if clip is None and bpy.data.movieclips:
        clip = bpy.data.movieclips[-1]
        scene.active_clip = clip
    return clip


class MOCAP_OT_load_clip(bpy.types.Operator, ImportHelper):
    bl_idname = "mocap.load_clip"
    bl_label = "Load video"
    bl_description = "Pick a video and open it in the tracking editor"

    filter_glob: StringProperty(default=";".join(VIDEO_EXT), options={'HIDDEN'})

    def execute(self, context):
        path = bpy.path.abspath(self.filepath)
        if not os.path.isfile(path):
            self.report({'ERROR'}, "file not found")
            return {'CANCELLED'}
        clip = bpy.data.movieclips.load(path)
        context.scene.active_clip = clip
        context.scene.frame_start = 1
        context.scene.frame_end = max(1, clip.frame_duration)

        area = _clip_area(context)
        if area is None:
            for candidate in context.screen.areas:
                if candidate.type == 'VIEW_3D':
                    candidate.type = 'CLIP_EDITOR'
                    area = candidate
                    break
        if area is not None:
            space = area.spaces[0]
            space.clip = clip
            space.mode = 'TRACKING'
            space.show_marker_paths = True
        self.report({'INFO'}, f"{os.path.basename(path)}: {clip.frame_duration} frames")
        return {'FINISHED'}


class MOCAP_OT_detect(bpy.types.Operator):
    bl_idname = "mocap.detect"
    bl_label = "Find features"
    bl_description = "Auto-detect trackable points in the current frame"

    threshold: bpy.props.FloatProperty(name="Threshold", default=0.3, min=0.01, max=1.0)

    def execute(self, context):
        clip = _ensure_clip(context)
        if clip is None:
            self.report({'WARNING'}, "load a video first")
            return {'CANCELLED'}
        area = _clip_area(context)
        if area is None:
            self.report({'WARNING'}, "open the tracking editor first")
            return {'CANCELLED'}
        try:
            with context.temp_override(area=area, region=area.regions[-1]):
                bpy.ops.clip.detect_features(placement='FRAME', margin=16, threshold=self.threshold)
        except Exception as exc:
            self.report({'ERROR'}, f"detect failed: {exc}")
            return {'CANCELLED'}
        self.report({'INFO'}, f"{len(clip.tracking.markers)} markers")
        return {'FINISHED'}


class MOCAP_OT_track(bpy.types.Operator):
    bl_idname = "mocap.track"
    bl_label = "Track all frames"
    bl_description = "Track every marker through the whole clip"

    def execute(self, context):
        clip = _ensure_clip(context)
        area = _clip_area(context)
        if clip is None or area is None:
            self.report({'WARNING'}, "load a video and open the tracking editor")
            return {'CANCELLED'}
        if not clip.tracking.markers:
            self.report({'WARNING'}, "no markers, press Find features first")
            return {'CANCELLED'}
        try:
            with context.temp_override(area=area, region=area.regions[-1]):
                bpy.ops.clip.track_markers(backwards=False, sequence=True)
        except Exception as exc:
            self.report({'ERROR'}, f"tracking failed: {exc}")
            return {'CANCELLED'}
        self.report({'INFO'}, "tracking finished")
        return {'FINISHED'}


class MOCAP_OT_solve(bpy.types.Operator):
    bl_idname = "mocap.solve"
    bl_label = "Solve camera"
    bl_description = "Work out the real camera move from the tracked points"

    def execute(self, context):
        clip = _ensure_clip(context)
        area = _clip_area(context)
        if clip is None or area is None:
            self.report({'WARNING'}, "load a video and open the tracking editor")
            return {'CANCELLED'}
        try:
            with context.temp_override(area=area, region=area.regions[-1]):
                bpy.ops.clip.solve_camera()
        except Exception as exc:
            self.report({'ERROR'}, f"solve failed: {exc}")
            return {'CANCELLED'}
        self.report({'INFO'}, "camera solved")
        return {'FINISHED'}


class MOCAP_OT_bake_marker(bpy.types.Operator):
    bl_idname = "mocap.bake_marker"
    bl_label = "Animate an empty from a marker"
    bl_description = "Turn a tracked marker into a moving object in the scene"

    marker_index: IntProperty(name="Marker", default=0, min=0)
    offset: bpy.props.FloatVectorProperty(name="Offset", size=3, default=(0.0, 0.0, 0.0))
    depth: bpy.props.FloatProperty(name="Depth", default=5.0, min=0.01)

    def execute(self, context):
        clip = _ensure_clip(context)
        scene = context.scene
        if clip is None or not clip.tracking.markers:
            self.report({'WARNING'}, "no tracked markers")
            return {'CANCELLED'}
        markers = list(clip.tracking.markers)
        index = min(self.marker_index, len(markers) - 1)
        marker = markers[index]

        empty = bpy.data.objects.new(name=f"Mocap_{marker.name}", object_data=None)
        scene.collection.objects.link(empty)
        empty.empty_display_type = 'PLAIN_AXES'
        empty.empty_display_size = 0.4

        camera = scene.camera
        start = scene.frame_start
        end = min(scene.frame_end, start + clip.frame_duration - 1)
        baked = 0
        for frame in range(start, end + 1):
            co = marker.footage_to_3d(self.depth, frame)
            if co is None:
                continue
            empty.location = (
                co.x + self.offset[0],
                co.y + self.offset[1],
                co.z + self.offset[2],
            )
            empty.keyframe_insert("location", frame=frame)
            baked += 1

        if not baked:
            bpy.data.objects.remove(empty, do_unlink=True)
            self.report({'WARNING'}, "that marker has no tracked frames")
            return {'CANCELLED'}
        if camera is not None and camera.parent is None:
            camera.parent = empty
        self.report({'INFO'}, f"{baked} frames baked")
        return {'FINISHED'}


class MOCAP_PT_panel(bpy.types.Panel):
    bl_label = "Mocap"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Mocap"

    def draw(self, context):
        touch = context.preferences.addons.get("touch_ui")
        scale = touch.preferences.button_scale if touch else 1.55
        layout = self.layout
        # Scene.clip does not exist in 5.x; the property is active_clip. Reading the old
        # name raised inside draw(), so this panel failed to render every time.
        clip = getattr(context.scene, "active_clip", None)

        col = layout.column(align=True)
        col.scale_y = scale
        col.operator("mocap.load_clip", text="Load video", icon='FILE_MOVIE')
        col.operator("mocap.detect", text="Find features", icon='TRACKER')
        col.operator("mocap.track", text="Track all frames", icon='ANIM_DATA')
        col.operator("mocap.solve", text="Solve camera", icon='CAMERA_DATA')
        col.operator("mocap.bake_marker", text="Animate from marker", icon='EMPTY_AXIS')

        if clip:
            box = layout.box()
            box.label(text=f"{clip.name}: {clip.frame_duration} frames")
            box.label(text=f"{len(clip.tracking.markers)} markers")
        else:
            layout.label(text="No video loaded", icon='INFO')


classes = (
    MOCAP_OT_load_clip,
    MOCAP_OT_detect,
    MOCAP_OT_track,
    MOCAP_OT_solve,
    MOCAP_OT_bake_marker,
    MOCAP_PT_panel,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(classes):
        try:
            bpy.utils.unregister_class(cls)
        except Exception:
            pass


if __name__ == "__main__":
    register()
