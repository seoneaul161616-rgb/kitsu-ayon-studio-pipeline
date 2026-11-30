"""Concept tasks: make the FigJam work visible in AYON.

For every AYON Concept task paired with Kitsu (task data kitsuId) in the Kitsu-paired AYON projects:

1. Workfile row: when the CONCEPT board has a section named like the asset (folder label), the task gets one
   AYON workfile entity "<ASSET>_FigJam.url" (data host_name "figjam", figma_url). The Launcher lists it under
   Workfiles. It is greyed out on a PC until the .url file exists there; the Launcher 'FigJam' button writes it.
2. Concept versions: every Kitsu comment on that task with image previews becomes one version of the product
   "conceptMain" (product type "concept") on the asset: the images are uploaded as reviewables (AYON viewer), the
   first one is the version + task thumbnail; author = AYON user with the Kitsu person's email (else none).
   Versions remember their Kitsu comment id (data kitsuCommentId), so each comment is mirrored once.

Only creates; never deletes or edits anything it did not make. Kitsu = bot token (KITSU_HOST / KITSUTOKEN), Figma =
FIGMA_TOKEN (read-only REST), AYON = AYON_SERVER_URL + AYON_API_KEY. Prints one summary line when it did something.
Usage: python ayon_concept_sync.py [--dry-run] [--project NAME]
"""
import argparse
import os
import sys
import tempfile

BOARD_KEY = os.environ.get("FIGMA_BOARD_KEY", "")  # file key of your FigJam board (the part after /board/ in its URL)
BOARD_URL = f"https://www.figma.com/board/{BOARD_KEY}/CONCEPT"
PRODUCT_NAME = "conceptMain"
PRODUCT_TYPE = "concept"
WORKFILE_HOST = "figjam"
IMAGE_EXT = {"png", "jpg", "jpeg", "webp", "gif", "bmp", "tif", "tiff"}
CONTENT_TYPES = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp",
                 "gif": "image/gif", "bmp": "image/bmp", "tif": "image/tiff", "tiff": "image/tiff"}


def env(name, fallback=None):
    value = os.environ.get(name)
    if not value and os.name == "nt":
        import winreg
        for key_name in (name, fallback):
            if not key_name:
                continue
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
                    value = winreg.QueryValueEx(key, key_name)[0]
                    break
            except OSError:
                continue
    return (value or "").strip()


def created(call, id_key, **kwargs):
    """Create with our own id; a 409 'already exists' for that id = an earlier try of this same request got through
    (the HTTP client retries slow requests through a NAT hairpin)."""
    from ayon_api.utils import create_entity_id

    entity_id = create_entity_id()
    kwargs[id_key] = entity_id
    try:
        call(**kwargs)
    except Exception as exc:  # noqa: BLE001
        if "409" not in str(exc) or entity_id not in str(exc).replace("-", ""):
            raise
    return entity_id


def board_sections():
    import httpx

    response = httpx.get(f"https://api.figma.com/v1/files/{BOARD_KEY}", params={"depth": 2},
                         headers={"X-Figma-Token": env("FIGMA_TOKEN")}, timeout=60)
    response.raise_for_status()
    found = {}
    for page in response.json()["document"].get("children") or []:
        for node in page.get("children") or []:
            if node.get("type") == "SECTION":
                name = (node.get("name") or "").strip().lower()
                found[name] = f"{BOARD_URL}?node-id={node['id'].replace(':', '-')}"
    return found


