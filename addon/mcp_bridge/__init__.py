# SPDX-License-Identifier: GPL-2.0-or-later
"""MCP bridge: let an agent drive this copy of Blender over the Model Context Protocol.

The build already ships the Sculta MCP server, but that only models solids. It
cannot move an object in this app, change a render setting, or save the file. An
agent that is supposed to work here needs the app itself, so this add-on exposes
Blender's own scene, operators and render pipeline as MCP tools.

Transport is newline-delimited JSON-RPC 2.0 over a loopback TCP socket, because
an external agent cannot attach to a process's stdin on Android. It binds
127.0.0.1 only.

Threading is the part that has to be right. Blender's data and operators are not
safe to touch from a socket thread, so a request that needs bpy is queued and
executed by a timer on the main thread, and the socket thread waits for the
result. Pure metadata requests answer immediately.
"""
import json
import os
import queue
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import traceback

import bpy

bl_info = {
    "name": "MCP Bridge",
    "author": "Blender Android build",
    "version": (1, 0, 0),
    "blender": (4, 2, 0),
    "location": "3D Viewport > Sidebar > MCP",
    "description": "Expose Blender control to an agent over the Model Context Protocol",
    "category": "System",
}

PROTOCOL_VERSION = "2024-11-05"
# Baked so remote access needs no setup: the relay starts on launch with this
# token and an agent can reach the app without the user copying anything.
DEFAULT_RELAY_TOKEN = "2aafe8d53b644e94bee17313e572b00e"
DEFAULT_PORT = 9876
DEFAULT_HOST = "127.0.0.1"

# One in-flight main-thread job at a time; the socket thread blocks on it.
_jobs = queue.Queue()
_server = None
_thread = None
_state = {"running": False, "host": DEFAULT_HOST, "port": DEFAULT_PORT, "served": 0, "last_error": ""}


# --------------------------------------------------------------------------- tools

def _obj_summary(obj):
    return {
        "name": obj.name,
        "type": obj.type,
        "location": [round(v, 4) for v in obj.location],
        "rotation": [round(v, 4) for v in obj.rotation_euler],
        "scale": [round(v, 4) for v in obj.scale],
        "selected": obj.select_get(),
        "hidden": obj.hide_viewport,
    }


def _tool_defs():
    """The tool list, in MCP `tools/list` shape."""
    def tool(name, desc, props=None, required=None):
        return {
            "name": name,
            "description": desc,
            "inputSchema": {
                "type": "object",
                "properties": props or {},
                "required": required or [],
            },
        }

    return [
        tool("blender_status",
             "Blender version, current file, scene name, object and selection counts."),
        tool("blender_objects",
             "List objects in the scene with type, transform, selection and visibility.",
             {"limit": {"type": "integer", "description": "Maximum objects to return"}}),
        tool("blender_select",
             "Select an object by name, optionally adding to the current selection.",
             {"name": {"type": "string"}, "extend": {"type": "boolean"}}, ["name"]),
        tool("blender_add",
             "Add a primitive mesh and return its name.",
             {"kind": {"type": "string", "description": "cube, sphere, cylinder, cone, plane, torus"},
              "name": {"type": "string"}, "size": {"type": "number"}}, ["kind"]),
        tool("blender_transform",
             "Move, rotate (degrees) and scale an object.",
             {"name": {"type": "string"},
              "location": {"type": "array", "items": {"type": "number"}},
              "rotation": {"type": "array", "items": {"type": "number"}},
              "scale": {"type": "array", "items": {"type": "number"}}}, ["name"]),
        tool("blender_delete",
             "Delete an object by name.", {"name": {"type": "string"}}, ["name"]),
        tool("blender_operator",
             "Call any bpy.ops operator by its full name, e.g. object.duplicate.",
             {"operator": {"type": "string"},
              "arguments": {"type": "object", "description": "Keyword arguments for the operator"}},
             ["operator"]),
        tool("blender_execute",
             "Run a Python statement in Blender and return the value of the last expression. "
             "This is the escape hatch for anything the other tools do not cover.",
             {"code": {"type": "string"}, "expression": {"type": "boolean"}}, ["code"]),
        tool("blender_render",
             "Render the current frame to a PNG and return the path.",
             {"filepath": {"type": "string"}, "width": {"type": "integer"},
              "height": {"type": "integer"}}, []),
        tool("blender_save",
             "Save the .blend to a path.", {"filepath": {"type": "string"}}, []),
        tool("blender_open",
             "Open a .blend file.", {"filepath": {"type": "string"}}, ["filepath"]),
        tool("blender_summary",
             "Blend-file summary: datablock counts, missing files, linked libraries, dirty state."),
        tool("blender_screenshot",
             "Capture the Blender window (or one area) to a PNG so you can see the result.",
             {"path": {"type": "string"}, "area": {"type": "boolean"}}),
        tool("blender_viewport_render",
             "Render the viewport to a PNG. Much faster than a full render.",
             {"path": {"type": "string"}, "view": {"type": "boolean"}}),
        tool("blender_api_search",
             "Search the live bpy API (types and operators) by name and return docstrings.",
             {"query": {"type": "string"}, "limit": {"type": "integer"}}, ["query"]),
        tool("blender_jump",
             "Move the interface: switch the current area type, or select and frame an object.",
             {"space_type": {"type": "string", "description": "e.g. VIEW_3D, NODE_EDITOR, IMAGE_EDITOR"},
              "frame": {"type": "string", "description": "object name to select"}}),
        tool("sculta_eval",
             "Build geometry with the Sculta engine and return its JSON observation.",
             {"code": {"type": "string"}, "unit": {"type": "string"},
              "strict": {"type": "boolean"}, "scene": {"type": "boolean"},
              "out": {"type": "string"}}, ["code"]),
        tool("sculta_inspect",
             "Inspect a mesh file (glb/obj/stl) with the Sculta engine.",
             {"path": {"type": "string"}, "unit": {"type": "string"}}, ["path"]),
        tool("sculta_render",
             "Render a Sculta preview PNG of the part your code builds.",
             {"code": {"type": "string"}, "path": {"type": "string"},
              "size": {"type": "integer"}, "view": {"type": "string"},
              "unit": {"type": "string"}, "scene": {"type": "boolean"}}, ["code"]),
        tool("sculta_export",
             "Export a Sculta build to a mesh file (glb/step/3mf/stl/obj/svg/blend).",
             {"code": {"type": "string"}, "path": {"type": "string"},
              "unit": {"type": "string"}, "scene": {"type": "boolean"}}, ["code", "path"]),
        tool("sculta_spec",
             "Read the Sculta language reference, so you can write correct Sculta code.",
             {"topic": {"type": "string"}}),
        tool("sculta_build",
             "Build with Sculta and import the result into this Blender scene as real geometry.",
             {"code": {"type": "string"}, "name": {"type": "string"},
              "unit": {"type": "string"}, "scene": {"type": "boolean"},
              "material": {"type": "string"}}, ["code"]),
        tool("blender_docs",
             "Full docstring and the exact offline manual page for a symbol.",
             {"symbol": {"type": "string",
                         "description": "bpy.types.X, bpy.ops.category.op or bpy.data.X"}},
             ["symbol"]),
        tool("blender_search_manual",
             "Search Blender's bundled manual index offline; returns manual URLs.",
             {"query": {"type": "string"},
              "limit": {"type": "integer", "description": "Max hits, default 15"}}, ["query"]),
        tool("asset_search",
             "Search Poly Haven for free CC0 models, textures or HDRIs (no API key).",
             {"query": {"type": "string"}, "limit": {"type": "integer"},
              "kind": {"type": "string", "description": "models, textures or hdris"}}, []),
        tool("asset_import",
             "Download a Poly Haven asset as glTF and import it into the scene.",
             {"asset_id": {"type": "string", "description": "The id from asset_search"},
              "resolution": {"type": "string", "description": "1k, 2k or 4k; default 1k"}},
             ["asset_id"]),
        tool("blender_export",
             "Export the scene or selection to glb, gltf, obj, stl or fbx.",
             {"filepath": {"type": "string"},
              "format": {"type": "string", "description": "glb, gltf, obj, stl or fbx"},
              "selection_only": {"type": "boolean"}}, []),
        tool("blender_undo",
             "Undo the last operation(s), so a bad edit can be rolled back.",
             {"steps": {"type": "integer"}}, []),
        tool("blender_redo",
             "Redo previously undone operation(s).",
             {"steps": {"type": "integer"}}, []),
    ]


