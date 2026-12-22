"""stdio <-> TCP bridge for the Blender Android MCP add-on.

Every mainstream Blender MCP setup is two halves:

    agent  --stdio-->  MCP server process  --TCP-->  add-on inside Blender

The official Blender Lab server and the community MCP for Blender both work this
way. Agents never speak TCP themselves: they spawn a process and talk JSON-RPC
over its stdin/stdout. The mcp_bridge add-on in the app is the second half and
listens on 127.0.0.1:9876. This module is the first half.
"""

from __future__ import annotations

import json
import os
import socket
import sys
import threading

DEFAULT_HOST = os.environ.get("BLENDER_MCP_HOST", "127.0.0.1")
DEFAULT_PORT = int(os.environ.get("BLENDER_MCP_PORT", "9876"))
DEFAULT_TIMEOUT = float(os.environ.get("BLENDER_MCP_TIMEOUT", "120"))


def _fail(msg_id, code, message):
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def connect(host=None, port=None, timeout=None):
    """Open a connection to the add-on, or raise OSError with the reason."""
    return socket.create_connection(
        (host or DEFAULT_HOST, int(port or DEFAULT_PORT)),
        timeout=timeout if timeout is not None else DEFAULT_TIMEOUT,
    )


def request(method, params=None, host=None, port=None, timeout=30.0):
    """One round trip, for the CLI. Returns the parsed JSON-RPC response."""
    sock = connect(host, port, timeout)
    try:
        payload = {"jsonrpc": "2.0", "id": 1, "method": method}
        if params is not None:
            payload["params"] = params
        sock.sendall((json.dumps(payload) + "\n").encode("utf-8"))
        buf = b""
        while b"\n" not in buf:
            chunk = sock.recv(65536)
            if not chunk:
                raise OSError("the add-on closed the connection")
            buf += chunk
        return json.loads(buf.split(b"\n", 1)[0].decode("utf-8"))
    finally:
        try:
            sock.close()
        except OSError:
            pass


def serve(host=None, port=None, timeout=None):
    """Run the stdio bridge until the agent closes stdin. Returns an exit code."""
    host = host or DEFAULT_HOST
    port = int(port or DEFAULT_PORT)
    try:
        sock = connect(host, port, timeout)
    except OSError as exc:
        # Answer in MCP terms rather than dying silently: a client that gets no
        # response just hangs, and the real cause stays invisible.
        sys.stderr.write(
            "blender-android-mcp: cannot reach the Blender add-on at %s:%d (%s).\n"
            "Open the app, then Add-ons > MCP (agent control) and press Start.\n"
            % (host, port, exc)
        )
        sys.stderr.flush()
        return 1

    sock.settimeout(None)
    stop = threading.Event()

    def pump_app_to_agent():
        buf = b""
        try:
            while not stop.is_set():
                chunk = sock.recv(65536)
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    if line.strip():
                        sys.stdout.write(line.decode("utf-8", "replace") + "\n")
                        sys.stdout.flush()
        except OSError:
            pass
        finally:
            stop.set()

    threading.Thread(target=pump_app_to_agent, daemon=True).start()

    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except ValueError:
            sys.stdout.write(json.dumps(_fail(None, -32700, "parse error")) + "\n")
            sys.stdout.flush()
            continue

        try:
            sock.sendall((json.dumps(msg) + "\n").encode("utf-8"))
        except OSError as exc:
            msg_id = msg.get("id") if isinstance(msg, dict) else None
            sys.stdout.write(json.dumps(
                _fail(msg_id, -32000, "add-on closed the socket: %s" % exc)) + "\n")
            sys.stdout.flush()
            stop.set()
            return 1

    stop.set()
    try:
        sock.close()
    except OSError:
        pass
    return 0
