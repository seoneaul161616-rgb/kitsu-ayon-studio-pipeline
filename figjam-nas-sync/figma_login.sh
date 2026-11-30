#!/bin/sh
# Figma login for the container WITHOUT pasting into the DSM web terminal (its clipboard does not work).
# Run inside the container:  sh /root/figma_login.sh
# 1. The login link is written to home/figma_login_link.txt (open it from \\nas-host\docker\studio-figma-sync\home).
# 2. Approve in the browser, copy the localhost address from the browser's address bar.
# 3. Save it with Notepad as home/figma_callback.txt -> this script feeds it to Claude Code and finishes.
OUT=/root/figma_login_out.txt
CB=/root/figma_callback.txt
LINK=/root/figma_login_link.txt
rm -f "$OUT" "$CB" "$LINK"
(
  # wait for the link, copy it to a clean text file
  while ! grep -q "https://www.figma.com/oauth" "$OUT" 2>/dev/null; do sleep 1; done
  sleep 2
  tr -d '\r' < "$OUT" | sed 's/\x1b\[[0-9;?]*[A-Za-z]//g' | tr -d '\n ' | grep -o "https://www.figma.com/oauth[^ ]*" \
    | sed 's/[^A-Za-z0-9%&=?:/._~+-].*$//' > "$LINK"
  echo "" >&2
  echo ">>> Login link saved: \\\\nas-host\\docker\\studio-figma-sync\\home\\figma_login_link.txt" >&2
  echo ">>> Waiting for figma_callback.txt ..." >&2
  while [ ! -s "$CB" ]; do sleep 1; done
  sleep 1
  # take only the localhost address, even if more text was saved around it
  url=$(sed '1s/^\xEF\xBB\xBF//' "$CB" | tr -d '\r\n' | grep -o "http://localhost:[0-9]*/callback?[^ \"'<>]*" | head -n 1)
  # the prompt runs in raw terminal mode: Enter is a carriage return, and the input must stay open while the
  # token exchange runs (closing it right away = Ctrl+C, exit 130)
  printf '%s' "$url"
  sleep 1
  printf '\r'
  sleep 45
) | script -qfec "claude mcp login figma" "$OUT"
rm -f "$CB"
echo "--- result ---"
claude mcp list
