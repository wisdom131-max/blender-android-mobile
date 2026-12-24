"""Turn the shipped add-ons back on, from inside a running Blender.

Every add-on ships in the APK but Blender cannot see any of them:

    touch_ui: operator raised RuntimeError: Error: Add-on not loaded:
              "touch_ui", cause: No module named 'touch_ui'

The files are in scripts/addons, but on Android that tree is served from the APK,
where opening a known path works and listing a directory does not. addon_utils
only ever lists, so it finds nothing and reports every add-on as missing.

This module never lists. It opens scripts/addons/<name>/__init__.py directly,
imports it and calls register(). Run it to repair a session without a rebuild:

    import urllib.request as u
    g = {"__name__": "boot"}
    exec(u.urlopen("https://raw.githubusercontent.com/wisdom131-max/"
                   "blender-android-mobile/main/ci/enable_addons.py").read(), g)
    g["run"]()

Pass a relay token to also switch on remote access in the same call.
"""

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


def _search_dirs():
    """Candidate add-on directories, most likely first."""
    import bpy
    import os

    out = []
    try:
        for path in bpy.utils.script_paths("addons"):
            if path and path not in out:
                out.append(path)
    except Exception:
        pass
    # scripts/addons sits beside scripts/startup, which is where this file is read
    # from at boot. Derive it too, in case script_paths points at the user dir.
    try:
        for path in bpy.utils.script_paths():
            candidate = os.path.join(path, "addons")
            if candidate not in out:
                out.append(candidate)
    except Exception:
        pass
    return out


def _load(name, directories):
    """Import one add-on from its file and register it. Never lists a directory."""
    import importlib.util
    import os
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
        try:
            import bpy
            addons = bpy.context.preferences.addons
            if name not in addons:
                addons.new()
                addons[-1].module = name
        except Exception:
            pass
        return True
    return False


def run(token=None):
    """Enable every add-on that is present, then optionally start the relay."""
    import traceback

    directories = _search_dirs()
    print("looking in:", directories)

    enabled, failed = [], []
    for name in ADDONS:
        try:
            if _load(name, directories):
                enabled.append(name)
                print("on    ", name)
            else:
                failed.append(name)
                print("MISSING", name)
        except Exception:
            failed.append(name)
            print("FAILED", name, "->", traceback.format_exc().strip().splitlines()[-1])

    print("enabled: %d/%d" % (len(enabled), len(ADDONS)))
    if failed:
        print("not loaded:", ", ".join(failed))

    if token:
        try:
            import relay
            relay.start(token)
            print("remote access on")
        except Exception:
            print("remote access failed:", traceback.format_exc().strip().splitlines()[-1])
    return enabled, failed
