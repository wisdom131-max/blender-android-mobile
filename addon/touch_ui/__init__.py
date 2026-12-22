"""Touch UI: bigger, finger-friendly controls, Prisma3D-style navigation and panel chevrons.

This file is the single source of truth for the add-on. It used to be patched four
times at CI time by string replacement, and one of those patches put a class name
into the registration tuple above the class itself, which raised NameError at import
and silently disabled the whole add-on. Nothing patches it any more.

Design rules, from Wisdom's brief:
  * buttons must be bold enough to see and hit
  * a little bigger, not comically big
  * the canvas still has to be visible, so every panel can be collapsed to a chevron
"""

bl_info = {
    "name": "Touch UI",
    "author": "Blender Android build",
    "version": (1, 1, 0),
    "blender": (4, 2, 0),
    "location": "3D Viewport > Sidebar > Touch",
    "description": "Finger-sized controls, Prisma3D navigation, collapsible panels",
    "category": "Interface",
}

import time

import bpy
from bpy.props import BoolProperty, FloatProperty

DEFAULT_UI_SCALE = 0.85
DEFAULT_BUTTON_SCALE = 1.25   # layout.scale_y: bigger than a desktop row, not double


def _prefs(context):
    addon = context.preferences.addons.get(__package__)
    return addon.preferences if addon else None


# --------------------------------------------------------------------------- settings

class TOUCH_PG_settings(bpy.types.PropertyGroup):
    keyboard_shown: BoolProperty(name="Keyboard shown", default=True)


def _settings(context):
    scene = getattr(context, "scene", None)
    if scene is None or not hasattr(scene, "touch_ui"):
        return type("_Fallback", (), {"keyboard_shown": True})()
    return scene.touch_ui


# --------------------------------------------------------------------------- chevrons
#
# Every collapsible region of every editor gets a chevron. Blender's own collapse
# arrow is a few pixels wide, which a finger cannot hit, so this draws a full-size
# button in the header instead. Closing a region leaves the chevron behind (in the
# header, which is never hidden by this add-on) and tapping it opens the region again.
#
# Each entry is (attribute on the space, label, icon when open, icon when closed).

REGION_FLAGS = (
    ("show_region_toolbar", "Tools", 'TOOL_SETTINGS'),
    ("show_region_ui", "Panel", 'MENU_PANEL'),
    ("show_region_tool_header", "Tool options", 'PROPERTIES'),
    ("show_region_hud", "Last action", 'INFO'),
    ("show_region_footer", "Footer", 'TRIA_DOWN_BAR'),
    ("show_region_channels", "Channels", 'ALIGN_JUSTIFY'),
    ("show_region_asset_shelf", "Assets", 'ASSET_MANAGER'),
    ("show_region_navigation_bar", "Navigation", 'TRIA_LEFT_BAR'),
    ("show_region_execute", "Options", 'PREFERENCES'),
)


class TOUCH_OT_region_toggle(bpy.types.Operator):
    bl_idname = "touch.region_toggle"
    bl_label = "Show or hide this panel"
    bl_description = "Collapse this panel to a chevron, tap the chevron to bring it back"
    bl_options = {'INTERNAL'}

    flag: bpy.props.StringProperty(options={'SKIP_SAVE'})

    def execute(self, context):
        # Take the space from the area, not from context.space_data: an override can
        # hand back a space whose writes do not reach the one being drawn, and the
        # chevron then reports success while the panel never moves.
        area = getattr(context, "area", None)
        space = area.spaces.active if area and area.spaces else None
        if space is None:
            space = getattr(context, "space_data", None)
        if space is None or not self.flag or not hasattr(space, self.flag):
            return {'CANCELLED'}
        setattr(space, self.flag, not bool(getattr(space, self.flag)))
        # Blender redraws a collapsed region lazily, so ask for it.
        area = getattr(context, "area", None)
        if area:
            area.tag_redraw()
        return {'FINISHED'}


def _draw_chevrons(self, context):
    """Appended to every editor header: one chevron per collapsible region."""
    space = getattr(context, "space_data", None)
    if space is None:
        return
    layout = self.layout
    row = layout.row(align=True)
    for flag, label, _icon in REGION_FLAGS:
        if not hasattr(space, flag):
            continue
        is_open = bool(getattr(space, flag))
        # Open shows a "close" chevron, closed shows an "open" chevron, so the
        # glyph always says what a tap will do.
        icon = 'DOWNARROW_HLT' if is_open else 'RIGHTARROW'
        op = row.operator("touch.region_toggle", text="", icon=icon, depress=not is_open)
        op.flag = flag


