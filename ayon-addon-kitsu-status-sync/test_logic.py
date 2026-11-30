"""Unit tests of server/logic.py (plain python, no AYON server needed).

    python test_logic.py
"""
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location(
    "logic", os.path.join(HERE, "server", "logic.py"))
logic = importlib.util.module_from_spec(spec)
spec.loader.exec_module(logic)

fails = []


def check(name, got, want):
    ok = got == want
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f": got {got!r}, want {want!r}"))
    if not ok:
        fails.append(name)


note = lambda product, v: f"Published\n| product | `{product}` |\n| version | `v{v:03d}` |"
S = {"s_rev": "rev", "s_ok": "Approved", "s_fix": "revision", "s_wip": "wip"}

check("parse note", logic.parse_note(note("renderMain", 7)), ("renderMain", 7))
check("parse no table", logic.parse_note("hello"), None)
check("parse version without v", logic.parse_note("| product | `a` |\n| version | `12` |"), ("a", 12))

comments = [
    {"created_at": "2026-11-01T10:00", "text": note("renderMain", 1), "task_status_id": "s_rev"},
    {"created_at": "2026-11-01T11:00", "text": "fix the light", "task_status_id": "s_fix"},
    {"created_at": "2026-11-02T10:00", "text": note("renderMain", 2), "task_status_id": "s_rev"},
    {"created_at": "2026-11-02T12:00", "text": "great", "task_status_id": "s_ok"},
    {"created_at": "2026-11-02T13:00", "text": "just a chat", "task_status_id": None},
]
check("v1 revision, v2 approved", logic.version_statuses(list(reversed(comments)), S),
      {("renderMain", 1): "revision", ("renderMain", 2): "Approved"})
check("status before any note is ignored",
      logic.version_statuses([{"created_at": "1", "text": "x", "task_status_id": "s_wip"}], S), {})

# ---- 0.6.5: only review results set a version status
REVIEW = {"rev", "revision", "Approved", "approved", "rejected"}
wip_after_retake = [
    {"created_at": "1", "text": note("renderMain", 1), "task_status_id": "s_rev"},
    {"created_at": "2", "text": "fix", "task_status_id": "s_fix"},
    {"created_at": "3", "text": "starting the fix", "task_status_id": "s_wip"},
]
check("WIP does not overwrite Retake (filter on)", logic.version_statuses(wip_after_retake, S, REVIEW),
      {("renderMain", 1): "revision"})
check("WIP overwrites Retake (filter off, 0.6.4 behaviour)", logic.version_statuses(wip_after_retake, S),
      {("renderMain", 1): "wip"})
check("note posted with WIP status stamps nothing",
      logic.version_statuses([{"created_at": "1", "text": note("renderPass", 3), "task_status_id": "s_wip"}], S, REVIEW),
      {("renderPass", 3): ""})
check("re-posted note keeps the earlier review result",
      logic.version_statuses([
          {"created_at": "1", "text": note("renderMain", 1), "task_status_id": "s_ok"},
          {"created_at": "2", "text": note("renderMain", 1), "task_status_id": "s_wip"}], S, REVIEW),
      {("renderMain", 1): "Approved"})

# ---- 0.6.5: Zou's plain task list returns assignees: null = unknown, never "nobody"
kt = [{"id": "t1", "assignees": None}, {"id": "t2"}, {"id": "t3", "assignees": []},
      {"id": "t4", "assignees": ["p_bob", "p_alice"]}]
wanted0, _ = logic.assignees_by_kitsu_task(kt, [{"id": "p_alice", "email": "alice@example.org"},
                                                {"id": "p_bob", "email": "bob@example.org"}],
                                           {"alice@example.org": "alice", "bob@example.org": "bob"}, {"alice", "bob"})
check("null / missing assignees are skipped", sorted(wanted0), ["t3", "t4"])
check("assignees mapped and sorted", wanted0["t4"], ["alice", "bob"])

statuses = [{"name": "Approved", "shortName": "Approved"}, {"name": "Pending review", "shortName": "rev"},
            {"name": "Revision", "shortName": "revision"}, {"name": "Todo"}]
check("status short exact", logic.ayon_status_name("rev", statuses), "Pending review")
check("status case-insensitive", logic.ayon_status_name("approved", statuses), "Approved")
check("status by name", logic.ayon_status_name("todo", statuses), "Todo")
check("status unknown", logic.ayon_status_name("nope", statuses), None)
check("status empty", logic.ayon_status_name("", statuses), None)

