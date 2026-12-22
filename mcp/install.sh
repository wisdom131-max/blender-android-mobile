#!/bin/bash
{
# Truncation guard: this brace group opens on line 2 and closes on the last line,
# so bash reads the whole file before running anything. A download cut short
# anywhere before the final } is an unterminated compound command, which bash
# reports as a syntax error without executing a partial installer.
set -euo pipefail

VERSION="${BLENDER_ANDROID_MCP_VERSION:-1.0.0}"
SRC="${BLENDER_ANDROID_MCP_SRC:-}"

say() { printf '%s\n' "$*"; }
fail() { printf 'install failed: %s\n' "$*" >&2; exit 1; }

command -v python3 >/dev/null 2>&1 || fail "python3 is required"

if [ -n "$SRC" ] && [ -d "$SRC" ]; then
  say "installing from $SRC"
  python3 -m pip install --quiet --upgrade "$SRC" || fail "pip install from $SRC"
else
  say "installing blender-android-mcp $VERSION from PyPI"
  python3 -m pip install --quiet --upgrade "blender-android-mcp==$VERSION" \
    || fail "pip install blender-android-mcp"
fi

command -v blender-android-mcp >/dev/null 2>&1 \
  || fail "installed, but blender-android-mcp is not on PATH (check ~/.local/bin)"

say "installed: $(blender-android-mcp --help >/dev/null 2>&1 && echo ok)"
say ""
say "next: open the Blender app, Add-ons > MCP (agent control) > Start, then run:"
say "  blender-android-mcp doctor"
}
