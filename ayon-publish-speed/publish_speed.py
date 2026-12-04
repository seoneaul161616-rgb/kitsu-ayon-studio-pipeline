# -*- coding: utf-8 -*-
"""Studio: faster server steps at the end of every publish.

Measured on a Painter texture publish (MYPROJECT prop_car, 25 maps): after the extraction the publish
spent minutes talking to the AYON server one request at a time. Three steps are made faster here, without changing
what ends up on the server:

1. Integrate Site Sync state (sitesync addon, 168 s): for every representation x site it re-read the representation
   (GraphQL), read the site state (0.5-1 s on our server) and then wrote it (0.7-1.8 s), strictly one after another.
   IntegrateStudioSiteSyncFast writes the SAME state (files, size, hash, status per site - the request the stock
   plugin ends with) for all representations of the publish in parallel, from the representation data the publish
   already has. The stock plugin still runs right after it; for pairs already written it does nothing (the addon's
   add_site skips them), for anything this step could not write it works as before. Hero versions: stock, untouched.
2. Integrate Thumbnails to AYON (45 s): one upload per instance, one after another. IntegrateStudioThumbnailsParallel
   uploads the same files (found the same way) in parallel just before; the stock plugin then gets the uploaded ids
   instead of uploading again and sets them on versions / folders exactly as before. Failed uploads: stock retries.
3. Server operations (Integrate Asset = 2 commits per product, thumbnails, hero ...): every commit used the server's
   BACKGROUND operations endpoint, which on our server takes 4-5x longer than the synchronous endpoint for the same
   batch (product+version+3 representations: 8.7-9.9 s vs 1.95 s). Batches up to 100 operations / 4 MB now
   go to the synchronous endpoint (one request, 180 s timeout, no blind resend - a resend could duplicate a
   committed batch: after a lost / 5xx / non-JSON answer the server is asked whether the batch landed first);
   bigger batches or a batch that certainly did not land use the background endpoint as before, polled at 0.05 s
   doubling to 0.4 s instead of every 1 s. Operation results are validated exactly like ayon_api does.

Off on one PC: STUDIO_PUBLISH_SPEED=0 (all three; then the stock behaviour is 100 % unchanged).
This folder is registered through the AYON core setting project_plugins (every host loads it).
"""
import functools
import inspect
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pyblish.api

WORKERS = int(os.environ.get("STUDIO_PUBLISH_WORKERS", "6"))
_LOCK = threading.Lock()


def _enabled():
    return os.environ.get("STUDIO_PUBLISH_SPEED", "1") != "0"


# ------------------------------------------------------------------------------------- 3. background operation polling

SYNC_MAX_OPS = int(os.environ.get("STUDIO_SYNC_MAX_OPS", "100"))
SYNC_MAX_BYTES = 4 * 1024 * 1024
SYNC_TIMEOUT = 180.0


VERIFY_WAITS = (0.0, 2.0, 4.0, 8.0, 16.0)      # seconds between "did the batch land?" checks (30 s in all)
_REJECTED = (400, 401, 403, 404, 405, 409, 413, 422)   # answered before anything was written: resending is safe


def _entity_exists(con, project_name, entity_type, entity_id):
    """True / False from the REST entity endpoint, None when the server could not be asked."""
    import requests
    url = con._endpoint_to_url(f"projects/{project_name}/{entity_type}s/{entity_id}")
    session = getattr(con, "_session", None)
    try:
        if session is not None:
            r = session.get(url, timeout=30)
        else:
            r = requests.get(url, headers=con.get_headers(), timeout=30)
    except requests.exceptions.RequestException:
        return None
    if r.status_code == 200:
        return True
    if r.status_code == 404:
        return False
    return None