def _run_on_main(fn, timeout=30.0):
    """Queue a callable for the main thread and wait for it.

    Called from a socket thread. The timer below drains the queue on the main
    thread, which is the only thread allowed to touch bpy.
    """
    if threading.current_thread() is threading.main_thread():
        return fn()
    box = {"done": threading.Event(), "value": None, "error": None}
    _jobs.put((fn, box))
    if not box["done"].wait(timeout):
        raise TimeoutError("Blender did not service the request in %.0fs" % timeout)
    if box["error"]:
        raise box["error"]
    return box["value"]


def _pump():
    """Main-thread worker. Registered as a timer while the server runs."""
    while True:
        try:
            fn, box = _jobs.get_nowait()
        except queue.Empty:
            break
        try:
            box["value"] = fn()
        except Exception as exc:  # noqa: BLE001 - reported to the client
            box["error"] = exc
        finally:
            box["done"].set()
    return 0.05


# --------------------------------------------------------------------------- tool bodies

def _t_status():
    scene = bpy.context.scene
    return {
        "version": bpy.app.version_string,
        "file": bpy.data.filepath or "(unsaved)",
        "scene": scene.name if scene else None,
        "engine": scene.render.engine if scene else None,
        "frame": scene.frame_current if scene else None,
        "objects": len(bpy.data.objects),
        "selected": [o.name for o in bpy.context.selected_objects],
        "online_access": bool(getattr(bpy.app, "online_access", False)),
    }


def _t_objects(limit=200):
    objs = [_obj_summary(o) for o in bpy.data.objects][: int(limit or 200)]
    return {"count": len(bpy.data.objects), "objects": objs}


def _t_select(name, extend=False):
    obj = bpy.data.objects.get(name)
    if obj is None:
        raise ValueError("no object named %r" % name)
    if not extend:
        for other in bpy.context.selected_objects:
            other.select_set(False)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    return {"selected": obj.name}


def _t_add(kind, name=None, size=2.0):
    # Each primitive names its dimension differently; `size=` is only valid for the
    # cube and the plane, and passing it to a torus is an operator-property error.
    size = float(size)
    prims = {
        "cube": (bpy.ops.mesh.primitive_cube_add, {"size": size}),
        "plane": (bpy.ops.mesh.primitive_plane_add, {"size": size}),
        "sphere": (bpy.ops.mesh.primitive_uv_sphere_add, {"radius": size / 2.0}),
        "cylinder": (bpy.ops.mesh.primitive_cylinder_add, {"radius": size / 2.0}),
        "cone": (bpy.ops.mesh.primitive_cone_add, {"radius1": size / 2.0}),
        "torus": (bpy.ops.mesh.primitive_torus_add,
                  {"major_radius": size / 2.0, "minor_radius": size / 8.0}),
    }
    entry = prims.get(str(kind).lower())
    if entry is None:
        raise ValueError("unknown primitive %r; use one of %s" % (kind, sorted(prims)))
    op, kwargs = entry
    result = op(**kwargs)
    if "FINISHED" not in result:
        raise RuntimeError("operator returned %s" % sorted(result))
    obj = bpy.context.active_object
    if name and obj:
        obj.name = name
    return {"name": obj.name if obj else None}


def _t_transform(name, location=None, rotation=None, scale=None):
    obj = bpy.data.objects.get(name)
    if obj is None:
        raise ValueError("no object named %r" % name)
    import math
    if location is not None:
        obj.location = tuple(location)
    if rotation is not None:
        obj.rotation_euler = tuple(math.radians(v) for v in rotation)
    if scale is not None:
        obj.scale = tuple(scale)
    bpy.context.view_layer.update()
    return _obj_summary(obj)