# Every header type that exists in this Blender, found by name so a header added in a
# later version is covered without editing this list.
def _header_classes():
    found = []
    for name in dir(bpy.types):
        if name.endswith("_HT_header"):
            cls = getattr(bpy.types, name, None)
            if cls is not None and hasattr(cls, "append"):
                found.append(cls)
    return found


_chevron_headers = []


def _install_chevrons():
    for cls in _header_classes():
        try:
            cls.append(_draw_chevrons)
            _chevron_headers.append(cls)
        except Exception:
            pass


def _remove_chevrons():
    for cls in _chevron_headers:
        try:
            cls.remove(_draw_chevrons)
        except Exception:
            pass
    _chevron_headers.clear()


# --------------------------------------------------------------------------- operators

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
        toggled = 0
        for area in (context.screen.areas if context.screen else []):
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
            try:
                bpy.ops.wm.tool_set_by_id(name="builtin.select")
            except Exception:
                return {'CANCELLED'}
        return {'FINISHED'}


class TOUCH_OT_frame_all(bpy.types.Operator):
    bl_idname = "touch.frame_all"
    bl_label = "Frame all"
    bl_description = "Fit everything in the viewport"

    def execute(self, context):
        # view_all polls for the viewport's WINDOW region; an area override alone leaves
        # the context on whatever region the button lives in, and the call is refused.
        for area in (context.screen.areas if context.screen else []):
            if area.type != 'VIEW_3D':
                continue
            region = next((r for r in area.regions if r.type == 'WINDOW'), None)
            if region is None:
                continue
            with context.temp_override(area=area, region=region, space_data=area.spaces[0]):
                bpy.ops.view3d.view_all(center=False)
            return {'FINISHED'}
        self.report({'WARNING'}, "no 3D viewport found")
        return {'CANCELLED'}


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
        # Blender has no primitive_sphere_add: its sphere is the UV sphere.
        name = {'SPHERE': 'uv_sphere'}.get(self.primitive, self.primitive.lower())
        op = getattr(bpy.ops.mesh, f"primitive_{name}_add", None)
        if op is None:
            self.report({'WARNING'}, f"no operator for {self.primitive}")
            return {'CANCELLED'}
        op()
        return {'FINISHED'}

    def invoke(self, context, event):
        return context.window_manager.invoke_search_popup(self)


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
        state = _settings(context)
        state.keyboard_shown = not state.keyboard_shown
        self.report({"INFO"}, "Keyboard shown" if state.keyboard_shown else "Keyboard hidden")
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


class TOUCH_OT_restore_layout(bpy.types.Operator):
    bl_idname = "touch.restore_layout"
    bl_label = "Fix layout"
    bl_description = "Undo a panel that snapped to full screen"

    def execute(self, context):
        screen = getattr(context, "screen", None)
        if screen is None or len(screen.areas) != 1:
            self.report({"INFO"}, "Layout is already normal")
            return {"CANCELLED"}
        try:
            bpy.ops.screen.screen_full_area(use_hide_panels=False)
        except Exception as exc:
            self.report({"WARNING"}, f"could not restore: {exc}")
            return {"CANCELLED"}
        self.report({"INFO"}, "Layout restored")
        return {"FINISHED"}


def _touch_set_drag_mode(rect_select):
    """Point a one-finger drag at the rectangle or at the orbit."""
    try:
        km = bpy.context.window_manager.keyconfigs.active.keymaps.get("3D View")
        if km is None:
            return
        for item in list(km.keymap_items):
            if item.type == 'LEFTMOUSE' and item.value == 'CLICK_DRAG' and not (
                    item.any or item.ctrl or item.shift or item.alt or item.oskey):
                km.keymap_items.remove(item)
        if rect_select:
            # Prisma3D adds what the box touches to the selection instead of replacing it.
            item = km.keymap_items.new("view3d.select_box", 'LEFTMOUSE', 'CLICK_DRAG')
            try:
                item.properties.mode = 'ADD'
            except Exception:
                pass
        # Otherwise nothing is bound on purpose: a one-finger drag orbits from the
        # Android touch layer, which presses the middle button for a drag that
        # starts straight away. Binding touch.orbit here used to shadow that with a
        # Python modal that is no longer registered.
    except Exception:
        pass


