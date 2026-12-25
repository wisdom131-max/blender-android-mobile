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
# The interface must never grow past what the slider allows. Anything above this is
# not a choice the user made, it is drift, and drift is what made the UI cover the
# whole screen and get bigger on every attempt.
MAX_UI_SCALE = 1.25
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


# A draw handler installed on a Blender class survives this module being loaded
# again, but the module-level flags below do not: a second load finds them reset and
# appends every handler a second time. That is what put two MENU buttons in the
# status bar. The record of what was installed therefore lives on the class, which
# is shared, so a second install replaces its own handler instead of stacking one.
_INSTALLED = "_touch_installed_draws"


def _installed_map(owner):
    registry = getattr(owner, _INSTALLED, None)
    if registry is None:
        registry = {}
        try:
            setattr(owner, _INSTALLED, registry)
        except Exception:
            return None
    return registry


def _append_once(owner, function, key):
    """Append a draw callback to a Blender class exactly once, across reloads."""
    if owner is None or not hasattr(owner, "append"):
        return False
    registry = _installed_map(owner)
    if registry is None:
        return False
    previous = registry.get(key)
    if previous is not None and previous is not function:
        try:
            owner.remove(previous)
        except Exception:
            pass
    try:
        owner.append(function)
    except Exception:
        return False
    registry[key] = function
    return True


def _detach(owner, key):
    if owner is None:
        return
    registry = getattr(owner, _INSTALLED, None)
    if not registry:
        return
    previous = registry.pop(key, None)
    if previous is None:
        return
    try:
        owner.remove(previous)
    except Exception:
        pass


def _install_chevrons():
    for cls in _header_classes():
        _append_once(cls, _draw_chevrons, "chevrons")


def _remove_chevrons():
    for cls in _header_classes():
        _detach(cls, "chevrons")
    _chevron_headers.clear()


# --------------------------------------------------------------------------- operators

def _ui_scale_holder():
    """The preference that actually holds the interface scale.

    Blender 5 moved it: preferences.view.ui_scale is the writable setting, while
    preferences.system.ui_scale is read-only and computed. The old code wrote to the
    read-only one, every write raised AttributeError, and the exception was swallowed,
    so the size button did nothing and the startup size was never applied. Both names
    are tried so this works on either version.
    """
    for name in ("view", "system"):
        holder = getattr(bpy.context.preferences, name, None)
        if holder is not None and hasattr(holder, "ui_scale"):
            return holder
    return None


def _get_ui_scale():
    holder = _ui_scale_holder()
    try:
        return float(holder.ui_scale) if holder is not None else DEFAULT_UI_SCALE
    except Exception:
        return DEFAULT_UI_SCALE


def _set_ui_scale(value):
    """Set the interface scale, clamped to what the slider allows."""
    value = max(0.5, min(MAX_UI_SCALE, float(value)))
    holder = _ui_scale_holder()
    if holder is None:
        return False
    try:
        holder.ui_scale = value
        return True
    except Exception:
        return False


class TOUCH_OT_reset_ui(bpy.types.Operator):
    bl_idname = "touch.reset_ui"
    bl_label = "Reset interface size"
    bl_description = "Put the interface back to its normal size when it has grown too large"

    def execute(self, _context):
        prefs = _prefs(_context)
        if prefs is not None:
            try:
                prefs.ui_scale = DEFAULT_UI_SCALE
            except Exception:
                pass
        if not _set_ui_scale(1.0):
            self.report({"WARNING"}, "Could not reset the size")
            return {"CANCELLED"}
        self.report({"INFO"}, "Interface size reset")
        return {"FINISHED"}