def _batch_committed(con, project_name, body, log_reason):
    """After an answer we could not read (read timeout, dropped connection, 5xx, non-JSON), find out whether the
    server committed the batch. A canFail=False batch is one transaction, so one create (it must now exist) or one
    delete (it must now be gone) tells for all. An update-only batch counts as not committed: sending the same updates
    again writes the same values. True / False, or None when the server cannot be reached to tell."""
    probe = next((op for op in body if op.get("type") == "create" and op.get("entityId")), None)
    want = True
    if probe is None:
        probe = next((op for op in body if op.get("type") == "delete" and op.get("entityId")), None)
        want = False
    if probe is None or not probe.get("entityType"):
        return False
    seen = None
    for wait in VERIFY_WAITS:              # the server may still be finishing the request we gave up on
        time.sleep(wait)
        seen = _entity_exists(con, project_name, probe["entityType"], probe["entityId"])
        if seen is want:
            print(f"Studio publish speed: {log_reason}, but the batch is on the server - not sent again")
            return True
    return False if seen is not None else None


def _send_small_batch_sync(con, project_name, operations, can_fail, raise_on_fail):
    """Small batches go to the synchronous operations endpoint: same server-side processing, ~4x faster on our server
    (product+version+3 representations: sync 1.95 s vs background 8.7-9.9 s).

    Sent ONCE with a long timeout and no automatic retry. Returns None -> the caller sends the batch through the stock
    background path. That is done only when the batch never reached the server, or when it reached it and was
    certainly not written: a resend of a committed batch would repeat its operation and entity ids and fail.
    - too big / connect failed / rejected answer (4xx)      -> None (nothing was written)
    - read timeout, dropped connection, 5xx incl. 502/503/504, non-JSON answer -> ambiguous: check the server.
      committed -> a completed result (callers ignore the result body); not committed -> None; cannot tell ->
      the publish stops with a clear error instead of risking a duplicate.
    canFail=True batches are not one transaction, so they are never checked: ambiguous -> None as before.
    Server-side operation failures are raised exactly like the stock validation does."""
    import json
    import requests
    body = con._prepare_operations_body(operations)
    if not body or len(body) > SYNC_MAX_OPS:
        return None
    payload = {"operations": body, "canFail": can_fail}
    if len(json.dumps(payload, default=str)) > SYNC_MAX_BYTES:
        return None
    url = con._endpoint_to_url(f"projects/{project_name}/operations")
    session = getattr(con, "_session", None)
    reason = None
    data = None
    try:
        if session is not None:
            response = session.post(url, json=payload, timeout=SYNC_TIMEOUT)
        else:
            response = requests.post(url, json=payload, headers=con.get_headers(), timeout=SYNC_TIMEOUT)
    except requests.exceptions.ConnectTimeout:
        return None                                     # never connected: nothing was sent
    except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as exc:
        if "NewConnectionError" in repr(exc) or isinstance(exc, requests.exceptions.SSLError):
            return None                                 # refused / TLS failed before the request was sent
        reason = f"no answer from the server ({exc.__class__.__name__})"
    else:
        if response.status_code in _REJECTED:
            return None
        if response.status_code >= 500:
            reason = f"server answered HTTP {response.status_code}"
        else:
            try:
                data = response.json()
            except ValueError:
                reason = f"unreadable answer (HTTP {response.status_code})"
            else:
                if not isinstance(data, dict) or data.get("operations") is None:
                    reason = f"unexpected answer (HTTP {response.status_code})"
                    data = None
    if data is None:
        if can_fail:
            return None
        committed = _batch_committed(con, project_name, body, reason)
        if committed is True:
            done = [{"id": op["id"], "type": op.get("type"), "entityType": op.get("entityType"),
                     "entityId": op.get("entityId"), "success": True, "status": 200} for op in body]
            return {"id": None, "status": "completed", "result": {"success": True, "operations": done}}
        if committed is None:
            raise RuntimeError(
                f"AYON server: {reason}. Could not tell whether this publish step was saved, so it was not sent "
                f"again (a second send could duplicate it). Check the AYON server, then publish again.")
        return None                                     # checked: not on the server, safe to send again
    if raise_on_fail:
        con._validate_operations_result(data, body)
    return {"id": None, "status": "completed", "result": data}