class TOUCH_OT_multi_select(bpy.types.Operator):
    bl_idname = "touch.multi_select"
    bl_label = "Multi select"
    bl_description = "Rectangle select mode: drag draws a box instead of orbiting"

    def execute(self, context):
        prefs = _prefs(context)
        if prefs is None:
            return {"CANCELLED"}
        prefs.rect_select = not prefs.rect_select
        _touch_set_drag_mode(prefs.rect_select)
        self.report({"INFO"}, "Rectangle select on" if prefs.rect_select else "Orbit on drag")
        return {"FINISHED"}


class TOUCH_OT_viewport_only(bpy.types.Operator):
    bl_idname = "touch.viewport_only"
    bl_label = "Viewport only"
    bl_description = "Collapse every panel, header and toolbar so only the model is visible"

    def execute(self, context):
        space = getattr(context, "space_data", None)
        if space is None or space.type != 'VIEW_3D':
            self.report({"WARNING"}, "Open the 3D viewport first")
            return {"CANCELLED"}
        hidden = not getattr(space, "show_region_ui", True)
        for attr in ("show_region_ui", "show_region_toolbar", "show_region_tool_header"):
            if hasattr(space, attr):
                setattr(space, attr, hidden)
        self.report({"INFO"}, "Panels back" if hidden else "Panels collapsed")
        return {"FINISHED"}


class TOUCH_OT_face_push(bpy.types.Operator):
    bl_idname = "touch.face_push"
    bl_label = "Push face"
    bl_description = "Select the face under the finger and drag it along its normal"

    def execute(self, context):
        obj = context.object
        if obj is None or obj.type != 'MESH':
            self.report({"WARNING"}, "Select a mesh object first")
            return {"CANCELLED"}
        try:
            if obj.mode != 'EDIT':
                bpy.ops.object.mode_set(mode='EDIT')
            bpy.ops.mesh.select_mode(type='FACE')
            bpy.ops.view3d.select('INVOKE_DEFAULT')
            bpy.ops.transform.translate('INVOKE_DEFAULT',
                                        orient_type='NORMAL',
                                        constraint_axis=(False, False, True))
        except Exception as exc:
            self.report({"WARNING"}, f"push unavailable: {exc}")
            return {"CANCELLED"}
        return {"FINISHED"}


# Prisma3D's navigation constants, recovered from libil2cpp.so (v3.3.7).
#
# These are not guesses. ViewPortManager.PanAndZoom (0x5135a10) multiplies the pan
# delta by a literal pool float 0.55, and Rotate (0x5136094) multiplies its two
# rotation components by 0.2. GetDistanceMul (0x51365f0) damps zoom by 0.8 and
# clamps at 0.05, and Rotate compares elapsed time against 0.3 to decide that a
# gesture has ended. The unit each multiplier applies to (per pixel, per
# normalised delta) is inferred, so they are exposed as preferences to tune.
PRISMA_PAN_PER_PX = 0.55        # 0xf142e0, PanAndZoom pan multiplier
PRISMA_ROTATE_RAD_PER_100PX = 0.2   # 0xf140f8, Rotate rotation multiplier
PRISMA_GESTURE_TIMEOUT = 0.3    # 0xf14288, Rotate elapsed-time cutoff
PRISMA_ZOOM_DAMP = 0.8          # 0xf13ff8, GetDistanceMul damping
PRISMA_ZOOM_MIN = 0.05          # 0xf14130, GetDistanceMul clamp


def _prisma_orbit_delta(rotation, dx, dy, rad_per_px):
    """Rotate the view the way Prisma does: yaw about the view up, pitch about its right."""
    from mathutils import Quaternion, Vector
    up = rotation @ Vector((0.0, 1.0, 0.0))
    right = rotation @ Vector((1.0, 0.0, 0.0))
    yaw = Quaternion(up, -dx * rad_per_px)
    pitch = Quaternion(right, -dy * rad_per_px)
    return (yaw @ pitch) @ rotation