# ---- no-note fallback (0.4.1): latest versions follow the task status
P = [{"name": "Todo", "state": "not_started"}, {"name": "Ready To Start", "state": "not_started"},
     {"name": "Review", "state": "in_progress"}, {"name": "Approved", "state": "done"},
     {"name": "Concept Approved", "state": "in_progress"}]
check("fallback: no comments -> task status", logic.fallback_status([], "Approved", P), "Approved")
check("fallback: plain comments only", logic.fallback_status([{"text": "thumbnail"}], "Review", P), "Review")
check("fallback: concept approved kept distinct", logic.fallback_status([], "Concept Approved", P), "Concept Approved")
check("fallback: a publish note -> note rules decide",
      logic.fallback_status([{"text": "x"}, {"text": note("usdAsset", 3)}], "Approved", P), None)
check("fallback: not_started never pushed", logic.fallback_status([], "Ready To Start", P), None)
check("fallback: unknown / empty status", (logic.fallback_status([], "Nope", P), logic.fallback_status([], None, P)),
      (None, None))

# ---- schedule dates (Kitsu -> AYON task startDate / endDate)
check("day from datetime", logic.kitsu_day("2026-11-15T00:00:00"), "2026-11-15")
check("day from none / junk", (logic.kitsu_day(None), logic.kitsu_day("soon")), (None, None))
k_tasks = [
    {"id": "own", "task_type_id": "anim", "start_date": "2027-04-01T00:00:00", "due_date": "2027-04-10T00:00:00"},
    {"id": "bar", "task_type_id": "anim", "start_date": None, "due_date": None},
    {"id": "half", "task_type_id": "anim", "start_date": None, "due_date": "2027-05-01"},
    {"id": "none", "task_type_id": "edit", "start_date": None, "due_date": None},
    {"id": "flip", "task_type_id": "edit", "start_date": "2027-06-10", "due_date": "2027-06-01"},
]
k_items = [{"task_type_id": "anim", "start_date": "2027-03-15", "end_date": "2027-06-20"}]
check("dates with fallback", logic.dates_by_kitsu_task(k_tasks, k_items, True),
      {"own": ("2027-04-01", "2027-04-10"), "bar": ("2027-03-15", "2027-06-20"),
       "half": ("2027-03-15", "2027-05-01"), "flip": ("2027-06-10", "2027-06-10")})
check("dates without fallback", logic.dates_by_kitsu_task(k_tasks, k_items, False),
      {"own": ("2027-04-01", "2027-04-10"), "half": (None, "2027-05-01"), "flip": ("2027-06-10", "2027-06-10")})
check("date change: both new", logic.date_changes(("2027-03-15", "2027-06-20"), None, None),
      {"startDate": "2027-03-15", "endDate": "2027-06-20"})
check("date change: same -> none",
      logic.date_changes(("2027-03-15", "2027-06-20"), "2027-03-15T00:00:00+00:00", "2027-06-20T00:00:00+00:00"), {})
check("date change: only end moved, missing start never clears",
      logic.date_changes((None, "2027-07-01"), "2027-03-15T00:00:00+00:00", "2027-06-20T00:00:00+00:00"),
      {"endDate": "2027-07-01"})

# ---- assignees (0.3.0)
users_by_email = {"alice@example.com": "alice", "dave.x@example.com": "dave.x.0212"}
names = {"alice", "bob", "erin", "dave.x.0212"}
persons = [
    {"id": "p_alice", "email": "Alice@example.com", "first_name": "Alice", "last_name": "Example"},
    {"id": "p_bob", "email": "bob@example.net", "first_name": "bob", "last_name": "bob"},
    {"id": "p_dp", "email": "dave.x@example.com", "first_name": "dave", "last_name": "dave"},
    {"id": "p_out", "email": "carol@example.org", "first_name": "Carol", "last_name": "Example"},
    {"id": "p_none", "email": "", "first_name": "no", "last_name": "mail"},
]
check("person by AYON email (case)", logic.ayon_user_for_person(persons[0], users_by_email, names), "alice")
check("person by email local part", logic.ayon_user_for_person(persons[1], users_by_email, names), "bob")
check("person by email wins over local part", logic.ayon_user_for_person(persons[2], users_by_email, names), "dave.x.0212")
check("person without AYON user", logic.ayon_user_for_person(persons[3], users_by_email, names), None)
check("person without email", logic.ayon_user_for_person(persons[4], users_by_email, names), None)
ktasks = [{"id": "t1", "assignees": ["p_bob", "p_alice", "p_bob"]}, {"id": "t2", "assignees": ["p_out"]},
          {"id": "t3", "assignees": []}, {"id": "t4"}]
