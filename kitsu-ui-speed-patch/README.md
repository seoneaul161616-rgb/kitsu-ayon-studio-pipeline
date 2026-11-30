# kitsu-ui-speed-patch

Runs inside the Kitsu container (Zou 1.0.51). `./run_ui_speed.sh apply|revert|status` copies the script and
`status_legend.js` into the container and runs it. Original files are kept as `*.studio_ui_orig`, so `revert` restores them.
It edits the minified web files, so it only works on the Zou / Kitsu version named above; run `status` first.

The database part turns `synchronous_commit` off server-wide when commits are the bottleneck (a power cut can lose the last
fraction of a second of writes, never corrupt the database). Read the docstring before using it.
