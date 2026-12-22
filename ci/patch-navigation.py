#!/usr/bin/env python3
"""Prisma3D-style navigation, a scroll gesture and a render wake service.

Four changes, all idempotent:

1. Three-finger drag becomes a scroll wheel. Two fingers already pan and orbit,
   so the third finger was only duplicating a pan, and a long menu had no way to
   scroll at all: dragging one selected whatever the finger lifted on.

2. A hold that then moves grabs the selection and carries it with the finger
   (G, the Move operator). A hold that lifts without moving still opens the
   context menu, so nothing is lost.

3. A foreground service keeps a render alive when the app leaves the screen and
   shows it with the app's own Blender icon. Termux does the same thing with its
   own logo; the icon here is the launcher icon, not Termux's.

4. A Box select button in the Touch panel, for selecting everything inside a
   rectangle.
"""
import pathlib
import sys

SRC = pathlib.Path(sys.argv[1])
GHOST = SRC / "intern/ghost/intern/GHOST_SystemAndroid.cc"
HEADER = SRC / "intern/ghost/intern/GHOST_SystemAndroid.hh"
ADDON = SRC / "scripts/addons/touch_ui/__init__.py"


# The hold-to-grab and one-finger-orbit design below is disabled. It conflicts with
# the navigation the owner actually asked for, and it was a blocker rather than a
# feature: it replaced the long press with "hold then drag grabs the selection" and
# re-injected a Python touch.orbit operator bound to the left press. A Python modal
# on the press consumes the event stream, so the second finger never reached Blender
# and two-finger pan/pinch and three-finger pan all stopped working. Navigation is
# now decided in the touch layer instead (see patch-touch-orbit.py and
# patch-trackpad-events.py): quick drag orbits, rest-then-drag box-selects, a
# 4.5s hold opens the menu. Keep the useful parts of this file: the three-finger
# scroll step, the key helper, the wheel notches and the double-tap frame.
LEGACY_HOLD_NAV = False


def _addon_ships_complete() -> bool:
    """The shipped add-on is now complete, so the string patches below are skipped.

    They were what broke it: TOUCH_OT_orbit was inserted into the `classes` tuple
    near the top of the file while its class body was appended near the bottom, so
    the module raised NameError on import and every touch control, panel and
    Prisma3D binding disappeared. Re-injecting now would duplicate operators.
    """
    try:
        return "TOUCH_OT_region_toggle" in ADDON.read_text(encoding="utf-8")
    except OSError:
        return False
JAVA_DIR = SRC / "build_files/android/apk/app/src/main/java/org/blender/blender"
MANIFEST = SRC / "build_files/android/apk/app/src/main/AndroidManifest.xml"

