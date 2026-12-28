"""Made-up courses and learners drawn at random, and what must be true of any plan: for plan_random_test and replan_test."""

import json
import random
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tutor import plan as P  # noqa: E402

DAY = timedelta(days=1)
MONDAY = date(2026, 12, 28)
TOPICS = ["Ledgers", "Trial balances", "Payables", "Receivables", "Payroll", "Stock counts", "Petty cash", "Depreciation"]


def random_course(rng: random.Random) -> dict:
    """A course (or a book) of a few units, with anything the planner takes left out here and there."""
    book = rng.random() < 0.3

    def some(low: int, high: int, chance: float = 0.8) -> int | None:
        return rng.randint(low, high) if rng.random() < chance else None

    units = []
    for u in range(1, rng.randint(1, 4) + 1):
        modules = []
        for m in range(1, rng.randint(1, 5) + 1):
            holds = {"pages": some(4, 60), "questions": some(3, 40), "scenarios": some(1, 9, 0.5)} if book else {
                "videos": some(1, 9, 0.5), "video_min": some(5, 260), "mcqs": some(5, 90), "mcq_min": some(8, 160, 0.5),
                "tbss": some(1, 6, 0.6)}
            mod = {"code": f"U{u}-M{m}", "title": rng.choice(TOPICS), "state": rng.choice(("new", "new", "new", "done", "partial")),
                   **{k: v for k, v in holds.items() if v}}
            if mod["state"] == "done" and rng.random() < 0.7:
                mod["first_attempt"] = {"correct": rng.randint(0, 20), "total": 20}
            modules.append(mod)
        units.append({"code": f"U{u}", "title": f"Part {u}", "modules": modules})
    exams = [{"code": f"ME{u}", "title": f"Mini exam {u}", "covers": [f"U{u}"], "after": f"U{u}", "minutes": rng.choice((40, 75, 120))}
             for u in range(1, len(units) + 1) if rng.random() < 0.4]
    if not book:
        exams += [{"code": f"SE{i}", "title": f"Simulated exam {i}", "minutes": rng.choice((150, 240))}
                  for i in range(1, rng.randint(0, 3) + 1)]
    return {"provider": "Bookkeeping Basics", **({"kind": "book"} if book else {}), "units": units, "exams": exams}


def spare(plan: dict, by_id: dict, day: date, today: date) -> int:
    """The time a day has left, optional sessions aside (none, if one long item has it to itself)."""
    entries = plan["schedule"].get(day.isoformat(), [])
    if any(o["date"] == day.isoformat() and not by_id[o["task"]].get("pin") for o in plan["long_items"]):
        return 0
    return (P.budget(plan, day) - sum(e["minutes"] for e in entries if not by_id[e["task"]].get("flex"))
            - (P.logged_today(plan, day) if day == today else 0))