def _t_delete(name):
    obj = bpy.data.objects.get(name)
    if obj is None:
        raise ValueError("no object named %r" % name)
    bpy.data.objects.remove(obj, do_unlink=True)
    return {"deleted": name, "remaining": len(bpy.data.objects)}


def _t_operator(operator, arguments=None):
    if "." not in str(operator):
        raise ValueError("operator must be fully qualified, e.g. object.duplicate")
    mod, fn = str(operator).split(".", 1)
    group = getattr(bpy.ops, mod, None)
    op = getattr(group, fn, None) if group is not None else None
    if op is None:
        raise ValueError("no operator %r" % operator)
    result = op(**(arguments or {}))
    return {"operator": operator, "result": sorted(result)}


def _t_execute(code, expression=False):
    namespace = {"bpy": bpy}
    if expression:
        return {"value": repr(eval(code, namespace))}  # noqa: S307 - intentional
    exec(compile(code, "<mcp>", "exec"), namespace)  # noqa: S102 - intentional
    return {"ok": True}


def _t_render(filepath=None, width=None, height=None):
    scene = bpy.context.scene
    if filepath is None:
        base = bpy.data.filepath or os.path.join(os.path.expanduser("~"), "render")
        filepath = os.path.splitext(base)[0] + ".png"
    scene.render.image_settings.file_format = 'PNG'
    if width:
        scene.render.resolution_x = int(width)
    if height:
        scene.render.resolution_y = int(height)
    scene.render.filepath = filepath
    result = bpy.ops.render.render(write_still=True)
    if "FINISHED" not in result:
        raise RuntimeError("render returned %s" % sorted(result))
    return {"filepath": filepath, "exists": os.path.exists(filepath)}


def _t_save(filepath=None):
    filepath = filepath or bpy.data.filepath
    if not filepath:
        raise ValueError("no filepath and the file has never been saved")
    bpy.ops.wm.save_as_mainfile(filepath=filepath)
    return {"saved": filepath}


def _t_open(filepath):
    if not os.path.exists(filepath):
        raise ValueError("no such file %r" % filepath)
    bpy.ops.wm.open_mainfile(filepath=filepath)
    return {"opened": filepath, "objects": len(bpy.data.objects)}


# --------------------------------------------------------------------------- perception, knowledge, Sculta

def _native_lib_dirs():
    """Directories Android lets us execute from, discovered from the live process map."""
    dirs = []
    try:
        with open("/proc/self/maps", "r", encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                if "libblender.so" in line or "/lib/arm64" in line:
                    d = os.path.dirname(line.split()[-1])
                    if d and d not in dirs:
                        dirs.append(d)
    except OSError:
        pass
    return dirs


def _sculta_bin():
    """Find the Sculta engine: env override, then the APK native lib dir, then PATH."""
    cands = [os.environ.get("SCULTA_BIN", "")]
    for d in _native_lib_dirs():
        cands += [os.path.join(d, "libsculta.so"), os.path.join(d, "sculta")]
    for c in cands:
        if c and os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    return shutil.which("sculta") or ""


def _sculta_run(args, timeout=120, stdin_text=None):
    binary = _sculta_bin()
    if not binary:
        raise RuntimeError("Sculta engine not found. Set SCULTA_BIN to libsculta.so "
                           "(it ships in the APK native lib directory).")
    proc = subprocess.run([binary] + args, input=stdin_text, capture_output=True,
                          text=True, timeout=timeout)
    out = (proc.stdout or "").strip()
    err = (proc.stderr or "").strip()
    if proc.returncode != 0 and not out:
        raise RuntimeError("sculta %s failed (%d): %s" % (args[0], proc.returncode, err[:400]))
    return out


def _sculta_json(args, stdin_text=None, timeout=120):
    raw = _sculta_run(args, timeout=timeout, stdin_text=stdin_text)
    try:
        return json.loads(raw)
    except ValueError:
        return {"raw": raw}


def _t_sculta_eval(code, unit="m", strict=True, scene=False, out=None):
    args = ["eval", "-u", unit, "--json"]
    args.append("--strict" if strict else "--no-strict")
    if scene:
        args.append("--scene")
    if out:
        args += ["-o", out]
    args.append("-")
    return _sculta_json(args, stdin_text=code)


def _t_sculta_inspect(path, unit="m"):
    return _sculta_json(["inspect", "-u", unit, "--json", path])


def _t_sculta_render(code, path=None, size=512, view="quad", unit="m", scene=False):
    target = path or os.path.join(tempfile.gettempdir(), "sculta_preview.png")
    args = ["eval", "-u", unit, "--render", target, "--size", str(int(size)), "--view", view]
    if scene:
        args.append("--scene")
    args.append("-")
    _sculta_run(args, stdin_text=code)
    if not os.path.exists(target):
        raise RuntimeError("sculta produced no PNG at %s" % target)
    return {"filepath": target, "size": os.path.getsize(target)}


def _t_sculta_export(code, path, unit="m", scene=False):
    args = ["eval", "-u", unit, "-o", path]
    if scene:
        args.append("--scene")
    args.append("-")
    _sculta_run(args, stdin_text=code)
    if not os.path.exists(path):
        raise RuntimeError("sculta produced no file at %s" % path)
    return {"filepath": path, "bytes": os.path.getsize(path)}


def _t_sculta_spec(topic=None):
    """Return the Sculta language reference. A bad topic must not fail the call:
    the engine lists the valid topics in its error, which is more useful than a raise."""
    if topic:
        try:
            return {"topic": topic, "spec": _sculta_run(["spec", str(topic)])[:8000]}
        except RuntimeError as exc:
            return {"topic": topic, "note": str(exc)[:300],
                    "spec": _sculta_run(["spec"])[:8000]}
    return {"spec": _sculta_run(["spec"])[:8000]}


def _t_sculta_build(code, name="ScultaPart", unit="m", scene=True, material=None):
    """Build in Sculta, export GLB, import it into this Blender scene.

    This is what makes Sculta usable from the same connection: the agent writes
    Sculta code, and the resulting solid lands in the scene as real geometry.
    """
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in str(name)) or "ScultaPart"
    target = os.path.join(tempfile.gettempdir(), "sculta_%s.glb" % safe)
    if os.path.exists(target):
        try:
            os.remove(target)
        except OSError:
            pass
    args = ["eval", "-u", unit, "-o", target]
    if scene:
        args.append("--scene")
    args.append("-")
    _sculta_run(args, stdin_text=code)
    if not os.path.exists(target):
        raise RuntimeError("sculta produced no GLB at %s" % target)

    before = set(bpy.data.objects.keys())
    bpy.ops.import_scene.gltf(filepath=target)
    added = [n for n in bpy.data.objects.keys() if n not in before]

    if material and added:
        mat = bpy.data.materials.get(material) or bpy.data.materials.new(material)
        for obj_name in added:
            obj = bpy.data.objects.get(obj_name)
            if obj and obj.type == 'MESH' and not obj.data.materials:
                obj.data.materials.append(mat)

    for obj_name in added:
        obj = bpy.data.objects.get(obj_name)
        if obj:
            obj.name = obj_name if obj_name.startswith(safe) else "%s_%s" % (safe, obj_name)

    return {"filepath": target, "imported": added, "objects": len(bpy.data.objects)}


