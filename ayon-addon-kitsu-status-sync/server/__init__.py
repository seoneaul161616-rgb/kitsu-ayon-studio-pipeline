"""Kitsu review status -> AYON version status, always on (runs inside the AYON server).

Kitsu is the master for reviews. When the Kitsu processor changes an AYON task status (entity.task.status_changed),
this addon reads that task's Kitsu comments and writes the status of the version under review onto the AYON version
(rules in logic.py). A full check of every Kitsu-paired task runs every
'reconcile_minutes' for changes no event reported (e.g. a resend while the task status stayed the same).

Kitsu is also the master for the schedule. Every 'date_sync_minutes' the planned dates of each Kitsu task (its own
start / due date, else the bar of its task type in the Kitsu production schedule) are copied to the AYON task's
Start date / End date (the stock Kitsu processor does not sync dates). One way only; a date is never cleared.
In the same run the Kitsu task assignees are mirrored onto the AYON task assignees. The stock processor maps a
Kitsu person to an AYON user called 'first.last', but our AYON users come from Keycloak (email part before '@'),
so here a person is matched by the AYON user's email, then by the email local part.

Kitsu is also the master for permissions. Every 'permission_sync_minutes' each Kitsu person is matched
to an AYON user (email, else email local part) and the AYON user is made to match: Kitsu role -> admin / manager /
supervisor / artist / freelancer access group on the Kitsu productions the person is in; Kitsu departments -> AYON
project teams of the same name (logic.plan_permissions). Bots, AYON service users and inactive people are left alone;
only Kitsu-paired projects and department-named teams are touched. Accounts are never created or deleted.

Pairing watch: the stock Kitsu processor reads the Kitsu<->AYON pairing list only at start-up and drops
live Kitsu events (asset:new, task:new, task:update ...) of projects paired later (they get new Kitsu
assets only through full syncs). Every 2 minutes this addon compares the paired projects with the last check and,
when a new pair appears, restarts the Kitsu processor service (stop, wait, start); the restart also full-syncs.

Task catch-up: Kitsu (its web UI) makes an asset's tasks right after the asset.
The processor pushes those task:new events before the AYON folder exists, AYON refuses them and they are lost (the
folder arrives, its tasks never). When a Kitsu-paired AYON folder is created, this addon waits 20 s, compares the
Kitsu tasks of that asset with the AYON tasks and, if some are missing, requests a Kitsu full sync of the project
(same request as the Kitsu addon's Sync button; at most one per project per minute).

Figma concept links (figma_concept.py): a Kitsu comment on a Concept task that holds a FigJam / Figma
section link gets that section rendered (Figma REST API, token in an AYON secret) and attached as the comment's
preview; the task data gets 'figma_url'. Checked every 'figma_poll_seconds' through each production's Kitsu news feed.

Active only while the addon is in the PRODUCTION bundle. Never creates or deletes tasks, folders or versions; on tasks it only writes dates and assignees.
Never logs Kitsu credentials or tokens.
"""
import asyncio
import hashlib
import json
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from ayon_server.addons import BaseServerAddon
from ayon_server.api.dependencies import CurrentUser
from ayon_server.exceptions import ForbiddenException
from ayon_server.entities import ProjectEntity, TaskEntity, UserEntity, VersionEntity
from ayon_server.events import EventModel, EventStream, dispatch_event, update_event
from ayon_server.lib.postgres import Postgres
from ayon_server.logging import logger
from ayon_server.secrets import Secrets

from .figma_concept import (auto_scan as figma_auto_scan, board_key as figma_board_key,
                            find_section as figma_find_section, scan_project as figma_scan_project, since_hours)
from .logic import (ayon_status_name, ayon_user_for_person, assignee_change, assignees_by_kitsu_task,
                    date_changes, dates_by_kitsu_task, describe_permission, plan_permissions,
                    fallback_status, schedule_task_changes, version_statuses)
from .settings import KitsuStatusSyncSettings

LOG = "[kitsu_status_sync]"