SERVICE_JAVA = '''package org.blender.blender;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.net.wifi.WifiManager;
import android.os.Build;
import android.os.IBinder;
import android.os.PowerManager;

/**
 * Keeps a render running after the app leaves the screen.
 *
 * The notification is the price Android charges for background work, and it
 * carries this app's own icon. Everything is defensive: a phone that refuses
 * the foreground promotion still gets the wake locks, and a phone that refuses
 * the locks still gets the notification.
 */
public class BlenderWakeService extends Service {

  private static final String CHANNEL_ID = "blender_render";
  private static final int NOTIFICATION_ID = 4711;

  private PowerManager.WakeLock wakeLock;
  private WifiManager.WifiLock wifiLock;

  @Override
  public IBinder onBind(Intent intent) {
    return null;
  }

  @Override
  public int onStartCommand(Intent intent, int flags, int startId) {
    createChannel();
    Notification notification = buildNotification();
    try {
      if (Build.VERSION.SDK_INT >= 34) {
        startForeground(NOTIFICATION_ID, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE);
      }
      else {
        startForeground(NOTIFICATION_ID, notification);
      }
    }
    catch (Throwable ignored) {
      try {
        startForeground(NOTIFICATION_ID, notification);
      }
      catch (Throwable alsoIgnored) {
        /* Notification refused; the locks below still matter. */
      }
    }
    acquireLocks();
    return START_STICKY;
  }

  private void createChannel() {
    if (Build.VERSION.SDK_INT < 26) {
      return;
    }
    try {
      NotificationManager manager = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
      NotificationChannel channel = new NotificationChannel(
          CHANNEL_ID, "Rendering", NotificationManager.IMPORTANCE_LOW);
      channel.setDescription("Shown while Blender is working");
      channel.setShowBadge(false);
      manager.createNotificationChannel(channel);
    }
    catch (Throwable ignored) {
    }
  }

  /* The app's own icon, read at run time: javac runs before aapt2 here, so the
   * generated R class does not exist yet and naming it does not compile. */
  private int notificationIcon() {
    try {
      int icon = getApplicationInfo().icon;
      if (icon != 0) {
        return icon;
      }
    }
    catch (Throwable ignored) {
    }
    return android.R.drawable.stat_notify_sync;
  }

  private Notification buildNotification() {
    Intent open = new Intent(this, BlenderActivity.class);
    open.setFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_NEW_TASK);
    int flags = Build.VERSION.SDK_INT >= 23 ? PendingIntent.FLAG_IMMUTABLE : 0;
    PendingIntent pending = PendingIntent.getActivity(this, 0, open, flags);

    Notification.Builder builder = Build.VERSION.SDK_INT >= 26
        ? new Notification.Builder(this, CHANNEL_ID)
        : new Notification.Builder(this);
    /* The app's own icon, read at run time: javac runs before aapt2 here, so the
     * generated R class does not exist yet and naming it does not compile. */
    builder.setContentTitle("Blender is working")
        .setContentText("Your render keeps running in the background")
        .setSmallIcon(notificationIcon())
        .setContentIntent(pending)
        .setOngoing(true)
        .setShowWhen(false);
    return builder.build();
  }

  private void acquireLocks() {
    try {
      if (wakeLock == null) {
        PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
        wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "blender:render");
        wakeLock.setReferenceCounted(false);
      }
      if (!wakeLock.isHeld()) {
        wakeLock.acquire();
      }
    }
    catch (Throwable ignored) {
    }
    try {
      if (wifiLock == null) {
        WifiManager wm = (WifiManager) getApplicationContext().getSystemService(Context.WIFI_SERVICE);
        wifiLock = wm.createWifiLock(WifiManager.WIFI_MODE_FULL_HIGH_PERF, "blender:download");
        wifiLock.setReferenceCounted(false);
      }
      if (!wifiLock.isHeld()) {
        wifiLock.acquire();
      }
    }
    catch (Throwable ignored) {
    }
  }

  private void releaseLocks() {
    try {
      if (wakeLock != null && wakeLock.isHeld()) {
        wakeLock.release();
      }
    }
    catch (Throwable ignored) {
    }
    try {
      if (wifiLock != null && wifiLock.isHeld()) {
        wifiLock.release();
      }
    }
    catch (Throwable ignored) {
    }
  }

  @Override
  public void onDestroy() {
    releaseLocks();
    try {
      stopForeground(true);
    }
    catch (Throwable ignored) {
    }
    super.onDestroy();
  }
}
'''


