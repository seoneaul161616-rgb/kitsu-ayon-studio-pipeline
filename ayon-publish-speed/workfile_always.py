# -*- coding: utf-8 -*-
"""Studio: every publish also publishes the current workfile.

Work files stay on the artist's PC (local-first, C:/AYON); the only way another artist can open a scene is its
published workfile product (workfileModel, workfileLookdev, ...). Once a scripted publish switched the workfile
item off, so workfileModel / workfileLookdev stayed at v001 while modelMain / lookMain moved on.

This collector runs just before core's CollectFromCreateContext (order -0.5), which is the step that drops inactive
items. If at least one other item of the SAME folder + task is active and the workfile item of that context is off,
it is switched on (in the create context, so the Publisher and scripted publishes behave the same).
Not touched: publishes without a workfile item (Tray Publisher), cross-context publishes (HDA / review sent to
another asset), and a publish with nothing else active.
Switch off on one PC with STUDIO_WORKFILE_ALWAYS=0.

This folder is registered through the AYON core setting project_plugins (every host loads it).
"""
import os

import pyblish.api


def _get(inst, key):
    try:
        return inst.get(key)
    except Exception:  # noqa: BLE001 - CreatedInstance vs. dict
        return None


def _product_type(inst):
    return _get(inst, "productType") or getattr(inst, "product_type", None)


def _context_key(inst):
    return (_get(inst, "folderPath"), _get(inst, "task"))


def workfiles_to_activate(instances):
    """The inactive workfile items whose folder + task have another active item."""
    active_keys = {_context_key(i) for i in instances if _product_type(i) != "workfile" and _get(i, "active")}
    return [i for i in instances
            if _product_type(i) == "workfile" and not _get(i, "active") and _context_key(i) in active_keys]


class CollectStudioWorkfileAlways(pyblish.api.ContextPlugin):
    """Studio: publish the workfile with every publish of its folder / task."""

    order = pyblish.api.CollectorOrder - 0.51      # before CollectFromCreateContext (-0.5)
    label = "Studio: Always Publish Workfile"

    def process(self, context):
        if os.environ.get("STUDIO_WORKFILE_ALWAYS", "1").lower() in ("0", "off", "no"):
            self.log.info("Switched off (STUDIO_WORKFILE_ALWAYS=0)")
            return
        create_context = context.data.get("create_context")
        if create_context is None:
            self.log.debug("No create context (legacy publish) - nothing to do")
            return
        try:
            instances = list(create_context.instances)
            for inst in workfiles_to_activate(instances):
                inst["active"] = True
                self.log.info("Workfile item switched on: {} ({} / {})".format(
                    _get(inst, "productName"), _get(inst, "folderPath"), _get(inst, "task")))
        except Exception as exc:  # noqa: BLE001 - never stop a publish over this convenience
            self.log.warning("Could not switch the workfile item on: {}: {}".format(type(exc).__name__, exc))