class TOUCH_OT_apply_scale(bpy.types.Operator):
    bl_idname = "touch.apply_scale"
    bl_label = "Apply UI scale"
    bl_description = "Resize the whole interface (takes effect immediately)"

    def execute(self, context):
        prefs = _prefs(context)
        scale = prefs.ui_scale if prefs else DEFAULT_UI_SCALE
        scale = max(0.8, min(MAX_UI_SCALE, float(scale)))
        if not _set_ui_scale(scale):
            self.report({'WARNING'}, "could not set the interface scale")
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
# (panel class, label, icon, sidebar tab). The tab is the panel's bl_category: it is
# what the sidebar actually groups by, and without it the menu could only pop the
# panel up instead of opening the tab the user was looking at.
ADDON_PANELS = (
    ("SCULTA_PT_panel", "Sculta 3D Parts (engine)", 'MESH_ICOSPHERE', "Sculta"),
    ("MOTION_PT_panel", "Motion FX (After Effects)", 'SHADERFX', "Motion FX"),
    ("IMPORT_PT_panel", "Import & Share", 'IMPORT', "Import"),
    ("MOCAP_PT_panel", "Mocap (video tracking)", 'CAMERA_DATA', "Mocap"),
    ("TERRAIN_PT_panel", "Terrain Erosion", 'RNDCURVE', "Terrain"),
    ("KEYS_PT_panel", "Big Keys (numbers)", 'EVENT_A', "Big Keys"),
    ("PERF_PT_panel", "Performance", 'SETTINGS', "Performance"),
    ("TOUCH_PT_panel", "Touch & Navigation", 'HAND', "Touch"),
    ("MCP_PT_panel", "MCP (agent control)", 'WORLD', "MCP"),
)


class TOUCH_OT_open_panel(bpy.types.Operator):
    bl_idname = "touch.open_panel"
    bl_label = "Open Panel"
    bl_description = "Open the sidebar on a specific tab"

    category: bpy.props.StringProperty(default="")

    def execute(self, context):
        area = _target_area(context)
        if area is None or area.type != 'VIEW_3D':
            self.report({"WARNING"}, "Switch to the 3D viewport first")
            return {"CANCELLED"}
        space = area.spaces.active
        if space is None:
            return {"CANCELLED"}
        # Show the sidebar, then select the tab. Doing only the first is what made the
        # menu open a sidebar that was not the one on screen.
        space.show_region_ui = True
        if self.category:
            for region in area.regions:
                if region.type == 'UI':
                    try:
                        region.active_panel_category = self.category
                    except Exception:
                        pass
                    break
        return {"FINISHED"}


class TOUCH_MT_addons(bpy.types.Menu):
    """Open any bundled add-on's panel without hunting for the sidebar."""
    bl_idname = "TOUCH_MT_addons"
    bl_label = "Add-ons"

    def draw(self, context):
        layout = self.layout
        any_shown = False
        for panel, label, icon, category in ADDON_PANELS:
            if not hasattr(bpy.types, panel):
                # The add-on did not load; listing it would raise on click.
                continue
            any_shown = True
            layout.operator("touch.open_panel", text=label, icon=icon).category = category
        if not any_shown:
            layout.label(text="No add-ons loaded", icon='ERROR')
        # The way out belongs in every menu that can be reached, not only the
        # status bar one: someone hunting for the exit will open whichever is nearest.
        layout.separator()
        layout.menu("TOUCH_MT_layout", text="Layout and fullscreen", icon='WINDOW')
        layout.menu("TOUCH_MT_panels", text="Panels", icon='MENU_PANEL')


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
    installed = False
    for owner, fn, key in (
            (getattr(bpy.types, "VIEW3D_HT_header", None), _draw_addons_button, "addons_button"),
            (getattr(bpy.types, "VIEW3D_MT_editor_menus", None), _draw_addons_menubar,
             "addons_menubar")):
        if _append_once(owner, fn, key):
            installed = True
    _addons_menu_installed = installed


def _remove_addons_menu():
    global _addons_menu_installed
    for owner, key in (
            (getattr(bpy.types, "VIEW3D_HT_header", None), "addons_button"),
            (getattr(bpy.types, "VIEW3D_MT_editor_menus", None), "addons_menubar")):
        _detach(owner, key)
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
            box.prop(prefs, "ui_scale", text="UI scale", slider=False)
            # Chrome only: headers, bars and pop-ups grow, editor contents do not. This is the
            # control to reach for when buttons are too small to hit, because the viewport, node
            # canvas and outliner keep their own size. Drawn only when the build has the setting.
            view = getattr(context.preferences, "view", None)
            if view is not None and hasattr(view, "ui_scale_menu"):
                box.prop(view, "ui_scale_menu", text="Menu scale", slider=False)
            box.prop(prefs, "button_scale", text="Button height")
            sub = box.column(align=True)
            sub.scale_y = scale * 0.8
            sub.operator("touch.apply_scale", icon='FULLSCREEN_ENTER')
            sub.operator("touch.reset_ui", text="Reset size", icon='FILE_REFRESH')
            sub.operator("touch.toggle_headers", icon='MENU_PANEL')