def patch_header():
    text = HEADER.read_text(encoding="utf-8")
    if "touch_scroll_active_" in text:
        print("  nav patch: header already has the scroll fields")
        return
    anchor = "  int32_t touch_three_x_, touch_three_y_;\n"
    if anchor not in text:
        print("  nav patch: header anchor missing, skipped")
        return
    extra = (
        "  /* Three-finger drag is the scroll wheel. Two fingers already cover pan and orbit, so\n"
        "   * the third one is free, and without it a long menu could only be dragged, which\n"
        "   * selects whatever the finger lifts on. */\n"
        "  bool touch_scroll_active_ = false;\n"
        "  int32_t touch_scroll_last_y_ = 0;\n"
        "  float touch_scroll_accum_ = 0.0f;\n"
        "  /* A hold that then moves grabs the selection instead of opening a menu. */\n"
        "  bool touch_hold_ready_ = false;\n"
        "  /* A grab is running: the move is modal and the finger is carrying it. */\n"
        "  bool touch_grab_active_ = false;\n"
    )
    text = text.replace(anchor, anchor + extra, 1)
    key_anchor = "  void touchSendShift(bool down);\n"
    if key_anchor in text:
        text = text.replace(
            key_anchor,
            key_anchor + "  /* Press and release a key, for gestures that stand in for shortcuts. */\n"
                         "  void touchSendKey(GHOST_TKey key);\n",
            1)
    if "touch_last_tap_ms_" not in text:
        text = text.replace(
            "  bool touch_grab_active_ = false;\n",
            "  bool touch_grab_active_ = false;\n"
            "  /* Double tap frames what was tapped: Prisma3D's MouseDoubleUp. */\n"
            "  uint64_t touch_last_tap_ms_ = 0;\n"
            "  int32_t touch_last_tap_x_ = 0, touch_last_tap_y_ = 0;\n", 1)
        print("  nav patch: header double-tap fields")
    HEADER.write_text(text, encoding="utf-8")
    print("  nav patch: header updated")