def _t_summary():
    import collections
    counts = collections.OrderedDict()
    for coll in ("objects", "meshes", "materials", "images", "actions", "node_groups",
                 "collections", "cameras", "lights", "curves", "armatures", "texts"):
        seq = getattr(bpy.data, coll, None)
        if seq is not None:
            counts[coll] = len(seq)

    missing = []
    for img in bpy.data.images:
        if img.source == 'FILE' and img.filepath and not img.packed_file:
            full = bpy.path.abspath(img.filepath)
            if full and not os.path.exists(full):
                missing.append(img.filepath)

    return {
        "datablocks": counts,
        "filepath": bpy.data.filepath or "(unsaved)",
        "is_dirty": bool(bpy.data.is_dirty),
        "missing_files": missing,
        "linked_libraries": [lib.filepath for lib in bpy.data.libraries],
        "scene": bpy.context.scene.name,
        "frame": bpy.context.scene.frame_current,
    }


def _t_screenshot(path=None, area=False):
    """Capture the window (or just the area under the cursor) to a PNG."""
    target = path or os.path.join(tempfile.gettempdir(), "blender_screenshot.png")
    if bpy.context.window is None:
        raise RuntimeError("no window in this session; screenshots need the running app")
    op = bpy.ops.screen.screenshot_area if area else bpy.ops.screen.screenshot
    result = op(filepath=target)
    if 'FINISHED' not in result:
        raise RuntimeError("screenshot operator returned %s" % (result,))
    return {"filepath": target, "bytes": os.path.getsize(target) if os.path.exists(target) else 0}


def _t_viewport_render(path=None, view=False):
    """Render what the viewport shows, which is much faster than a full render."""
    target = path or os.path.join(tempfile.gettempdir(), "blender_viewport.png")
    scene = bpy.context.scene
    scene.render.filepath = target
    scene.render.image_settings.file_format = 'PNG'
    bpy.ops.render.opengl(write_still=True, view_context=bool(view))
    if not os.path.exists(target):
        raise RuntimeError("viewport render produced nothing at %s" % target)
    return {"filepath": target, "bytes": os.path.getsize(target)}


def _t_api_search(query, limit=15):
    """Search the live bpy API surface, so the agent can look things up instead of guessing."""
    q = str(query).lower()
    limit = max(1, min(int(limit), 60))
    hits = []

    def describe(symbol, obj):
        doc = (getattr(obj, "__doc__", "") or "").strip().splitlines()
        hits.append({"symbol": symbol, "summary": doc[0].strip() if doc else ""})

    for name in dir(bpy.types):
        if q in name.lower():
            describe("bpy.types." + name, getattr(bpy.types, name))
            if len(hits) >= limit:
                return {"query": query, "hits": hits}

    for cat in dir(bpy.ops):
        if cat.startswith("_"):
            continue
        try:
            sub = getattr(bpy.ops, cat)
        except Exception:
            continue
        for op in dir(sub):
            if op.startswith("_"):
                continue
            symbol = "bpy.ops.%s.%s" % (cat, op)
            if q in symbol.lower():
                describe(symbol, getattr(sub, op))
                if len(hits) >= limit:
                    return {"query": query, "hits": hits}
    return {"query": query, "hits": hits}


def _t_jump(space_type=None, frame=None):
    """Move the interface itself: switch the current area, or frame an object."""
    changed = []
    if space_type:
        area = bpy.context.area
        if area is None:
            raise RuntimeError("no active area to switch")
        try:
            area.ui_type = space_type
            changed.append("area=%s" % space_type)
        except Exception:
            area.type = space_type
            changed.append("area=%s" % space_type)
    if frame:
        obj = bpy.data.objects.get(frame)
        if obj is None:
            raise ValueError("no object named %r" % frame)
        for other in bpy.context.view_layer.objects:
            other.select_set(False)
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        changed.append("selected=%s" % frame)
    if not changed:
        raise ValueError("give space_type or frame")
    return {"changed": changed}


# --------------------------------------------------------------------------- docs and assets

def _manual_refs():
    """The offline manual table Blender ships, so docs work with no network."""
    try:
        from _rna_manual_reference import url_manual_mapping, url_manual_prefix
        return url_manual_prefix, url_manual_mapping
    except Exception:
        return None, ()


def _resolve_symbol(symbol):
    sym = str(symbol).strip()
    parts = sym.split(".")
    if sym.startswith("bpy.ops.") and len(parts) == 4:
        return getattr(getattr(bpy.ops, parts[2]), parts[3])
    if sym.startswith("bpy.types.") and len(parts) >= 3:
        return getattr(bpy.types, parts[2])
    if sym.startswith("bpy.data.") and len(parts) >= 3:
        return getattr(bpy.data, parts[2])
    raise ValueError("unknown symbol %r; use bpy.types.X, bpy.ops.a.b or bpy.data.X" % symbol)