def _prisma_pan_delta(rotation, distance, dx, dy, per_px):
    """Slide the view target so the scene follows the finger, scaled by how far away it is."""
    from mathutils import Vector
    right = rotation @ Vector((1.0, 0.0, 0.0))
    up = rotation @ Vector((0.0, 1.0, 0.0))
    scale = (distance * per_px) / 1000.0
    return (right * dx + up * dy) * scale


class TOUCH_OT_navigate(bpy.types.Operator):
    """Prisma3D's gesture model: drag rotates, hold-then-drag selects a rectangle.

    Prisma does not use Blender's split between "drag selects" and "middle-drag
    orbits". It decides from one gesture:

      * a quick drag rotates the view, the way dragging the x/y/z rings does
      * press, wait, then drag draws a selection rectangle
      * press and hold without moving opens the context menu
      * a tap selects whatever is under the finger

    One operator owns the press so the decision is made once, from how long the
    finger stayed down before it moved. Blender's own view3d.rotate is not used:
    it applies its own speed curve, which is why the view never felt like Prisma.
    """
    bl_idname = "touch.navigate"
    bl_label = "Navigate"
    bl_options = {'REGISTER', 'UNDO'}

    # How far a finger must travel before it counts as a drag, in pixels.
    DRAG_PX = 6
    # Hold this long before dragging and the drag becomes a rectangle select.
    HOLD_SELECT_S = 0.25
    # Hold this long without moving and the context menu opens.
    HOLD_MENU_S = 6.0

    @classmethod
    def poll(cls, context):
        return (context.area is not None and context.area.type == 'VIEW_3D'
                and context.region is not None and context.region.type == 'WINDOW')

    def invoke(self, context, event):
        self._r3d = context.region_data
        if self._r3d is None:
            return {'CANCELLED'}
        self._start = (event.mouse_x, event.mouse_y)
        self._last = self._start
        self._press = time.monotonic()
        self._mode = None
        self._pan = bool(event.shift) or event.type == 'MIDDLEMOUSE'
        self._timer = context.window_manager.event_timer_add(0.1, window=context.window)
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def _stop_timer(self, context):
        if self._timer is not None:
            context.window_manager.event_timer_remove(self._timer)
            self._timer = None

    def modal(self, context, event):
        if event.type == 'TIMER':
            held = time.monotonic() - self._press
            if self._mode is None and held >= self.HOLD_MENU_S:
                self._stop_timer(context)
                self._open_menu(context)
                return {'FINISHED'}
            return {'RUNNING_MODAL'}

        if event.type in {'MOUSE_MOVE', 'INBETWEEN_MOUSEMOVE'}:
            dx = event.mouse_x - self._last[0]
            dy = event.mouse_y - self._last[1]
            self._last = (event.mouse_x, event.mouse_y)

            if self._mode is None:
                travel = abs(event.mouse_x - self._start[0]) + abs(event.mouse_y - self._start[1])
                if travel <= self.DRAG_PX:
                    return {'RUNNING_MODAL'}
                held = time.monotonic() - self._press
                if held >= self.HOLD_SELECT_S:
                    # Held first, so this drag is a rectangle select, not a rotate.
                    self._stop_timer(context)
                    self._mode = 'select'
                    bpy.ops.view3d.select_box('INVOKE_DEFAULT')
                    return {'CANCELLED'}
                self._mode = 'orbit'

            if dx or dy:
                if self._pan:
                    self._r3d.view_location += _prisma_pan_delta(
                        self._r3d.view_rotation, self._r3d.view_distance,
                        -dx, dy, PRISMA_PAN_PER_PX)
                else:
                    self._r3d.view_rotation = _prisma_orbit_delta(
                        self._r3d.view_rotation, dx, dy,
                        PRISMA_ROTATE_RAD_PER_100PX / 100.0)
                context.area.tag_redraw()
            return {'RUNNING_MODAL'}

        if event.type == 'LEFTMOUSE' and event.value == 'RELEASE':
            self._stop_timer(context)
            if self._mode is None:
                # A tap that never became a drag: select what is under the finger.
                try:
                    bpy.ops.view3d.select('INVOKE_DEFAULT')
                except Exception:
                    pass
            return {'FINISHED'}

        if event.type in {'ESC', 'RIGHTMOUSE'}:
            self._stop_timer(context)
            return {'CANCELLED'}

        return {'RUNNING_MODAL'}

    def _open_menu(self, context):
        """The menu a long press used to open, now only after the long hold."""
        for name in ("VIEW3D_MT_object_context_menu", "VIEW3D_MT_context_menu"):
            try:
                bpy.ops.wm.call_menu(name=name)
                return
            except Exception:
                continue