class KitsuClient:
    def __init__(self, server: str, email: str, password: str):
        self.base = server.rstrip("/")
        if self.base.endswith("/api"):
            self.base = self.base[:-4]
        self._email = email
        self._password = password
        self._token = None

    async def _login(self, client):
        response = await client.post(
            f"{self.base}/api/auth/login",
            data={"email": self._email, "password": self._password},
        )
        self._token = (response.json() or {}).get("access_token") if response.status_code == 200 else None
        if not self._token:
            raise RuntimeError(f"Kitsu login failed (HTTP {response.status_code})")

    async def request(self, method: str, endpoint: str, **kwargs: Any) -> Any:
        async with httpx.AsyncClient(timeout=120) as client:
            if not self._token:
                await self._login(client)
            for attempt in (1, 2):
                response = await client.request(
                    method,
                    f"{self.base}/api/{endpoint}",
                    headers={"Authorization": f"Bearer {self._token}"},
                    **kwargs,
                )
                if response.status_code == 401 and attempt == 1:
                    await self._login(client)
                    continue
                response.raise_for_status()
                return response.json() if response.content else None

    async def get(self, endpoint: str) -> Any:
        return await self.request("GET", endpoint)

    async def post(self, endpoint: str, data: dict) -> Any:
        return await self.request("POST", endpoint, json=data)

    async def put(self, endpoint: str, data: dict) -> Any:
        return await self.request("PUT", endpoint, json=data)

    async def upload(self, endpoint: str, filename: str, content: bytes) -> Any:
        return await self.request("POST", endpoint, files={"file": (filename, content, "image/png")})