wanted, unmatched = logic.assignees_by_kitsu_task(ktasks, persons, users_by_email, names)
check("assignees mapped, sorted, no duplicates", wanted["t1"], ["alice", "bob"])
check("unmatched person skipped", (wanted["t2"], unmatched), ([], {"p_out"}))
check("empty Kitsu list -> empty; missing key -> unknown, skipped (0.6.5)", (wanted["t3"], "t4" in wanted), ([], False))
check("change when different", logic.assignee_change(["a", "b"], ["a"]), ["a", "b"])
check("no change when same set", logic.assignee_change(["b", "a"], ["a", "b"]), None)
check("clear when Kitsu empty", logic.assignee_change([], ["a"]), [])
check("no change both empty / None", logic.assignee_change([], None), None)

# ---- permissions (Kitsu role / production team / departments -> AYON level / access / teams)
D = {"d_mod": "Modeling", "d_fx": "FX"}
paired = {"PROJ_A": ["p1", "p2"], "PROJ_B": ["p3"]}
P = lambda **kw: dict({"id": "p1", "role": "user", "active": True, "departments": []}, **kw)
U = lambda **kw: dict({"name": "artist1", "isAdmin": False, "isManager": False, "accessGroups": None}, **kw)
check("artist in PROJ_A team gets artist access",
      logic.plan_permissions(P(), U(), paired, D, {}), [("access", "PROJ_A", ["artist"])])
check("supervisor gets supervisor group",
      logic.plan_permissions(P(role="supervisor"), U(), paired, D, {}), [("access", "PROJ_A", ["supervisor"])])
check("nothing when already right",
      logic.plan_permissions(P(), U(accessGroups={"PROJ_A": ["artist"]}), paired, D, {}), [])
check("removed from Kitsu team -> access removed",
      logic.plan_permissions(P(id="p9"), U(accessGroups={"PROJ_A": ["artist"]}), paired, D, {}),
      [("access", "PROJ_A", [])])
check("unpaired AYON project left alone",
      logic.plan_permissions(P(), U(accessGroups={"PROJ_A": ["artist"], "OTHER": ["artist"]}), paired, D, {}), [])
check("Kitsu admin -> AYON admin, access groups untouched",
      logic.plan_permissions(P(role="admin"), U(), paired, D, {}), [("level", "admin", "user")])
check("demoted manager restored",
      logic.plan_permissions(P(role="manager"), U(), paired, D, {}), [("level", "manager", "user")])
check("admin demoted to user when Kitsu says artist",
      logic.plan_permissions(P(), U(isAdmin=True, accessGroups={"PROJ_A": ["artist"]}), paired, D, {}),
      [("level", "user", "admin")])
check("bot / service / inactive / client left alone",
      [logic.plan_permissions(P(is_bot=True), U(), paired, D, {}),
       logic.plan_permissions(P(), U(isService=True), paired, D, {}),
       logic.plan_permissions(P(active=False), U(), paired, D, {})], [[], [], []])
check("client only noted", logic.plan_permissions(P(role="client"), U(), paired, D, {})[0][0], "note")
check("department -> team in the productions the person is in",
      logic.plan_permissions(P(departments=["d_fx"]), U(accessGroups={"PROJ_A": ["artist"]}), paired, D, {}),
      [("team+", "PROJ_A", "FX", False)])
check("supervisor leads the team",
      logic.plan_permissions(P(role="supervisor", departments=["d_mod"]), U(accessGroups={"PROJ_A": ["supervisor"]}),
                             paired, D, {"PROJ_A": {"Modeling": {"artist1": False}}}),
      [("team+", "PROJ_A", "Modeling", True)])
check("left department -> leaves the team; other teams untouched",
      logic.plan_permissions(P(), U(accessGroups={"PROJ_A": ["artist"]}), paired, D,
                             {"PROJ_A": {"FX": {"artist1": False}, "Custom": {"artist1": False}}}),
      [("team-", "PROJ_A", "FX")])

