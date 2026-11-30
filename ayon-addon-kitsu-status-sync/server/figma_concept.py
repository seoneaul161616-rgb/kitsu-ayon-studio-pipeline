"""Figma / FigJam concept link -> Kitsu preview .

Artist flow: in Kitsu, on a Concept task, post a comment with a link to a FigJam / Figma section or frame
(right-click it -> "Copy link to selection"; the link carries ?node-id=...). This module finds such comments in the
Kitsu news feed, renders the linked node as a PNG with the Figma REST API and attaches it to THAT comment as a
preview, and stores the link in the task data ("figma_url") so the task always points at the live board.

The Figma token lives only in an AYON secret on the server; artists need no Figma token or install.

Kept free of ayon_server imports so scripts/figma_concept_local_test.py can run the same code from a PC.
A comment is handled once: it gets a preview (success) or a "[Figma sync]" reply (problem the artist must fix).
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from urllib.parse import parse_qs, unquote, urlparse

import httpx

MARK = "[Figma sync]"
FIGMA_API = "https://api.figma.com/v1"
LINK_RE = re.compile(r"https?://(?:www\.)?figma\.com/(board|design|file)/([0-9A-Za-z]{10,128})[^\s)\]\"'<>]*",
                     re.IGNORECASE)


class FigmaRateLimited(RuntimeError):
    """Figma said 429: try the comment again on a later run (no reply to the artist)."""


class FigmaProblem(RuntimeError):
    """Something the artist must fix (wrong link, no access, empty node): told in a reply."""


def parse_figma_link(text: str) -> dict | None:
    """First figma.com board / design link in a comment -> {url, kind, file_key, node_id (or None)}."""
    match = LINK_RE.search(text or "")
    if not match:
        return None
    url = match.group(0).rstrip(".,;")
    node = None
    raw = (parse_qs(urlparse(url).query).get("node-id") or [None])[0]
    if raw:
        node = unquote(raw).replace("-", ":")
        if not re.fullmatch(r"\d+:\d+", node):
            node = None
    return {"url": url, "kind": match.group(1).lower(), "file_key": match.group(2), "node_id": node}


def link_problem(link: dict) -> str | None:
    """Reason a link cannot be exported, in the words the artist will read; None = fine."""
    if not link["node_id"]:
        return ("This Figma link points at the whole file. Right-click the section (or frame) on the board -> "
                "'Copy link to selection' and post that link.")
    if link["node_id"] == "0:1":
        return ("This Figma link points at the whole page, not a section. Right-click the section on the board -> "
                "'Copy link to selection' and post that link.")
    return None


async def export_png(token: str, file_key: str, node_id: str, scale: float) -> bytes:
    """Render one node as PNG through the Figma REST API (GET /v1/images)."""
    headers = {"X-Figma-Token": token}
    async with httpx.AsyncClient(timeout=120, follow_redirects=True) as client:
        for attempt_scale in dict.fromkeys((scale, 1.0)):  # very large sections fail at 2x: retry at 1x
            response = await client.get(f"{FIGMA_API}/images/{file_key}",
                                        params={"ids": node_id, "format": "png", "scale": attempt_scale},
                                        headers=headers)
            if response.status_code == 429:
                raise FigmaRateLimited(f"Figma rate limit (retry-after {response.headers.get('retry-after')})")
            if response.status_code in (403, 404):
                raise FigmaProblem("The Figma account used by the sync cannot open this file. Share the board with the "
                                   "Figma account used by the sync (or move it into the team) and post the link again.")
            body = response.json() if response.content else {}
            url = (body.get("images") or {}).get(node_id)
            if response.status_code == 200 and url:
                image = await client.get(url)
                image.raise_for_status()
                return image.content
            if response.status_code == 200 and node_id in (body.get("images") or {}):
                raise FigmaProblem("Figma rendered nothing for this link (empty or hidden section).")
            if response.status_code == 400 and attempt_scale != 1.0:
                continue
            raise RuntimeError(f"Figma export failed: HTTP {response.status_code} {str(body.get('err'))[:120]}")
    raise RuntimeError("Figma export failed")


def _created(item: dict) -> datetime:
    return datetime.fromisoformat(str(item.get("created_at"))[:19]).replace(tzinfo=timezone.utc)


async def handle_comment(kitsu: Any, token: str, task_id: str, comment: dict, scale: float) -> str:
    """Attach the Figma render to one comment. Returns a short result for the log."""
    link = parse_figma_link(comment.get("text") or "")
    if link is None:
        return "no link"
    problem = link_problem(link)
    if problem is None:
        try:
            png = await export_png(token, link["file_key"], link["node_id"], scale)
        except FigmaProblem as exc:
            problem = str(exc)
    if problem is not None:
        await kitsu.post(f"data/tasks/{task_id}/comments/{comment['id']}/reply", {"text": f"{MARK} {problem}"})
        return f"told the artist: {problem[:60]}"
    preview = await kitsu.post(f"actions/tasks/{task_id}/comments/{comment['id']}/add-preview", {})
    await kitsu.upload(f"pictures/preview-files/{preview['id']}", f"figma_{link['node_id'].replace(':', '-')}.png", png)
    task = await kitsu.get(f"data/tasks/{task_id}")
    data = dict(task.get("data") or {})
    if data.get("figma_url") != link["url"]:
        data["figma_url"] = link["url"]
        await kitsu.put(f"data/tasks/{task_id}", {"data": data})
    return f"preview attached ({len(png) // 1024} KB, node {link['node_id']})"


async def scan_project(kitsu: Any, token: str, kitsu_project_id: str, task_type_ids: set, since: datetime,
                       scale: float, done: set, note: Callable[[str], None], label: str = "",
                       failures: dict | None = None) -> int:
    """Look at the latest Kitsu comments of one production; handle new Figma links on the wanted task types."""
    failures = {} if failures is None else failures
    news = await kitsu.get(f"data/projects/{kitsu_project_id}/news?limit=50")
    handled = 0
    for item in (news or {}).get("data") or []:
        comment_id = item.get("comment_id")
        if (not comment_id or comment_id in done or item.get("preview_file_id")
                or item.get("task_type_id") not in task_type_ids or _created(item) < since):
            continue
        comment = await kitsu.get(f"data/comments/{comment_id}")
        if comment.get("previews") or not LINK_RE.search(comment.get("text") or ""):
            done.add(comment_id)
            continue
        if any(MARK in (reply.get("text") or "") for reply in comment.get("replies") or []):
            done.add(comment_id)
            continue
        try:
            result = await handle_comment(kitsu, token, item["task_id"], comment, scale)
        except FigmaRateLimited as exc:
            note(f"figma: {label} {item.get('full_entity_name')}: {exc} - will retry")
            continue
        except Exception as exc:  # noqa: BLE001 - network / server hiccup: retry on the next runs, 3 tries max
            failures[comment_id] = failures.get(comment_id, 0) + 1
            if failures[comment_id] >= 3:
                done.add(comment_id)
            note(f"WARNING figma: {label} {item.get('full_entity_name')}: {type(exc).__name__}: "
                 f"{str(exc)[:160]} (try {failures[comment_id]}/3)")
            continue
        done.add(comment_id)
        handled += 1
        note(f"figma: {label} {item.get('full_entity_name')}: {result}")
    return handled


_BOARD_CACHE: dict = {}


def board_key(board_url: str) -> str | None:
    match = LINK_RE.search(board_url or "")
    return match.group(2) if match else None


def node_url(board_url: str, node_id: str) -> str:
    base = (board_url or "").split("?")[0]
    return f"{base}?node-id={node_id.replace(':', '-')}"


async def board_sections(token: str, file_key: str, max_age: float = 60.0) -> dict:
    """Top-level node names of every page of the board -> node id (cached max_age seconds, one Figma call)."""
    import time
    cached = _BOARD_CACHE.get(file_key)
    if cached and time.monotonic() - cached[0] < max_age:
        return cached[1]
    async with httpx.AsyncClient(timeout=60) as client:
        response = await client.get(f"{FIGMA_API}/files/{file_key}", params={"depth": 2},
                                    headers={"X-Figma-Token": token})
    if response.status_code == 429:
        raise FigmaRateLimited("Figma rate limit")
    response.raise_for_status()
    names = {}
    for page in (response.json().get("document") or {}).get("children") or []:
        for node in page.get("children") or []:
            names.setdefault((node.get("name") or "").strip().lower(), node["id"])
    _BOARD_CACHE[file_key] = (time.monotonic(), names)
    return names


async def find_section(token: str, board_url: str, asset_name: str, template_name: str) -> dict:
    """Launcher 'FigJam' button: where should this asset's concept work open?"""
    file_key = board_key(board_url)
    if not file_key:
        raise RuntimeError("figma_board_url is not a Figma board link")
    names = await board_sections(token, file_key)
    node = names.get(asset_name.strip().lower())
    if node is None:  # maybe made a minute ago: read the board again once
        names = await board_sections(token, file_key, max_age=0)
        node = names.get(asset_name.strip().lower())
    if node:
        return {"found": True, "url": node_url(board_url, node), "node_id": node}
    template = names.get(template_name.strip().lower())
    return {"found": False, "url": node_url(board_url, template) if template else board_url.split("?")[0],
            "template": template_name if template else None}


def since_hours(hours: int) -> datetime:
    return datetime.now(timezone.utc) - timedelta(hours=max(hours, 1))