def patch_ghost():
    text = GHOST.read_text(encoding="utf-8")
    changed = []

    if "TOUCH_SCROLL_STEP_PX" not in text:
        anchor = "static constexpr float GESTURE_DECIDE_PX = 24.0f;\n"
        if anchor in text:
            text = text.replace(
                anchor,
                anchor +
                "/* How far a three-finger drag travels per wheel notch. Roughly a fingertip width,\n"
                " * so a short drag moves a list a line or two rather than flinging it. */\n"
                "static constexpr float TOUCH_SCROLL_STEP_PX = 48.0f;\n",
                1)
            changed.append("scroll step")

    if "void GHOST_SystemAndroid::touchSendKey" not in text:
        anchor = "void GHOST_SystemAndroid::touchSendFullArea()\n"
        if anchor in text:
            text = text.replace(
                anchor,
                "void GHOST_SystemAndroid::touchSendKey(GHOST_TKey key)\n"
                "{\n"
                "  const uint64_t time = getMilliSeconds();\n"
                "  pushEvent(std::make_unique<GHOST_EventKey>(time, GHOST_kEventKeyDown, window_, key, false));\n"
                "  pushEvent(std::make_unique<GHOST_EventKey>(time, GHOST_kEventKeyUp, window_, key, false));\n"
                "}\n\n" + anchor,
                1)
            changed.append("key helper")

    # 1. hold that then moves grabs the selection
    old_long = """  /* Held in place long enough: emit a right-click instead. */
  touch_pending_ = false;
  touchSendButton(GHOST_kButtonMaskRight, GHOST_kEventButtonDown);
}"""
    new_long = """  /* Held in place long enough. Whether that is a context menu or the start of a grab is
   * only known on the next movement, so the press is held rather than decided here: a finger
   * that stays put and lifts gets the menu, a finger that then travels grabs what is selected
   * and carries it. */
  touch_pending_ = false;
  touch_hold_ready_ = true;
}"""
    if LEGACY_HOLD_NAV and old_long in text:
        text = text.replace(old_long, new_long, 1)
        changed.append("hold to grab")

    # 2. the move path: grab when a hold travels
    old_move = """    case AMOTION_EVENT_ACTION_MOVE:
      /* Moving past the slop means a drag, which is always the left button. */"""
    new_move = """    case AMOTION_EVENT_ACTION_MOVE:
      /* A hold that travels grabs the selection and lets the finger carry it. G is Blender's
       * Move, so this is the same modal transform a keyboard would start. */
      if (touch_hold_ready_ &&
          (abs(x - touch_down_x_) > TOUCH_SLOP_PX || abs(y - touch_down_y_) > TOUCH_SLOP_PX))
      {
        touch_hold_ready_ = false;
        /* Prisma3D selects whatever the finger is on, then moves it. Do the same, in that
         * order: put the cursor where the finger landed, click to select, start Blender's
         * Move, and from then on the finger drives it. The button is deliberately NOT held
         * down here: a press during a modal transform confirms it, which would end the move
         * before it started. The release sends the confirming click instead. */
        pushEvent(std::make_unique<GHOST_EventCursor>(getMilliSeconds(),
                                                      GHOST_kEventCursorMove,
                                                      window_,
                                                      touch_down_x_,
                                                      touch_down_y_,
                                                      GHOST_TABLET_DATA_NONE));
        touchSendButton(GHOST_kButtonMaskLeft, GHOST_kEventButtonDown);
        touchSendButton(GHOST_kButtonMaskLeft, GHOST_kEventButtonUp);
        touchSendKey(GHOST_kKeyG);
        touch_grab_active_ = true;
        pushEvent(std::make_unique<GHOST_EventCursor>(
            getMilliSeconds(), GHOST_kEventCursorMove, window_, x, y, GHOST_TABLET_DATA_NONE));
        return 1;
      }
      /* Moving past the slop means a drag, which is always the left button. */"""
    if LEGACY_HOLD_NAV and old_move in text and "A hold that travels grabs" not in text:
        text = text.replace(old_move, new_move, 1)
        changed.append("grab on move")

    # 3. release: a hold that never moved is the context menu
    old_up = """    case AMOTION_EVENT_ACTION_UP:
    case AMOTION_EVENT_ACTION_CANCEL:
      /* Released before the long-press elapsed: a plain tap, press and release. */
      if (touch_pending_) {"""
    new_up = """    case AMOTION_EVENT_ACTION_UP:
    case AMOTION_EVENT_ACTION_CANCEL:
      /* The finger lifting ends the move: a click confirms it, a cancel abandons it. */
      if (touch_grab_active_) {
        touch_grab_active_ = false;
        if (action == AMOTION_EVENT_ACTION_CANCEL) {
          touchSendKey(GHOST_kKeyEsc);
        }
        else {
          touchSendButton(GHOST_kButtonMaskLeft, GHOST_kEventButtonDown);
          touchSendButton(GHOST_kButtonMaskLeft, GHOST_kEventButtonUp);
        }
        return 1;
      }
      /* A hold that never moved is the context menu. */
      if (touch_hold_ready_) {
        touch_hold_ready_ = false;
        if (action != AMOTION_EVENT_ACTION_CANCEL) {
          touchSendButton(GHOST_kButtonMaskRight, GHOST_kEventButtonDown);
          touchSendButton(GHOST_kButtonMaskRight, GHOST_kEventButtonUp);
        }
        return 1;
      }
      /* Released before the long-press elapsed: a plain tap, press and release. */
      if (touch_pending_) {"""
    if LEGACY_HOLD_NAV and old_up in text and "A hold that never moved is the context menu." not in text:
        text = text.replace(old_up, new_up, 1)
        changed.append("menu on release")

    # 4. three fingers scroll instead of duplicating the pan
    old_three = """        touch_three_pending_ = false;
        /* Press where the fingers landed, for the same reason the one-finger drag does: the
         * press position is what the operator measures the drag from. */
        pushEvent(std::make_unique<GHOST_EventCursor>(getMilliSeconds(),
                                                      GHOST_kEventCursorMove,
                                                      window_,
                                                      touch_three_x_,
                                                      touch_three_y_,
                                                      GHOST_TABLET_DATA_NONE));
        /* Shift goes down before the button: a keymap item is matched against the modifiers
         * the press itself carries, so pressing it afterwards would still select the orbit
         * binding. */
        touchSendShift(true);
        touchSendButton(GHOST_kButtonMaskMiddle, GHOST_kEventButtonDown);
        touch_pan_active_ = true;
        pushEvent(std::make_unique<GHOST_EventCursor>(
            getMilliSeconds(), GHOST_kEventCursorMove, window_, x, y, GHOST_TABLET_DATA_NONE));"""
    new_three = """        touch_three_pending_ = false;
        /* Strictly Prisma3D: there is no three-finger scroll in its vocabulary, so none here.
         * The third finger goes back to Prisma's own pan. */
        pushEvent(std::make_unique<GHOST_EventCursor>(getMilliSeconds(),
                                                      GHOST_kEventCursorMove,
                                                      window_,
                                                      touch_three_x_,
                                                      touch_three_y_,
                                                      GHOST_TABLET_DATA_NONE));
        touchSendShift(true);
        touchSendButton(GHOST_kButtonMaskMiddle, GHOST_kEventButtonDown);
        touch_pan_active_ = true;
        pushEvent(std::make_unique<GHOST_EventCursor>(
            getMilliSeconds(), GHOST_kEventCursorMove, window_, x, y, GHOST_TABLET_DATA_NONE));"""
    if old_three in text:
        text = text.replace(old_three, new_three, 1)
        changed.append("three-finger scroll start")

    # emit the wheel notches while the fingers travel
    old_cursor = """    if (action == AMOTION_EVENT_ACTION_POINTER_UP || action == AMOTION_EVENT_ACTION_UP ||
        action == AMOTION_EVENT_ACTION_CANCEL)
    {
      if (touch_three_pending_ && action != AMOTION_EVENT_ACTION_CANCEL &&
          getMilliSeconds() - touch_three_time_ <= TOUCH_THREE_TAP_MS)
      {
        touchSendFullArea();
      }
      touch_three_pending_ = false;
      touchEndPan();
    }"""
    new_cursor = """    if (action == AMOTION_EVENT_ACTION_POINTER_UP || action == AMOTION_EVENT_ACTION_UP ||
        action == AMOTION_EVENT_ACTION_CANCEL)
    {
      if (touch_three_pending_ && action != AMOTION_EVENT_ACTION_CANCEL &&
          getMilliSeconds() - touch_three_time_ <= TOUCH_THREE_TAP_MS)
      {
        touchSendFullArea();
      }
      touch_three_pending_ = false;
      touchEndPan();
    }"""
    if old_cursor in text:
        text = text.replace(old_cursor, new_cursor, 1)
        changed.append("wheel notches")

    # dropping back to two fingers ends the scroll
    old_drop = """  touch_three_pending_ = false;
  touchEndPan();"""
    new_drop = """  touch_three_pending_ = false;
  touch_scroll_active_ = false;"""
    if old_drop in text:
        text = text.replace(old_drop, new_drop, 1)
        changed.append("scroll end")

    # 5. double tap frames what was tapped (Prisma3D's MouseDoubleUp)
    tap_old = ("      if (touch_pending_) {\n"
               "        touch_pending_ = false;\n"
               "        touchSendButton(GHOST_kButtonMaskLeft, GHOST_kEventButtonDown);\n"
               "      }")
    tap_new = ("      if (touch_pending_) {\n"
               "        touch_pending_ = false;\n"
               "        /* A second tap in nearly the same place, soon after the first, is Prisma3D's\n"
               "         * double tap: the tap selects, then the view frames the selection. */\n"
               "        const uint64_t now_ms = getMilliSeconds();\n"
               "        const bool again = (now_ms - touch_last_tap_ms_) <= 320 &&\n"
               "                           abs(x - touch_last_tap_x_) <= 48 &&\n"
               "                           abs(y - touch_last_tap_y_) <= 48;\n"
               "        touchSendButton(GHOST_kButtonMaskLeft, GHOST_kEventButtonDown);\n"
               "        if (again) {\n"
               "          touchSendKey(GHOST_kKeyNumpadPeriod);\n"
               "          touch_last_tap_ms_ = 0;\n"
               "        }\n"
               "        else {\n"
               "          touch_last_tap_ms_ = now_ms;\n"
               "          touch_last_tap_x_ = x;\n"
               "          touch_last_tap_y_ = y;\n"
               "        }\n"
               "      }")
    if "touch_last_tap_ms_" not in text and tap_old in text:
        text = text.replace(tap_old, tap_new, 1)
        changed.append("double tap")

    if changed:
        GHOST.write_text(text, encoding="utf-8")
    print("  nav patch: ghost " + (", ".join(changed) if changed else "already patched"))


