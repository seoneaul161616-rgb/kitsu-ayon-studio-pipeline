# Studio FigJam concept-section sync: watches Kitsu, makes missing FigJam sections through Claude Code +
# the Figma MCP (the only route that can create FigJam nodes; Figma refuses other OAuth clients).
# No apt-get: the NAS build network cannot reach deb.debian.org on port 80. Python base + Node copied from the
# official node image; pip and npm use HTTPS. tini comes from `docker run --init`.
FROM node:22-bookworm-slim AS node
FROM python:3.12-slim-bookworm
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s /usr/local/lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx \
    && pip install --no-cache-dir gazu httpx ayon-python-api \
    && npm install -g @anthropic-ai/claude-code \
    && node --version && claude --version
WORKDIR /app
COPY ayon_concept_sync.py check_missing.py make_prompt.py prompt.txt watcher.sh entrypoint.sh /app/
RUN chmod +x /app/watcher.sh /app/entrypoint.sh
ENTRYPOINT ["/app/entrypoint.sh"]
