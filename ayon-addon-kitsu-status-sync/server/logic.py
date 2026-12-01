"""Pure logic of the Kitsu -> AYON version status sync (no ayon_server imports, unit-testable).

Every publish / resend note on Kitsu carries a table "| version | `vNNN` |", "| product | `name` |". Reading a Kitsu
task's comments in time order, the last such note is "the version under review"; any later comment that sets a status
(Approved, Revision, Rejected, ...) belongs to that version.
"""
import re

ROW = re.compile(r"\|\s*(version|product)\s*\|\s*`([^`]+)`\s*\|")


def parse_note(text):
    """(product_name, version_number) from a publish / resend note, else None."""
    found = dict(ROW.findall(text or ""))
    if "version" in found and "product" in found:
        match = re.match(r"v?(\d+)", found["version"])
        if match:
            return found["product"], int(match.group(1))
    return None


def chronological(comments):
    """Comments oldest first, keeping the true order of comments posted within the same second.

    Zou sorts a task's comments newest first on the full-precision created_at, but serialises created_at without
    microseconds. Sorting on that string alone keeps the API's newest-first order inside one second, so two comments
    posted in the same second came out swapped (a Retake could land on the next note's version). A newest-first list
    (no ascending pair, Zou's order) is reversed first; the stable sort then only moves real out-of-order items.
    """
    items = list(comments or [])
    stamps = [c.get("created_at") or "" for c in items]
    if all(a >= b for a, b in zip(stamps, stamps[1:])):
        items.reverse()
    return sorted(items, key=lambda c: c.get("created_at") or "")


def version_statuses(comments, status_short, review_shorts=None):
    """{(product, version): kitsu status short name} from one Kitsu task's comments.

    Args:
        comments (list[dict]): Kitsu comments with 'created_at', 'text', 'task_status_id'.
        status_short (dict[str, str]): Kitsu task status id -> short name.
        review_shorts (set[str] | None): only these short names (review results: waiting for approval, retake,
            approved, ...) may set a version status. Work statuses (WIP, Todo ...) are ignored, so a note posted with the
            task's current status does not stamp it onto a new version, and an artist's WIP does not overwrite the
            Retake / Approved a version already got. None = every status counts (0.6.4 behaviour).
    """
    current, result = None, {}
    for comment in chronological(comments):
        short = status_short.get(comment.get("task_status_id"), "")
        if review_shorts is not None and short not in review_shorts:
            short = ""
        note = parse_note(comment.get("text"))
        if note:
            current = note
            result[current] = short or result.get(current, "")
        elif current and short:
            result[current] = short
    return result


def fallback_status(comments, task_status, project_statuses):
    """AYON status for the latest versions of a task whose Kitsu task has NO publish note at all, else None.

    Versions registered by script (e.g. bulk-registered props) never posted a note, so the note rules
    cannot tell which version a Kitsu status is about. For such tasks every product's latest version simply follows
    the task status (the AYON task status is the Kitsu processor's mirror of the Kitsu task). As soon as one publish
    note exists on the task, the note rules alone decide (returns None). Statuses whose AYON state is not_started
    (Todo, Ready To Start) are not pushed onto versions.

    Args:
        comments (list[dict]): the Kitsu task's comments ('text').
        task_status (str): the AYON task status name.
        project_statuses (list[dict]): AYON project statuses with 'name' and 'state'.
    """
    if not task_status or any(parse_note(c.get("text")) for c in comments or []):
        return None
    status = next((s for s in project_statuses if s.get("name") == task_status), None)
    if status is None or status.get("state") == "not_started":
        return None
    return task_status


def kitsu_day(value):
    """'2026-11-15T00:00:00' / '2026-11-15' / None -> '2026-11-15' / None."""
    text = str(value or "")[:10]
    return text if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text) else None


def dates_by_kitsu_task(kitsu_tasks, type_items, fallback=True):
    """{kitsu task id: (start day, end day)} planned dates for AYON; a day is 'YYYY-MM-DD' or None.

    A task's own start_date / due_date win. Without them, and with fallback on, the task gets the bar of its task
    type in the Kitsu production schedule. Tasks with no date at all are left out.

    Args:
        kitsu_tasks (list[dict]): Kitsu tasks with 'id', 'task_type_id', 'start_date', 'due_date'.
        type_items (list[dict]): Kitsu task-type schedule items with 'task_type_id', 'start_date', 'end_date'.
        fallback (bool): use the task-type bar for tasks without own dates.
    """
    bars = {i.get("task_type_id"): (kitsu_day(i.get("start_date")), kitsu_day(i.get("end_date")))
            for i in (type_items or [])}
    result = {}
    for task in kitsu_tasks or []:
        start, end = kitsu_day(task.get("start_date")), kitsu_day(task.get("due_date"))
        if fallback:
            bar_start, bar_end = bars.get(task.get("task_type_id"), (None, None))
            start, end = start or bar_start, end or bar_end
        if start and end and start > end:
            end = start
        if start or end:
            result[task["id"]] = (start, end)
    return result


