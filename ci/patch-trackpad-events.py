"""Report two-finger pan and pinch as the trackpad events Blender binds.

The phone has no trackpad: two fingers on the glass are the only way to pan and
pinch. GHOST_SystemAndroid reports those as GHOST_kTrackpadEventScroll and
GHOST_kTrackpadEventMagnify, and this file's conversion turns them into MOUSEPAN
and MOUSEZOOM.

Those two are not bindable keymap events. Blender's keymap enum offers
TRACKPADPAN, TRACKPADZOOM, MOUSEROTATE and MOUSESMARTZOOM, but not MOUSEPAN or
MOUSEZOOM, and the default keymap binds two-finger movement to TRACKPADPAN
(view3d.move in the 3D view, view2d.pan in 2D views). So every two-finger pan and
every pinch produced an event that no operator was listening for, and two-finger
navigation did nothing at all.

Mapping the two subtypes onto the events the keymaps are actually built around
makes pan and pinch work, and it also means the existing "Trackpad Scroll
Direction" preference controls the direction, so the scene can be made to follow
the fingers or move opposite to them without a rebuild.

Android only: the other platforms keep their current behaviour.
"""

import pathlib
import sys

src = pathlib.Path(sys.argv[1]) / "source/blender/windowmanager/intern/wm_event_system.cc"
if not src.exists():
    print("  trackpad events: wm_event_system.cc missing")
    raise SystemExit(0)

text = src.read_text()

anchor = """        case GHOST_kTrackpadEventScroll:
        default:
          event.type = MOUSEPAN;
          break;
      }
"""
addition = """        case GHOST_kTrackpadEventScroll:
        default:
          event.type = MOUSEPAN;
          break;
      }

#ifdef __ANDROID__
      /* A phone has no trackpad: two fingers on the glass are the only way to pan
       * and pinch. Scroll and Magnify arrive here as MOUSEPAN and MOUSEZOOM, but
       * neither is a bindable keymap event, and the keymaps bind two-finger motion
       * to TRACKPADPAN (view3d.move, view2d.pan) and TRACKPADZOOM (view3d.zoom).
       * Unmapped, every two-finger pan and every pinch was delivered to no
       * operator, so two-finger navigation did nothing at all. Report them as the
       * trackpad events the keymaps expect. The direction stays under the existing
       * "Trackpad Scroll Direction" preference. */
      if (pd->subtype == GHOST_kTrackpadEventScroll) {
        event.type = TRACKPADPAN;
      }
      else if (pd->subtype == GHOST_kTrackpadEventMagnify) {
        event.type = TRACKPADZOOM;
      }
#endif
"""

if "#ifdef __ANDROID__\n      /* A phone has no trackpad" in text:
    print("  trackpad events: already patched")
elif anchor in text:
    text = text.replace(anchor, addition, 1)
    src.write_text(text)
    print("  trackpad events: Scroll->TRACKPADPAN, Magnify->TRACKPADZOOM (Android)")
else:
    print("  trackpad events: anchor missing")
