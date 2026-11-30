# kitsu-publish-patch

`build_kitsu_studio_package.py` builds a patched copy of the **official** `ayon-kitsu` 1.2.7 release zip. The official
zip is not included - download it from the AYON add-on market and run:

```
python build_kitsu_studio_package.py kitsu-1.2.7.zip _py39_compat.py OUT_DIR
```

The module docstring lists every change (studio.2 ... studio.6). The patch fails loudly when a piece of the official
code it expects is not found exactly once, so a different `ayon-kitsu` version will stop instead of being half patched.
Upload the resulting zip to your AYON server like any add-on.

`integrate_studio_publish_log.py` is a Pyblish plugin that appends one CSV line per publish
(`STUDIO_PIPELINE_NAS` or `STUDIO_PIPELINE` sets the folder, `//nas-host/pipeline` is a placeholder).
