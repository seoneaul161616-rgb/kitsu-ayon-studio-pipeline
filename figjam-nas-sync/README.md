# figjam-nas-sync

Docker service meant for a NAS. A watcher compares Kitsu assets with the sections of a FigJam board. Only when
something is missing does it start Claude Code (with the Figma MCP) once to create / rename / archive sections.
A second script writes concept work into AYON.

Needs: Kitsu bot token, Figma personal access token (read), the file key of your board (`FIGMA_BOARD_KEY`), a Claude Code
token (`claude setup-token`) and optionally an AYON bot key. `setup_env.ps1` collects them into a `.env` next to
`run_on_nas.sh` - the `.env` is never committed. The board needs a section named `_TEMPLATE_CONCEPT`. Paths such as
`//nas-host/docker/studio-figma-sync` are placeholders.
