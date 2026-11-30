# -*- coding: utf-8 -*-
"""Studio: one line per publish in a shared CSV log.

//nas-host/pipeline/logs/publish/<YYYY-MM>.csv  (falls back to %LOCALAPPDATA%/Studio/publish_log.csv)
columns: time, user, host, project, folder, task, products (name vNNN), errors, nas, kitsu, kitsu_failed
kitsu_failed = review products that did not reach Kitsu (kitsu 1.2.7-studio.3 records them in
context.data["studioKitsuFailures"]) as "name vNNN (reason)"; scripts/kitsu_resend.py --from-log re-sends them.
No secrets, no file paths of the work files. Runs after the integrators; a publish that stops at validation
never gets here (the Publisher shows that error itself).
Same file for every host: build/ayon_publish_plugins/_common -> pipeline/ayon/publish/<host>.
"""
import csv
import datetime
import getpass
import os

import pyblish.api

LOG_DIR = (os.environ.get("STUDIO_PIPELINE_NAS") or os.environ.get("STUDIO_PIPELINE") or "//nas-host/pipeline").rstrip("/\\") + "/logs/publish"   # logs are WRITTEN to the NAS (not the local mirror)
FIELDS = ["time", "user", "host", "project", "folder", "task", "products", "errors", "nas", "kitsu", "kitsu_failed"]


def _row(context):
    products = []
    for inst in context:
        if not inst.data.get("publish", True):
            continue
        name, version = inst.data.get("productName"), inst.data.get("version")
        if name:
            products.append(f"{name} v{int(version):03d}" if isinstance(version, int) else str(name))
    errors = [r for r in context.data.get("results", []) if r.get("error")]
    conn = context.data.get("studioConnections") or {}
    return {
        "time": datetime.datetime.now().isoformat(timespec="seconds"),
        "user": getpass.getuser(),
        "host": context.data.get("hostName") or os.environ.get("AYON_HOST_NAME", ""),
        "project": context.data.get("projectName") or os.environ.get("AYON_PROJECT_NAME", ""),
        "folder": context.data.get("folderPath") or os.environ.get("AYON_FOLDER_PATH", ""),
        "task": context.data.get("task") or os.environ.get("AYON_TASK_NAME", ""),
        "products": "; ".join(products),
        "errors": "; ".join(str(r["error"]).splitlines()[0][:200] for r in errors),
        "nas": conn.get("nas", ""),
        "kitsu": conn.get("kitsu", ""),
        "kitsu_failed": "; ".join(
            f"{f.get('product')} v{int(f['version']):03d} ({f.get('reason', '')})" if isinstance(f.get("version"), int)
            else f"{f.get('product')} ({f.get('reason', '')})"
            for f in context.data.get("studioKitsuFailures", [])),
    }


def write_row(row, log_dir=LOG_DIR):
    month = row["time"][:7]
    local = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~/Library/Logs"), "Studio")
    for folder in (log_dir, local):
        try:
            os.makedirs(folder, exist_ok=True)
            path = os.path.join(folder, f"{month}.csv" if folder == log_dir else "publish_log.csv")
            new = not os.path.isfile(path)
            if not new:                                    # older file without the kitsu_failed column
                with open(path, encoding="utf-8") as f:
                    if "kitsu_failed" not in f.readline():
                        path = path[:-4] + "_v2.csv"
                        new = not os.path.isfile(path)
            with open(path, "a", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=FIELDS)
                if new:
                    w.writeheader()
                w.writerow(row)
            return path
        except OSError:
            continue
    return None


class IntegrateStudioPublishLog(pyblish.api.ContextPlugin):
    """Studio publish log line (shared CSV)."""

    order = pyblish.api.IntegratorOrder + 0.499
    label = "Studio Publish Log"

    def process(self, context):
        try:
            path = write_row(_row(context))
            self.log.info("Publish logged: %s" % path)
        except Exception as exc:  # noqa: BLE001 - logging must never fail a publish
            self.log.warning("Publish log not written: %s" % exc)
