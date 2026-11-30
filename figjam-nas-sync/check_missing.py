"""READ-ONLY on Kitsu + Figma: what must change on the CONCEPT FigJam board to follow Kitsu?

Prints one JSON object when there is work, an empty line when the board already matches:
  {"missing": [{"project", "asset"}],            Concept asset without a section          -> clone the template
   "rename":  [{"project", "old", "new"}],        asset renamed in Kitsu (same asset id)   -> rename its section
   "orphan":  [{"project", "name"}]}              asset deleted / no Concept task any more -> remove (empty) or
                                                                                               archive (has content)
rename + orphan handling: name changes must follow automatically. Sections are matched to Kitsu asset
ids through a small state file (STUDIO_FIGMA_STATE, default /root/state/sections.json on the NAS home folder): an id's
name is remembered only once its section exists on the board, so a later Kitsu rename is recognised as a rename instead
of a new asset. Sections the state never saw (made by hand) are left alone. Section names compare case-insensitively.
Kitsu = bot token (KITSU_HOST / KITSUTOKEN), Figma = FIGMA_TOKEN.
"""
import json
import os
import sys

import gazu
import httpx

BOARD_KEY = os.environ.get("FIGMA_BOARD_KEY", "")  # file key of your FigJam board (the part after /board/ in its URL)
STATE = os.environ.get("STUDIO_FIGMA_STATE", "/root/state/sections.json")


def env(name):
    value = os.environ.get(name)
    if not value and os.name == "nt":
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            value = winreg.QueryValueEx(key, name)[0]
    return (value or "").strip()


def board_sections():
    response = httpx.get(f"https://api.figma.com/v1/files/{BOARD_KEY}", params={"depth": 2},
                         headers={"X-Figma-Token": env("FIGMA_TOKEN")}, timeout=60)
    response.raise_for_status()
    names = set()
    for page in response.json()["document"].get("children") or []:
        for node in page.get("children") or []:
            if node.get("type") == "SECTION":
                names.add((node.get("name") or "").strip().lower())
    return names


def load_state():
    try:
        with open(STATE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(state):
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    tmp = STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(tmp, STATE)


def main():
    gazu.set_host(env("KITSU_HOST"))
    gazu.set_token(env("KITSUTOKEN"))
    concept_ids = {t["id"] for t in gazu.task.all_task_types() if t["name"].lower() == "concept"}
    board = board_sections()
    state = load_state()            # asset id -> {"project", "name"} (name = its section on the board)
    current = {}                    # asset id -> {"project", "name"} for every Kitsu asset with a Concept task
    for project in gazu.project.all_open_projects():
        assets = {a["id"]: a["name"] for a in gazu.asset.all_assets_for_project(project)}
        for task in gazu.task.all_tasks_for_project(project):
            if task["task_type_id"] in concept_ids and task["entity_id"] in assets:
                current[task["entity_id"]] = {"project": project["name"], "name": assets[task["entity_id"]]}

    missing, rename, orphan = [], [], []
    planned = set()
    for asset_id, info in sorted(current.items(), key=lambda kv: (kv[1]["project"], kv[1]["name"])):
        name = info["name"]
        if name.lower() in board:
            state[asset_id] = info                       # section exists under the current name
            continue
        old = (state.get(asset_id) or {}).get("name")
        if old and old.lower() in board and old.lower() != name.lower():
            rename.append({"project": info["project"], "old": old, "new": name})
        elif name.lower() not in planned:
            missing.append({"project": info["project"], "asset": name})
            # remember the id now: a Kitsu rename DURING the section-making run must still be a rename next time
            state[asset_id] = dict(info, pending=True)
        planned.add(name.lower())
    for asset_id in list(state):
        if asset_id in current:
            continue
        old = state[asset_id]["name"]
        if old.lower() in board and old.lower() not in planned:
            orphan.append({"project": state[asset_id]["project"], "name": old})
        else:
            del state[asset_id]                          # its section is already gone
    save_state(state)
    if missing or rename or orphan:
        json.dump({"missing": missing, "rename": rename, "orphan": orphan}, sys.stdout, ensure_ascii=False)
    print()


if __name__ == "__main__":
    main()
