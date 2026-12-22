---
name: blender-android-mcp
description: Drive Blender on Android from an agent over MCP. Use when a task needs to inspect or change a Blender scene, run Blender Python, build geometry with the bundled Sculta engine, render, screenshot, or import Poly Haven assets on the phone. The app must be running with its MCP server started; this skill connects to it.
metadata:
  version: "1"
  tool_count: 29
---

# Blender Android MCP

The app ships the server. This skill is the client half.

## Connect

Two transports, same 29 tools. Pick whichever the client supports.

- **URL only** (no process): `http://127.0.0.1:9876/mcp`
- **stdio** (client spawns a process): `blender-android-mcp serve`

Print the exact config with `blender-android-mcp config --transport http` or
`--transport stdio`.

## Check it is alive

    blender-android-mcp doctor

That prints the server name, protocol version and every tool, or says plainly
that the add-on is not reachable and how to start it.

## What the 29 tools cover

- **Scene**: `blender_status`, `blender_objects`, `blender_summary`, `blender_select`,
  `blender_add`, `blender_transform`, `blender_delete`, `blender_operator`, `blender_execute`
- **Perception**: `blender_screenshot`, `blender_viewport_render`, `blender_render`
- **Knowledge**: `blender_docs`, `blender_search_manual`, `blender_api_search`
- **Output**: `blender_export` (glb, gltf, obj, stl, fbx), `blender_save`, `blender_open`
- **Sculta**: `sculta_spec`, `sculta_eval`, `sculta_inspect`, `sculta_render`,
  `sculta_export`, `sculta_build`
- **Assets**: `asset_search`, `asset_import` (Poly Haven)
- **UI and history**: `blender_jump`, `blender_undo`, `blender_redo`

## Working rules

- `blender_execute` runs arbitrary Python in Blender and is the escape hatch when
  no structured tool fits. Prefer the structured tool when one exists.
- Call `sculta_spec` before writing Sculta code; the language is small but not
  guessable.
- After any visual change, take `blender_screenshot` or `blender_viewport_render`
  and look at it. Do not claim a visual result you have not seen.
- `blender_save` before anything destructive.