class TOUCH_AP_preferences(bpy.types.AddonPreferences):
    bl_idname = __package__

    ui_scale: FloatProperty(name="UI scale", default=DEFAULT_UI_SCALE, min=0.8, max=1.25)
    button_scale: FloatProperty(name="Button height", default=DEFAULT_BUTTON_SCALE, min=1.0, max=2.4)
    auto_hide_headers: BoolProperty(name="Auto-hide headers", default=True)
    prisma_navigation: BoolProperty(name="Prisma3D navigation", default=True,
                                    description="Tap selects, drag orbits the view")
    rect_select: BoolProperty(name="Rectangle select", default=False,
                              description="Drag draws a selection box instead of orbiting")

    def draw(self, context):
        col = self.layout.column()
        col.prop(self, "ui_scale", slider=False)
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


def _ui_scale_guard():
    """Keep the interface from growing without limit.

    Blender recomputes ui_scale when the window changes, and on this port every
    rotation fed the new value back in, so the interface got bigger each time until it
    covered the screen. A value above MAX_UI_SCALE cannot be something the slider
    asked for, so it is treated as drift and pulled back to the default.
    """
    try:
        if _get_ui_scale() > MAX_UI_SCALE:
            _set_ui_scale(DEFAULT_UI_SCALE)
    except Exception:
        pass
    return 2.0


def _startup_tick():
    """Apply the interface size and the navigation once the window exists."""
    try:
        prefs_now = bpy.context.preferences.addons.get(__package__)
        current = _get_ui_scale()
        # The preference panel is the source of truth. This used to force the add-on's own
        # default over whatever was saved on every launch, which is why a size chosen in
        # Blender's own Resolution Scale came back bigger after a restart. Now only an
        # out-of-band value is corrected, and the add-on's field follows what is saved.
        # Only the high end is drift: a small size is a choice someone made.
        if not (0.5 <= current <= MAX_UI_SCALE):
            _set_ui_scale(prefs_now.preferences.ui_scale if prefs_now else DEFAULT_UI_SCALE)
        elif prefs_now is not None:
            prefs_now.preferences.ui_scale = round(current, 2)
    except Exception:
        pass
    try:
        if not bpy.app.timers.is_registered(_ui_scale_guard):
            bpy.app.timers.register(_ui_scale_guard, first_interval=3.0, persistent=True)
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


# ------------------------------------------------------------------- escape menu
#
# Everything here exists because the app had no way out. The 3D viewport owns the
# only recovery controls (the Add-ons menu, the Touch panel, "Fix layout"), so
# switching that area to another editor - the Dope Sheet, a node tree - took every
# one of them away at once, and the Android back button is passed to the IME rather
# than navigating. The status bar is the one surface drawn in every editor, so the
# menu that gets you out lives there. See _install_statusbar_menu.

# Editors offered by the "Switch editor" submenu, in the order they are listed. The
# label and the icon are read from RNA at draw time, so an icon can never be one
# Blender does not have.
_EDITOR_ORDER = ("VIEW_3D", "DOPESHEET_EDITOR", "GRAPH_EDITOR", "NLA_EDITOR",
                 "IMAGE_EDITOR", "NODE_EDITOR", "SEQUENCE_EDITOR", "OUTLINER",
                 "PROPERTIES", "TEXT_EDITOR", "CONSOLE")


def _editor_items():
    """(space type, label, icon) for each editor we offer."""
    prop = bpy.types.Space.bl_rna.properties.get("type")
    known = {}
    if prop is not None:
        for item in prop.enum_items:
            known[item.identifier] = (item.name, item.icon)
    items = []
    for space_type in _EDITOR_ORDER:
        label, icon = known.get(space_type, (space_type.replace("_", " ").title(), 'NONE'))
        items.append((space_type, label, icon))
    return items


