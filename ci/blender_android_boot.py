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


def _ca_bundle():
    """Build one PEM bundle from Android's system store, once.

    Python ships here without a certificate list, so every secure request fails
    before it leaves the phone. Android keeps its certificates as individual
    hashed files; joining them gives OpenSSL the bundle it expects.
    """
    import glob
    import os
    target = os.path.join(os.path.expanduser("~"), ".blender_ca.pem")
    if os.path.exists(target) and os.path.getsize(target) > 1024:
        return target
    chunks = []
    for path in sorted(glob.glob("/system/etc/security/cacerts/*")):
        try:
            with open(path, "rb") as handle:
                data = handle.read()
        except OSError:
            continue
        if b"BEGIN CERTIFICATE" in data:
            chunks.append(data)
    if not chunks:
        return None
    try:
        with open(target, "wb") as handle:
            handle.write(b"\n".join(chunks))
    except OSError:
        return None
    return target


def _wire_network():
    """Point Python at the certificates and let Blender go online."""
    import os
    bundle = _ca_bundle()
    if bundle:
        os.environ["SSL_CERT_FILE"] = bundle
        os.environ["REQUESTS_CA_BUNDLE"] = bundle
        os.environ["CURL_CA_BUNDLE"] = bundle
    else:
        os.environ.setdefault("SSL_CERT_DIR", "/system/etc/security/cacerts")
    try:
        bpy.context.preferences.system.use_online_access = True
    except Exception:
        pass
    return bundle


def _enable_all():
    import addon_utils
    bundle = _wire_network()

    report = []
    for name in ADDONS:
        enabled = False
        try:
            enabled = bool(addon_utils.enable(name, default_set=True))
        except Exception:
            report.append("%s: enable raised %s" % (name, traceback.format_exc().strip().splitlines()[-1]))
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
    bpy.app.timers.register(_enable_all, first_interval=1.5)
    bpy.app.timers.register(_restore_tick, first_interval=3.0)
    bpy.app.timers.register(_autosave_tick, first_interval=AUTOSAVE_SECONDS, persistent=True)


if __name__ == "__main__":
    register()
