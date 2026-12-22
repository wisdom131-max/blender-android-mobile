"""One-finger orbit, and a long press long enough to be deliberate.

Everything here happens in GHOST_SystemAndroid.cc, where the finger count is
already known. That is deliberate: a Python operator on the left press consumes
the event stream and the second finger never arrives, which is what broke two
and three finger navigation before.

Three things this patch does:

1. A one-finger drag presses the MIDDLE button, which the 3D view already binds
   to view3d.rotate, so Blender's own orbit runs. A drag that only starts after
   the finger rested on the spot keeps the LEFT button and box-selects.
2. The rest that means "select" is its own short threshold. It used to share the
   long-press constant, so raising the menu delay would have pushed box select
   out to several seconds as well.
3. The long press that opens a context menu waits TOUCH_LONG_PRESS_MS. The menu
   reaches almost every panel in the app, so 500 ms was far too eager and fired
   while a finger was merely slow to lift.
"""

import pathlib
import sys

src = pathlib.Path(sys.argv[1]) / "intern/ghost/intern/GHOST_SystemAndroid.cc"
if not src.exists():
    print("  touch orbit: GHOST_SystemAndroid.cc missing")
    raise SystemExit(0)

text = src.read_text()
changed = []

# 1. A long press that opens a menu should feel deliberate, not twitchy.
old_long = "static constexpr uint64_t TOUCH_LONG_PRESS_MS = 500;"
new_long = (
    "/* Hold a finger this long without moving to get a right-click. The menu this\n"
    " * opens reaches nearly every panel in the app, so it has to be clearly\n"
    " * deliberate: at 500ms a finger that was merely slow to lift opened one. */\n"
    "static constexpr uint64_t TOUCH_LONG_PRESS_MS = 4500;\n"
    "/* A finger that rests this long and only then travels meant to select rather\n"
    " * than orbit. Kept well below the menu delay above, and separate from it, so\n"
    " * box select does not have to wait for the menu timeout. */\n"
    "static constexpr uint64_t TOUCH_SELECT_REST_MS = 250;"
)
if old_long in text:
    # Replace the existing comment block above it too, if it is the one-liner form.
    text = text.replace(
        "/* Hold a finger this long without moving to get a right-click. */\n" + old_long,
        new_long, 1)
    if old_long in text:
        text = text.replace(old_long, new_long, 1)
    changed.append("long press 4.5s")
elif "TOUCH_SELECT_REST_MS" in text:
    changed.append("long press already set")
else:
    print("  touch orbit: long-press anchor missing")

# 2. The drag button decision uses the short rest, not the menu delay.
old_rest = "        const bool rested_before_drag = (getMilliSeconds() - touch_down_time_) >=\n" \
           "                                        TOUCH_LONG_PRESS_MS;"
new_rest = "        const bool rested_before_drag = (getMilliSeconds() - touch_down_time_) >=\n" \
           "                                        TOUCH_SELECT_REST_MS;"
if old_rest in text:
    text = text.replace(old_rest, new_rest, 1)
    changed.append("select rest decoupled")
elif "TOUCH_SELECT_REST_MS;" in text:
    changed.append("select rest already decoupled")

# 3. The one-finger drag button choice, scoped to the finger-drag block only.
# The same touchSendButton(Left, Down) call also appears in the stylus path, and
# that one must keep pressing the left button, so the edit is bounded by the
# ACTION_MOVE case rather than applied to the whole file.
move_start = text.find("case AMOTION_EVENT_ACTION_MOVE:")
move_end = text.find("return 1;", move_start) if move_start != -1 else -1
if move_start != -1 and move_end != -1:
    seg = text[move_start:move_end]
    if "drag_mask" in seg:
        changed.append("drag button already patched")
    else:
        old_comment = "      /* Moving past the slop means a drag, which is always the left button. */"
        new_comment = "      /* Moving past the slop means a drag; which button it becomes is decided below. */"
        seg = seg.replace(old_comment, new_comment, 1)

        old_send = "        touchSendButton(GHOST_kButtonMaskLeft, GHOST_kEventButtonDown);"
        new_send = """        /* Which button a one-finger drag becomes depends on how long the finger
         * rested before it travelled. A drag straight away orbits: the middle button
         * is what the 3D view already binds to view3d.rotate, so this reuses
         * Blender's own orbit instead of reimplementing it. A finger that rested on
         * the spot and only then moved meant to select, so it keeps the left button
         * and box-selects. Two and three finger navigation never reaches this code,
         * so pan and pinch are unaffected. */
        const bool rested_before_drag = (getMilliSeconds() - touch_down_time_) >=
                                        TOUCH_SELECT_REST_MS;
        const GHOST_TButton drag_mask = rested_before_drag ? GHOST_kButtonMaskLeft :
                                                             GHOST_kButtonMaskMiddle;
        touchSendButton(drag_mask, GHOST_kEventButtonDown);"""
        if old_send in seg:
            seg = seg.replace(old_send, new_send, 1)
            changed.append("one-finger drag button")
        else:
            print("  touch orbit: drag send anchor missing")
        text = text[:move_start] + seg + text[move_end:]
else:
    print("  touch orbit: ACTION_MOVE not found")

src.write_text(text)
print("  touch orbit: " + (", ".join(changed) if changed else "already patched"))
