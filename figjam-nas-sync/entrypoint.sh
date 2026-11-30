#!/bin/sh
# /root is a NAS folder (home/), so the Claude Code config and the Figma login survive restarts and image rebuilds.
if ! claude mcp list 2>/dev/null | grep -q '^figma'; then
  claude mcp add --scope user --transport http figma https://mcp.figma.com/mcp || true
fi
mkdir -p /root/logs
exec /app/watcher.sh
