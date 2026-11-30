#!/bin/sh
# Studio FigJam concept-section sync - NAS container.
# DSM > Control Panel > Task Scheduler > Create > Scheduled Task > User-defined script, user root, run once:
#   sh /volume1/docker/studio-figma-sync/run_on_nas.sh start > /volume1/docker/studio-figma-sync/run_log.txt 2>&1
# Modes: start (build image + (re)start container) | stop | status
# Needs .env next to this file (written by setup_env.ps1 on the admin PC): KITSU_HOST, KITSUTOKEN, FIGMA_TOKEN, FIGMA_BOARD_KEY,
# CLAUDE_CODE_OAUTH_TOKEN. Claude Code config + Figma login live in ./home (mounted as /root).
set -e
MODE="${1:-start}"
HERE="$(cd "$(dirname "$0")" && pwd)"
NAME=studio-figma-sync
echo "== $(date) mode=$MODE"
case "$MODE" in
  start)
    [ -f "$HERE/.env" ] || { echo "missing $HERE/.env - run setup_env.ps1 first"; exit 1; }
    mkdir -p "$HERE/home"
    docker build --network host -t $NAME:latest "$HERE"
    docker rm -f $NAME 2>/dev/null || true
    # host network: the default bridge network has no working outbound internet on this NAS (Figma MCP and the public
    # Kitsu URL timed out), and the public Kitsu URL does not loop back from inside the NAS -> Kitsu on its local port.
    docker run -d --init --name $NAME --restart unless-stopped --network host --env-file "$HERE/.env" \
      -e KITSU_HOST=http://127.0.0.1:8012/api -e AYON_SERVER_URL=http://127.0.0.1:5500 \
      -v "$HERE/home:/root" $NAME:latest
    sleep 5
    docker ps --filter name=$NAME
    docker exec $NAME claude mcp list || true
    ;;
  stop)
    docker rm -f $NAME || true
    ;;
  status)
    docker ps -a --filter name=$NAME
    docker exec $NAME claude mcp list || true
    tail -n 30 "$HERE/home/logs/sync.log" || true
    ;;
esac
echo "== done $(date)"