def problems(plan: dict, today: date):
    """What is wrong with how a plan is laid out: nothing, it should turn out."""
    by_id = {t["id"]: t for t in plan["tasks"]}
    place = {t["id"]: i for i, t in enumerate(plan["tasks"])}
    exam = P._d(plan["exam_date"])
    logged = [e for e in plan["log"] if e["date"] == today.isoformat()]
    lone = {(o["task"], o["date"]) for o in plan["long_items"]}
    got, first, last = Counter(), {}, {}
    for iso, entries in plan["schedule"].items():
        day = P._d(iso)
        ids = [e["task"] for e in entries]
        room = P.budget(plan, day) - (sum(e["minutes"] for e in logged) if day == today else 0)
        if not today <= day < exam:
            yield f"{iso} is outside the plan"
        if P.budget(plan, day) <= 0:
            yield f"something is planned on {iso}, a day off"
        if len(set(ids)) < len(ids):
            yield f"twice on {iso}: {ids}"
        ordinary = sum(e["minutes"] for e in entries if not by_id[e["task"]].get("pin"))
        own = [i for i in ids if (i, iso) in lone and not by_id[i].get("pin")]
        if own and ids != own:
            yield f"{own} should have {iso} to itself: {ids}"
        if not own and ordinary > max(0, room) + P.OVERRUN_OK:
            yield f"{ordinary} minutes on {iso}, which has {room}"
        sat = sum(P.is_sitting(by_id[i]) for i in ids) + sum(P.is_sitting(by_id[e["task"]]) for e in logged if day == today)
        if sat > 1:
            yield f"{sat} simulated exams on {iso}"
        if day == exam - DAY and not P.is_book(plan) and ids != ["final-day"]:
            yield f"more than the light review the day before the exam: {ids}"
        for e in entries:
            if e["minutes"] <= 0:
                yield f"{e} on {iso}"
            got[e["task"]] += e["minutes"]
            first.setdefault(e["task"], (day, len(first)))
            last[e["task"]] = (day, ids.index(e["task"]))
    for o in plan["long_items"]:
        if o["minutes"] <= o["day_min"] + P.OVERRUN_OK or (P._d(o["date"]), o["minutes"]) != (last[o["task"]][0], got[o["task"]]):
            yield f"named as too long: {o}"

    over = {o["task"]: o["why"] for o in plan["overflow"]}
    missing = 0
    for t in plan["tasks"]:
        n = got[t["id"]]
        if not P.is_open(t):
            if n or t["id"] in over:
                yield f"{t['id']} is planned or reported, but it's {'done' if t['done'] else 'left out'}"
            continue
        need = max(1, P.remaining(t))
        if t.get("flex"):
            if n not in (0, need):
                yield f"part of an optional session: {t['id']} {n}"
        elif t["id"] in over:
            missing += need - n
            if n >= need or len(over[t["id"]]) < 10:
                yield f"{t['id']} is reported as not fitting ({over[t['id']]!r}), with {n} of {need} minutes planned"
        elif n != need:
            yield f"{t['id']}: {n} of {need} minutes planned, and it isn't reported"
    listed = sum(o["minutes"] for o in plan["overflow"])
    if not missing == listed == plan["overflow_min"] or list(over) != plan["overflow_tasks"]:
        yield f"what doesn't fit doesn't add up: {missing} minutes, not {plan['overflow_min']}, or {listed} item by item"
    time = P.budget(plan, today)  # (with more of it than there was at the tick, the rest of an item can still come today)
    done_today = {e["task"] for e in logged
                  if not e.get("more") and time <= e.get("day_min", time) and not by_id[e["task"]].get("pin")}
    again = done_today & {e["task"] for e in plan["schedule"].get(today.isoformat(), [])}
    if again:
        yield f"today's part was done, and it's back on today's list: {again}"

    # What an item builds on comes first (what was talked through already holds nothing up).
    steps = [t for t in plan["tasks"] if P.is_open(t) and t["id"] in first and not t.get("covered_on")]
    for t in steps:
        for before in steps:
            if place[before["id"]] >= place[t["id"]] or t.get("flex") or before.get("flex"):
                continue
            same_module = t.get("module") and t["module"] == before.get("module") and not (t.get("drip") or before.get("drip"))
            whole_course = t["kind"] == "exam" and not t.get("pin") and not (before.get("pin") or before.get("drip"))
            unit_end = not t.get("module") and t.get("unit") and t["unit"] == before.get("unit") and not before.get("drip")
            if (same_module or whole_course or unit_end or t["id"] == f"{before['id']}-review") and (
                    before["id"] in over or first[t["id"]] <= last[before["id"]]):
                yield f"{t['id']} comes before {before['id']} is done"
        after = by_id.get(t.get("after") or "")
        if t.get("drip") and after and not after.get("skipped_on"):
            since = P._d(after["done_on"]) if after["done"] else last[after["id"]][0] if after["id"] in last else None
            on, end = first[t["id"]][0], exam - DAY * (1 if P.is_book(plan) else 2)
            due = since and since + timedelta(days=t["delay_days"])
            if not due or after["id"] in over or on <= since:
                yield f"{t['id']} on {on}, though {after['id']} is done on {since}"
            elif on < due <= end:  # sooner than it should be: only if there is no time left from then on
                for i in range((end - due).days + 1):
                    if spare(plan, by_id, due + i * DAY, today) >= P.remaining(t):
                        yield f"{t['id']} on {on}, though {after['id']} is done on {since} and {due + i * DAY} has time for it"
    for t in plan["tasks"]:
        if t.get("covered_on") and P.is_open(t) and t["id"] in first and not t.get("flex"):
            if first[t["id"]][0] <= P._d(t["covered_on"]):
                yield f"{t['id']} is back on the day it was talked through"

    # Each module's questions come after its teach-back, or before it if the learner wants that.
    first_try, live = bool(plan.get("questions_first")), [t for t in plan["tasks"] if t.get("module") and not t.get("gone")]
    for t in (t for t in live if t["kind"] == "teachback" and not t["done"]):
        for x in (x for x in live if x["module"] == t["module"] and x["kind"] in P.QUESTION_SETS):
            if (place[x["id"]] < place[t["id"]]) != first_try:
                yield f"{x['id']} should come {'before' if first_try else 'after'} {t['id']}"
            if first_try and t["id"] in first and P.is_open(x) and not x.get("covered_on") and (
                    x["id"] in over or first[t["id"]][0] < last[x["id"]][0]):
                yield f"{t['id']} is planned before {x['id']} is done"

    # The dates it promises are the ones it plans.
    for key, items in (("main_finish", [t for t in plan["tasks"] if P.is_open(t) and not (
                           t.get("drip") or t.get("flex") or t.get("pin"))]),
                       ("content_finish", [t for t in plan["tasks"] if P.is_open(t) and P.is_first_pass(t)])):
        fits = not any(t["id"] in over for t in items) and exam > today
        want = max(last[t["id"]][0] for t in items).isoformat() if fits and items else None
        if fits and not items and key == "main_finish":
            want = today.isoformat()
        if plan[key] != want:
            yield f"{key} is {plan[key]}, but the last of it is on {want}"


def check(plan: dict, today: date, told: str) -> None:
    before = json.dumps(plan)
    bad = list(problems(plan, today))
    assert not bad, "\n".join([told, *bad[:8]])
    P.summary(plan, today), P.calendar(plan, today), P.prompt_block(plan, today)
    groups = P.units(plan)
    listed = {i["task"]: i for g in groups for row in g["rows"] for i in row["items"]}
    core, over = [t for t in plan["tasks"] if not t.get("flex")], {o["task"] for o in plan["overflow"]}
    assert sum(len(row["items"]) for g in groups for row in g["rows"]) == len(core) == len(listed), told
    assert {k: sum(g[k] for g in groups) for k in ("done_min", "total_min")}.items() <= P.progress(plan).items(), told
    for t in core:
        i = listed[t["id"]]
        want = "done" if t["done"] else "left_out" if t.get("skipped_on") else "no_room" if t["id"] in over else None
        assert (i["state"] == want) if want else i["state"] in ("todo", "part", "covered") and i["on"], (told, i)
    assert json.dumps(plan) == before, f"{told}: looking at a plan changed it"
