"""WRITE (needs --apply): register local publish folders in an AYON project (env AYON_PROJECT).

For every <ASSET_SRC_ROOT>/<NAME>:
  usdAsset   (product type usd,   task Lookdev) <- publish/usd/usdAsset/<latest vNNN>/**       (all files, incl. textures/)
  textureMain (product type image, task Texture) <- publish/texture/textureMain/<latest vNNN>/**  (reps per extension)
Files are copied to the studio root (\\\\nas-host\\projects\\MYPROJECT\\assets\\prop\\<folder>\\publish\\<type>\\<product>\\vNNN),
then product / version / representations are created with the same field layout the AYON integrator writes, and the
studio site is marked OK in sitesync (local site stays empty -> normal "download on demand").

The version number of the local publish is kept (v002, v003 ...). Idempotent: a version that already exists is skipped.
Usage: register_local_publishes.py [--apply] [--what usd|tex|all] [--only NAME ...] [--limit N]
Run with the bot key:  $env:AYON_API_KEY="<bot key>"   (never commit a key)
"""
import argparse
import csv
import os
import re
import subprocess
import sys
import uuid
from datetime import datetime

import ayon_api

PROJECT = os.environ.get("AYON_PROJECT", "MYPROJECT")
SRC_ROOT = os.environ.get("ASSET_SRC_ROOT", r"D:\Assets")   # one subfolder per asset
NAS_ROOT = os.environ.get("STUDIO_PROJECTS_ROOT", r"\\nas-host\projects")   # AYON studio root
LOCAL_ROOT_STR = "C:/AYON"
REMOTE_SITE = "studio"
OK = 4
TEMPLATE = ("{root[work]}/{project[name]}/{hierarchy}/{folder[name]}/publish/{product[type]}/{product[name]}/"
            "v{version:0>3}/{project[code]}_{folder[name]}_{product[name]}_v{version:0>3}<_{output}><.{frame:0>4}>"
            "<_{udim}>.{ext}")

ap = argparse.ArgumentParser()
ap.add_argument("--apply", action="store_true")
ap.add_argument("--what", default="all", choices=["usd", "tex", "all"])
ap.add_argument("--only", nargs="*", default=[])
ap.add_argument("--limit", type=int, default=0)
args = ap.parse_args()

con = ayon_api.get_server_api_connection()
project = con.get_project(PROJECT)
code = project["code"]
task_types = {t["name"]: t.get("shortName", "") for t in project["taskTypes"]}
prod_bundle = next(b for b in con.get_bundles()["bundles"] if b.get("isProduction"))
sync_prefix = "addons/sitesync/{}/{}".format(prod_bundle["addons"]["sitesync"], PROJECT)

folders = {f["name"]: f for f in con.get_folders(PROJECT, fields=["id", "name", "path"])}


def latest_version_dir(base):
    if not os.path.isdir(base):
        return None, None
    best = None
    for d in os.listdir(base):
        m = re.fullmatch(r"v(\d{3,})", d)
        if m and os.path.isdir(os.path.join(base, d)):
            if best is None or int(m.group(1)) > best[0]:
                best = (int(m.group(1)), os.path.join(base, d))
    return best if best else (None, None)


def list_files(root):
    out = []
    for dp, _dn, fn in os.walk(root):
        for f in fn:
            full = os.path.join(dp, f)
            out.append((os.path.relpath(full, root).replace("\\", "/"), full))
    return sorted(out)


def file_hash(path):
    st = os.stat(path)
    name, ext = os.path.splitext(os.path.basename(path))
    return "{},{}|{},{}|{}".format(name, ext.lstrip("."), int(st.st_mtime), int((st.st_mtime % 1) * 10_000_000), st.st_size)


def robocopy(src, dst):
    r = subprocess.run(["robocopy", src, dst, "/E", "/R:3", "/W:3", "/MT:8", "/NFL", "/NDL", "/NJH", "/NJS", "/NP"],
                       capture_output=True, text=True)
    if r.returncode >= 8:
        raise RuntimeError("robocopy failed rc={}: {}".format(r.returncode, r.stdout[-500:]))