class KitsuStatusSyncAddon(BaseServerAddon):
    settings_model = KitsuStatusSyncSettings

    active: bool = False
    event_token: Any = None
    loop_task: asyncio.Task | None = None
    date_task: asyncio.Task | None = None
    perm_task: asyncio.Task | None = None
    pair_task: asyncio.Task | None = None
    figma_task: asyncio.Task | None = None
    asset_task: asyncio.Task | None = None
    kitsu: KitsuClient | None = None
    kitsu_key: tuple | None = None
    lock: asyncio.Lock | None = None

    def initialize(self) -> None:
        self.recent = []
        EventStream.subscribe("bundle.updated", self.on_bundle_updated, all_nodes=True)
        self.add_endpoint("/status", self.get_status, method="GET")
        self.add_endpoint("/figma-section", self.get_figma_section, method="GET")

    def note(self, message: str) -> None:
        """Remember the last 50 messages for GET /status (and log them)."""
        logger.info(f"{LOG} {message}")
        self.recent = (self.recent + [f"{datetime.now().isoformat(timespec='seconds')} {message}"])[-50:]

    async def get_status(self, user: CurrentUser) -> dict[str, Any]:
        if not user.is_admin:
            raise ForbiddenException("Admins only")
        return {"active": self.active, "recent": self.recent}

    async def get_figma_section(self, user: CurrentUser, asset: str) -> dict[str, Any]:
        """Launcher 'FigJam' button (any logged-in user): link to the concept board section named like the asset.
        The Figma token stays here; the client only gets the link."""
        settings = await self.get_studio_settings()
        token = await Secrets.get(settings.figma_token_secret) if settings.figma_token_secret else None
        if not token:
            return {"found": False, "url": settings.figma_board_url.split("?")[0], "error": "no figma token"}
        try:
            return await figma_find_section(token.strip(), settings.figma_board_url, asset,
                                            settings.figma_template_section)
        except Exception as exc:  # noqa: BLE001 - the button still opens the board
            self.note(f"WARNING figma-section {asset}: {type(exc).__name__}: {str(exc)[:160]}")
            return {"found": False, "url": settings.figma_board_url.split("?")[0], "error": type(exc).__name__}

    async def setup(self) -> None:
        await self.refresh_state()

    async def on_bundle_updated(self, *args: Any, **kwargs: Any) -> None:
        await self.refresh_state()

    async def refresh_state(self) -> None:
        try:
            active = bool(await self.is_production())
        except Exception:  # noqa: BLE001
            active = False
        self.active = active
        if active and self.event_token is None:
            self.lock = asyncio.Lock()
            # The Kitsu processor writes task status with a plain update -> "entity.task.updated"
            self.event_token = [
                EventStream.subscribe("entity.task.updated", self.on_task_status),
                EventStream.subscribe("entity.task.status_changed", self.on_task_status),
                EventStream.subscribe("entity.folder.created", self.on_folder_created),
                EventStream.subscribe("auth.login", self.on_login),
            ]
            self.loop_task = asyncio.create_task(self.reconcile_loop())
            self.date_task = asyncio.create_task(self.date_loop())
            self.perm_task = asyncio.create_task(self.permission_loop())
            self.pair_task = asyncio.create_task(self.pairing_loop())
            self.figma_task = asyncio.create_task(self.figma_loop())
            self.asset_task = asyncio.create_task(self.asset_column_loop())
            self.note("active (production bundle)")
        elif not active and self.event_token is not None:
            for token in self.event_token:
                EventStream.unsubscribe(token)
            self.event_token = None
            if self.loop_task is not None:
                self.loop_task.cancel()
                self.loop_task = None
            if self.date_task is not None:
                self.date_task.cancel()
                self.date_task = None
            if self.perm_task is not None:
                self.perm_task.cancel()
                self.perm_task = None
            if self.pair_task is not None:
                self.pair_task.cancel()
                self.pair_task = None
            if self.figma_task is not None:
                self.figma_task.cancel()
                self.figma_task = None
            if self.asset_task is not None:
                self.asset_task.cancel()
                self.asset_task = None
            self.note("inactive (not in the production bundle)")

    # ---------------------------------------------------------------- helpers
    async def get_client(self, settings) -> KitsuClient | None:
        if not settings.enabled or not settings.kitsu_server:
            return None
        email = await Secrets.get(settings.login_email_secret) if settings.login_email_secret else None
        password = await Secrets.get(settings.login_password_secret) if settings.login_password_secret else None
        if not email or not password:
            self.note("WARNING Kitsu login secrets are not set in the addon settings")
            return None
        key = (settings.kitsu_server, email, hash(password))
        if self.kitsu is None or self.kitsu_key != key:
            self.kitsu = KitsuClient(settings.kitsu_server, email, password)
            self.kitsu_key = key
        return self.kitsu

    async def sync_task(self, project_name: str, task_id: str, folder_id: str, kitsu_id: str,
                        client: KitsuClient, status_short: dict, project_statuses: list,
                        task_status: str | None = None) -> int:
        comments = await client.get(f"data/tasks/{kitsu_id}/comments")
        changed = 0
        # re-read the task status NOW: the full check lists all tasks first and takes minutes, so a passed-in value
        # can be stale (0.4.1 wrote an old "Review" over just-approved versions)
        async with Postgres.transaction():
            await Postgres.set_project_schema(project_name)
            fresh = await Postgres.fetch("SELECT status FROM tasks WHERE id = $1", task_id)
        task_status = fresh[0]["status"] if fresh else None
        settings = await self.get_studio_settings()
        review_shorts = set(settings.version_review_statuses or []) or None
        target = fallback_status(comments, task_status, project_statuses)
        if target:  # no publish note on this Kitsu task: latest version of each product follows the task status
            async with Postgres.transaction():
                await Postgres.set_project_schema(project_name)
                rows = await Postgres.fetch(
                    """
                    SELECT DISTINCT ON (v.product_id) v.id, v.status, v.version, p.name AS product
                    FROM versions v JOIN products p ON p.id = v.product_id
                    WHERE v.task_id = $1 AND v.version > 0
                    ORDER BY v.product_id, v.version DESC
                    """,
                    task_id,
                )
            for row in rows:
                if row["status"] == target:
                    continue
                version = await VersionEntity.load(project_name, row["id"])
                old = version.status
                version.status = target
                await version.save()
                changed += 1
                self.note(f"{project_name} {row['product']} v{row['version']:03d}: {old} -> {target} (task status, no note)")
            return changed
        for (product_name, version_number), short in version_statuses(comments, status_short, review_shorts).items():
            target = ayon_status_name(short, project_statuses)
            if not target:
                continue
            async with Postgres.transaction():
                await Postgres.set_project_schema(project_name)
                rows = await Postgres.fetch(
                    """
                    SELECT v.id, v.status FROM versions v JOIN products p ON p.id = v.product_id
                    WHERE p.folder_id = $1 AND p.name = $2 AND v.version = $3
                    """,
                    folder_id, product_name, version_number,
                )
            for row in rows:
                if row["status"] == target:
                    continue
                version = await VersionEntity.load(project_name, row["id"])
                old = version.status
                version.status = target
                await version.save()
                changed += 1
                self.note(f"{project_name} {product_name} v{version_number:03d}: {old} -> {target}")
        return changed

    async def lookups(self, project_name: str, client: KitsuClient):
        statuses = await client.get("data/task-status")
        status_short = {s["id"]: s.get("short_name", "") for s in statuses}
        project = await ProjectEntity.load(project_name)
        return status_short, list(project.statuses or [])

    # ----------------------------------------------------------------- events
    async def on_task_status(self, event: EventModel) -> None:
        if not self.active or not event.project:
            return
        task_id = (event.summary or {}).get("entityId")
        if task_id:
            asyncio.create_task(self.handle_task(event.project, task_id))

    async def handle_task(self, project_name: str, task_id: str) -> None:
        try:
            await asyncio.sleep(2)  # let the processor finish its write
            settings = await self.get_studio_settings()
            client = await self.get_client(settings)
            if client is None:
                return
            task = await TaskEntity.load(project_name, task_id)
            kitsu_id = (task.data or {}).get("kitsuId")
            if not kitsu_id:
                return
            status_short, project_statuses = await self.lookups(project_name, client)
            async with self.lock:
                await self.sync_task(project_name, task_id, task.folder_id, kitsu_id,
                                     client, status_short, project_statuses, task.status)
        except Exception as exc:  # noqa: BLE001 - never break the event stream
            self.note(f"WARNING task {task_id} in {project_name}: {type(exc).__name__}: {str(exc)[:200]}")

    # -------------------------------------------------------------- full check
    async def reconcile_loop(self) -> None:
        await asyncio.sleep(60)
        while True:
            minutes = 30
            try:
                settings = await self.get_studio_settings()
                minutes = settings.reconcile_minutes
                if minutes > 0:
                    await self.reconcile_all(settings)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                self.note(f"WARNING full check failed: {type(exc).__name__}: {str(exc)[:200]}")
            await asyncio.sleep(max(minutes, 5) * 60)

    async def reconcile_all(self, settings) -> int:
        client = await self.get_client(settings)
        if client is None:
            return 0
        projects = [r["name"] for r in await Postgres.fetch("SELECT name FROM public.projects WHERE active")]
        total = 0
        for project_name in projects:
            async with Postgres.transaction():
                await Postgres.set_project_schema(project_name)
                tasks = await Postgres.fetch(
                    "SELECT id, folder_id, status, data->>'kitsuId' AS kitsu_id FROM tasks WHERE data ? 'kitsuId'"
                )
            if not tasks:
                continue
            status_short, project_statuses = await self.lookups(project_name, client)
            for row in tasks:
                try:
                    async with self.lock:
                        total += await self.sync_task(project_name, row["id"], row["folder_id"], row["kitsu_id"],
                                                      client, status_short, project_statuses, row["status"])
                except Exception as exc:  # noqa: BLE001
                    self.note(f"WARNING {project_name} task {row['id']}: {type(exc).__name__}: {str(exc)[:120]}")
        self.note(f"full check done: {total} version status change(s)")
        return total

    # ------------------------------------------------------------ schedule dates
    async def date_loop(self) -> None:
        await asyncio.sleep(90)
        while True:
            minutes = 5
            try:
                settings = await self.get_studio_settings()
                minutes = settings.date_sync_minutes
                if minutes > 0:
                    await self.sync_all_dates(settings)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                self.note(f"WARNING date sync failed: {type(exc).__name__}: {str(exc)[:200]}")
            await asyncio.sleep(max(minutes, 1) * 60)

    async def sync_all_dates(self, settings) -> int:
        client = await self.get_client(settings)
        if client is None:
            return 0
        projects = [r["name"] for r in await Postgres.fetch("SELECT name FROM public.projects WHERE active")]
        people = None
        if settings.assignee_sync:
            persons = await client.get("data/persons")
            rows = await Postgres.fetch("SELECT name, attrib->>'email' AS email FROM public.users WHERE active")
            users_by_email = {(r["email"] or "").strip().lower(): r["name"] for r in rows if r["email"]}
            people = (persons, users_by_email, {r["name"] for r in rows})
        total = 0
        for project_name in projects:
            try:
                total += await self.sync_project_dates(project_name, client, settings.date_fallback_task_type, people)
            except Exception as exc:  # noqa: BLE001
                self.note(f"WARNING dates / assignees of {project_name}: {type(exc).__name__}: {str(exc)[:160]}")
        return total

    async def sync_project_dates(self, project_name: str, client: KitsuClient, fallback: bool,
                                 people: tuple | None = None) -> int:
        project = await ProjectEntity.load(project_name)
        kitsu_project_id = (project.data or {}).get("kitsuProjectId")
        if not kitsu_project_id:
            return 0
        kitsu_tasks = await client.get(f"data/tasks?project_id={kitsu_project_id}")
        type_items = []
        if fallback:
            type_items = await client.get(f"data/projects/{kitsu_project_id}/schedule-items/task-types")
        wanted = dates_by_kitsu_task(kitsu_tasks, type_items, fallback)
        if people is not None:
            # Zou's plain task list returns assignees: null for every task; the project route with relations=true
            # carries them (0.6.4 read null as "nobody" and cleared the AYON assignees)
            assignee_tasks = await client.get(f"data/projects/{kitsu_project_id}/tasks?relations=true")
            await self.sync_project_assignees(project_name, assignee_tasks, *people)
        if not wanted:
            return 0
        async with Postgres.transaction():
            await Postgres.set_project_schema(project_name)
            rows = await Postgres.fetch(
                """
                SELECT id, data->>'kitsuId' AS kitsu_id,
                       attrib->>'startDate' AS start_date, attrib->>'endDate' AS end_date
                FROM tasks WHERE data ? 'kitsuId'
                """
            )
        changed = 0
        for row in rows:
            dates = wanted.get(row["kitsu_id"])
            if not dates:
                continue
            changes = date_changes(dates, row["start_date"], row["end_date"])
            if not changes:
                continue
            async with self.lock:
                task = await TaskEntity.load(project_name, row["id"])
                for key, day in changes.items():
                    # save() writes only keys in own_attrib; a date inherited from the folder is not there, so a
                    # bare setattr was silently dropped (0.6.3 live: "copied to 27 task(s)", nothing stored)
                    if key not in task.own_attrib:
                        task.own_attrib.append(key)
                    setattr(task.attrib, key, datetime.fromisoformat(day).replace(tzinfo=timezone.utc))
                await task.save()
            changed += 1
        if changed:
            self.note(f"{project_name}: schedule dates copied to {changed} task(s)")
        return changed

    # ---------------------------------------------------------------- Added / Start / Due columns
    async def asset_column_loop(self) -> None:
        """Every 2 minutes, independent of the (off) date sync: Added / Start / Due on Kitsu assets."""
        await asyncio.sleep(50)
        while True:
            try:
                settings = await self.get_studio_settings()
                client = await self.get_client(settings) if settings.asset_columns_enabled else None
                if client is not None:
                    rows = await Postgres.fetch("SELECT name, data->>'kitsuProjectId' AS kpid FROM public.projects "
                                                "WHERE active AND data ? 'kitsuProjectId'")
                    for row in rows:
                        try:
                            tasks = await client.get(f"data/tasks?project_id={row['kpid']}")
                            await self.asset_metadata(row["name"], client, row["kpid"], tasks)
                        except Exception as exc:  # noqa: BLE001
                            self.note(f"WARNING Added / Start / Due of {row['name']}: "
                                      f"{type(exc).__name__}: {str(exc)[:160]}")
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                self.note(f"WARNING asset column loop: {type(exc).__name__}: {str(exc)[:200]}")
            await asyncio.sleep(120)

    ASSET_COLUMNS = (("added", "Added"), ("start", "Start"), ("due", "Due"))

    async def asset_metadata(self, project_name: str, client: KitsuClient, kitsu_project_id: str,
                             kitsu_tasks: list) -> int:
        """Asset metadata columns :
        - "Added": Kitsu cannot sort assets by creation date; KST 'YYYY-MM-DD HH:MM' (sorts as text) on every asset.
        - "Start" / "Due": typed in the Create Assets dialog (or the asset list), e.g. 12-01 / 2026-12-10; copied to
          the asset's Kitsu tasks (start / due date) when a task date is empty or still holds the value applied last
          time, so per-task edits are kept. The date loop then copies the task dates to AYON.
        Returns the number of Kitsu task dates changed."""
        descs = await client.get(f"data/projects/{kitsu_project_id}/metadata-descriptors")
        have = {d.get("field_name") for d in descs if d.get("entity_type") == "Asset"}
        for field, label in self.ASSET_COLUMNS:
            if field not in have:
                await client.post(f"data/projects/{kitsu_project_id}/metadata-descriptors",
                                  {"entity_type": "Asset", "name": label, "choices": [], "for_client": False})
        tasks_by_entity: dict[str, list] = {}
        for task in kitsu_tasks:
            tasks_by_entity.setdefault(task.get("entity_id"), []).append(task)
        today = (datetime.now(timezone.utc) + timedelta(hours=9)).date()
        stamped = task_changes = 0
        for asset in await client.get(f"data/projects/{kitsu_project_id}/assets"):
            data = dict(asset.get("data") or {})
            dirty = False
            if not data.get("added") and asset.get("created_at"):
                data["added"] = (datetime.fromisoformat(asset["created_at"][:19]) + timedelta(hours=9)).strftime(
                    "%Y-%m-%d %H:%M")
                stamped += 1
                dirty = True
            changes, signature = schedule_task_changes(data, tasks_by_entity.get(asset["id"], []), today)
            for task_id, change in changes.items():
                await client.put(f"data/tasks/{task_id}", change)
                task_changes += 1
            if signature and signature != data.get("schedule_applied"):
                data["schedule_applied"] = signature
                dirty = True
            if dirty:
                await client.put(f"data/entities/{asset['id']}", {"data": data})
        if stamped:
            self.note(f"{project_name}: Added date written on {stamped} new Kitsu asset(s)")
        if task_changes:
            self.note(f"{project_name}: asset Start / Due copied to {task_changes} Kitsu task(s)")
        return task_changes

    # ---------------------------------------------------------------- assignees
    async def sync_project_assignees(self, project_name: str, kitsu_tasks: list, persons: list,
                                     users_by_email: dict, user_names: set) -> int:
        wanted, unmatched = assignees_by_kitsu_task(kitsu_tasks, persons, users_by_email, user_names)
        if unmatched:
            names = sorted(p.get("full_name") or p.get("email") or p["id"] for p in persons if p["id"] in unmatched)
            key = (project_name, tuple(names))
            if getattr(self, "_last_unmatched", None) != key:   # say it once, not every run
                self._last_unmatched = key
                self.note(f"WARNING {project_name}: Kitsu assignees without an AYON user: {', '.join(names)}")
        async with Postgres.transaction():
            await Postgres.set_project_schema(project_name)
            rows = await Postgres.fetch("SELECT id, data->>'kitsuId' AS kitsu_id, assignees FROM tasks WHERE data ? 'kitsuId'")
        changed = 0
        for row in rows:
            if row["kitsu_id"] not in wanted:
                continue
            new = assignee_change(wanted[row["kitsu_id"]], row["assignees"])
            if new is None:
                continue
            async with self.lock:
                task = await TaskEntity.load(project_name, row["id"])
                old = list(task.assignees or [])
                task.assignees = new
                await task.save()
            changed += 1
            self.note(f"{project_name} task {task.name} ({row['id'][:8]}): assignees {old} -> {new}")
        return changed

    # -------------------------------------------------------------- permissions
    # ------------------------------------------------------------ task catch-up
    async def on_folder_created(self, event: EventModel) -> None:
        folder_id = (event.summary or {}).get("entityId")
        if event.project and folder_id:
            asyncio.create_task(self.catch_up_tasks(event.project, folder_id))

    async def catch_up_tasks(self, project_name: str, folder_id: str) -> None:
        try:
            await asyncio.sleep(20)
            schema = f"project_{project_name.lower()}"
            rows = await Postgres.fetch(f"SELECT data->>'kitsuId' AS kid FROM {schema}.folders WHERE id = $1",
                                        folder_id)
            kid = rows[0]["kid"] if rows else None
            if not kid:
                return
            pair = await Postgres.fetch("SELECT data->>'kitsuProjectId' AS kpid FROM public.projects WHERE name = $1",
                                        project_name)
            kitsu_project_id = pair[0]["kpid"] if pair else None
            if not kitsu_project_id:
                return
            settings = await self.get_studio_settings()
            client = await self.get_client(settings)
            if client is None:
                return
            try:
                kitsu_tasks = await client.get(f"data/assets/{kid}/tasks")
            except Exception:  # noqa: BLE001 - not an asset (episode / sequence / shot): use the generic route
                kitsu_tasks = await client.get(f"data/tasks?entity_id={kid}")
            ayon_rows = await Postgres.fetch(f"SELECT data->>'kitsuId' AS kid FROM {schema}.tasks WHERE folder_id = $1",
                                             folder_id)
            missing = {t["id"] for t in kitsu_tasks} - {r["kid"] for r in ayon_rows}
            if missing:
                await self.request_kitsu_sync(project_name, kitsu_project_id,
                                              f"{len(missing)} Kitsu task(s) of a new folder missing in AYON")
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            self.note(f"WARNING task catch-up failed: {type(exc).__name__}: {str(exc)[:200]}")

    async def request_kitsu_sync(self, project_name: str, kitsu_project_id: str, reason: str) -> None:
        last = getattr(self, "_last_sync_request", {})
        if time.monotonic() - last.get(project_name, -999) < 60:
            return
        self._last_sync_request = {**last, project_name: time.monotonic()}
        digest = hashlib.sha256(f"kitsu_sync_{project_name}_{kitsu_project_id}".encode("utf-8")).hexdigest()
        rows = await Postgres.fetch("SELECT id FROM events WHERE hash = $1", digest)
        if rows:   # same as the Kitsu addon's sync_request: re-arm its existing sync event
            await update_event(rows[0][0], description="Sync request from Kitsu", project=project_name)
            await Postgres.execute(
                "UPDATE events SET updated_at = NOW(), status = 'restarted', retries = 0 "
                "WHERE topic = 'kitsu.sync' AND depends_on = $1", rows[0][0])
        else:
            await dispatch_event("kitsu.sync_request", hash=digest, description="Sync request from Kitsu",
                                 project=project_name, summary={"kitsuProjectId": kitsu_project_id})
        self.note(f"Kitsu full sync requested for {project_name}: {reason}")

    # ------------------------------------------------------- Figma concept links
    async def figma_loop(self) -> None:
        await asyncio.sleep(40)
        done: set = set()
        failures: dict = {}
        since = None
        while True:
            seconds = 60
            try:
                settings = await self.get_studio_settings()
                seconds = settings.figma_poll_seconds
                if since is None:
                    since = since_hours(settings.figma_max_age_hours)
                if settings.figma_enabled and seconds > 0:
                    await self.scan_figma(settings, since, done, failures)
                if len(done) > 5000:
                    done.clear()
                    since = since_hours(1)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                self.note(f"WARNING figma scan failed: {type(exc).__name__}: {str(exc)[:200]}")
            await asyncio.sleep(max(seconds, 20))

    async def scan_figma(self, settings, since, done: set, failures: dict) -> int:
        client = await self.get_client(settings)
        if client is None:
            return 0
        token = await Secrets.get(settings.figma_token_secret) if settings.figma_token_secret else None
        if not token:
            if not getattr(self, "_figma_token_warned", False):
                self._figma_token_warned = True
                self.note(f"WARNING figma: AYON secret '{settings.figma_token_secret}' is empty - Figma links skipped")
            return 0
        self._figma_token_warned = False
        wanted = {name.strip().lower() for name in settings.figma_task_types if name.strip()}
        type_ids = {t["id"] for t in await client.get("data/task-types") if (t.get("name") or "").lower() in wanted}
        if not type_ids:
            return 0
        rows = await Postgres.fetch(
            "SELECT name, data->>'kitsuProjectId' AS kid FROM public.projects "
            "WHERE active AND coalesce(data->>'kitsuProjectId', '') <> ''")
        total = 0
        for row in rows:
            try:
                total += await figma_scan_project(client, token.strip(), row["kid"], type_ids, since,
                                                  settings.figma_scale, done, self.note, row["name"], failures)
            except Exception as exc:  # noqa: BLE001
                self.note(f"WARNING figma: {row['name']}: {type(exc).__name__}: {str(exc)[:160]}")
        if settings.figma_auto_enabled and figma_board_key(settings.figma_board_url):
            if not hasattr(self, "figma_auto_pending"):
                self.figma_auto_pending, self.figma_auto_state = {}, {}
            try:
                total += await figma_auto_scan(
                    client, token.strip(), settings.figma_board_url,
                    [{"kid": r["kid"], "name": r["name"]} for r in rows], type_ids, settings.figma_auto_quiet_minutes,
                    settings.figma_auto_status, settings.figma_scale, self.figma_auto_pending, self.figma_auto_state,
                    self.note)
            except Exception as exc:  # noqa: BLE001 - Figma / Kitsu hiccup: next run tries again
                self.note(f"WARNING figma auto: {type(exc).__name__}: {str(exc)[:160]}")
        return total

    # ----------------------------------------------------------- pairing watch
    async def paired_projects(self) -> set:
        rows = await Postgres.fetch(
            "SELECT name FROM public.projects WHERE active AND coalesce(data->>'kitsuProjectId', '') <> ''")
        return {r["name"] for r in rows}

    async def pairing_loop(self) -> None:
        await asyncio.sleep(30)
        known = None
        while True:
            try:
                paired = await self.paired_projects()
                if known is not None and paired - known:
                    settings = await self.get_studio_settings()
                    new = ", ".join(sorted(paired - known))
                    if settings.restart_processor_on_new_pairing:
                        self.note(f"new Kitsu pairing: {new} -> restarting the Kitsu processor")
                        await self.restart_kitsu_processor()
                    else:
                        self.note(f"new Kitsu pairing: {new} (processor restart is off - live sync will miss it)")
                known = paired
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                self.note(f"WARNING pairing watch failed: {type(exc).__name__}: {str(exc)[:200]}")
            await asyncio.sleep(120)

    async def restart_kitsu_processor(self) -> None:
        rows = await Postgres.fetch(
            "SELECT name FROM public.services WHERE addon_name = 'kitsu' AND service = 'processor'")
        for row in rows:
            name = row["name"]
            await Postgres.execute("UPDATE public.services SET should_run = FALSE WHERE name = $1", name)
            for _ in range(36):
                await asyncio.sleep(5)
                state = await Postgres.fetch("SELECT is_running FROM public.services WHERE name = $1", name)
                if not state or not state[0]["is_running"]:
                    break
            await Postgres.execute("UPDATE public.services SET should_run = TRUE WHERE name = $1", name)
            self.note(f"Kitsu processor service '{name}' restarted")
        if not rows:
            self.note("WARNING no Kitsu processor service found to restart")

    async def permission_loop(self) -> None:
        await asyncio.sleep(45)
        while True:
            minutes = 3
            try:
                settings = await self.get_studio_settings()
                minutes = settings.permission_sync_minutes
                if minutes > 0:
                    await self.sync_permissions(settings)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                self.note(f"WARNING permission sync failed: {type(exc).__name__}: {str(exc)[:200]}")
            await asyncio.sleep(max(minutes, 1) * 60)

    async def on_login(self, event: EventModel) -> None:
        """An SSO (e.g. Keycloak) login can rewrite the AYON level (admins come back as 'user'): re-apply the Kitsu
        permissions a few seconds after any login instead of waiting up to permission_sync_minutes (0.7.2)."""
        asyncio.create_task(self.sync_after_login(event.user or "?"))

    async def sync_after_login(self, name: str) -> None:
        await asyncio.sleep(3)  # let the login finish writing the user first
        try:
            settings = await self.get_studio_settings()
            if settings.permission_sync_minutes > 0:
                done = await self.sync_permissions(settings)
                if done:
                    self.note(f"permissions re-applied right after {name} logged in ({done} change(s))")
        except Exception as exc:  # noqa: BLE001
            self.note(f"WARNING permission sync after login failed: {type(exc).__name__}: {str(exc)[:200]}")

    async def sync_permissions(self, settings) -> int:
        client = await self.get_client(settings)
        if client is None:
            return 0
        persons = await client.get("data/persons?relations=true")
        dept_names = {d["id"]: d["name"] for d in await client.get("data/departments")}
        teams_by_kid = {p["id"]: p.get("team") or [] for p in await client.get("data/projects/open")}
        rows = await Postgres.fetch("SELECT name, data->>'kitsuProjectId' AS kid FROM public.projects WHERE active")
        paired = {r["name"]: teams_by_kid[r["kid"]] for r in rows if r["kid"] in teams_by_kid}
        teams = {}
        for project_name in paired:
            project = await ProjectEntity.load(project_name)
            teams[project_name] = {t["name"]: {m["name"]: bool(m.get("leader")) for m in t.get("members") or []}
                                   for t in (project.data or {}).get("teams") or []}
        user_rows = await Postgres.fetch("SELECT name, attrib->>'email' AS email, data FROM public.users WHERE active")
        by_email, user_data = {}, {}
        for row in user_rows:
            data = row["data"]
            user_data[row["name"]] = json.loads(data) if isinstance(data, str) else (data or {})
            if row["email"]:
                by_email[row["email"].strip().lower()] = row["name"]
        apply = settings.permission_sync_apply
        done = 0
        for person in persons:
            name = ayon_user_for_person(person, by_email, set(user_data))
            if not name:
                continue
            data = user_data[name]
            user = {"name": name, "isAdmin": data.get("isAdmin"), "isManager": data.get("isManager"),
                    "isService": data.get("isService"), "accessGroups": data.get("accessGroups")}
            changes = plan_permissions(person, user, paired, dept_names, teams)
            real = [c for c in changes if c[0] != "note"]
            for change in changes:
                if change[0] == "note":
                    key = (name, change[1])
                    seen = getattr(self, "_perm_notes", set())
                    if key not in seen:
                        self._perm_notes = seen | {key}
                        self.note(f"permissions: {describe_permission(name, change)}")
            if not real:
                continue
            if not apply:
                for change in real:
                    self.note(f"permissions (report only): would set {describe_permission(name, change)}")
                continue
            async with self.lock:
                await self.apply_permissions(name, real, teams)
            for change in real:
                self.note(f"permissions: {describe_permission(name, change)}")
            done += len(real)
        return done

    async def apply_permissions(self, name: str, changes: list, teams: dict) -> None:
        user_changes = [c for c in changes if c[0] in ("level", "access")]
        if user_changes:
            user = await UserEntity.load(name)
            for change in user_changes:
                if change[0] == "level":
                    user.data["isAdmin"] = change[1] == "admin"
                    user.data["isManager"] = change[1] == "manager"
                else:
                    groups = dict(user.data.get("accessGroups") or {})
                    if change[2]:
                        groups[change[1]] = list(change[2])
                    else:
                        groups.pop(change[1], None)
                    user.data["accessGroups"] = groups
            await user.save()
        by_project = {}
        for change in changes:
            if change[0] in ("team+", "team-"):
                by_project.setdefault(change[1], []).append(change)
        for project_name, project_changes in by_project.items():
            project = await ProjectEntity.load(project_name)
            team_list = list((project.data or {}).get("teams") or [])
            for change in project_changes:
                team = next((t for t in team_list if t.get("name") == change[2]), None)
                if change[0] == "team+":
                    if team is None:
                        team = {"name": change[2], "members": []}
                        team_list.append(team)
                    members = [m for m in team.get("members") or [] if m.get("name") != name]
                    members.append({"name": name, "leader": bool(change[3]), "roles": []})
                    team["members"] = members
                elif team is not None:
                    team["members"] = [m for m in team.get("members") or [] if m.get("name") != name]
            project.data["teams"] = team_list
            await project.save()
            teams[project_name] = {t["name"]: {m["name"]: bool(m.get("leader")) for m in t.get("members") or []}
                                   for t in team_list}