def install_fast_operation_polling():
    """Patch ayon_api.ServerAPI.send_background_batch_operations (wait=True path only). Idempotent."""
    import ayon_api
    cls = getattr(ayon_api, "ServerAPI", None)
    orig = getattr(cls, "send_background_batch_operations", None)
    if orig is None or getattr(orig, "_studio_fast", False):
        return False
    needed = ("_prepare_operations_body", "_validate_operations_result", "get_background_operations_status",
              "_endpoint_to_url", "get_headers")
    sig = inspect.signature(orig)
    if "wait" not in sig.parameters or not all(hasattr(cls, n) for n in needed):
        return False        # unknown ayon_api version: leave it alone

    @functools.wraps(orig)
    def send_background_batch_operations(self, project_name, operations, *args, **kwargs):
        bound = sig.bind(self, project_name, operations, *args, **kwargs)
        bound.apply_defaults()
        if not bound.arguments.get("wait"):
            return orig(self, project_name, operations, *args, **kwargs)
        raise_on_fail = bound.arguments.get("raise_on_fail", True)
        result = _send_small_batch_sync(self, project_name, operations,
                                        bound.arguments.get("can_fail", False), raise_on_fail)
        if result is not None:
            return result
        bound.arguments["wait"] = False
        task = orig(*bound.args, **bound.kwargs)        # posts the operations (ids are filled in `operations`)
        delay = 0.05
        while True:
            status = self.get_background_operations_status(project_name, task["id"])
            if status["status"] == "completed":
                break
            time.sleep(delay)
            delay = min(delay * 2, 0.4)
        if raise_on_fail:
            self._validate_operations_result(status["result"], self._prepare_operations_body(operations))
        return status

    send_background_batch_operations._studio_fast = True
    cls.send_background_batch_operations = send_background_batch_operations
    return True


class CollectStudioPublishSpeed(pyblish.api.ContextPlugin):
    """Install the faster server-operation polling for this process."""
    label = "Studio: Publish Speed"
    order = pyblish.api.CollectorOrder - 0.49

    def process(self, context):
        if not _enabled():
            self.log.debug("STUDIO_PUBLISH_SPEED=0 - stock behaviour")
            return
        try:
            if install_fast_operation_polling():
                self.log.debug("Faster AYON background-operation polling installed")
        except Exception:  # noqa: BLE001 - never block a publish
            self.log.debug("Polling patch skipped", exc_info=True)


# ------------------------------------------------------------------------------------------- 2. thumbnails, parallel

_THUMBS = {}            # (project, normpath, size, mtime) -> thumbnail id, filled per publish


def _thumb_key(project_name, path):
    path = os.path.normcase(os.path.normpath(os.path.abspath(path)))
    st = os.stat(path)
    return project_name, path, st.st_size, int(st.st_mtime)


def install_thumbnail_cache():
    """Wrap ayon_api.create_thumbnail: a file uploaded by the parallel step returns its id. Idempotent."""
    import ayon_api
    orig = ayon_api.create_thumbnail
    if getattr(orig, "_studio_cached", False):
        return

    @functools.wraps(orig)
    def create_thumbnail(project_name, src_filepath, *args, **kwargs):
        if not args and not kwargs:
            try:
                with _LOCK:
                    cached = _THUMBS.get(_thumb_key(project_name, src_filepath))
            except OSError:
                cached = None
            if cached:
                return cached
        return orig(project_name, src_filepath, *args, **kwargs)

    create_thumbnail._studio_cached = True
    ayon_api.create_thumbnail = create_thumbnail


def thumbnail_path(instance, context, anatomy):
    """Same lookup as core IntegrateThumbnailsAYON._prepare_instances."""
    repres = instance.data.get("published_representations")
    if not repres:
        return None
    path = instance.data.get("thumbnailPath")
    if not path:
        for info in repres.values():
            repre = info["representation"]
            if "thumbnail" in repre["name"].lower():
                filled = anatomy.fill_root(repre["attrib"]["path"])
                path = os.path.normpath(filled) if os.path.exists(filled) else None
                break
    if not path:
        ctx_path = context.data.get("thumbnailPath")
        path = ctx_path if ctx_path and os.path.exists(ctx_path) else None
    return path if path and os.path.exists(path) else None