# --------------------------------------------------------------------------- add-ons menu

# Every bundled add-on, by the panel class that draws it. The sidebar they live in is
# not reachable on a phone (N opens a different panel), so the header menu is the only
# reliable way in. Labels say what the thing does, not what it was called.
ADDON_PANELS = (
    ("SCULTA_PT_panel", "Sculta 3D Parts (engine)", 'MESH_ICOSPHERE'),
    ("MOTION_PT_panel", "Motion FX (After Effects)", 'SHADERFX'),
    ("IMPORT_PT_panel", "Import & Share", 'IMPORT'),
    ("MOCAP_PT_panel", "Mocap (video tracking)", 'CAMERA_DATA'),
    ("TERRAIN_PT_panel", "Terrain Erosion", 'RNDCURVE'),
    ("KEYS_PT_panel", "Big Keys (numbers)", 'EVENT_A'),
    ("PERF_PT_panel", "Performance", 'SETTINGS'),
    ("TOUCH_PT_panel", "Touch & Navigation", 'HAND'),
    ("MCP_PT_panel", "MCP (agent control)", 'WORLD'),
)


class TOUCH_MT_addons(bpy.types.Menu):
    """Open any bundled add-on's panel without hunting for the sidebar."""
    bl_idname = "TOUCH_MT_addons"
    bl_label = "Add-ons"

    def draw(self, context):
        layout = self.layout
        any_shown = False
        for panel, label, icon in ADDON_PANELS:
            if not hasattr(bpy.types, panel):
                # The add-on did not load; listing it would raise on click.
                continue
            any_shown = True
            layout.operator("wm.call_panel", text=label, icon=icon).name = panel
        if not any_shown:
            layout.label(text="No add-ons loaded", icon='ERROR')


def _draw_addons_button(self, context):
    self.layout.menu("TOUCH_MT_addons", text="Add-ons", icon='TOOL_SETTINGS')


def _draw_addons_menubar(self, context):
    """Draw Add-ons in the viewport menubar row, next to View and Add.

    The header button alone was not enough: on a phone the header is narrow and
    the button was being clipped, so the panels stayed unreachable. The menubar
    row is always drawn and always wide enough.
    """
    self.layout.menu("TOUCH_MT_addons", text="Add-ons")


_addons_menu_installed = False


def _install_addons_menu():
    """Append the button to the viewport header.

    `Header.draw` is a plain function, not a list, until something is appended to it,
    so a membership test raises. Track the install ourselves instead.
    """
    global _addons_menu_installed
    header = getattr(bpy.types, "VIEW3D_HT_header", None)
    if header is None or _addons_menu_installed:
        return
    installed = False
    for owner, fn in ((header, _draw_addons_button),
                      (getattr(bpy.types, "VIEW3D_MT_editor_menus", None), _draw_addons_menubar)):
        if owner is None:
            continue
        try:
            owner.append(fn)
            installed = True
        except Exception:
            pass
    _addons_menu_installed = installed


def _remove_addons_menu():
    global _addons_menu_installed
    header = getattr(bpy.types, "VIEW3D_HT_header", None)
    if header is None:
        return
    for owner, fn in ((header, _draw_addons_button),
                      (getattr(bpy.types, "VIEW3D_MT_editor_menus", None), _draw_addons_menubar)):
        if owner is None:
            continue
        try:
            owner.remove(fn)
        except Exception:
            pass
    _addons_menu_installed = False


# --------------------------------------------------------------------------- panel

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
        box.operator("touch.system_keyboard", icon="EVENT_OS")
        box.label(text="Blender's keyboard carries Ctrl/Shift/Alt", icon="INFO")

        col = layout.column(align=True)
        col.scale_y = scale
        row = col.row(align=True)
        row.operator("touch.select_mode", text="Select", icon='RESTRICT_SELECT_OFF')
        row.operator("touch.frame_all", text="Frame", icon='FULLSCREEN_ENTER')

        col.operator("touch.quick_add", text="Add object", icon='ADD')
        col.operator("ed.undo", text="Undo", icon='LOOP_BACK')
        col.operator("ed.redo", text="Redo", icon='LOOP_FORWARDS')
        col.operator("touch.restore_layout", text="Fix layout", icon='WINDOW')
        col.operator("touch.viewport_only", text="Viewport only", icon='HIDE_ON')
        col.operator("touch.multi_select", text="Multi select", icon='SELECT_SET',
                     depress=bool(prefs.rect_select) if prefs else False)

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


