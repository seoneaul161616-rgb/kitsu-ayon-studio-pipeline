"""BUILD: studio-patched kitsu addon package from the official 1.2.7 release zip.

Changes vs the release:
- client: add ayon_kitsu/_py39_compat.py and call it first in ayon_kitsu/__init__.py, so `import gazu` works in
  Python 3.9 hosts (Substance Painter 9.x) instead of crashing the publish; version.py bumped.
- package.py: version bumped; processor service image pinned to the official 1.2.7 image (no studio image exists).
- studio.2: no secrets in publish logs - the farm-env collector logged KITSU_PWD in clear text and
  the entity collector logged whole Kitsu dicts (person data); now only key names / entity names + ids.
- studio.3: a Kitsu problem never fails the publish. Login / entity collectors turn
  errors into context.data["kitsuUnavailable"] + a warning; the note / review integrators catch errors, warn, and
  record context.data["studioKitsuFailures"] (product, version, reason) - the AYON version is already integrated
  by then. The studio publish log writes those rows; scripts/kitsu_resend.py re-sends them.
- studio.4: KitsuLogOut (IntegratorOrder+10) no longer fails the publish when the login never
  happened (Kitsu down, or no Kitsu login in the session, e.g. a headless Tray publish): found when the Studio
  Textures tray publish ended with "Kitsu Log Out" although every product was integrated.
- studio.5: publishes WITHOUT a review still leave a text note on Kitsu - one note per
  Kitsu task per publish (main product in the version/product table, the others listed below it; workfiles skipped).
  Skipped when the same publish already sends a review note to that task. Same status rule as review notes.
- studio.6: one review note per Kitsu task per publish, disabled instances skipped (a Substance
  publish posted 65 notes = 260 s); all review instances share the note, Kitsu Review attaches every preview to it.
  Kitsu Review retries a preview without a revision number when "Revision N already exists" (25 texture maps are all
  v001 - every preview after the first used to fail).
Server code and prebuilt frontend are untouched.
Usage: build_kitsu_studio_package.py RELEASE_ZIP COMPAT_PY OUT_DIR [VERSION]"""
import io
import os
import sys
import zipfile

