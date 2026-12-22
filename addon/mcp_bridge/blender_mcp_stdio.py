"""stdio <-> TCP bridge for the Blender Android MCP add-on.

Every mainstream Blender MCP setup is two halves:

    agent  --stdio-->  MCP server process  --TCP-->  add-on inside Blender

The official Blender Lab server (projects.blender.org/lab/blender_mcp) and the
community MCP for Blender (ahujasid/mcp-for-blender) both work this way. Agents
never speak TCP themselves: they spawn a process and talk JSON-RPC over its
stdin/stdout.

The mcp_bridge add-on in this app is the second half: it listens on
127.0.0.1:9876. This script is the first half. Point any MCP client at it:

    {"mcpServers": {"blender-android": {
        "command": "python3",
        "args": ["/path/to/blender_mcp_stdio.py"],
        "env": {"BLENDER_MCP_HOST": "127.0.0.1", "BLENDER_MCP_PORT": "9876"}
    }}}

Newline-delimited JSON-RPC 2.0 in both directions. Requests flow straight
through; nothing is rewritten, so the add-on's tools and errors reach the agent
exactly as the add-on produced them.
"""

from __future__ import annotations

import json
import os
import socket
import sys
import threading

HOST = os.environ.get("BLENDER_MCP_HOST", "127.0.0.1")
PORT = int(os.environ.get("BLENDER_MCP_PORT", "9876"))
TIMEOUT = float(os.environ.get("BLENDER_MCP_TIMEOUT", "120"))


def _fail(msg_id, code, message):
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def main() -> int:
    try:
        sock = socket.create_connection((HOST, PORT), timeout=TIMEOUT)
    except OSError as exc:
        # Answer the agent in MCP terms rather than dying silently: a client that
        # gets no response just hangs, and the real cause is invisible.
        sys.stderr.write(
            "blender_mcp_stdio: cannot reach the Blender add-on at %s:%d (%s).\n"
            "Open the app, then Viewport > Add-ons > MCP (agent control) and press "
            "Start.\n" % (HOST, PORT, exc)
        )
        sys.stderr.flush()
        return 1

    sock.settimeout(None)
    stop = threading.Event()

    def pump_app_to_agent():
        """Copy the add-on's replies onto our stdout."""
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
            sys.stdout.write(json.dumps(_fail(msg_id, -32000, "add-on closed the socket: %s" % exc)) + "\n")
            sys.stdout.flush()
            stop.set()
            return 1

    stop.set()
    try:
        sock.close()
    except OSError:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
