"""MCP bridge for Blender on Android.

The app ships an add-on (mcp_bridge) that exposes 29 tools over loopback on port
9876, in two transports: newline-delimited JSON-RPC for stdio clients, and HTTP
for clients that take a URL. This package is the stdio half.
"""

from .bridge import serve, request, connect  # noqa: F401

__version__ = "1.0.0"