release_zip, compat_py, out_dir = sys.argv[1:4]
VERSION = sys.argv[4] if len(sys.argv) > 4 else "1.2.7-studio.6"
OLD = "1.2.7"
INIT_OLD = b"from .version import __version__\n"
INIT_NEW = b"from . import _py39_compat\n_py39_compat.install()\n\nfrom .version import __version__  # noqa: E402\n"
IMAGE_OLD = b'{"image": f"ynput/ayon-kitsu-processor:{version}"}'
IMAGE_NEW = b'{"image": "ynput/ayon-kitsu-processor:1.2.7"}'
PUB = "ayon_kitsu/plugins/publish/"
# studio.3: Kitsu failures -> warnings + record (each old must be found exactly once)
RECORD_HELPER = b"""

def _studio_record(context, reason, only_missing=False):
    # Studio studio.3: remember review instances that did not reach Kitsu (studio publish log + kitsu_resend.py)
    failures = context.data.setdefault("studioKitsuFailures", [])
    for inst in context:
        fams = set([inst.data.get("family")] + list(inst.data.get("families") or []))
        if "review" not in fams or "kitsu" not in fams or not inst.data.get("publish", True):
            continue
        if only_missing and inst.data.get("kitsuComment"):
            continue
        failures.append({"product": inst.data.get("productName"), "version": inst.data.get("version"),
                         "reason": str(reason)[:200]})

"""
NONFATAL_FIXES = {
    PUB + "collect_kitsu_credential.py": [
        (b'''        gazu.set_host(os.environ["KITSU_SERVER"])
        gazu.log_in(os.environ["KITSU_LOGIN"], os.environ["KITSU_PWD"])''',
         b'''        try:  # Studio studio.3: Kitsu down / bad login must not stop the AYON publish
            gazu.set_host(os.environ["KITSU_SERVER"])
            gazu.log_in(os.environ["KITSU_LOGIN"], os.environ["KITSU_PWD"])
        except Exception as exc:
            context.data["kitsuUnavailable"] = f"login: {type(exc).__name__}"
            self.log.warning("Kitsu is not reachable (%s). The AYON publish continues; the review will not reach "
                             "Kitsu - resend later (Resend to Kitsu)." % type(exc).__name__)''')],
    PUB + "collect_kitsu_entities.py": [
        (b'''    def process(self, context):
        project_entity = context.data["projectEntity"]''',
         b'''    def process(self, context):
        # Studio studio.3: Kitsu problems become a warning, the AYON publish continues
        if context.data.get("kitsuUnavailable"):
            self.log.warning("Kitsu unavailable - Kitsu entities not collected")
            return
        try:
            self._studio_process(context)
        except Exception as exc:
            context.data["kitsuUnavailable"] = f"entities: {type(exc).__name__}: {exc}"[:200]
            self.log.warning("Kitsu entities not collected (%s: %s). The AYON publish continues." % (
                type(exc).__name__, exc))

    def _studio_process(self, context):
        project_entity = context.data["projectEntity"]''')],
    PUB + "integrate_kitsu_note.py": [
        (b"class IntegrateKitsuNote(KitsuPublishContextPlugin):",
         RECORD_HELPER + b"class IntegrateKitsuNote(KitsuPublishContextPlugin):"),
        (b'''    def process(self, context):
        for instance in context:
            # Check if instance is a review by checking its family''',
         b'''    def process(self, context):
        # Studio studio.3: never fail the publish here (the AYON version is already integrated)
        if context.data.get("kitsuUnavailable"):
            _studio_record(context, context.data["kitsuUnavailable"])
            self.log.warning("Kitsu unavailable - no Kitsu note. Resend later (Resend to Kitsu).")
            return
        try:
            self._studio_process(context)
        except Exception as exc:
            _studio_record(context, f"note: {type(exc).__name__}: {exc}", only_missing=True)
            self.log.warning("Kitsu note failed (%s: %s). The AYON version is published; resend later "
                             "(Resend to Kitsu)." % (type(exc).__name__, exc))

    def _studio_process(self, context):
        for instance in context:
            # Check if instance is a review by checking its family''')],
    PUB + "integrate_kitsu_review.py": [
        (b'''            gazu.task.add_preview(
                task=task_id,
                comment=comment_id,
                preview_file_path=review_path,
                normalize_movie=True,
                revision=instance.data["version"],
            )
            self.log.info("Review upload on comment")''',
         b'''            try:  # Studio studio.3: a failed preview upload is a warning + record
                gazu.task.add_preview(
                    task=task_id,
                    comment=comment_id,
                    preview_file_path=review_path,
                    normalize_movie=True,
                    revision=instance.data["version"],
                )
                self.log.info("Review upload on comment")
            except Exception as exc:
                instance.context.data.setdefault("studioKitsuFailures", []).append({
                    "product": instance.data.get("productName"), "version": instance.data.get("version"),
                    "reason": f"preview: {type(exc).__name__}: {exc}"[:200]})
                self.log.warning("Kitsu preview upload failed (%s). Resend later (Resend to Kitsu)." % exc)''')],
}
TEXT_NOTES = b"""            instance.data["kitsuComment"] = kitsu_comment

        # Studio studio.5: publishes without a review still leave one text note per Kitsu task
        self._studio_text_notes(context)

    _STUDIO_SKIP_TYPES = {"workfile"}
    _STUDIO_ORDER = ["model", "rig", "look", "usd", "animation", "camera", "pointcache", "image"]

    def _studio_note_status(self, kitsu_task):
        shortname = kitsu_task["task_status"]["short_name"].upper()
        allow = True
        for cond in self.status_change_conditions["status_conditions"]:
            equal = cond["condition"] == "equal"
            match = cond["short_name"].upper() == shortname
            if (match and not equal) or (equal and not match):
                allow = False
                break
        status = kitsu_task["task_status_id"]
        if self.set_status_note and allow:
            found = gazu.task.get_task_status_by_short_name(self.note_status_shortname)
            if found:
                status = found
        return status

    def _studio_text_notes(self, context):
        review_tasks, groups = set(), {}
        for instance in context:
            if not instance.data.get("publish", True):
                continue
            families = set([instance.data.get("family")] + list(instance.data.get("families") or []))
            kitsu_task = instance.data.get("kitsuTask")
            if not kitsu_task or "kitsu" not in families:
                continue
            if "review" in families:
                review_tasks.add(kitsu_task["id"])
                continue
            ptype = (instance.data.get("productBaseType") or instance.data.get("productType")
                     or instance.data.get("family"))
            if ptype in self._STUDIO_SKIP_TYPES or instance.data.get("version") is None:
                continue
            groups.setdefault(kitsu_task["id"], (kitsu_task, []))[1].append(instance)

        order = self._STUDIO_ORDER
        for task_id, (kitsu_task, instances) in groups.items():
            if task_id in review_tasks:
                continue  # the review note of this publish already covers the task
            def rank(inst):
                ptype = inst.data.get("productBaseType") or inst.data.get("productType") or ""
                name = inst.data.get("productName") or ""
                return (order.index(ptype) if ptype in order else len(order), len(name), name)
            instances.sort(key=rank)
            main = instances[0]
            if self.custom_comment_template["enabled"]:
                text = self.format_publish_comment(main)
            else:
                text = main.data.get("comment") or ""
            others = instances[1:]
            if others:
                text += "\\n\\nAlso published:\\n" + "\\n".join(
                    "- %s v%03d" % (i.data.get("productName"), int(i.data.get("version") or 0)) for i in others)
            try:
                comment = gazu.task.add_comment(kitsu_task, self._studio_note_status(kitsu_task), comment=text)
                main.data["kitsuComment"] = comment
                self.log.info("Kitsu text note (no review): %s v%03d%s" % (
                    main.data.get("productName"), int(main.data.get("version") or 0),
                    " + %d more" % len(others) if others else ""))
            except Exception as exc:
                self.log.warning("Kitsu text note failed (%s: %s). The AYON version is published." % (
                    type(exc).__name__, exc))
"""
NONFATAL_FIXES[PUB + "integrate_kitsu_note.py"].append(
    (b"""            instance.data["kitsuComment"] = kitsu_comment
""", TEXT_NOTES))
# studio.6: ONE review note per Kitsu task per publish. The stock loop posted one note per review
# instance and also walked DISABLED instances (publish=False): a 5-material Substance publish with 25 active maps
# posted 65 notes (one Kitsu POST = 3-6 s on the NAS) = 260 s. Now disabled instances are skipped and every review
# instance of a task shares one note (main product + "Also published" list); Kitsu Review attaches all previews to
# it. The per-instance stock method is kept, renamed and unused, so the older patches still anchor.
GROUPED_NOTES = b"""    def _studio_family_allows_status(self, context):
        families = {i.data.get("family") for i in context if i.data.get("publish")}
        for req in self.status_change_conditions["family_requirements"]:
            equal = req["condition"] == "equal"
            for family in families:
                match = req["family"].lower() == family
                if (match and not equal) or (equal and not match):
                    return False
        return True

    def _studio_process(self, context):
        # Studio studio.6: one review note per Kitsu task (active instances only)
        groups = {}
        for instance in context:
            if not instance.data.get("publish", True):
                continue
            families = set([instance.data.get("family")] + list(instance.data.get("families") or []))
            if "review" not in families or "kitsu" not in families:
                continue
            kitsu_task = instance.data.get("kitsuTask")
            if not kitsu_task:
                continue
            groups.setdefault(kitsu_task["id"], (kitsu_task, []))[1].append(instance)

        family_ok = self._studio_family_allows_status(context) if groups else True
        for task_id, (kitsu_task, instances) in groups.items():
            instances.sort(key=lambda i: (len(i.data.get("productName") or ""), i.data.get("productName") or ""))
            main = instances[0]
            if self.custom_comment_template["enabled"]:
                text = self.format_publish_comment(main)
            else:
                text = main.data.get("comment") or ""
            others = instances[1:]
            if others:
                text += "\\n\\nAlso published:\\n" + "\\n".join(
                    "- %s v%03d" % (i.data.get("productName"), int(i.data.get("version") or 0)) for i in others)
            status = self._studio_note_status(kitsu_task) if family_ok else kitsu_task["task_status_id"]
            kitsu_comment = gazu.task.add_comment(kitsu_task, status, comment=text)
            for inst in instances:
                inst.data["kitsuComment"] = kitsu_comment
            self.log.info("Kitsu review note: %s v%03d%s" % (
                main.data.get("productName"), int(main.data.get("version") or 0),
                " + %d more" % len(others) if others else ""))

        # Studio studio.5: publishes without a review still leave one text note per Kitsu task
        self._studio_text_notes(context)

    def _studio_process_per_instance(self, context):
        # stock per-instance loop (unused since studio.6)
        for instance in context:
            # Check if instance is a review by checking its family"""