def date_changes(wanted, ayon_start, ayon_end):
    """{'startDate': day, 'endDate': day} that differ from the AYON task's own values (never clears a date).

    Args:
        wanted (tuple): (start day, end day) from dates_by_kitsu_task.
        ayon_start, ayon_end (str | None): the AYON task's own attrib values (ISO datetime text).
    """
    changes = {}
    for key, day, current in (("startDate", wanted[0], ayon_start), ("endDate", wanted[1], ayon_end)):
        if day and kitsu_day(current) != day:
            changes[key] = day
    return changes


def ayon_status_name(short, project_statuses):
    """AYON status name for a Kitsu short name (AYON statuses share the Kitsu short names), else None.

    Args:
        short (str): Kitsu status short name.
        project_statuses (list[dict]): AYON project statuses with 'name' and optional 'shortName'.
    """
    if not short:
        return None
    by_short = {(s.get("shortName") or s["name"]): s["name"] for s in project_statuses}
    if short in by_short:
        return by_short[short]
    lowered = short.lower()
    for key, name in by_short.items():
        if key.lower() == lowered or name.lower() == lowered:
            return name
    return None


def ayon_user_for_person(person, users_by_email, user_names):
    """AYON user name for a Kitsu person, else None.

    Our AYON users come from Keycloak and are named after the email part before '@' (the stock Kitsu sync expects
    'first.last', which never matches). Match on the AYON user's email first, then on the email local part.

    Args:
        person (dict): Kitsu person with 'email'.
        users_by_email (dict[str, str]): lower-case email -> AYON user name.
        user_names (set[str]): existing AYON user names.
    """
    email = (person.get("email") or "").strip().lower()
    if not email:
        return None
    if email in users_by_email:
        return users_by_email[email]
    local = email.split("@")[0]
    return local if local in user_names else None


def assignees_by_kitsu_task(kitsu_tasks, persons, users_by_email, user_names):
    """({kitsu task id: [AYON user names]}, {unmatched Kitsu person ids}).

    Kitsu is the master: the list mirrors the Kitsu assignees (an empty Kitsu list means no AYON assignees).
    Persons without an AYON user are left out and reported.
    A task whose 'assignees' is null / missing is UNKNOWN, not "nobody": it is left out of the result so the AYON
    assignees stay as they are (Zou's plain task list returns null for every task, 0.6.4 cleared them all).
    """
    by_person = {p["id"]: ayon_user_for_person(p, users_by_email, user_names) for p in persons or []}
    result, unmatched = {}, set()
    for task in kitsu_tasks or []:
        if task.get("assignees") is None:
            continue
        names = []
        for pid in task["assignees"]:
            name = by_person.get(pid)
            if name:
                if name not in names:
                    names.append(name)
            else:
                unmatched.add(pid)
        result[task["id"]] = sorted(names)
    return result, unmatched


def assignee_change(wanted, current):
    """New assignee list when it differs from the AYON task's (order ignored), else None."""
    wanted = sorted(wanted or [])
    return wanted if wanted != sorted(current or []) else None


# ------------------------------------------------------------------ permissions (Kitsu -> AYON)
# One table for both systems (Kitsu is the master):
#   Kitsu role            AYON
#   admin (Studio Mgr)    admin
#   manager (Production)  manager
#   supervisor            user + 'supervisor' access group on each Kitsu production the person is in
#   user (Artist)         user + 'artist' access group on each production the person is in
#   vendor                user + 'freelancer' access group
#   client                left alone (no AYON account wanted; reported)
# Kitsu departments = AYON project teams with the same name, in each production the person is in
# (supervisors and managers lead them). Only Kitsu-paired AYON projects and department-named teams are touched.
KITSU_LEVEL = {"admin": "admin", "manager": "manager", "supervisor": "user", "user": "user", "vendor": "user"}
KITSU_GROUP = {"supervisor": "supervisor", "user": "artist", "vendor": "freelancer"}
KITSU_LEADER = ("admin", "manager", "supervisor")