def rep_context(folder, product_name, product_type, version, rep_name, ext, task_type):
    parents = folder["path"].strip("/").split("/")[:-1]
    return {
        "ext": ext,
        "folder": {"name": folder["name"], "parents": parents, "path": folder["path"], "type": "Asset"},
        "hierarchy": "/".join(parents),
        "product": {"basetype": product_type, "name": product_name, "type": product_type},
        "project": {"code": code, "name": PROJECT},
        "representation": rep_name,
        "root": {"work": LOCAL_ROOT_STR},
        "task": {"name": task_type.lower(), "short": task_types.get(task_type, ""), "type": task_type},
        "user": {"name": "sync-bot"},
        "username": "sync-bot",
        "version": version,
    }


def register(asset, folder, product_name, product_type, src_dir, version, task_type, groups, thumb_id, extra_attrib):
    """groups: {rep_name: [relpaths]} -> returns (product_id, version_id, n_files, total_size)"""
    hier = "/".join(folder["path"].strip("/").split("/")[:-1])
    rel_dir = "{}/{}/{}/publish/{}/{}/v{:03d}".format(PROJECT, hier, folder["name"], product_type, product_name, version)
    dst_dir = os.path.join(NAS_ROOT, rel_dir.replace("/", "\\"))
    robocopy(src_dir, dst_dir)

    # rename + patch main usd (usdAsset only)
    renames = {}
    if product_name == "usdAsset":
        old_main = "{}_usdAsset_v{:03d}.usd".format(asset, version)
        new_main = "{}_{}_{}_v{:03d}.usd".format(code, folder["name"], product_name, version)
        p_old = os.path.join(dst_dir, old_main)
        if os.path.exists(p_old):
            with open(p_old, "r", encoding="utf-8") as fh:
                txt = fh.read()
            if txt.startswith("#usda"):
                txt = txt.replace(old_main, new_main)
                with open(os.path.join(dst_dir, new_main), "w", encoding="utf-8", newline="\n") as fh:
                    fh.write(txt)
                os.remove(p_old)
                renames[old_main] = new_main
            else:
                raise RuntimeError("main usd is not usda text: " + p_old)

    product = con.get_product_by_name(PROJECT, product_name, folder["id"])
    if product:
        product_id = product["id"]
    else:
        product_id = con.create_product(PROJECT, product_name, product_type, folder["id"], product_base_type=product_type)
    task = next(iter(con.get_tasks(PROJECT, folder_ids=[folder["id"]], task_types=[task_type], fields=["id", "name"])), None)
    attrib = {"comment": "Registered from a local publish folder",
              "families": ["usd", "usdAsset"] if product_name == "usdAsset" else [product_type],
              "fps": 24.0, "source": "{}/{}".format(SRC_ROOT.replace("\\", "/"), os.path.relpath(src_dir, os.path.join(SRC_ROOT, asset)).replace("\\", "/"))}
    attrib.update(extra_attrib)
    version_id = con.create_version(PROJECT, version, product_id, task_id=task["id"] if task else None, attrib=attrib,
                                    data={"time": datetime.utcnow().strftime("%Y%m%dT%H%M%SZ"), "registeredBy": "register_local_publishes"},
                                    thumbnail_id=thumb_id)
    all_files = {}
    for rel, _full in list_files(dst_dir):
        full = os.path.join(dst_dir, rel.replace("/", "\\"))
        all_files[rel] = full
    n_files = total = 0
    for rep_name, rels in groups.items():
        rels = [renames.get(r, r) for r in rels]
        files = []
        for rel in rels:
            full = all_files[rel]
            size = os.path.getsize(full)
            files.append({"id": uuid.uuid4().hex, "name": os.path.basename(rel), "size": size, "hash": file_hash(full),
                          "path": "{{root[work]}}/{}/{}".format(rel_dir, rel)})
            total += size
        n_files += len(files)
        ext = os.path.splitext(files[0]["name"])[1].lstrip(".")
        ctx = rep_context(folder, product_name, product_type, version, rep_name, ext, task_type)
        main_path = (LOCAL_ROOT_STR + "/" + rel_dir + "/" + files[0]["name"]).replace("/", "\\")
        repre_id = con.create_representation(PROJECT, rep_name, version_id, files=files,
                                              attrib={"path": main_path, "template": TEMPLATE},
                                              data={"context": ctx})
        payload = {"files": [{"size": f["size"], "status": OK, "timestamp": datetime.now().timestamp(), "id": f["id"],
                              "fileHash": f["hash"]} for f in files]}
        con.post("{}/state/{}/{}?reset=true".format(sync_prefix, repre_id, REMOTE_SITE), **payload)
    return product_id, version_id, n_files, total