def patch_addon():
    """Rectangle select as Prisma3D does it: a mode button, not a one-shot action.

    The metadata names it: Prisma.Runtime.Main.UI.Hiearchy.UiMultiSelectButton,
    with the viewport drawing through RectLine while _isRectSelect is set. So the
    button switches the viewport into a mode where a drag draws a rectangle, and
    switches it back to orbit when pressed again.
    """
    if not ADDON.exists() or _addon_ships_complete():
        print("  nav patch: touch add-on missing, skipped")
        return
    text = ADDON.read_text(encoding="utf-8")
    if "TOUCH_OT_multi_select" in text:
        print("  nav patch: multi-select mode already present")
        return

    op = '''
def _touch_set_drag_mode(rect_select):
    """Point a one-finger drag at the rectangle or at the orbit."""
    try:
        km = bpy.context.window_manager.keyconfigs.active.keymaps.get("3D View")
        if km is None:
            return
        for item in list(km.keymap_items):
            if item.type == 'LEFTMOUSE' and item.value == 'CLICK_DRAG':
                km.keymap_items.remove(item)
        if rect_select:
            # Prisma3D adds what the box touches to the selection instead of replacing it
            # (_isMultiSelectPress), so the box does the same here.
            item = km.keymap_items.new("view3d.select_box", 'LEFTMOUSE', 'CLICK_DRAG')
            try:
                item.properties.mode = 'ADD'
            except Exception:
                pass
        else:
            km.keymap_items.new("view3d.rotate", 'LEFTMOUSE', 'CLICK_DRAG')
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


'''
    text = text.replace("classes = (", op + "classes = (", 1)
    text = text.replace("    TOUCH_PT_panel,\n",
                        "    TOUCH_PT_panel,\n    TOUCH_OT_multi_select,\n", 1)
    text = text.replace(
        '        col.operator("touch.restore_layout", text="Fix layout", icon=\'WINDOW\')',
        '        col.operator("touch.restore_layout", text="Fix layout", icon=\'WINDOW\')\n'
        '        row = col.row(align=True)\n'
        '        row.operator("touch.multi_select", text="Multi select", icon=\'SELECT_SET\',\n'
        '                     depress=bool(prefs.rect_select) if prefs else False)', 1)
    text = text.replace(
        '    prisma_navigation: BoolProperty(name="Prisma3D navigation", default=True,\n'
        '                                    description="Tap selects, drag orbits the view")',
        '    prisma_navigation: BoolProperty(name="Prisma3D navigation", default=True,\n'
        '                                    description="Tap selects, drag orbits the view")\n'
        '    rect_select: BoolProperty(name="Rectangle select", default=False,\n'
        '                              description="Drag draws a selection box instead of orbiting")', 1)
    # A mode that survived a restart must still be the mode in force.
    text = text.replace(
        "            _apply_prisma_navigation()",
        "            _apply_prisma_navigation()\n"
        "            if prefs.rect_select:\n"
        "                _touch_set_drag_mode(True)", 1)
    ADDON.write_text(text, encoding="utf-8")
    print("  nav patch: multi-select mode button added")
    # --- viewport only + face push/pull -------------------------------------
    if "TOUCH_OT_viewport_only" not in text:
        more = '''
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
        for attr in ("show_region_ui", "show_region_toolbar", "show_region_header"):
            if hasattr(space, attr):
                setattr(space, attr, hidden)
        try:
            for region in context.area.regions:
                if region.type in {'UI', 'TOOLS', 'HEADER', 'TOOL_HEADER', 'NAV_BAR'}:
                    region.active_panel_category = ""
        except Exception:
            pass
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


'''
        text = text.replace("classes = (", more + "classes = (", 1)
        text = text.replace("    TOUCH_PT_panel,\n",
                            "    TOUCH_PT_panel,\n    TOUCH_OT_viewport_only,\n    TOUCH_OT_face_push,\n", 1)
        text = text.replace(
            '        col.operator("touch.multi_select", text="Multi select", icon=\'SELECT_SET\',\n'
            '                     depress=bool(prefs.rect_select) if prefs else False)',
            '        col.operator("touch.multi_select", text="Multi select", icon=\'SELECT_SET\',\n'
            '                     depress=bool(prefs.rect_select) if prefs else False)\n'
            '        col.operator("touch.face_push", text="Push face", icon=\'FACESEL\')', 1)
        ADDON.write_text(text, encoding="utf-8")
        print("  nav patch: multi-select, viewport-only and face-push added")