# The context menu each editor offers, by area type. A right-click cannot be
# simulated on a phone, and screen.region_context_menu needs a cursor position,
# which the status bar does not have, so the menu is named directly instead.
_CONTEXT_MENUS = {
    "DOPESHEET_EDITOR": "DOPESHEET_MT_context_menu",
    "GRAPH_EDITOR": "GRAPH_MT_context_menu",
    "NLA_EDITOR": "NLA_MT_context_menu",
    "NODE_EDITOR": "NODE_MT_context_menu",
    "OUTLINER": "OUTLINER_MT_context_menu",
    "CONSOLE": "CONSOLE_MT_context_menu",
    "TEXT_EDITOR": "TEXT_MT_context_menu",
    "INFO": "INFO_MT_context_menu",
    "SEQUENCE_EDITOR": "SEQUENCER_MT_context_menu",
    "FILE_BROWSER": "FILEBROWSER_MT_context_menu",
    "ASSET_BROWSER": "ASSETBROWSER_MT_context_menu",
}

# The 3D viewport picks its menu from the interaction mode.
_VIEW3D_CONTEXT_MENUS = {
    'EDIT_MESH': "VIEW3D_MT_edit_mesh_context_menu",
    'EDIT_CURVE': "VIEW3D_MT_edit_curve_context_menu",
    'EDIT_CURVES': "VIEW3D_MT_edit_curves_context_menu",
    'EDIT_LATTICE': "VIEW3D_MT_edit_lattice_context_menu",
    'POSE': "VIEW3D_MT_pose_context_menu",
    'PAINT_WEIGHT': "VIEW3D_PT_paint_weight_context_menu",
    'PAINT_VERTEX': "VIEW3D_PT_paint_vertex_context_menu",
    'SCULPT': "VIEW3D_PT_sculpt_context_menu",
}


def _context_menu_idname(area_type, object_mode=None):
    """The context menu that belongs to this editor, or None when it has none."""
    if area_type == 'VIEW_3D':
        return _VIEW3D_CONTEXT_MENUS.get(object_mode or 'OBJECT',
                                         "VIEW3D_MT_object_context_menu")
    return _CONTEXT_MENUS.get(area_type)


def _pick_area(areas):
    """The biggest area that is not the status bar.

    Kept free of bpy so the choice can be tested without a window.
    """
    best, best_size = None, -1
    for area in areas:
        if getattr(area, "type", None) == 'STATUSBAR':
            continue
        size = int(getattr(area, "width", 0)) * int(getattr(area, "height", 0))
        if size > best_size:
            best, best_size = area, size
    return best


def _area_override(context, area, region=None):
    """Context to run an editor operator in, from a status bar button.

    The button is drawn in the status bar, so context.area is the status bar, not
    the editor the user wants changed. Everything the screen operators read has to
    be handed back explicitly.
    """
    override = {"area": area}
    window = getattr(context, "window", None)
    if window is not None:
        override["window"] = window
        screen = getattr(window, "screen", None)
        if screen is not None:
            override["screen"] = screen
    if region is not None:
        override["region"] = region
    return override


def _target_area(context):
    """The editor a status bar button should act on."""
    window = getattr(context, "window", None)
    screen = getattr(window, "screen", None) if window else None
    if screen is None:
        return None
    return _pick_area(list(screen.areas))


class TOUCH_OT_set_editor(bpy.types.Operator):
    bl_idname = "touch.set_editor"
    bl_label = "Switch Editor"
    bl_description = "Change the main editor, so no screen can hold you"

    space_type: bpy.props.StringProperty(default='VIEW_3D')

    def execute(self, context):
        area = _target_area(context)
        if area is None:
            self.report({'WARNING'}, "No editor to change")
            return {'CANCELLED'}
        if area.type == self.space_type:
            self.report({'INFO'}, "Already showing that editor")
            return {'FINISHED'}
        try:
            with bpy.context.temp_override(**_area_override(context, area)):
                bpy.ops.screen.space_type_set_or_cycle(space_type=self.space_type)
        except Exception as exc:
            self.report({'ERROR'}, f"Could not switch editor: {exc}")
            return {'CANCELLED'}
        return {'FINISHED'}