class TOUCH_AP_preferences(bpy.types.AddonPreferences):
    bl_idname = __package__

    ui_scale: FloatProperty(name="UI scale", default=DEFAULT_UI_SCALE, min=0.8, max=1.6)
    button_scale: FloatProperty(name="Button height", default=DEFAULT_BUTTON_SCALE, min=1.0, max=2.4)
    auto_hide_headers: BoolProperty(name="Auto-hide headers", default=True)
    prisma_navigation: BoolProperty(name="Prisma3D navigation", default=True,
                                    description="Tap selects, drag orbits the view")
    rect_select: BoolProperty(name="Rectangle select", default=False,
                              description="Drag draws a selection box instead of orbiting")

    def draw(self, context):
        col = self.layout.column()
        col.prop(self, "ui_scale")
        col.prop(self, "button_scale")
        col.prop(self, "auto_hide_headers")
        col.prop(self, "prisma_navigation")


# --------------------------------------------------------------------------- navigation
#
# Prisma3D's model, applied to the 3D viewport only: a tap selects, a drag orbits.
# Blender binds selection to a press, so a drag that starts on a menu row also selects
# it. Moving selection to CLICK and orbit to CLICK_DRAG means a finger that travels is
# navigating, and only a tap picks something.

def _enforce_navigation():
    """Hand the viewport's navigation back to the port's own touch layer.

    One-finger orbit lives in GHOST_SystemAndroid.cc now, decided there from the
    finger count, so this add-on must not bind the left press at all. Binding it
    here (the earlier touch.navigate modal) meant the first finger was swallowed
    by a Python operator and the two and three finger gestures never reached
    Blender, which is what removed two-finger pan and pinch.

    What is left to do is undo the bindings earlier versions installed, so an
    upgraded install does not keep a stale operator on the press.
    """
    try:
        km = bpy.context.window_manager.keyconfigs.active.keymaps.get("3D View")
        if km is None:
            return
        for item in list(km.keymap_items):
            if item.idname in {"touch.navigate", "touch.orbit"}:
                try:
                    km.keymap_items.remove(item)
                except Exception:
                    pass
    except Exception:
        pass


def _startup_tick():
    """Apply the interface size and the navigation once the window exists."""
    try:
        bpy.context.preferences.system.ui_scale = DEFAULT_UI_SCALE
    except Exception:
        pass
    try:
        prefs = bpy.context.preferences.addons[__package__].preferences
        if prefs.prisma_navigation:
            _enforce_navigation()
            if prefs.rect_select:
                _touch_set_drag_mode(True)
    except Exception:
        pass
    return None


classes = (
    TOUCH_PG_settings,
    TOUCH_OT_region_toggle,
    TOUCH_OT_apply_scale,
    TOUCH_OT_toggle_headers,
    TOUCH_OT_select_mode,
    TOUCH_OT_frame_all,
    TOUCH_OT_quick_add,
    TOUCH_OT_keyboard,
    TOUCH_OT_use_system_keyboard,
    TOUCH_OT_restore_layout,
    TOUCH_OT_multi_select,
    TOUCH_OT_viewport_only,
    TOUCH_OT_face_push,
    TOUCH_MT_addons,
    TOUCH_PT_panel,
    TOUCH_AP_preferences,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.Scene.touch_ui = bpy.props.PointerProperty(type=TOUCH_PG_settings)
    _install_chevrons()
    _install_addons_menu()
    try:
        bpy.app.timers.register(_startup_tick, first_interval=3.0)
    except Exception:
        pass


def unregister():
    try:
        bpy.app.timers.unregister(_startup_tick)
    except Exception:
        pass
    _remove_chevrons()
    _remove_addons_menu()
    if hasattr(bpy.types.Scene, "touch_ui"):
        del bpy.types.Scene.touch_ui
    for cls in reversed(classes):
        try:
            bpy.utils.unregister_class(cls)
        except Exception:
            pass


if __name__ == "__main__":
    register()