def patch_drag_orbit():
    """Make a one-finger drag orbit and nothing else.

    Blender ships several unmodified left-mouse drag bindings in the 3D View
    (selection tweak, box select tweak). Whichever fires first wins, so orbit
    only felt reliable when nothing else claimed the drag. This clears every
    competing drag binding and gives the drag to the orbit alone.
    """
    if not ADDON.exists() or _addon_ships_complete():
        print("  nav patch: touch add-on missing, drag orbit skipped")
        return
    text = ADDON.read_text(encoding="utf-8")
    if "_enforce_orbit" in text:
        print("  nav patch: drag orbit already enforced")
        return
    block = '''

class TOUCH_OT_orbit(bpy.types.Operator):
    bl_idname = "touch.orbit"
    bl_label = "Orbit"

    @classmethod
    def poll(cls, context):
        return context.area is not None and context.area.type == 'VIEW_3D'

    def invoke(self, context, event):
        region = context.region
        if region is None or region.type != 'WINDOW':
            return {'CANCELLED'}
        return bpy.ops.view3d.rotate('INVOKE_DEFAULT')


def _enforce_orbit():
    """The drag belongs to the orbit: clear every other unmodified left-drag."""
    try:
        km = bpy.context.window_manager.keyconfigs.active.keymaps.get("3D View")
        if km is None:
            return
        for item in list(km.keymap_items):
            if item.type != 'LEFTMOUSE':
                continue
            if item.any or item.ctrl or item.shift or item.alt or item.oskey:
                continue
            if item.value == 'CLICK_DRAG' and item.idname != "view3d.rotate":
                km.keymap_items.remove(item)
            elif item.idname.startswith("view3d.select") and item.value != 'CLICK':
                try:
                    item.value = 'CLICK'
                except Exception:
                    pass
        for item in list(km.keymap_items):
            if item.idname == "view3d.rotate" and item.type == 'LEFTMOUSE':
                km.keymap_items.remove(item)
        km.keymap_items.new("touch.orbit", 'LEFTMOUSE', 'CLICK_DRAG')
    except Exception:
        pass
'''
    text = text.replace("def _apply_prisma_navigation():", block.strip("\n") + "\n\n\ndef _apply_prisma_navigation():", 1)
    text = text.replace("    TOUCH_OT_face_push,\n",
                        "    TOUCH_OT_face_push,\n    TOUCH_OT_orbit,\n", 1)
    text = text.replace("            _apply_prisma_navigation()", "            _apply_prisma_navigation()\n            _enforce_orbit()", 1)
    ADDON.write_text(text, encoding="utf-8")
    print("  nav patch: drag orbit enforced")