class TOUCH_OT_exit_fullscreen(bpy.types.Operator):
    bl_idname = "touch.exit_fullscreen"
    bl_label = "Exit Fullscreen"
    bl_description = "Leave a maximised editor and get the other editors back"

    def execute(self, context):
        area = _target_area(context)
        if area is None:
            return {'CANCELLED'}
        try:
            with bpy.context.temp_override(**_area_override(context, area)):
                bpy.ops.screen.screen_full_area(use_hide_panels=False)
        except Exception as exc:
            self.report({'WARNING'}, f"Nothing to restore: {exc}")
            return {'CANCELLED'}
        return {'FINISHED'}


class TOUCH_OT_open_sidebar(bpy.types.Operator):
    bl_idname = "touch.open_sidebar"
    bl_label = "Open Sidebar"
    bl_description = "Reopen the sidebar that holds the add-on panels"

    def execute(self, context):
        area = _target_area(context)
        if area is None or area.type != 'VIEW_3D':
            self.report({'WARNING'}, "Switch to the 3D viewport first")
            return {'CANCELLED'}
        space = area.spaces.active
        if space is None or not hasattr(space, "show_region_ui"):
            return {'CANCELLED'}
        space.show_region_ui = True
        return {'FINISHED'}


class TOUCH_OT_context_menu(bpy.types.Operator):
    bl_idname = "touch.context_menu"
    bl_label = "This Editor's Menu"
    bl_description = "Open the editor's own right-click menu, without a long press"

    def execute(self, context):
        area = _target_area(context)
        if area is None:
            return {'CANCELLED'}
        mode = None
        if area.type == 'VIEW_3D':
            obj = getattr(context, "object", None)
            mode = getattr(obj, "mode", None) if obj is not None else None
        idname = _context_menu_idname(area.type, mode)
        if idname:
            try:
                with bpy.context.temp_override(**_area_override(context, area)):
                    bpy.ops.wm.call_menu(name=idname)
                return {'FINISHED'}
            except Exception:
                pass
        # Nothing named for this editor: ask the region for whatever it offers.
        try:
            window_region = next((r for r in area.regions if r.type == 'WINDOW'), None)
            if window_region is None:
                raise RuntimeError("this editor has no window region")
            with bpy.context.temp_override(**_area_override(context, area, window_region)):
                bpy.ops.screen.region_context_menu()
            return {'FINISHED'}
        except Exception as exc:
            self.report({'WARNING'}, f"No menu here: {exc}")
            return {'CANCELLED'}


class TOUCH_MT_editors(bpy.types.Menu):
    bl_label = "Switch editor"

    def draw(self, _context):
        layout = self.layout
        for space_type, label, icon in _editor_items():
            op = layout.operator("touch.set_editor", text=label, icon=icon)
            op.space_type = space_type


class TOUCH_OT_maximize_area(bpy.types.Operator):
    bl_idname = "touch.maximize_area"
    bl_label = "Maximise This Area"
    bl_description = "Fill the window with this editor (Ctrl+Space); the same key brings the others back"

    def execute(self, context):
        area = _target_area(context)
        if area is None:
            self.report({"WARNING"}, "No editor to maximise")
            return {"CANCELLED"}
        try:
            with bpy.context.temp_override(**_area_override(context, area)):
                bpy.ops.screen.screen_full_area(use_hide_panels=False)
        except Exception as exc:
            self.report({"WARNING"}, "Could not maximise: %s" % exc)
            return {"CANCELLED"}
        return {"FINISHED"}


class TOUCH_OT_previous_layout(bpy.types.Operator):
    bl_idname = "touch.previous_layout"
    bl_label = "Restore Previous Layout"
    bl_description = "Undo a fullscreen area and go back to the layout from before it"

    def execute(self, context):
        area = _target_area(context)
        if area is None:
            self.report({"WARNING"}, "No editor to restore")
            return {"CANCELLED"}
        try:
            with bpy.context.temp_override(**_area_override(context, area)):
                bpy.ops.screen.back_to_previous()
        except Exception as exc:
            self.report({"WARNING"}, "Nothing to restore: %s" % exc)
            return {"CANCELLED"}
        return {"FINISHED"}


