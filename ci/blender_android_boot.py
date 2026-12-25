"""Turn the Android build's add-ons on once the interface exists.

Two things went wrong with the first version. It ran during startup, before the
window and the preferences exist, so enabling an add-on could fail with nothing
to catch it. And it swallowed the error, so a build could ship with every add-on
off and no way to tell. This runs on a timer instead, retries through the
operator, and writes what happened to a log next to the app's other diagnostics.

It also owns the session autosave, so work survives the app being killed even if
an add-on fails to load.
"""
import os
import traceback

import bpy

ADDONS = (
    "sculta_bridge",
    "perf_governor",
    "ae_pack",
    "touch_ui",
    "import_hub",
    "terrain_erosion",
    "input_pack",
    "mocap_pack",
    "mcp_bridge",
)

AUTOSAVE_SECONDS = 60


def _diag_dir():
    directory = os.environ.get("BLENDER_ANDROID_DIAG_DIR")
    if not directory:
        directory = os.path.join(os.path.expanduser("~"), "logs")
    try:
        os.makedirs(directory, exist_ok=True)
    except Exception:
        return None
    return directory


def _log(message):
    directory = _diag_dir()
    if not directory:
        return
    try:
        with open(os.path.join(directory, "addons.log"), "a", encoding="utf-8") as handle:
            handle.write(message + "\n")
    except Exception:
        pass


def _writable_dirs():
    """Places we can actually write, best first.

    The app process has no usable HOME: Blender resolves it to "/", so anything
    that writes to ~ fails with EACCES. The diagnostics directory is created by
    the activity and is known writable.
    """
    import os
    import tempfile
    out = []
    diag = os.environ.get("BLENDER_ANDROID_DIAG_DIR")
    if diag:
        out.append(diag)
    try:
        out.append(tempfile.gettempdir())
    except Exception:
        pass
    for base in ("CONFIG", "DATAFILES"):
        try:
            path = bpy.utils.user_resource(base, create=True)
            if path:
                out.append(path)
        except Exception:
            pass
    return [d for d in out if d and os.path.isdir(d)]


def _ca_bundle():
    """Return a PEM bundle OpenSSL will accept.

    Python here ships without a certificate list, so every HTTPS request fails
    with CERTIFICATE_VERIFY_FAILED before it leaves the phone. Two sources, in
    order:

    1. the Mozilla bundle shipped beside this script, which is complete and needs
       no cooperation from the platform
    2. Android's own store, which is where the device's extra roots live

    Android 14 moved the system roots to the Conscrypt APEX: /system/etc/security
    /cacerts is empty there, and the old code read only that path, found nothing
    and left SSL_CERT_DIR pointing at an empty directory. Both locations are read
    now, and the shipped bundle means the result is never empty.
    """
    import glob
    import os

    chunks = []
    seen = set()

    def _add(data):
        if b"BEGIN CERTIFICATE" not in data:
            return
        # Android stores one certificate per hashed file; the shipped bundle holds
        # many per file, so de-duplicate on the whole block rather than the file.
        for block in data.split(b"-----END CERTIFICATE-----"):
            block = block.strip()
            if b"BEGIN CERTIFICATE" not in block:
                continue
            if block in seen:
                continue
            seen.add(block)
            chunks.append(block + b"\n-----END CERTIFICATE-----\n")

    shipped = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cacert.pem")
    for path in (shipped,):
        try:
            with open(path, "rb") as handle:
                _add(handle.read())
        except OSError:
            pass
    shipped_count = len(chunks)

    for directory in ("/apex/com.android.conscrypt/cacerts",
                      "/system/etc/security/cacerts"):
        for path in sorted(glob.glob(os.path.join(directory, "*"))):
            try:
                with open(path, "rb") as handle:
                    _add(handle.read())
            except OSError:
                continue

    if not chunks:
        return None

    _log("ca bundle: %d roots (%d shipped, %d from the device store)"
         % (len(chunks), shipped_count, len(chunks) - shipped_count))

    for directory in _writable_dirs():
        target = os.path.join(directory, "blender_ca.pem")
        try:
            with open(target, "wb") as handle:
                handle.write(b"".join(chunks))
            if os.path.getsize(target) > 1024:
                return target
        except OSError:
            continue
    return None