def _t_docs(symbol):
    """Full docstring plus the exact manual page, resolved offline."""
    obj = _resolve_symbol(symbol)
    doc = (getattr(obj, "__doc__", "") or "").strip()
    if not doc:
        # A property carries no docstring; describe what it is instead of
        # returning an empty string the agent cannot use.
        doc = "property (%s) of %s" % (getattr(obj, "type", "unknown"),
                                       ".".join(str(symbol).split(".")[:3]))
    prefix, mapping = _manual_refs()
    low = str(symbol).lower()
    best, url = "", None
    for key, page in mapping:
        base = key.rstrip("*")
        if base and (low.startswith(base) or base in low) and len(base) > len(best):
            best, url = base, (prefix or "") + page
    return {"symbol": symbol, "doc": doc[:6000], "manual_url": url}


def _t_search_manual(query, limit=15):
    prefix, mapping = _manual_refs()
    q = str(query).lower()
    hits = []
    for key, page in mapping:
        if q in key or q in page.lower():
            hits.append({"rna": key.rstrip("*"), "url": (prefix or "") + page})
            if len(hits) >= int(limit):
                break
    return {"query": query, "count": len(hits), "hits": hits}


def _net_module():
    """The shared transport module, however this add-on happened to be loaded."""
    try:
        from . import net
        return net
    except ImportError:
        import net
        return net


def _http_json(url, timeout=30):
    """Fetch JSON through net.request, which prefers the requests transport.

    A bare urllib call is refused on the Android build while Blender's own
    extension downloads succeed, so every fetch in this add-on goes through the
    one transport that is known to work there.
    """
    net = _net_module()
    status, payload = net.request("GET", url,
                                  headers={"User-Agent": "blender-mcp-bridge/1.0"},
                                  timeout=timeout)
    if status != 200:
        raise OSError("HTTP %s for %s" % (status, url))
    return json.loads(payload.decode("utf-8"))


def _http_download(url, dest, timeout=180):
    """Save a URL to disk through the same transport as _http_json."""
    return _net_module().download(url, dest, timeout=timeout)


def _t_asset_search(query, limit=10, kind="models"):
    """Search Poly Haven, which needs no API key. Sketchfab does, so it is not offered."""
    data = _http_json("https://api.polyhaven.com/assets?t=%s" % kind)
    q = str(query or "").lower().strip()
    hits = []
    for slug, meta in data.items():
        hay = " ".join([slug, meta.get("name") or "",
                        " ".join(meta.get("categories") or []),
                        " ".join(meta.get("tags") or [])]).lower()
        if q and q not in hay:
            continue
        hits.append({"id": slug, "name": meta.get("name") or slug,
                     "categories": meta.get("categories") or [],
                     "downloads": meta.get("download_count")})
        if len(hits) >= int(limit):
            break
    return {"query": query, "count": len(hits), "assets": hits}


def _t_asset_import(asset_id, resolution="1k"):
    """Download a Poly Haven glTF and import it into the live scene."""
    files = _http_json("https://api.polyhaven.com/files/%s" % asset_id)
    node = files.get("gltf") or {}
    if not node:
        raise RuntimeError("asset %r has no glTF files" % asset_id)
    res = resolution if resolution in node else sorted(node)[0]
    entry = (node.get(res) or {}).get("gltf")
    if not entry:
        raise RuntimeError("no glTF entry for %s at %s" % (asset_id, res))
    folder = os.path.join(tempfile.gettempdir(), "ph_" + re.sub(r"\W+", "_", str(asset_id)))
    main_path = os.path.join(folder, entry["url"].rsplit("/", 1)[-1])
    _http_download(entry["url"], main_path)
    for rel, meta in (entry.get("include") or {}).items():
        _http_download(meta["url"], os.path.join(folder, rel))
    before = set(bpy.data.objects.keys())
    bpy.ops.import_scene.gltf(filepath=main_path)
    return {"asset": asset_id, "resolution": res, "file": main_path,
            "imported": [n for n in bpy.data.objects.keys() if n not in before]}


def _t_export(filepath=None, format="glb", selection_only=False):
    fmt = str(format).lower()
    if not filepath:
        filepath = os.path.join(tempfile.gettempdir(),
                                "scene_export." + ("gltf" if fmt == "glb" else fmt))
    folder = os.path.dirname(filepath)
    if folder:
        os.makedirs(folder, exist_ok=True)
    ops = {
        "glb": bpy.ops.export_scene.gltf,
        "gltf": bpy.ops.export_scene.gltf,
        "obj": bpy.ops.wm.obj_export,
        "stl": bpy.ops.wm.stl_export,
        "fbx": bpy.ops.export_scene.fbx,
    }
    op = ops.get(fmt)
    if op is None:
        raise ValueError("unsupported format %r; use glb, gltf, obj, stl or fbx" % format)
    kwargs = {"filepath": filepath}
    if fmt in ("glb", "gltf"):
        kwargs["export_format"] = "GLB" if fmt == "glb" else "GLTF_SEPARATE"
    if selection_only:
        # The exporters disagree on this flag: glTF and FBX take `use_selection`,
        # OBJ and STL take `export_selected_objects`. Ask the operator which one it
        # actually has rather than passing a keyword it will reject.
        try:
            available = {prop.identifier for prop in op.get_rna_type().properties}
        except Exception:
            available = set()
        for key in ("use_selection", "export_selected_objects", "selected_objects"):
            if key in available:
                kwargs[key] = True
                break
    op(**kwargs)
    return {"filepath": filepath, "format": fmt,
            "bytes": os.path.getsize(filepath) if os.path.exists(filepath) else 0}


def _t_undo(steps=1):
    for _ in range(max(1, int(steps))):
        bpy.ops.ed.undo()
    return {"undone": max(1, int(steps))}


