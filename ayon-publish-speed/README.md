# ayon-publish-speed

Two Pyblish plugin files. Put the folder on your AYON core setting `project_plugins` path list so every host loads it.

- `publish_speed.py` - switch off per PC with `STUDIO_PUBLISH_SPEED=0` (stock behaviour is then unchanged). Worker count:
  `STUDIO_PUBLISH_WORKERS`.
- `workfile_always.py` - every publish also publishes the workfile; switch off with `STUDIO_WORKFILE_ALWAYS=0`.

They wrap internals of the `ayon_api` / sitesync add-on, so test after each AYON update.