def _install_ca():
    """Point Python and OpenSSL at the certificates. Safe to call at import time.

    Kept separate from the preferences half of `_wire_network` because the asset
    browser can start a listing download before the first timer fires. Anything that
    runs on a timer is too late for that request, and it is the request that reports
    "Could not read asset listing".
    """
    import os
    import ssl

    bundle = _ca_bundle()
    if bundle:
        os.environ["SSL_CERT_FILE"] = bundle
        os.environ["REQUESTS_CA_BUNDLE"] = bundle
        os.environ["CURL_CA_BUNDLE"] = bundle
        os.environ.pop("SSL_CERT_DIR", None)
        # urllib builds its context through this hook, so setting the environment
        # alone is not enough once a context has already been created.
        try:
            context = ssl.create_default_context(cafile=bundle)
            ssl._create_default_https_context = lambda: context  # noqa: SLF001
            ssl.get_default_verify_paths = lambda: ssl.DefaultVerifyPaths(
                cafile=bundle, capath=None, openssl_cafile_env="SSL_CERT_FILE",
                openssl_cafile=bundle, openssl_capath_env="SSL_CERT_DIR",
                openssl_capath=None)
        except Exception as exc:
            _log("ca bundle: could not install default ssl context: %r" % (exc,))
    else:
        os.environ.setdefault("SSL_CERT_DIR", "/apex/com.android.conscrypt/cacerts")
        _log("ca bundle: none found, network stays limited")
    return bundle


def _quiet_online_essentials():
    """Stop the Asset Browser advertising a library this platform cannot download.

    Remote asset libraries are switched off on Android (no `_multiprocessing`, and
    `remote_libraries_supported()` is false), but the online entry stays in the UI.
    Every visit then tries to read a listing that was never downloaded and reports
    "Could not read asset listing 'Online Essentials'". Hiding the entry is honest:
    the feature is not available here, so it should not be offered.
    """
    try:
        libraries = getattr(bpy.context.preferences, "asset_libraries", None)
        if libraries is None:
            return False
        if getattr(libraries, "use_online_essentials", False):
            libraries.use_online_essentials = False
            return True
    except Exception as exc:
        _log("online essentials: could not disable: %r" % (exc,))
    return False


def _wire_network():
    """The preference half of going online, plus hiding what cannot work here."""
    bundle = _install_ca()
    try:
        bpy.context.preferences.system.use_online_access = True
    except Exception:
        pass
    if _quiet_online_essentials():
        _log("online essentials: hidden (remote asset libraries are unsupported here)")
    return bundle



def _addon_search_dirs():
    """Where the add-ons may live, most likely first.

    The boot script runs from scripts/startup/, so its own location is the reliable
    way to find scripts/addons. On Android the scripts tree is served from the APK,
    where opening a known path works but listing a directory does not. addon_utils
    only ever lists, so it found nothing and every add-on reported "No module named
    <name>" even though the files were shipped.
    """
    out = []
    try:
        here = os.path.dirname(os.path.abspath(__file__))
        out.append(os.path.join(os.path.dirname(here), "addons"))
    except Exception:
        pass
    # script_paths is keyword-only in 5.x (subdir=) and takes no argument at all in
    # some builds, so both spellings are tried and neither is assumed.
    try:
        for path in bpy.utils.script_paths(subdir="addons"):
            if path and path not in out:
                out.append(path)
    except Exception:
        pass
    try:
        for root in bpy.utils.script_paths():
            candidate = os.path.join(root, "addons")
            if candidate not in out:
                out.append(candidate)
    except Exception:
        pass
    return out


def _enable_by_path(name, directories):
    """Import one add-on straight from its file and register it.

    Never lists a directory: it opens <dir>/<name>/__init__.py directly, which is
    the one operation the APK-backed scripts tree always supports.
    """
    import importlib.util
    import sys

    for directory in directories:
        candidate = os.path.join(directory, name, "__init__.py")
        try:
            if not os.path.exists(candidate):
                continue
        except Exception:
            continue
        spec = importlib.util.spec_from_file_location(name, candidate)
        if spec is None or spec.loader is None:
            continue
        module = importlib.util.module_from_spec(spec)
        if directory not in sys.path:
            sys.path.insert(0, directory)
        sys.modules[name] = module
        try:
            spec.loader.exec_module(module)
            register = getattr(module, "register", None)
            if register is not None:
                register()
        except Exception:
            sys.modules.pop(name, None)
            raise
        # An add-on loaded this way is not in preferences, and several read
        # bpy.context.preferences.addons[__package__].preferences while registering.
        try:
            addons = bpy.context.preferences.addons
            if name not in addons:
                addons.new()
                addons[-1].module = name
        except Exception:
            pass
        return True
    return False