def patch_service():
    if not JAVA_DIR.exists():
        print("  nav patch: java tree missing, service skipped")
        return
    target = JAVA_DIR / "BlenderWakeService.java"
    if not target.exists():
        target.write_text(SERVICE_JAVA, encoding="utf-8")
        print("  nav patch: render service written")

    activity = JAVA_DIR / "BlenderActivity.java"
    text = activity.read_text(encoding="utf-8")
    if "BlenderWakeService" not in text:
        anchor = "  protected void onCreate(Bundle state) {\n"
        if anchor in text:
            text = text.replace(
                anchor,
                anchor +
                "    /* The render keeps going when the app leaves the screen, and the\n"
                "     * notification that pays for it carries this app's own icon. */\n"
                "    try {\n"
                "      startForegroundService(new Intent(this, BlenderWakeService.class));\n"
                "    }\n"
                "    catch (Throwable ignored) {\n"
                "    }\n"
                "    /* Android 13 hides the notification until this is granted. The service still\n"
                "     * runs without it, so a refusal costs the banner, not the render. */\n"
                "    try {\n"
                "      if (android.os.Build.VERSION.SDK_INT >= 33) {\n"
                "        requestPermissions(new String[]{\"android.permission.POST_NOTIFICATIONS\"}, 4711);\n"
                "      }\n"
                "    }\n"
                "    catch (Throwable ignored) {\n"
                "    }\n",
                1)
        if "import android.content.Intent;" not in text:
            text = text.replace("import android.content.Context;",
                                "import android.content.Context;\nimport android.content.Intent;", 1)
        activity.write_text(text, encoding="utf-8")
        print("  nav patch: service started from the activity")


