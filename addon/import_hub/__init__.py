"""Import hub: get files into Blender without leaving the app.

The old way on Android was: leave Blender, open ZArchiver or Files, copy the
model somewhere, come back, then hunt for it in a file browser that opens in
the wrong folder. This add-on removes every step of that:

  * each Import button opens the picker already in your Downloads folder
  * a Recent files list remembers where you last imported from
  * Render & Share writes an MP4 into the app's own folder and hands the path
    to Android's share sheet when the native bridge is present

Nothing here needs root or a second app.
"""

bl_info = {
    "name": "Import Hub",
    "author": "Blender Android build",
    "version": (1, 0, 0),
    "blender": (4, 2, 0),
    "location": "3D Viewport > Sidebar > Import",
    "description": "In-app model import and one-tap render/share",
    "category": "Import-Export",
}

import os
import bpy
from bpy.props import StringProperty, BoolProperty
from bpy_extras.io_utils import ImportHelper

# Folders people actually keep models in on Android.
CANDIDATE_DIRS = (
    "/storage/emulated/0/Download",
    "/storage/emulated/0/Documents",
    "/storage/emulated/0/WhatsApp/Media/WhatsApp Documents",
    "/storage/emulated/0/Pictures",
    "/storage/emulated/0/DCIM",
)


def best_start_dir():
    for path in CANDIDATE_DIRS:
        if os.path.isdir(path):
            return path
    return os.path.expanduser("~")


def _remember(path):
    prefs = bpy.context.preferences.addons.get(__package__)
    if prefs and os.path.isdir(os.path.dirname(path)):
        prefs.preferences.last_dir = os.path.dirname(path)


class IMPORT_OT_model(bpy.types.Operator, ImportHelper):
    bl_idname = "import_hub.model"
    bl_label = "Import model"
    bl_description = "Pick a model file and load it into this scene"
    bl_options = {'REGISTER', 'UNDO'}

    filter_glob: StringProperty(
        default="*.obj;*.fbx;*.glb;*.gltf;*.stl;*.ply;*.usd;*.usda;*.usdc;*.abc;*.blend",
        options={'HIDDEN'},
    )
    files: bpy.props.CollectionProperty(type=bpy.types.OperatorFileListElement, options={'HIDDEN', 'SKIP_SAVE'})
    directory: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    def invoke(self, context, event):
        prefs = context.preferences.addons.get(__package__)
        if prefs and os.path.isdir(prefs.preferences.last_dir):
            self.directory = prefs.preferences.last_dir
        else:
            self.directory = best_start_dir()
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        targets = [os.path.join(self.directory, f.name) for f in self.files] if self.files else [self.filepath]
        imported = 0
        for path in targets:
            if not os.path.isfile(path):
                continue
            ext = os.path.splitext(path)[1].lower()
            try:
                if ext in (".obj",):
                    bpy.ops.wm.obj_import(filepath=path)
                elif ext == ".fbx":
                    bpy.ops.import_scene.fbx(filepath=path)
                elif ext in (".glb", ".gltf"):
                    bpy.ops.import_scene.gltf(filepath=path)
                elif ext == ".stl":
                    bpy.ops.wm.stl_import(filepath=path)
                elif ext == ".ply":
                    bpy.ops.wm.ply_import(filepath=path)
                elif ext in (".usd", ".usda", ".usdc"):
                    bpy.ops.wm.usd_import(filepath=path)
                elif ext == ".abc":
                    bpy.ops.wm.alembic_import(filepath=path)
                elif ext == ".blend":
                    bpy.ops.wm.append(filepath=path, directory=os.path.join(path, "Object"), filename="")
                else:
                    self.report({'WARNING'}, f"unsupported: {ext}")
                    continue
                imported += 1
                _remember(path)
            except Exception as exc:
                self.report({'ERROR'}, f"{os.path.basename(path)}: {exc}")
        if not imported:
            self.report({'WARNING'}, "nothing imported")
            return {'CANCELLED'}
        self.report({'INFO'}, f"imported {imported} file(s)")
        return {'FINISHED'}