# The files each add-on ships beyond its __init__.py. Everything except mcp_bridge is a
# single module, and this list is explicit rather than read from disk because the APK
# scripts tree may refuse to be listed, which is the reason for all of this.
_ADDON_FILES = {
    "mcp_bridge": ("__init__.py", "blender_mcp_stdio.py", "net.py", "relay.py"),
}


def _mirror_addons(directories):
    """Copy the shipped add-ons into a directory Blender can actually list.

    Loading them by path got them running, but Blender's Add-ons preferences panel
    asks addon_utils for the modules it can enumerate, and the APK-backed scripts tree
    cannot be enumerated, so every add-on showed there as missing. Mirroring them into
    the writable user scripts directory makes them ordinary add-ons: listed, enabled,
    with their preferences, and nothing special needed.
    """
    import shutil

    try:
        target = bpy.utils.user_resource("SCRIPTS", path="addons", create=True)
    except Exception:
        return None
    if not target:
        return None

    copied = 0
    for name in ADDONS:
        wanted = _ADDON_FILES.get(name, ("__init__.py",))
        for directory in directories:
            source = os.path.join(directory, name)
            if not os.path.exists(os.path.join(source, "__init__.py")):
                continue
            destination = os.path.join(target, name)
            current = os.path.join(destination, "__init__.py")
            try:
                unchanged = (os.path.exists(current) and
                             os.path.getsize(current) ==
                             os.path.getsize(os.path.join(source, "__init__.py")))
            except Exception:
                unchanged = False
            if unchanged:
                break
            try:
                os.makedirs(destination, exist_ok=True)
                for filename in wanted:
                    origin = os.path.join(source, filename)
                    if os.path.exists(origin):
                        shutil.copyfile(origin, os.path.join(destination, filename))
                copied += 1
            except Exception:
                pass
            break
    return target, copied


# Menu Scale is the chrome-only multiplier: headers, bars and pop-ups grow while editor
# contents keep their size. Rather than a number picked for one device, it is derived from
# the screen's own density so the same build suits any phone, and a tablet ends up with
# almost none of it because its chrome is already large in dp.
#
# The arithmetic: Blender's widget unit at the 160 dpi this port assumes is
# 18 * (160/72) + 2 = 42 px. On a screen whose real density is D, that same 42 px is only
# 42 * 160 / D dp, so a 320 dpi phone gets a 21 dp widget unit -- about half the size a
# finger needs. The multiplier is whatever brings that back up to TARGET_CHROME_DP.
MENU_SCALE_DEFAULT = 0.5
TARGET_CHROME_DP = 40.0
ASSUMED_DPI = 160.0
MAX_MENU_SCALE = 0.8


def _screen_density_dpi():
    """The display density Android reports for this device, or None if it is not readable.

    ro.sf.lcd_density is the classic location; vendor and system partitions carry it on
    newer builds. None means "work it out another way", not "assume a phone".
    """
    for path in ("/system/build.prop",
                 "/vendor/build.prop",
                 "/system/system/build.prop",
                 "/default.prop"):
        try:
            with open(path, "r", errors="ignore") as handle:
                for line in handle:
                    line = line.strip()
                    if line.startswith("ro.sf.lcd_density="):
                        return int(line.split("=", 1)[1])
        except Exception:
            continue
    return None


def _adaptive_menu_scale():
    """Menu Scale that suits this screen rather than one hand-picked number."""
    dpi = _screen_density_dpi()
    if dpi is None or not (120 <= dpi <= 640):
        return MENU_SCALE_DEFAULT
    widget_px = 18.0 * (ASSUMED_DPI / 72.0) + 2.0
    widget_dp = widget_px * ASSUMED_DPI / float(dpi)
    if widget_dp <= 0.0:
        return MENU_SCALE_DEFAULT
    extra = (TARGET_CHROME_DP / widget_dp) - 1.0
    return round(max(0.0, min(MAX_MENU_SCALE, extra)), 2)


