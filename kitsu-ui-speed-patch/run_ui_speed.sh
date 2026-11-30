#!/bin/sh
# Studio Kitsu patch: Start/Due date pickers + faster writes (see kitsu_ui_speed_patch.py). No container restart.
# DSM > Control Panel > Task Scheduler > Create > Scheduled Task > User-defined script, user root, run once:
#   sh /volume1/docker/kitsu/supervisor_patch/run_ui_speed.sh apply > /volume1/docker/kitsu/supervisor_patch/ui_speed_log.txt 2>&1
# Modes: apply | revert | status. Re-run "apply" after a Container Manager rebuild or a Kitsu image update.
set -e
MODE="${1:-apply}"
HERE="$(cd "$(dirname "$0")" && pwd)"
SCRIPT=kitsu_ui_speed_patch.py
echo "== $(date) mode=$MODE"
docker cp "$HERE/$SCRIPT" kitsu:/tmp/$SCRIPT
docker cp "$HERE/status_legend.js" kitsu:/tmp/status_legend.js
docker exec kitsu /opt/zou/env/bin/python /tmp/$SCRIPT "$MODE" || true
echo "== done $(date)"