class IntegrateStudioThumbnailsParallel(pyblish.api.ContextPlugin):
    """Upload the thumbnails of all published instances in parallel (stock plugin then reuses the ids)."""
    label = "Studio: Upload Thumbnails (parallel)"
    order = pyblish.api.IntegratorOrder + 0.009     # core IntegrateThumbnailsAYON is + 0.01

    def process(self, context):
        if not _enabled():
            return
        import ayon_api
        project_name = context.data["projectName"]
        anatomy = context.data["anatomy"]
        paths = {p for p in (thumbnail_path(i, context, anatomy) for i in context) if p}
        with _LOCK:
            _THUMBS.clear()
        if len(paths) < 2:
            return                                  # nothing to win: stock uploads its single file
        install_thumbnail_cache()
        con = ayon_api.get_server_api_connection()
        start = time.time()

        def upload(path):
            try:
                tid = con.create_thumbnail(project_name, path)
                with _LOCK:
                    _THUMBS[_thumb_key(project_name, path)] = tid
                return True
            except Exception:  # noqa: BLE001 - the stock plugin uploads it again and reports errors
                self.log.debug("Parallel thumbnail upload failed: %s" % path, exc_info=True)
                return False

        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            ok = sum(pool.map(upload, sorted(paths)))
        self.log.info("Uploaded %d/%d thumbnails in %.1f s (parallel)" % (ok, len(paths), time.time() - start))


# ---------------------------------------------------------------------------------------------- 1. site sync, parallel

def _install_add_site_skip(addon):
    """addon.add_site returns at once for (project, representation, site) written by the fast step. Idempotent."""
    if getattr(addon, "_studio_fast_done", None) is not None:
        return addon._studio_fast_done
    done = set()
    orig = addon.add_site
    sig = inspect.signature(orig)

    @functools.wraps(orig)
    def add_site(*args, **kwargs):
        try:
            a = sig.bind(*args, **kwargs).arguments
            key = (a.get("project_name"), a.get("representation_id"), a.get("site_name"))
            skip = key in done and not a.get("force") and not a.get("file_id")
        except TypeError:
            skip = False
        if skip:
            return None
        return orig(*args, **kwargs)

    addon.add_site = add_site
    addon._studio_fast_done = done
    return done


class IntegrateStudioSiteSyncFast(pyblish.api.ContextPlugin):
    """Write the Site Sync state of every published representation in parallel (before the stock plugin)."""
    label = "Studio: Site Sync State (parallel)"
    order = pyblish.api.IntegratorOrder + 0.19      # sitesync IntegrateSiteSync is + 0.2 (per instance)

    def process(self, context):
        if not _enabled():
            return
        manager = context.data.get("ayonAddonsManager")
        addon = manager.get_enabled_addon("sitesync") if manager else None
        if addon is None or not hasattr(addon, "_set_state_sync_state"):
            return
        project_name = context.data["projectEntity"]["name"]
        if not addon.get_sync_project_setting(project_name):
            return                                  # stock plugin raises its own "Project not configured"
        sites = addon.compute_resource_sync_sites(project_name=project_name)
        jobs = []
        for instance in context:
            for repre_id, info in (instance.data.get("published_representations") or {}).items():
                files = (info.get("representation") or {}).get("files") or []
                if not files or not all(k in f for f in files for k in ("id", "size", "hash")):
                    continue                        # stock plugin handles anything unusual
                for site in sites:
                    jobs.append((repre_id, site["name"], site["status"], files))
        if not jobs:
            return
        done = _install_add_site_skip(addon)
        start = time.time()

        def write(job):
            repre_id, site_name, status, files = job
            payload = {"files": [{"size": f["size"], "status": status, "timestamp": time.time(),
                                  "id": f["id"], "fileHash": f["hash"]} for f in files]}
            try:
                addon._set_state_sync_state(project_name, repre_id.replace("-", ""), site_name, payload)
            except Exception:  # noqa: BLE001 - the stock plugin writes it again and reports errors
                self.log.debug("Parallel site state failed: %s %s" % (repre_id, site_name), exc_info=True)
                return False
            with _LOCK:
                done.add((project_name, repre_id, site_name))
            return True

        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            ok = sum(pool.map(write, jobs))
        self.log.info("Site Sync state: %d/%d representation x site written in %.1f s (parallel)"
                      % (ok, len(jobs), time.time() - start))