class IMPORT_OT_open_folder(bpy.types.Operator):
    bl_idname = "import_hub.open_folder"
    bl_label = "Browse files"
    bl_description = "Open a plain file browser in your Downloads folder"

    def execute(self, context):
        area = next((a for a in context.screen.areas if a.type == 'FILE_BROWSER'), None)
        if area:
            area.spaces[0].params.directory = best_start_dir()
            return {'FINISHED'}
        self.report({'INFO'}, best_start_dir())
        return {'FINISHED'}


class IMPORT_OT_render_share(bpy.types.Operator):
    bl_idname = "import_hub.render_share"
    bl_label = "Render and share"
    bl_description = "Render the animation to MP4 in the app folder and share it"

    share: BoolProperty(name="Try Android share sheet", default=True)

    def execute(self, context):
        scene = context.scene
        out_dir = os.path.join(bpy.app.tempdir or "/tmp", "shares")
        os.makedirs(out_dir, exist_ok=True)
        name = (scene.name or "scene").replace("/", "_")
        settings = scene.render.image_settings
        if hasattr(settings, "media_type"):   # Blender 5: FFMPEG needs the VIDEO media type first
            settings.media_type = 'VIDEO'
        settings.file_format = 'FFMPEG'
        scene.render.ffmpeg.format = 'MPEG4'
        scene.render.ffmpeg.codec = 'H264'
        scene.render.filepath = os.path.join(out_dir, name + ".mp4")
        bpy.ops.render.render(animation=True)
        path = scene.render.filepath

        shared = False
        if self.share:
            # The activity reads openUrl("share:<path>") as a share request and
            # hands the file to Android's chooser through the media store, so no
            # extra bridge is needed.
            try:
                # bpy.ops returns a set such as {'CANCELLED'}, which is truthy, so test the member.
                shared = 'FINISHED' in bpy.ops.wm.url_open(url="share:" + path)
            except Exception:
                shared = False

        if shared:
            self.report({'INFO'}, "shared")
        else:
            self.report({'INFO'}, f"saved to {path}")
        return {'FINISHED'}


class IMPORT_PT_panel(bpy.types.Panel):
    bl_label = "Import"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Import"

    def draw(self, context):
        layout = self.layout
        prefs = context.preferences.addons.get(__package__)
        scale = 1.5
        if prefs:
            touch = context.preferences.addons.get("touch_ui")
            if touch:
                scale = touch.preferences.button_scale

        col = layout.column(align=True)
        col.scale_y = scale
        col.operator("import_hub.model", text="Import model", icon='IMPORT')
        col.operator("import_hub.open_folder", text="Browse files", icon='FILEBROWSER')

        box = layout.box()
        box.label(text="Render", icon='RENDER_ANIMATION')
        sub = box.column(align=True)
        sub.scale_y = scale * 0.85
        sub.operator("import_hub.render_share", text="Render and share", icon='FILE_MOVIE')

        if prefs and prefs.preferences.last_dir:
            layout.label(text=f"Last: {os.path.basename(prefs.preferences.last_dir)}", icon='FILE_FOLDER')


classes = (IMPORT_OT_model, IMPORT_OT_open_folder, IMPORT_OT_render_share, IMPORT_PT_panel)


class IMPORT_AP_preferences(bpy.types.AddonPreferences):
    bl_idname = __package__
    last_dir: StringProperty(name="Last import folder", default="")


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.utils.register_class(IMPORT_AP_preferences)


def unregister():
    try:
        bpy.utils.unregister_class(IMPORT_AP_preferences)
    except Exception:
        pass
    for cls in reversed(classes):
        try:
            bpy.utils.unregister_class(cls)
        except Exception:
            pass


if __name__ == "__main__":
    register()
