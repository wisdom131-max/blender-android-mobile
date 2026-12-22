"""Command line for the Blender Android MCP bridge.

Four ways to reach the same add-on, so an agent or a person can pick whichever
suits the client they have:

    blender-android-mcp serve     stdio bridge for MCP clients that spawn a process
    blender-android-mcp doctor    check the app is reachable and list its tools
    blender-android-mcp config    print the agent config for a transport
    blender-android-mcp url       print the URL-only (HTTP) transport

The add-on also speaks HTTP directly, so a client that supports streamable HTTP
needs no process at all: point it at http://127.0.0.1:9876/mcp.
"""

from __future__ import annotations

import argparse
import json
import sys

from . import bridge

VERSION = "1.0.0"
TOOL_URL = "http://{host}:{port}/mcp"


def _config_http(host, port):
    return {"mcpServers": {"blender-android": {
        "type": "http",
        "url": TOOL_URL.format(host=host, port=port),
    }}}


def _config_stdio(host, port):
    return {"mcpServers": {"blender-android": {
        "command": sys.executable or "python3",
        "args": ["-m", "blender_android_mcp", "serve"],
        "env": {"BLENDER_MCP_HOST": host, "BLENDER_MCP_PORT": str(port)},
    }}}


def cmd_serve(args):
    return bridge.serve(args.host, args.port, args.timeout)


def cmd_url(args):
    print(TOOL_URL.format(host=args.host, port=args.port))
    return 0


def cmd_config(args):
    if args.transport == "http":
        cfg = _config_http(args.host, args.port)
    else:
        cfg = _config_stdio(args.host, args.port)
    text = json.dumps(cfg, indent=2)
    if args.write:
        with open(args.write, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
        print("wrote %s" % args.write)
    else:
        print(text)
    return 0


def cmd_doctor(args):
    print("blender-android-mcp %s" % VERSION)
    print("target: %s:%d" % (args.host, args.port))
    try:
        init = bridge.request("initialize", host=args.host, port=args.port)
    except OSError as exc:
        print("FAIL  cannot reach the add-on: %s" % exc)
        print("      Open the app, then Add-ons > MCP (agent control) and press Start.")
        return 1

    if "error" in init:
        print("FAIL  initialize: %s" % init["error"])
        return 1
    info = init.get("result", {}).get("serverInfo", {})
    print("OK    server: %s %s" % (info.get("name"), info.get("version")))
    print("OK    protocol: %s" % init.get("result", {}).get("protocolVersion"))

    try:
        listing = bridge.request("tools/list", host=args.host, port=args.port)
        tools = listing.get("result", {}).get("tools", [])
        print("OK    tools: %d" % len(tools))
        for tool in tools:
            print("        %s" % tool.get("name"))
    except OSError as exc:
        print("FAIL  tools/list: %s" % exc)
        return 1

    print()
    print("stdio config:")
    print(json.dumps(_config_stdio(args.host, args.port), indent=2))
    print()
    print("url config:")
    print(json.dumps(_config_http(args.host, args.port), indent=2))
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        prog="blender-android-mcp",
        description="MCP bridge for Blender on Android.")
    parser.add_argument("--host", default=bridge.DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=bridge.DEFAULT_PORT)
    sub = parser.add_subparsers(dest="command", required=True)

    p_serve = sub.add_parser("serve", help="run the stdio bridge")
    p_serve.add_argument("--timeout", type=float, default=bridge.DEFAULT_TIMEOUT)
    p_serve.set_defaults(func=cmd_serve)

    p_doctor = sub.add_parser("doctor", help="check the app and list its tools")
    p_doctor.set_defaults(func=cmd_doctor)

    p_config = sub.add_parser("config", help="print the agent config")
    p_config.add_argument("--transport", choices=("stdio", "http"), default="stdio")
    p_config.add_argument("--write", metavar="PATH", help="write the config to a file")
    p_config.set_defaults(func=cmd_config)

    p_url = sub.add_parser("url", help="print the HTTP endpoint")
    p_url.set_defaults(func=cmd_url)

    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