def _ensure_user_dirs():
    """Create the folders Blender's own tools copy into, and say which are writable.

    Installing a studio light runs user_resource('DATAFILES', 'studiolights/<type>',
    create=True) and reports "Failed to create" when that returns None. The same call
    backs matcaps, HDRIs, asset libraries and the config, so a single unwritable or
    uncreatable folder breaks several buttons at once and looks like a bug in the button.
    Creating them here, once, at startup, is the difference between a working Install
    Light button and an error.
    """
    results = []
    for kind, sub in (("DATAFILES", "studiolights/matcap"),
                      ("DATAFILES", "studiolights/world"),
                      ("DATAFILES", "studiolights/studio"),
                      ("DATAFILES", "assets"),
                      ("CONFIG", None),
                      ("SCRIPTS", "addons")):
        label = "%s/%s" % (kind, sub or "")
        try:
            # CONFIG takes no path argument: passing one raises TypeError, which used to
            # show up as a failed directory in the log for no reason.
            if sub is None:
                path = bpy.utils.user_resource(kind)
            else:
                path = bpy.utils.user_resource(kind, path=sub, create=True)
        except Exception as exc:
            results.append("%s FAILED %s" % (label, type(exc).__name__))
            continue
        if not path:
            results.append("%s FAILED null" % label)
            continue
        try:
            probe = os.path.join(path, ".write-probe")
            with open(probe, "w", encoding="utf-8") as handle:
                handle.write("1")
            os.remove(probe)
            results.append("%s ok" % label)
        except Exception:
            results.append("%s NOT WRITABLE" % label)
    _log("user dirs: " + " | ".join(results))


def _ensure_menu_scale():
    """Turn the chrome scale on for a preferences file that predates the setting.

    The build already scales the chrome (Menu Scale: headers, top bar, status bar, tool
    and navigation bars, pop-ups) and leaves editor contents alone. It is on by default
    for a fresh install, but a preferences file written before the setting existed reads
    back 0, and 0 now legitimately means "off" rather than "missing". So an upgraded
    install kept the old small touch targets and the cure looked absent.

    Applied once, then recorded, so a later deliberate 0 is respected instead of being
    re-enabled on every launch. Silently does nothing on a build without the property.
    """
    directory = _diag_dir()
    marker = os.path.join(directory, "menuscale-applied") if directory else None
    if marker and os.path.exists(marker):
        return
    try:
        view = bpy.context.preferences.view
        current = float(view.ui_scale_menu)
    except Exception:
        # No such setting in this build: nothing to do, and nothing to record.
        return
    try:
        if current <= 0.0:
            wanted = _adaptive_menu_scale()
            view.ui_scale_menu = wanted
            _log("menu scale was 0 (off), set to %.2f for density %s dpi"
                 % (wanted, _screen_density_dpi()))
        else:
            _log("menu scale already %.2f" % current)
    except Exception:
        return
    if marker:
        try:
            with open(marker, "w", encoding="utf-8") as handle:
                handle.write("1\n")
        except Exception:
            pass


def _enable_all():
    import addon_utils
    bundle = _wire_network()

    directories = _addon_search_dirs()
    report = []
    # Put them where Blender can list them first: that is what makes the Add-ons
    # preferences panel show them instead of calling them missing.
    try:
        mirrored = _mirror_addons(directories)
        if mirrored is not None:
            target, copied = mirrored
            report.append("addons mirrored to %s (%d updated)" % (target, copied))
            try:
                addon_utils.modules(refresh=True)
            except Exception:
                pass
    except Exception:
        report.append("addons mirror failed")
    # Say which directory was used and whether it can be listed at all. The listing
    # is the whole reason the old path failed, so its result belongs in the log.
    for directory in directories:
        try:
            entries = len(os.listdir(directory))
            report.append("addons dir %s (%d entries)" % (directory, entries))
            break
        except Exception as exc:
            report.append("addons dir %s unreadable (%s)" % (directory, type(exc).__name__))

    for name in ADDONS:
        enabled = False
        try:
            enabled = bool(addon_utils.enable(name, default_set=True))
        except Exception:
            report.append("%s: enable raised %s" % (name, traceback.format_exc().strip().splitlines()[-1]))
        if not enabled:
            # addon_utils could not find it, which on Android means the scripts tree
            # refused to be listed. Open the file directly instead.
            try:
                if _enable_by_path(name, directories):
                    enabled = True
                    report.append("%s: loaded by path" % name)
            except Exception:
                report.append("%s: by-path raised %s" % (name, traceback.format_exc().strip().splitlines()[-1]))
        if not enabled:
            try:
                bpy.ops.preferences.addon_enable(module=name)
                enabled = True
            except Exception:
                report.append("%s: operator raised %s" % (name, traceback.format_exc().strip().splitlines()[-1]))
        report.append("%s=%s" % (name, "on" if enabled else "OFF"))
    try:
        paths = bpy.context.preferences.filepaths
        paths.use_auto_save_temporary_files = True
        paths.auto_save_time = 1
        paths.save_version = 1
        report.append("blender autosave on")
    except Exception:
        report.append("blender autosave unavailable")
    _log(" | ".join(report))
    return None