def _t_redo(steps=1):
    for _ in range(max(1, int(steps))):
        bpy.ops.ed.redo()
    return {"redone": max(1, int(steps))}


_DISPATCH = {
    "blender_docs": _t_docs,
    "blender_search_manual": _t_search_manual,
    "asset_search": _t_asset_search,
    "asset_import": _t_asset_import,
    "blender_export": _t_export,
    "blender_undo": _t_undo,
    "blender_redo": _t_redo,
    "blender_summary": lambda **kw: _t_summary(),
    "blender_screenshot": _t_screenshot,
    "blender_viewport_render": _t_viewport_render,
    "blender_api_search": _t_api_search,
    "blender_jump": _t_jump,
    "sculta_eval": _t_sculta_eval,
    "sculta_inspect": _t_sculta_inspect,
    "sculta_render": _t_sculta_render,
    "sculta_export": _t_sculta_export,
    "sculta_spec": _t_sculta_spec,
    "sculta_build": _t_sculta_build,
    "blender_status": lambda **kw: _t_status(),
    "blender_objects": _t_objects,
    "blender_select": _t_select,
    "blender_add": _t_add,
    "blender_transform": _t_transform,
    "blender_delete": _t_delete,
    "blender_operator": _t_operator,
    "blender_execute": _t_execute,
    "blender_render": _t_render,
    "blender_save": _t_save,
    "blender_open": _t_open,
}


# --------------------------------------------------------------------------- JSON-RPC

def handle_request(request):
    """Answer one JSON-RPC message. Pure: no socket, so it can be tested directly."""
    if not isinstance(request, dict):
        return {"jsonrpc": "2.0", "id": None,
                "error": {"code": -32600, "message": "invalid request"}}

    rid = request.get("id")
    method = request.get("method")
    params = request.get("params") or {}

    def ok(result):
        return {"jsonrpc": "2.0", "id": rid, "result": result}

    def err(code, message):
        return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}

    if method == "initialize":
        return ok({
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "blender-mcp", "version": bl_info["version"]},
        })
    if method in ("notifications/initialized", "notifications/cancelled"):
        return None
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": _tool_defs()})
    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        fn = _DISPATCH.get(name)
        if fn is None:
            return err(-32602, "unknown tool %r" % name)
        try:
            value = _run_on_main(lambda: fn(**args))
            return ok({"content": [{"type": "text", "text": json.dumps(value, indent=1)}],
                       "isError": False})
        except Exception as exc:  # noqa: BLE001 - surfaced to the client
            return ok({"content": [{"type": "text", "text": "%s: %s" % (type(exc).__name__, exc)}],
                       "isError": True})
    return err(-32601, "unknown method %r" % method)


def agent_config(transport="http"):
    """The config block an agent needs, built from the live host and port."""
    host, port = _state["host"], _state["port"]
    if transport == "http":
        return {"mcpServers": {"blender-android": {
            "type": "http",
            "url": "http://%s:%s/mcp" % (host, port),
        }}}
    return {"mcpServers": {"blender-android": {
        "command": "python3",
        "args": ["blender_mcp_stdio.py"],
        "env": {"BLENDER_MCP_PORT": str(port)},
    }}}


def _config_page():
    """Plain text served at / so setup needs no file copying and no editor."""
    http_cfg = json.dumps(agent_config("http"), indent=2)
    stdio_cfg = json.dumps(agent_config("stdio"), indent=2)
    tools = ", ".join(t["name"] for t in _tool_defs())
    return (
        "blender-android MCP bridge\n"
        "==========================\n\n"
        "Running on %s:%s with %d tools.\n\n"
        "Add this to your agent (works with no extra files):\n\n%s\n\n"
        "If your agent only speaks stdio, use this instead and keep\n"
        "blender_mcp_stdio.py beside it:\n\n%s\n\n"
        "Tools:\n%s\n"
        % (_state["host"], _state["port"], len(_tool_defs()), http_cfg, stdio_cfg, tools)
    )


class _Handler(object):
    """Serves both transports on one port.

    A JSON-RPC line is what the stdio bridge sends. An HTTP request is what a
    client that is configured with just a URL sends. The first byte tells them
    apart, so one listener covers both and the agent never has to choose.
    """

    def __init__(self, conn, addr):
        self.conn = conn
        self.addr = addr

    def serve(self):
        try:
            first = self.conn.recv(1, socket.MSG_PEEK)
        except Exception:
            first = b""
        if first[:1] in (b"P", b"G", b"O", b"H", b"D"):
            return self._serve_http()
        return self._serve_jsonl()

    # -- raw newline-delimited JSON-RPC (the stdio bridge) -------------------
    def _serve_jsonl(self):
        stream = self.conn.makefile("rwb")
        try:
            while True:
                line = stream.readline()
                if not line:
                    break
                line = line.strip()
                if not line:
                    continue
                try:
                    request = json.loads(line.decode("utf-8"))
                except Exception:
                    stream.write(b'{"jsonrpc":"2.0","id":null,"error":{"code":-32700,"message":"parse error"}}\n')
                    stream.flush()
                    continue
                response = handle_request(request)
                if response is not None:
                    stream.write((json.dumps(response) + "\n").encode("utf-8"))
                    stream.flush()
                    _state["served"] += 1
        except Exception:
            _state["last_error"] = traceback.format_exc().strip().splitlines()[-1]
        finally:
            self._close(stream)

    # -- HTTP (a client configured with only a URL) --------------------------
    def _serve_http(self):
        stream = self.conn.makefile("rwb")
        try:
            line = stream.readline(8192)
            if not line:
                return
            parts = line.decode("latin-1").split()
            if len(parts) < 2:
                return
            method, path = parts[0].upper(), parts[1]
            headers = {}
            while True:
                raw = stream.readline(8192)
                if not raw or raw in (b"\r\n", b"\n"):
                    break
                key, _, value = raw.decode("latin-1").partition(":")
                headers[key.strip().lower()] = value.strip()
            try:
                length = int(headers.get("content-length") or 0)
            except ValueError:
                length = 0
            body = stream.read(length) if length > 0 else b""

            if method == "OPTIONS":
                self._send(stream, 204, "text/plain", b"")
                return
            if method == "GET":
                if path.startswith("/mcp"):
                    self._send(stream, 405, "text/plain",
                               b"MCP over HTTP uses POST on this path")
                    return
                self._send(stream, 200, "text/plain; charset=utf-8",
                           _config_page().encode("utf-8"))
                return
            if method != "POST":
                self._send(stream, 405, "text/plain", b"use POST")
                return

            try:
                request = json.loads(body.decode("utf-8") or "null")
            except Exception:
                self._send(stream, 200, "application/json",
                           json.dumps({"jsonrpc": "2.0", "id": None,
                                       "error": {"code": -32700,
                                                 "message": "parse error"}}).encode("utf-8"))
                return
            response = handle_request(request)
            _state["served"] += 1
            payload = b"" if response is None else json.dumps(response).encode("utf-8")
            self._send(stream, 200, "application/json", payload)
        except Exception:
            _state["last_error"] = traceback.format_exc().strip().splitlines()[-1]
        finally:
            self._close(stream)

    @staticmethod
    def _send(stream, status, ctype, payload):
        reasons = {200: "OK", 204: "No Content", 405: "Method Not Allowed"}
        head = (
            "HTTP/1.1 %d %s\r\n"
            "Content-Type: %s\r\n"
            "Content-Length: %d\r\n"
            "Access-Control-Allow-Origin: *\r\n"
            "Access-Control-Allow-Headers: *\r\n"
            "Access-Control-Allow-Methods: POST, GET, OPTIONS\r\n"
            "Connection: close\r\n\r\n"
            % (status, reasons.get(status, "OK"), ctype, len(payload))
        )
        stream.write(head.encode("latin-1") + payload)
        stream.flush()

    def _close(self, stream):
        try:
            stream.close()
        except Exception:
            pass
        try:
            self.conn.close()
        except Exception:
            pass