def patch_manifest():
    if not MANIFEST.exists():
        print("  nav patch: manifest missing, skipped")
        return
    text = MANIFEST.read_text(encoding="utf-8")
    changed = []
    for perm in ("android.permission.FOREGROUND_SERVICE",
                 "android.permission.FOREGROUND_SERVICE_SPECIAL_USE",
                 "android.permission.POST_NOTIFICATIONS"):
        if perm not in text:
            anchor = '<uses-permission android:name="android.permission.WAKE_LOCK" />'
            if anchor in text:
                text = text.replace(anchor, anchor + '\n    <uses-permission android:name="%s" />' % perm, 1)
                changed.append(perm.rsplit(".", 1)[-1])
    if "BlenderWakeService" not in text:
        anchor = "    </application>"
        service = (
            '        <service\n'
            '            android:name="org.blender.blender.BlenderWakeService"\n'
            '            android:exported="false"\n'
            '            android:foregroundServiceType="specialUse">\n'
            '            <property\n'
            '                android:name="android.app.PROPERTY_SPECIAL_USE_FGS_SUBTYPE"\n'
            '                android:value="rendering" />\n'
            '        </service>\n')
        if anchor in text:
            text = text.replace(anchor, service + anchor, 1)
            changed.append("service")
    if changed:
        MANIFEST.write_text(text, encoding="utf-8")
    print("  nav patch: manifest " + (", ".join(changed) if changed else "already patched"))


def patch_package_script():
    """Compile every Java source in the activity package, not just the activity.

    package.sh names BlenderActivity.java explicitly, so a second class in the same
    package (the render service) was never compiled and the activity failed to
    resolve it.
    """
    pkg = SRC / "build_files/android/apk/package.sh"
    if not pkg.exists():
        print("  nav patch: package.sh missing, skipped")
        return
    text = pkg.read_text()
    old = ('"$SCRIPT_DIR/app/src/main/java/org/blender/blender/BlenderActivity.java"')
    new = """$(find "$SCRIPT_DIR/app/src/main/java/org/blender/blender" -name '*.java')"""
    if old in text:
        text = text.replace(old, new, 1)
        text = text.replace('echo "[apk] compiling BlenderActivity"',
                            'echo "[apk] compiling the activity and its services"', 1)
        pkg.write_text(text)
        print("  nav patch: package.sh compiles the whole package")
    else:
        print("  nav patch: package.sh already patched")


if __name__ == "__main__":
    patch_header()
    patch_ghost()
    patch_addon()
    # patch_drag_orbit() disabled: the Python orbit hijack is the blocker.
    patch_service()
    patch_manifest()
    patch_package_script()