class TOUCH_MT_layout(bpy.types.Menu):
    bl_label = "Layout and fullscreen"

    def draw(self, _context):
        layout = self.layout
        col = layout.column()
        col.scale_y = 1.5
        # The shortcuts are printed in the labels on purpose: the point of this menu
        # is to get someone out of a fullscreen area, and the key that does it is
        # worth learning while they are here.
        col.operator("touch.exit_fullscreen", text="Exit fullscreen   Ctrl+Space",
                     icon='WINDOW')
        col.operator("touch.maximize_area", text="Maximise this area   Ctrl+Space",
                     icon='WINDOW')
        col.operator("touch.previous_layout", text="Restore previous layout",
                     icon='FILE_REFRESH')
        col.operator("touch.reset_ui", text="Reset interface size", icon='FILE_REFRESH')
        col.separator()
        col.operator("touch.open_sidebar", text="Open sidebar   N", icon='MENU_PANEL')
        col.operator("touch.restore_layout", text="Fix layout", icon='FILE_REFRESH')

class TOUCH_OT_show_area(bpy.types.Operator):
    bl_idname = "touch.show_area"
    bl_label = "Show Panel"
    bl_description = "Show this panel on the right, creating it if it is not there"

    space_type: bpy.props.StringProperty(default='OUTLINER')
    # The Timeline is not its own editor: it is the Dope Sheet with mode TIMELINE.
    mode: bpy.props.StringProperty(default="")
    factor: bpy.props.FloatProperty(default=0.72, min=0.2, max=0.9)

    def _areas(self, context):
        window = getattr(context, "window", None)
        screen = getattr(window, "screen", None) if window else None
        return screen, (list(screen.areas) if screen else [])

    def _leave_fullscreen(self, context, areas):
        """A maximised area hides every other panel while keeping it alive."""
        if len(areas) != 1:
            return False
        try:
            with bpy.context.temp_override(**_area_override(context, areas[0])):
                bpy.ops.screen.screen_full_area(use_hide_panels=False)
            return True
        except Exception:
            return False

    def _apply_mode(self, area):
        if not self.mode:
            return
        space = area.spaces.active if area.spaces else None
        if space is None:
            return
        try:
            space.mode = self.mode
        except Exception:
            pass

    def execute(self, context):
        screen, areas = self._areas(context)
        if screen is None or not areas:
            self.report({"WARNING"}, "No screen to change")
            return {"CANCELLED"}

        # Step 1: if everything is maximised, restore the layout first. The panel may
        # already exist and simply be hidden behind the fullscreen area.
        if self._leave_fullscreen(context, areas):
            screen, areas = self._areas(context)

        # Step 2: already there. Just make sure it shows the right mode.
        for area in areas:
            if area.type == self.space_type:
                self._apply_mode(area)
                self.report({"INFO"}, "Already showing")
                return {"FINISHED"}

        # Step 3: create it by splitting the editor being looked at.
        target = _target_area(context) or areas[0]
        if target.type == 'STATUSBAR' or target.type == 'TOPBAR':
            target = areas[0]
        before = {area.as_pointer() for area in areas}
        try:
            with bpy.context.temp_override(**_area_override(context, target)):
                bpy.ops.screen.area_split(
                    direction='VERTICAL',
                    factor=self.factor,
                    cursor=(target.x + target.width // 2, target.y + target.height // 2),
                )
        except Exception as exc:
            self.report({"WARNING"}, "Could not split the editor: %s" % exc)
            return {"CANCELLED"}

        _screen, after = self._areas(context)
        created = [area for area in after if area.as_pointer() not in before]
        if not created:
            self.report({"WARNING"}, "No new panel appeared")
            return {"CANCELLED"}
        area = created[0]

        # Keep the new panel on the right-hand side whatever the split produced.
        if area.x < target.x:
            try:
                with bpy.context.temp_override(**_area_override(context, area)):
                    bpy.ops.screen.area_swap(
                        cursor=(area.x + area.width // 2, area.y + area.height // 2))
            except Exception:
                pass

        try:
            with bpy.context.temp_override(**_area_override(context, area)):
                bpy.ops.screen.space_type_set_or_cycle(space_type=self.space_type)
        except Exception as exc:
            self.report({"WARNING"}, "Could not show %s: %s" % (self.space_type, exc))
            return {"CANCELLED"}
        self._apply_mode(area)
        self.report({"INFO"}, "Panel shown")
        return {"FINISHED"}


class TOUCH_MT_panels(bpy.types.Menu):
    bl_label = "Panels"

    def draw(self, _context):
        layout = self.layout
        col = layout.column()
        col.scale_y = 1.5
        col.operator("touch.open_sidebar", text="N-panel sidebar   N", icon='MENU_PANEL')
        op = col.operator("touch.show_area", text="Outliner", icon='ALIGN_JUSTIFY')
        op.space_type = 'OUTLINER'
        op = col.operator("touch.show_area", text="Properties", icon='PROPERTIES')
        op.space_type = 'PROPERTIES'
        op = col.operator("touch.show_area", text="Timeline   (the player bar)", icon='PLAY')
        op.space_type = 'DOPESHEET_EDITOR'
        op.mode = 'TIMELINE'


class TOUCH_MT_escape(bpy.types.Menu):
    bl_label = "Get out of here"

    def draw(self, _context):
        layout = self.layout
        col = layout.column()
        col.scale_y = 1.5
        op = col.operator("touch.set_editor", text="Back to 3D View   Shift+F5",
                          icon='VIEW3D')
        op.space_type = 'VIEW_3D'
        col.menu("TOUCH_MT_layout", text="Layout and fullscreen", icon='WINDOW')
        col.menu("TOUCH_MT_panels", text="Panels", icon='MENU_PANEL')
        col.separator()
        col.operator("touch.context_menu", text="This editor's menu", icon='MENU_PANEL')
        col.separator()
        col.menu("TOUCH_MT_addons", text="Add-ons", icon='TOOL_SETTINGS')
        col.menu("TOUCH_MT_editors", text="Switch editor", icon='FILE_REFRESH')


def _draw_statusbar_menu(self, context):
    """The way out of any editor.

    Appended to the status bar, which is the only surface every editor draws, and
    put in its left region beside KEYBOARD so it cannot be scrolled off the edge.
    """
    region = getattr(context, "region", None)
    if region is None:
        return
    # Same rule the status bar itself follows: when a left region exists the button
    # belongs there and nowhere else, but a window restored from an older layout may
    # have only one region, and then this is the only chance to draw it.
    area = getattr(context, "area", None)
    regions = getattr(area, "regions", ()) if area is not None else ()
    if any(getattr(r, "alignment", None) == 'LEFT' for r in regions):
        if region.alignment != 'LEFT':
            return
    self.layout.menu("TOUCH_MT_escape", text="MENU", icon='MENU_PANEL')


_statusbar_owner = None


def _install_statusbar_menu():
    global _statusbar_owner
    cls = getattr(bpy.types, "STATUSBAR_HT_header", None)
    _statusbar_owner = cls if _append_once(cls, _draw_statusbar_menu, "statusbar_menu") else None


def _remove_statusbar_menu():
    global _statusbar_owner
    _detach(getattr(bpy.types, "STATUSBAR_HT_header", None), "statusbar_menu")
    _statusbar_owner = None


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
    TOUCH_OT_set_editor,
    TOUCH_OT_exit_fullscreen,
    TOUCH_OT_open_sidebar,
    TOUCH_OT_reset_ui,
    TOUCH_OT_context_menu,
    TOUCH_MT_editors,
    TOUCH_OT_maximize_area,
    TOUCH_OT_previous_layout,
    TOUCH_OT_show_area,
    TOUCH_MT_panels,
    TOUCH_OT_open_panel,
    TOUCH_MT_layout,
    TOUCH_MT_escape,
    TOUCH_PT_panel,
    TOUCH_AP_preferences,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.Scene.touch_ui = bpy.props.PointerProperty(type=TOUCH_PG_settings)
    _install_chevrons()
    _install_addons_menu()
    _install_statusbar_menu()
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
    _remove_statusbar_menu()
    if hasattr(bpy.types.Scene, "touch_ui"):
        del bpy.types.Scene.touch_ui
    for cls in reversed(classes):
        try:
            bpy.utils.unregister_class(cls)
        except Exception:
            pass


if __name__ == "__main__":
    register()