def _session_path():
    return os.path.join(os.path.expanduser("~"), "autosave", "session.blend")


def _autosave_tick():
    try:
        target = bpy.data.filepath or _session_path()
        folder = os.path.dirname(target)
        if folder:
            os.makedirs(folder, exist_ok=True)
        if bpy.data.is_dirty:
            bpy.ops.wm.save_as_mainfile(filepath=target, copy=True, check_existing=False)
        bpy.ops.wm.save_userpref()
    except Exception:
        _log("autosave failed: " + traceback.format_exc().strip().splitlines()[-1])
    return AUTOSAVE_SECONDS


def _restore_tick():
    try:
        path = _session_path()
        if os.path.exists(path) and not bpy.data.filepath:
            bpy.ops.wm.open_mainfile(filepath=path)
            _log("restored session from " + path)
    except Exception:
        _log("restore failed: " + traceback.format_exc().strip().splitlines()[-1])
    return None


def register():
    # Certificates first, before anything can make a request. The asset browser
    # starts its listing download during startup, well before the 1.5 s timer.
    try:
        _install_ca()
    except Exception:
        _log("ca bundle: early install failed: "
             + traceback.format_exc().strip().splitlines()[-1])
    _clamp_ui_scale()
    _ensure_menu_scale()
    _ensure_user_dirs()
    _ensure_render_divisor()
    # Before the restore timer can open the autosave session.
    _ensure_load_ui()
    bpy.app.timers.register(_enable_all, first_interval=1.5)
    bpy.app.timers.register(_restore_tick, first_interval=3.0)
    bpy.app.timers.register(_autosave_tick, first_interval=AUTOSAVE_SECONDS, persistent=True)


# The interface scale is saved in userpref and restored on every launch, so one stray
# drag on a scale slider came back as a huge interface on the next start and had to be
# fought again each time. These are the bounds the app will accept from saved settings.
UI_SCALE_MIN = 0.5
UI_SCALE_MAX = 1.25


def _clamp_ui_scale():
    """Correct a saved interface scale before the first frame is drawn.

    Done at startup rather than on a timer, because a timer runs after the first paint
    and the point is that the app should never open wrong in the first place.
    preferences.view is the writable one; preferences.system.ui_scale is read-only in
    5.x and silently rejects writes.
    """
    try:
        holder = bpy.context.preferences.view
        current = float(holder.ui_scale)
    except Exception:
        return
    if UI_SCALE_MIN <= current <= UI_SCALE_MAX:
        return
    try:
        holder.ui_scale = 1.0
        _log("ui scale %.2f was outside %.2f-%.2f, reset to 1.00"
             % (current, UI_SCALE_MIN, UI_SCALE_MAX))
    except Exception:
        pass


def _ensure_render_divisor():
    """Keep the interface sharp unless the phone genuinely cannot afford it.

    The render divisor scales the whole window: 2 means Blender draws at half
    resolution and the surface upscales it, which is why the interface looked blurry.
    It defaults to 2 on any device the port calls low-memory, which is almost every
    phone. Writing 1 once makes the display native-sharp; the performance governor can
    still lower it later, and this never overwrites a choice already recorded.
    """
    import os
    try:
        home = os.environ.get("HOME") or os.path.expanduser("~")
        path = os.path.join(home, ".config", "blender", "renderdiv")
        if os.path.exists(path):
            return
        # Under 3 GB there is no headroom for a full-resolution surface.
        pages = os.sysconf("SC_PHYS_PAGES")
        page_size = os.sysconf("SC_PAGE_SIZE")
        total_gb = (pages * page_size) / (1024.0 ** 3)
        if total_gb < 3.0:
            return
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("1")
        _log("render divisor set to 1 (%.1f GB RAM): native sharpness" % total_gb)
    except Exception:
        pass


def _ensure_load_ui():
    """Stop opening a file from overriding the interface settings.

    A .blend carries its own UI: screens, and with "Load UI" enabled, the interface
    settings that were current when it was saved. This port restores the autosave session
    on every launch, so the app came back with the sizes of whenever that file was
    written, which is why leaving the app and returning made everything bigger than the
    preference panel said, even after saving the preference. Turning Load UI off keeps the
    saved preferences in charge. This is the standard Blender answer to exactly this
    complaint.
    """
    try:
        bpy.context.preferences.filepaths.use_load_ui = False
        _log("load UI off: opening a file no longer overrides the interface")
    except Exception:
        pass


if __name__ == "__main__":
    register()
