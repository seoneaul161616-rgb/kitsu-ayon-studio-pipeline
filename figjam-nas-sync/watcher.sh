#!/bin/sh
# Every CHECK_SECONDS: ask Kitsu + the board what is missing (read-only, no Claude). Only when something is missing,
# run Claude Code once to make / rename / archive sections. Same list failing 3 times -> wait 10 minutes before trying again.
LOG=/root/logs/sync.log
CHECK_SECONDS="${CHECK_SECONDS:-20}"
last=""
fails=0
loops=0
AYON_EVERY="${AYON_EVERY:-3}"   # AYON concept sync (ayon_concept_sync.py) every N checks
log() { echo "$(date '+%F %T') $*" >> "$LOG"; }
log "watcher started (every ${CHECK_SECONDS}s)"
while true; do
  missing=$(python3 /app/check_missing.py 2>>"$LOG")
  if [ $? -ne 0 ]; then
    log "check failed (see error above)"; sleep 60; continue
  fi
  if [ -n "$missing" ]; then
    if [ "$missing" = "$last" ] && [ "$fails" -ge 3 ]; then
      sleep 600; fails=0
    fi
    log "actions: $missing"
    python3 /app/make_prompt.py "$missing" > /tmp/prompt.txt
    claude -p "$(cat /tmp/prompt.txt)" \
      --allowedTools "mcp__figma__create_session,mcp__figma__use_figma" \
      --permission-mode dontAsk --max-turns 10 >> "$LOG" 2>&1
    after=$(python3 /app/check_missing.py 2>>"$LOG")
    if [ -z "$after" ]; then
      log "done: board matches Kitsu"; fails=0; last=""
    else
      fails=$((fails + 1)); last="$missing"; log "still to do after run $fails: $after"
    fi
  fi
  # FigJam workfile rows + Kitsu concept images -> AYON (needs AYON_API_KEY in .env)
  loops=$((loops + 1))
  if [ -n "$AYON_API_KEY" ] && [ $((loops % AYON_EVERY)) -eq 0 ]; then
    out=$(python3 /app/ayon_concept_sync.py 2>>"$LOG")
    [ -n "$out" ] && log "$out"
  fi
  # keep the log small
  if [ -f "$LOG" ] && [ "$(wc -c < "$LOG")" -gt 2000000 ]; then tail -n 2000 "$LOG" > "$LOG.tmp" && mv "$LOG.tmp" "$LOG"; fi
  sleep "$CHECK_SECONDS"
done