assets = sorted(d for d in os.listdir(SRC_ROOT) if os.path.isdir(os.path.join(SRC_ROOT, d)))
if args.only:
    wanted = {a.upper() for a in args.only}
    assets = [a for a in assets if a.upper() in wanted]
if args.limit:
    assets = assets[:args.limit]

rows = []
mode = "APPLY" if args.apply else "DRY-RUN"
print("{} {} assets, what={}".format(mode, len(assets), args.what))
for asset in assets:
    folder = folders.get(asset.lower())
    if not folder:
        print("  {:<40} SKIP no AYON folder".format(asset))
        rows.append([asset, "", "", "no-folder", 0, 0])
        continue
    # ---- usdAsset
    if args.what in ("usd", "all"):
        v, src = latest_version_dir(os.path.join(SRC_ROOT, asset, "publish", "usd", "usdAsset"))
        if v is None:
            print("  {:<40} usdAsset: no local publish".format(asset))
            rows.append([asset, "usdAsset", "", "no-local-publish", 0, 0])
        else:
            files = list_files(src)
            size = sum(os.path.getsize(p) for _r, p in files)
            product = con.get_product_by_name(PROJECT, "usdAsset", folder["id"])
            exists = product and con.get_version_by_name(PROJECT, v, product["id"])
            status = "exists" if exists else ("would-register" if not args.apply else "registered")
            if args.apply and not exists:
                thumb = os.path.join(src, "thumbnail.png")
                thumb_id = con.create_thumbnail(PROJECT, thumb) if os.path.exists(thumb) else None
                main = "{}_usdAsset_v{:03d}.usd".format(asset, v)
                rels = [r for r, _p in files]
                main_rel = main
                ordered = [main_rel] + [r for r in rels if r != main_rel]
                try:
                    register(asset, folder, "usdAsset", "usd", src, v, "Lookdev", {"usd": ordered}, thumb_id, {})
                except Exception as exc:
                    status = "ERROR " + str(exc)[:200]
            print("  {:<40} usdAsset v{:03d} files={:<4} {:>8.1f} MB  {}".format(asset, v, len(files), size / 1e6, status))
            rows.append([asset, "usdAsset", v, status, len(files), size])
    # ---- textureMain
    if args.what in ("tex", "all"):
        v, src = latest_version_dir(os.path.join(SRC_ROOT, asset, "publish", "texture", "textureMain"))
        if v is None:
            rows.append([asset, "textureMain", "", "no-local-publish", 0, 0])
        else:
            files = list_files(src)
            size = sum(os.path.getsize(p) for _r, p in files)
            product = con.get_product_by_name(PROJECT, "textureMain", folder["id"])
            exists = product and con.get_version_by_name(PROJECT, v, product["id"])
            status = "exists" if exists else ("would-register" if not args.apply else "registered")
            if args.apply and not exists:
                groups = {}
                for rel, _p in files:
                    ext = os.path.splitext(rel)[1].lstrip(".").lower() or "file"
                    groups.setdefault(ext, []).append(rel)
                try:
                    register(asset, folder, "textureMain", "image", src, v, "Texture", groups, None, {})
                except Exception as exc:
                    status = "ERROR " + str(exc)[:200]
            print("  {:<40} textureMain v{:03d} files={:<4} {:>8.1f} MB  {}".format(asset, v, len(files), size / 1e6, status))
            rows.append([asset, "textureMain", v, status, len(files), size])

log = os.path.join(os.path.dirname(os.path.abspath(__file__)), "register_local_publishes_{}.csv".format(datetime.now().strftime("%Y%m%d_%H%M%S")))
with open(log, "w", newline="", encoding="utf-8") as fh:
    csv.writer(fh).writerows([["asset", "product", "version", "status", "files", "bytes"]] + rows)
print("log:", log)