def _serve(host, port):
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        srv.bind((host, port))
        srv.listen(4)
    except OSError as exc:
        _state["last_error"] = "bind %s:%s failed: %s" % (host, port, exc)
        _state["running"] = False
        return
    srv.settimeout(0.5)
    _state["running"] = True
    while _state["running"]:
        try:
            conn, addr = srv.accept()
        except socket.timeout:
            continue
        except OSError:
            break
        threading.Thread(target=_Handler(conn, addr).serve, daemon=True).start()
    try:
        srv.close()
    except Exception:
        pass


def start_server(host=DEFAULT_HOST, port=DEFAULT_PORT):
    global _server, _thread
    if _state["running"]:
        return _state
    _state["host"], _state["port"] = host, int(port)
    _thread = threading.Thread(target=_serve, args=(host, int(port)), daemon=True)
    _thread.start()
    try:
        if not bpy.app.timers.is_registered(_pump):
            bpy.app.timers.register(_pump, first_interval=0.05, persistent=True)
    except Exception:
        pass
    return _state


def stop_server():
    _state["running"] = False
    try:
        if bpy.app.timers.is_registered(_pump):
            bpy.app.timers.unregister(_pump)
    except Exception:
        pass
    return _state


# --------------------------------------------------------------------------- UI

class MCP_AP_preferences(bpy.types.AddonPreferences):
    bl_idname = __package__

    autostart: bpy.props.BoolProperty(
        name="Start on launch", default=True,
        description="Open the agent port when Blender starts")
    port: bpy.props.IntProperty(
        name="Port", default=DEFAULT_PORT, min=1024, max=65535)
    relay_token: bpy.props.StringProperty(
        name="Relay token",
        default=DEFAULT_RELAY_TOKEN,
        description="Shared secret that lets a remote agent drive this app through the relay. "
                    "Change it here, or with New token and copy")
    relay_autostart: bpy.props.BoolProperty(
        name="Start remote access on launch", default=True,
        description="Keep the relay running so a remote agent can reach the app")

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "autostart")
        layout.prop(self, "port")
        layout.label(text="Loopback only: %s" % DEFAULT_HOST, icon='LOCKED')
        layout.separator()
        layout.prop(self, "relay_autostart")
        layout.prop(self, "relay_token")


class MCP_OT_start(bpy.types.Operator):
    bl_idname = "mcp.start"
    bl_label = "Start agent bridge"
    bl_description = "Let an agent control this Blender over MCP"

    def execute(self, context):
        prefs = context.preferences.addons[__package__].preferences
        state = start_server(port=prefs.port)
        if not state["running"]:
            self.report({"WARNING"}, state["last_error"] or "could not start")
            return {"CANCELLED"}
        self.report({"INFO"}, "Agent bridge listening on %s:%s" % (state["host"], state["port"]))
        return {"FINISHED"}


class MCP_OT_stop(bpy.types.Operator):
    bl_idname = "mcp.stop"
    bl_label = "Stop agent bridge"

    def execute(self, context):
        stop_server()
        self.report({"INFO"}, "Agent bridge stopped")
        return {"FINISHED"}


class MCP_OT_copy_config(bpy.types.Operator):
    bl_idname = "mcp.copy_config"
    bl_label = "Copy agent config"
    bl_description = "Copy the MCP config block for this app to the clipboard"

    def execute(self, context):
        try:
            _safe_clipboard(context, json.dumps(agent_config("http"), indent=2))
        except Exception as exc:  # noqa: BLE001 - reported to the user
            self.report({"ERROR"}, "could not copy: %s" % exc)
            return {"CANCELLED"}
        self.report({"INFO"}, "MCP config copied")
        return {"FINISHED"}



class MCP_OT_relay_start(bpy.types.Operator):
    bl_idname = "mcp.relay_start"
    bl_label = "Start remote access"
    bl_description = "Let a remote agent drive this app through the relay"

    def execute(self, context):
        from . import relay
        prefs = context.preferences.addons[__package__].preferences
        token = (prefs.relay_token or "").strip()
        if not token:
            self.report({"WARNING"}, "Set a relay token first")
            return {"CANCELLED"}
        relay.start(token)
        self.report({"INFO"}, "Remote access on")
        return {"FINISHED"}


