# blender-android-mcp

MCP bridge for Blender on Android. Drive the app from any agent: 29 tools covering
the scene, rendering, screenshots, the Blender API, Poly Haven assets and the
bundled Sculta modelling engine.

## Two halves, like every Blender MCP setup

    agent  --stdio-->  blender-android-mcp serve  --TCP-->  add-on in the app

The app ships the add-on. It listens on `127.0.0.1:9876` and speaks two transports
on that one port, told apart by the first byte:

- **newline-delimited JSON-RPC** for stdio bridges like this package
- **HTTP**, where `GET /` returns a ready-made config page and `POST /mcp` answers
  JSON-RPC

So a client that supports streamable HTTP needs no process at all.

## Install

    curl -fsSL https://raw.githubusercontent.com/wisdom131-max/blender-android-mobile/main/mcp/install.sh | bash

or from a checkout:

    python3 -m pip install ./mcp

## Use

    blender-android-mcp doctor                 # is the app reachable, what tools exist
    blender-android-mcp config --transport http
    blender-android-mcp config --transport stdio
    blender-android-mcp serve                  # what an MCP client spawns

## Pick a transport

| Client | Use |
| --- | --- |
| Supports streamable HTTP | `http://127.0.0.1:9876/mcp` |
| Spawns a command | `blender-android-mcp serve` |
| On the phone, no Python | the URL, from the app's own browser |

## Before it works

Open the app and start the server: **Add-ons > MCP (agent control) > Start**. It
autostarts a few seconds after launch, so normally there is nothing to do.

## Loopback only

The add-on binds `127.0.0.1`. An agent on the phone can reach it; anything off the
device cannot, by design. A tunnel would need a token first.