def plan_permissions(person, user, paired, dept_names, teams):
    """AYON changes that make one AYON user match one Kitsu person.

    Args:
        person (dict): Kitsu person: 'id', 'role', 'active', 'is_bot', 'departments' (ids).
        user (dict): AYON user: 'name', 'isAdmin', 'isManager', 'isService', 'accessGroups' {project: [groups]}.
        paired (dict[str, list]): Kitsu-paired AYON project name -> Kitsu production team (person ids).
        dept_names (dict[str, str]): Kitsu department id -> name (every department).
        teams (dict): AYON project -> {team name -> {member -> leader}} (paired projects only).
    Returns:
        list[tuple]: ('level', new, old) / ('access', project, [groups] or []) / ('team+', project, team, leader) /
        ('team-', project, team) / ('note', text). Empty when nothing to do or the person must be left alone.
    """
    role = person.get("role")
    if not person.get("active", True) or person.get("is_bot") or user.get("isService"):
        return []
    if role == "client":
        return [("note", "Kitsu client: no AYON account wanted - disable it in AYON Users")]
    level = KITSU_LEVEL.get(role)
    if level is None:
        return [("note", f"unknown Kitsu role '{role}' - left alone")]
    changes = []
    is_admin, is_manager = bool(user.get("isAdmin")), bool(user.get("isManager"))
    old = "admin" if is_admin else "manager" if is_manager else "user"
    if old != level:
        changes.append(("level", level, old))

    member_of = sorted(p for p, team in paired.items() if person["id"] in (team or []))
    group = KITSU_GROUP.get(role)
    if group:  # admins / managers see every project: their access groups are left alone
        have = user.get("accessGroups") or {}
        for project in sorted(paired):
            want = [group] if project in member_of else []
            if sorted(have.get(project) or []) != want:
                changes.append(("access", project, want))

    name = user["name"]
    leader = role in KITSU_LEADER
    my_depts = {dept_names[d] for d in person.get("departments") or [] if d in dept_names}
    managed = set(dept_names.values())
    for project in sorted(paired):
        project_teams = teams.get(project) or {}
        for team in sorted(managed | set(project_teams)):
            if team not in managed:
                continue  # a team that is not a Kitsu department belongs to someone else
            members = project_teams.get(team) or {}
            want = project in member_of and team in my_depts
            if want and members.get(name) != leader:
                changes.append(("team+", project, team, leader))
            elif not want and name in members:
                changes.append(("team-", project, team))
    return changes


def describe_permission(user_name, change):
    kind = change[0]
    if kind == "level":
        return f"{user_name}: level {change[2]} -> {change[1]}"
    if kind == "access":
        return f"{user_name}: {change[1]} access -> {change[2] or 'none'}"
    if kind == "team+":
        return f"{user_name}: {change[1]} team {change[2]}" + (" (leader)" if change[3] else "")
    if kind == "team-":
        return f"{user_name}: leaves {change[1]} team {change[2]}"
    return f"{user_name}: {change[1]}"


# ---------------------------------------------------------------- asset schedule 
def parse_day(value, today):
    """'2026-12-05', '2026.12.5', '12-05', '12/5', '1205' -> '2026-12-05' (no year = this year, or next year when
    that day is more than ~2 months in the past). None when empty or unreadable."""
    text = (value or "").strip().replace(".", "-").replace("/", "-").replace(" ", "")
    if not text:
        return None
    parts = [p for p in text.split("-") if p]
    try:
        if len(parts) == 3:
            year, month, day = int(parts[0]), int(parts[1]), int(parts[2])
        elif len(parts) == 2:
            year, month, day = None, int(parts[0]), int(parts[1])
        elif len(parts) == 1 and len(parts[0]) in (4, 8) and parts[0].isdigit():
            digits = parts[0]
            year = int(digits[:4]) if len(digits) == 8 else None
            month, day = int(digits[-4:-2]), int(digits[-2:])
        else:
            return None
        if year is None:
            year = today.year
            if (today.month, today.day) > (month, day) and (today.month - month) % 12 > 2:
                year += 1
        if year < 100:
            year += 2000
        import datetime as _dt
        return _dt.date(year, month, day).isoformat()
    except (ValueError, TypeError):
        return None


def schedule_task_changes(asset_data, tasks, today):
    """Kitsu asset metadata 'start' / 'due' -> task start_date / due_date.

    A task date is set when it is empty or still equals the value this sync applied last time
    (asset_data['schedule_applied'] = 'start|due'), so per-task edits made in Kitsu are kept.
    Returns ({task_id: {field: 'YYYY-MM-DD'}}, new applied signature or None when nothing to apply).
    """
    start = parse_day(asset_data.get("start"), today)
    due = parse_day(asset_data.get("due"), today)
    if start and due and due < start:
        start, due = due, start
    if not start and not due:
        return {}, None
    signature = f"{start or ''}|{due or ''}"
    old_start, _, old_due = (asset_data.get("schedule_applied") or "|").partition("|")
    changes = {}
    for task in tasks:
        change = {}
        for field, new, old in (("start_date", start, old_start), ("due_date", due, old_due)):
            if not new:
                continue
            current = (task.get(field) or "")[:10]
            if current != new and (not current or current == old):
                change[field] = new
        if change:
            changes[task["id"]] = change
    return changes, signature
