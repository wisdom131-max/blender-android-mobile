#!/usr/bin/env python3
"""Give a one-finger drag the orbit, inside the Android touch layer.

The port already classifies touches in GHOST_SystemAndroid.cc: one finger taps,
drags or holds; two fingers pan or zoom; three fingers pan. Doing the orbit here
means it is decided by the finger count that code already knows, so the two and
three finger gestures keep working. The earlier attempt drove the orbit from a
Python modal operator bound to the left press, which swallowed the first finger
and stopped every multi-touch gesture from ever being seen.
"""
from __future__ import annotations

import pathlib
import sys

ANCHOR = """      if (touch_pending_ && (abs(x - touch_down_x_) > TOUCH_SLOP_PX ||
                             abs(y - touch_down_y_) > TOUCH_SLOP_PX))
      {
        touch_pending_ = false;
"""

REPLACEMENT = """      if (touch_pending_ && (abs(x - touch_down_x_) > TOUCH_SLOP_PX ||
                             abs(y - touch_down_y_) > TOUCH_SLOP_PX))
      {
        touch_pending_ = false;
        /* Which button a one-finger drag becomes depends on how long the finger
         * rested before it travelled. A drag straight away orbits: the middle
         * button is what the 3D view already binds to view3d.rotate, so this
         * reuses Blender's own orbit instead of reimplementing it. A finger that
         * rested on the spot and only then moved meant to select, so it keeps the
         * left button and box-selects. Two and three finger navigation never
         * reaches this code, so pan and pinch are unaffected. */
        const bool rested_before_drag = (getMilliSeconds() - touch_down_time_) >=
                                        TOUCH_LONG_PRESS_MS;
        const GHOST_TButton drag_mask = rested_before_drag ? GHOST_kButtonMaskLeft :
                                                             GHOST_kButtonMaskMiddle;
"""


def main() -> int:
    src = pathlib.Path(sys.argv[1]) / "intern/ghost/intern/GHOST_SystemAndroid.cc"
    if not src.exists():
        print("  touch orbit: GHOST_SystemAndroid.cc missing")
        return 0

    text = src.read_text()
    if "rested_before_drag" in text:
        print("  touch orbit: already patched")
        return 0
    if text.count(ANCHOR) != 1:
        print("  touch orbit: anchor missing (%d)" % text.count(ANCHOR))
        return 0

    text = text.replace(ANCHOR, REPLACEMENT, 1)

    # The comment above the block still claims a drag is always the left button.
    old_comment = """      /* Moving past the slop means a drag, which is always the left button. */"""
    new_comment = """      /* Moving past the slop means a drag; which button it becomes is decided below. */"""
    if old_comment in text:
        text = text.replace(old_comment, new_comment, 1)

    # The press still has to be sent from where the finger landed, and the button
    # that is pressed is now the one chosen above.
    old_press = """        touchSendButton(GHOST_kButtonMaskLeft, GHOST_kEventButtonDown);
        pushEvent(std::make_unique<GHOST_EventCursor>(
            getMilliSeconds(), GHOST_kEventCursorMove, window_, x, y, tablet));"""
    new_press = """        touchSendButton(drag_mask, GHOST_kEventButtonDown);
        pushEvent(std::make_unique<GHOST_EventCursor>(
            getMilliSeconds(), GHOST_kEventCursorMove, window_, x, y, tablet));"""
    if text.count(old_press) != 1:
        print("  touch orbit: press anchor missing (%d)" % text.count(old_press))
        return 0
    text = text.replace(old_press, new_press, 1)

    src.write_text(text)
    print("  touch orbit: one-finger drag orbits, rested drag selects")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