NONFATAL_FIXES[PUB + "integrate_kitsu_note.py"].append(
    (b"""    def _studio_process(self, context):
        for instance in context:
            # Check if instance is a review by checking its family""", GROUPED_NOTES))
# studio.6: previews of products that share one note - the AYON version number (e.g. v001 for 25 texture maps) is
# usually already a Kitsu revision of the task -> 400 "Revision 1 already exists"; retry and let Kitsu pick it.
NONFATAL_FIXES[PUB + "integrate_kitsu_review.py"].append(
    (b"""            try:  # Studio studio.3: a failed preview upload is a warning + record
                gazu.task.add_preview(
                    task=task_id,
                    comment=comment_id,
                    preview_file_path=review_path,
                    normalize_movie=True,
                    revision=instance.data["version"],
                )""",
     b"""            try:  # Studio studio.3: a failed preview upload is a warning + record
                try:
                    gazu.task.add_preview(
                        task=task_id,
                        comment=comment_id,
                        preview_file_path=review_path,
                        normalize_movie=True,
                        revision=instance.data["version"],
                    )
                except Exception as rev_exc:
                    # Studio studio.6: revision taken (products share one note) -> Kitsu picks the revision
                    if "already exists" not in str(rev_exc):
                        raise
                    gazu.task.add_preview(
                        task=task_id,
                        comment=comment_id,
                        preview_file_path=review_path,
                        normalize_movie=True,
                    )"""))