class Sync:
    def __init__(self, dry_run):
        import ayon_api
        import gazu

        self.ayon = ayon_api
        self.gazu = gazu
        self.dry = dry_run
        self.done = []
        gazu.set_host(env("KITSU_HOST"))
        gazu.set_token(env("KITSUTOKEN"))
        if not os.environ.get("AYON_API_KEY"):
            os.environ["AYON_API_KEY"] = env("AYON_API_KEY")
        if not os.environ.get("AYON_SERVER_URL"):
            os.environ["AYON_SERVER_URL"] = env("AYON_SERVER_URL")
        self.users_by_email = {}
        for user in ayon_api.get_users(fields={"name", "attrib.email", "active"}):
            email = ((user.get("attrib") or {}).get("email") or "").strip().lower()
            if email and user.get("active", True):
                self.users_by_email[email] = user["name"]
        self.person_email = {}

    def log(self, text):
        self.done.append(text)

    # ------------------------------------------------------------------ projects
    def projects(self, only=None):
        names = []
        for project in self.ayon.get_projects(fields={"name", "data", "active"}):
            if only and project["name"] != only:
                continue
            if project.get("active", True) and (project.get("data") or {}).get("kitsuProjectId"):
                names.append(project["name"])
        return names

    def run(self, only=None):
        sections = board_sections()
        for project in self.projects(only):
            tasks = [t for t in self.ayon.get_tasks(project, task_types=["Concept"],
                                                    fields={"id", "name", "folderId", "data"})
                     if (t.get("data") or {}).get("kitsuId")]
            if not tasks:
                continue
            folders = {f["id"]: f for f in self.ayon.get_folders(
                project, folder_ids=list({t["folderId"] for t in tasks}), fields={"id", "name", "label", "path"})}
            for task in tasks:
                folder = folders.get(task["folderId"])
                if not folder:
                    continue
                label = folder.get("label") or folder["name"]
                try:
                    self.ensure_workfile(project, folder, task, label, sections.get(label.strip().lower()))
                    self.mirror_comments(project, folder, task, label)
                except Exception as exc:  # noqa: BLE001 - one task never stops the others
                    print(f"ayon-sync {project}/{label}: {type(exc).__name__}: {str(exc)[:200]}", file=sys.stderr)
        return self.done

    # ------------------------------------------------------------------ workfile row
    def ensure_workfile(self, project, folder, task, label, section_url):
        if not section_url:
            return
        rows = [w for w in self.ayon.get_workfiles_info(project, task_ids={task["id"]}, fields={"id", "path", "data"})
                if (w.get("data") or {}).get("host_name") == WORKFILE_HOST]
        if rows:
            row = rows[0]
            if (row.get("data") or {}).get("figma_url") != section_url and not self.dry:
                data = dict(row.get("data") or {})
                data["figma_url"] = section_url
                self.ayon.update_workfile_entity(project, row["id"], data=data)
                self.log(f"{project}/{label}: FigJam link updated")
            return
        path = f"{{root[work]}}/{project}{folder['path']}/work/{task['name']}/{label}_FigJam.url"
        if not self.dry:
            created(self.ayon.create_workfile_entity, "workfile_id", project_name=project, path=path,
                    task_id=task["id"], data={"host_name": WORKFILE_HOST, "figma_url": section_url,
                                              "version": 1, "comment": "FigJam concept board"})
        self.log(f"{project}/{label}: FigJam workfile row{' (dry)' if self.dry else ''}")

    # ------------------------------------------------------------------ concept versions
    def mirror_comments(self, project, folder, task, label):
        comments = self.gazu.client.fetch_all(f"tasks/{task['data']['kitsuId']}/comments") or []
        wanted = []
        for comment in sorted(comments, key=lambda c: c.get("created_at") or ""):
            previews = [p for p in (comment.get("previews") or [])
                        if isinstance(p, dict) and (p.get("extension") or "").lower() in IMAGE_EXT]
            if previews:
                wanted.append((comment, previews))
        if not wanted:
            return
        product = self.ayon.get_product_by_name(project, PRODUCT_NAME, folder["id"], fields={"id"})
        versions = []
        if product:
            versions = list(self.ayon.get_versions(project, product_ids=[product["id"]],
                                                   fields={"id", "version", "data"}))
        mirrored = {(v.get("data") or {}).get("kitsuCommentId") for v in versions}
        next_version = max([v["version"] for v in versions] or [0]) + 1
        for comment, previews in wanted:
            if comment["id"] in mirrored:
                continue
            if self.dry:
                self.log(f"{project}/{label}: v{next_version:03d} from Kitsu comment {comment['id'][:8]} (dry)")
                next_version += 1
                continue
            if not product:
                product_id = created(self.ayon.create_product, "product_id", project_name=project,
                                     name=PRODUCT_NAME, product_type=PRODUCT_TYPE, folder_id=folder["id"],
                                     data={"source": "studio-figma-sync"})
                product = {"id": product_id}
            self.create_version(project, task, product["id"], next_version, comment, previews)
            self.log(f"{project}/{label}: {PRODUCT_NAME} v{next_version:03d} ({len(previews)} image(s))")
            next_version += 1

    def author_for(self, comment):
        person_id = comment.get("person_id")
        if not person_id:
            return None
        if person_id not in self.person_email:
            try:
                self.person_email[person_id] = (self.gazu.person.get_person(person_id).get("email") or "").lower()
            except Exception:  # noqa: BLE001
                self.person_email[person_id] = ""
        return self.users_by_email.get(self.person_email[person_id])

    def create_version(self, project, task, product_id, number, comment, previews):
        text = (comment.get("text") or "").strip()
        data = {"kitsuCommentId": comment["id"], "kitsuPreviewIds": [p["id"] for p in previews],
                "source": "Kitsu concept comment"}
        version_id = created(self.ayon.create_version, "version_id", project_name=project, version=number,
                             product_id=product_id, task_id=task["id"], author=self.author_for(comment), data=data,
                             attrib={"comment": text[:1000]} if text else None)
        with tempfile.TemporaryDirectory(prefix="studio_concept_") as tmp:
            first = None
            for index, preview in enumerate(previews, 1):
                ext = (preview.get("extension") or "png").lower()
                path = os.path.join(tmp, f"{number:03d}_{index:02d}.{ext}")
                self.gazu.files.download_preview_file(preview, path)
                first = first or path
                try:
                    self.ayon.upload_reviewable(project, version_id, path,
                                                label=preview.get("original_name") or f"image {index}",
                                                content_type=CONTENT_TYPES.get(ext, "image/png"))
                except Exception as exc:  # noqa: BLE001 - the version + thumbnail still show
                    print(f"ayon-sync reviewable {project} v{number}: {type(exc).__name__}: {str(exc)[:160]}",
                          file=sys.stderr)
            if first:
                thumbnail_id = self.ayon.create_thumbnail(project, first)
                self.ayon.update_version(project, version_id, thumbnail_id=thumbnail_id)
                self.ayon.set_entity_thumbnail(project, "task", task["id"], first)
        return version_id


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--project")
    args = parser.parse_args()
    done = Sync(args.dry_run).run(args.project)
    if done:
        print("ayon: " + "; ".join(done))


if __name__ == "__main__":
    main()
