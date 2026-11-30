# Kitsu + AYON studio pipeline tools

Small tools I built (together with a friend who knows networking / NAS, and with a lot of help from
[Claude Code](https://claude.com/claude-code)) for a student animation pipeline on **Kitsu + AYON**.
They have only been used in a small student production so far. Read the code before running anything on your own server,
and try it on a test project first.

All studio names, paths and keys were removed. Everything that needs a secret reads it from an environment variable or an
AYON secret. **Never commit keys.**

| Folder | What it does | Runs where |
|---|---|---|
| [`ayon-addon-kitsu-status-sync`](ayon-addon-kitsu-status-sync) | AYON **server add-on**: Kitsu is the master. Syncs review status, schedule dates, assignees and permissions to AYON, restarts the stock Kitsu processor when a new project is paired, turns Figma / FigJam links in Kitsu comments into previews. Has unit tests. | AYON server |
| [`kitsu-publish-patch`](kitsu-publish-patch) | A **patch script** for the official `ayon-kitsu` 1.2.7 release zip: a Kitsu problem never fails an AYON publish, one review note per task per publish, no secrets in logs, Python 3.9 hosts (Substance Painter) work. Plus a publish plugin that writes one CSV line per publish (including reviews that did not reach Kitsu). Does **not** contain the add-on itself - you download the release and run the script on it. | build machine |
| [`ayon-publish-speed`](ayon-publish-speed) | Pyblish project plugins that make the end of a publish faster (parallel site sync state, parallel thumbnail upload, synchronous operations endpoint for small batches; one Painter texture publish went from 409 s to 104 s on our server) and always publish the workfile with every publish. | every DCC host |
| [`kitsu-ui-speed-patch`](kitsu-ui-speed-patch) | Patch run inside the Kitsu (Zou 1.0.51) container: date pickers for Start / Due metadata columns, a one-line status legend, and a database commit-speed check. Has `apply` / `revert` / `status`. | Kitsu container (NAS) |
| [`figjam-nas-sync`](figjam-nas-sync) | Docker service for a NAS: keeps FigJam concept-board sections in step with Kitsu assets (create / rename / archive) and puts the concept work into AYON. Needs a Claude Code token and the Figma MCP, because that was the only way I found to create FigJam nodes. | NAS (Docker) |
| [`ayon-bulk-register`](ayon-bulk-register) | Script that registers a folder of already-published local assets (usdAsset + textures) as AYON products / versions / representations in bulk, with a dry run. Written for our folder layout - treat it as an example and adapt the layout. | admin PC |

## Versions these were written for

AYON server 1.16, `ayon-kitsu` 1.2.7, Kitsu / Zou 1.0.51, Python 3.9-3.12. The patches touch internals of other
projects, so they can break with other versions.

## Not included

My internal pipeline (DCC menus, USD workflow, setup packs, lookdev tools) is not part of this repository.

## License

MIT. The patch scripts contain only my own code. The third-party projects they patch (AYON, ayon-kitsu, Kitsu / Zou) keep
their own licenses.