NONFATAL_FIXES[PUB + "other_kitsu_log_out.py"] = [
    (b"""    def process(self, context):
        gazu.log_out()""",
     b"""    def process(self, context):
        # Studio studio.4: logging out of a session that never logged in must not fail the publish
        if context.data.get("kitsuUnavailable"):
            return
        try:
            gazu.log_out()
        except Exception as exc:
            self.log.warning("Kitsu log out skipped (%s)" % type(exc).__name__)""")]
SECRET_FIXES = {   # file -> [(old, new)] - each old must be found exactly once
    PUB + "collect_farm_env_variables.py": [
        (b'self.log.debug(f"Setting job env: {key}: {value}")',
         b'self.log.debug(f"Setting job env: {key}")  # Studio: never log the value')],
    PUB + "collect_kitsu_entities.py": [
        (b'self.log.debug(f"Collect kitsu project: {kitsu_project}")',
         b"self.log.debug(f\"Collect kitsu project: {kitsu_project.get('name')} ({kitsu_project.get('id')})\")"),
        (b'self.log.debug(f"Collect kitsu: {kitsu_entity}")',
         b"self.log.debug(f\"Collect kitsu: {kitsu_entity.get('name')} ({kitsu_entity.get('id')})\")"),
        (b'self.log.debug(f"Collect kitsu task: {kitsu_task}")',
         b"self.log.debug(f\"Collect kitsu task: {kitsu_task.get('name')} ({kitsu_task.get('id')})\")")],
}


def patched_client(data):
    src = zipfile.ZipFile(io.BytesIO(data))
    stream = io.BytesIO()
    done = set()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as zf:
        for info in src.infolist():
            d = src.read(info.filename)
            if info.filename == "ayon_kitsu/__init__.py":
                d2 = d.replace(b"\r\n", b"\n")
                assert d2.count(INIT_OLD) == 1, "__init__ anchor not found"
                d = d2.replace(INIT_OLD, INIT_NEW)
            elif info.filename in SECRET_FIXES or info.filename in NONFATAL_FIXES:
                d = d.replace(b"\r\n", b"\n")
                for old, new in SECRET_FIXES.get(info.filename, []) + NONFATAL_FIXES.get(info.filename, []):
                    assert d.count(old) == 1, (info.filename, old)
                    d = d.replace(old, new)
                done.add(info.filename)
            elif info.filename == "ayon_kitsu/version.py":
                new = d.replace(f'"{OLD}"'.encode(), f'"{VERSION}"'.encode())
                assert new != d, "version.py not bumped"
                d = new
            zf.writestr(info.filename, d)
        assert done == set(SECRET_FIXES) | set(NONFATAL_FIXES), done
        zf.writestr("ayon_kitsu/_py39_compat.py", open(compat_py, "rb").read().replace(b"\r\n", b"\n"))
    return stream.getvalue()


os.makedirs(out_dir, exist_ok=True)
out_path = os.path.join(out_dir, f"kitsu-{VERSION}.zip")
src = zipfile.ZipFile(release_zip)
with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as dst:
    for info in src.infolist():
        data = src.read(info.filename)
        if info.filename == "package.py":
            new = data.replace(f'version = "{OLD}"'.encode(), f'version = "{VERSION}"'.encode())
            assert new != data, "package.py version not replaced"
            assert new.count(IMAGE_OLD) == 1, "service image line not found"
            data = new.replace(IMAGE_OLD, IMAGE_NEW)
        elif info.filename == "private/client.zip":
            data = patched_client(data)
        dst.writestr(info.filename, data)
print("written:", out_path, os.path.getsize(out_path), "bytes")