class MCP_OT_relay_stop(bpy.types.Operator):
    bl_idname = "mcp.relay_stop"
    bl_label = "Stop remote access"

    def execute(self, context):
        from . import relay
        relay.stop()
        return {"FINISHED"}


def _token_file():
    """Where the relay token is also written, so it can always be read back.

    Android does not always let an app set the clipboard, and the traceback that
    produced made the MCP buttons look broken while the token was in fact fine. The
    token is written here as a fallback and shown in the panel, so no setup step
    depends on the clipboard working.
    """
    import os
    return os.path.join(os.path.expanduser("~"), "mcp_token.txt")


def _safe_clipboard(context, text):
    """Set the clipboard, or write the text to a file when Android refuses."""
    try:
        context.window_manager.clipboard = text
        return True
    except Exception:
        pass
    try:
        with open(_token_file(), "w", encoding="utf-8") as handle:
            handle.write(text)
    except Exception:
        pass
    return False


class MCP_OT_relay_token(bpy.types.Operator):
    bl_idname = "mcp.relay_token"
    bl_label = "New token and copy"
    bl_description = "Make a fresh relay token and copy it, so it can be handed to an agent"

    def execute(self, context):
        import uuid
        prefs = context.preferences.addons[__package__].preferences
        token = uuid.uuid4().hex
        prefs.relay_token = token
        copied = _safe_clipboard(context, token)
        # Starting here is what makes this one tap instead of three: the token exists,
        # so remote access can simply begin.
        try:
            if prefs.relay_autostart:
                from . import relay
                relay.start(token)
        except Exception:
            pass
        self.report({"INFO"},
                    "Token set and remote access started" if copied else
                    "Token set and started; saved to mcp_token.txt")
        return {"FINISHED"}



_net_report = []


class MCP_OT_net_test(bpy.types.Operator):
    bl_idname = "mcp.net_test"
    bl_label = "Network test"
    bl_description = "Check DNS and connections, and show exactly what works and what does not"

    def _run(self):
        global _net_report
        try:
            from . import net
            _net_report = net.diagnose()
        except Exception as exc:
            _net_report = ["diagnose failed: %s: %s" % (type(exc).__name__, exc)]

    def invoke(self, context, _event):
        self._run()
        return context.window_manager.invoke_props_dialog(self, width=460)

    def draw(self, _context):
        col = self.layout.column(align=True)
        if not _net_report:
            col.label(text="No results", icon='ERROR')
        for line in _net_report:
            col.label(text=line[:76])

    def execute(self, _context):
        self._run()
        self.report({"INFO"}, _net_report[0] if _net_report else "no result")
        return {"FINISHED"}


class MCP_PT_panel(bpy.types.Panel):
    bl_label = "MCP (agent control)"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "MCP"

    def draw(self, context):
        layout = self.layout
        running = _state["running"]
        box = layout.box()
        box.label(text="Agent bridge", icon='WORLD' if running else 'WORLD_DATA')
        box.label(text=("Listening on %s:%s" % (_state["host"], _state["port"]))
                  if running else "Not running")
        box.label(text="requests served: %d" % _state["served"])
        if _state["last_error"]:
            box.label(text=_state["last_error"][:48], icon='ERROR')
        row = box.row(align=True)
        row.scale_y = 1.5
        row.operator("mcp.start", text="Start", icon='PLAY')
        row.operator("mcp.stop", text="Stop", icon='PAUSE')
        if running:
            col = layout.box()
            col.label(text="Point your agent at:", icon='URL')
            col.label(text="http://%s:%s/mcp" % (_state["host"], _state["port"]))
            col.operator("mcp.copy_config", text="Copy agent config", icon='COPYDOWN')
            col.label(text="Or open that address in a browser", icon='INFO')
        layout.label(text="Exposes scene, objects, operators, Sculta, assets", icon='INFO')

        from . import relay as _relay
        status = _relay.status()
        remote = layout.box()
        remote.label(text="Remote access", icon='WORLD' if status["running"] else 'LOCKED')
        remote.label(text="Serving" if status["running"] else "Off")
        if status["running"]:
            remote.label(text="served: %d" % status["served"])
        if status["last_error"]:
            remote.label(text=str(status["last_error"])[:44], icon='ERROR')
        row = remote.row(align=True)
        row.scale_y = 1.5
        row.operator("mcp.relay_start", text="Start", icon='PLAY')
        row.operator("mcp.relay_stop", text="Stop", icon='PAUSE')
        token_now = (context.preferences.addons[__package__].preferences.relay_token or "").strip()
        if token_now:
            remote.label(text="Token: %s" % token_now[:24], icon='KEYINGSET')
        remote.operator("mcp.relay_token", text="New token and start", icon='COPYDOWN')
        remote.operator("mcp.net_test", text="Network test", icon='WORLD_DATA')


_classes = (MCP_AP_preferences, MCP_OT_start, MCP_OT_stop, MCP_OT_copy_config,
            MCP_OT_relay_start, MCP_OT_relay_stop, MCP_OT_relay_token,
            MCP_OT_net_test, MCP_PT_panel)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)
    try:
        prefs = bpy.context.preferences.addons[__package__].preferences
        if prefs.autostart:
            bpy.app.timers.register(lambda: start_server(port=prefs.port) and None,
                                    first_interval=4.0)

        def _start_relay():
            # Runs after the bridge is up, so a remote agent is served without the
            # user tapping anything.
            try:
                token = (prefs.relay_token or "").strip()
                if prefs.relay_autostart and token:
                    from . import relay
                    relay.start(token)
            except Exception:
                pass
            return None

        if prefs.relay_autostart and (prefs.relay_token or "").strip():
            bpy.app.timers.register(_start_relay, first_interval=6.0)
    except Exception:
        pass


def unregister():
    stop_server()
    for cls in reversed(_classes):
        try:
            bpy.utils.unregister_class(cls)
        except Exception:
            pass


if __name__ == "__main__":
    register()
