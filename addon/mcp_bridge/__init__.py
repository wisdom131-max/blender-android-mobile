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
import socket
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


_DISPATCH = {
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


class _Handler(object):
    """Minimal newline-delimited JSON-RPC connection handler."""

    def __init__(self, conn, addr):
        self.conn = conn
        self.addr = addr

    def serve(self):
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

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "autostart")
        layout.prop(self, "port")
        layout.label(text="Loopback only: %s" % DEFAULT_HOST, icon='LOCKED')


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
        layout.label(text="Exposes scene, objects, operators and render", icon='INFO')


_classes = (MCP_AP_preferences, MCP_OT_start, MCP_OT_stop, MCP_PT_panel)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)
    try:
        prefs = bpy.context.preferences.addons[__package__].preferences
        if prefs.autostart:
            bpy.app.timers.register(lambda: start_server(port=prefs.port) and None,
                                    first_interval=4.0)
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
