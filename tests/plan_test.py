"""Offline checks for the study plan (no API calls): packing, budgets, re-planning, scores, tools, prompt.

    .venv\\Scripts\\python tests\\plan_test.py
"""

import asyncio
import json
import os
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

tmp = tempfile.mkdtemp()
os.environ["TUTOR_DATA_DIR"] = tmp
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tutor import plan as P  # noqa: E402
from tutor import store  # noqa: E402
from tutor.prompts import build_system  # noqa: E402
from tutor.tools import ToolContext, _pace_text  # noqa: E402


def module(code, title, state="new", fa=None, mcqs=20):
    m = {"code": code, "title": title, "videos": 3, "video_min": 45, "mcqs": mcqs, "mcq_min": 40, "tbss": 2,
         "tbs_min": 30, "state": state}
    if state == "done":
        m["done"] = {"videos": True, "mcqs": True, "tbss": True}
    if fa:
        m["first_attempt"] = {"correct": fa[0], "total": fa[1]}
    return m


COURSE = {
    "provider": "Test", "version": "V1",
    "units": [
        {"code": "U1", "title": "Unit one", "modules": [
            module("U1-M1", "Old weak", "done", (3, 20)),
            module("U1-M2", "Old strong", "done", (18, 20)),
            module("U1-M3", "New A"),
        ]},
        {"code": "U2", "title": "Unit two", "modules": [module("U2-M1", "New B"), module("U2-M2", "New C")]},
    ],
    "exams": [
        {"code": "ME1", "title": "Mini Exam 1", "covers": ["U1", "U2"], "after": "U2", "minutes": 75},
        {"code": "SE1", "title": "Simulated Exam 1", "minutes": 240},
        {"code": "SE2", "title": "Simulated Exam 2", "minutes": 240},
    ],
}


def check_schedule(pl, start):
    by_id = {t["id"]: t for t in pl["tasks"]}
    long = {(o["date"], o["task"]) for o in pl["long_items"]}
    for iso, entries in pl["schedule"].items():
        d = date.fromisoformat(iso)
        assert d >= start, iso
        used = sum(e["minutes"] for e in entries)
        # (An item longer than any day near it has a day to itself, and is named.)
        assert used <= P.budget(pl, d) + P.OVERRUN_OK or any(by_id[e["task"]].get("pin") for e in entries) \
            or len(entries) == 1 and (iso, entries[0]["task"]) in long, (iso, used)
    # Every open task (except spare weak-area sessions) is fully scheduled when nothing overflows.
    if not pl["overflow_min"]:
        planned = {}
        for entries in pl["schedule"].values():
            for e in entries:
                planned[e["task"]] = planned.get(e["task"], 0) + e["minutes"]
        for t in pl["tasks"]:
            if not t["done"] and not t.get("flex"):
                assert planned.get(t["id"], 0) == P.remaining(t), (t["id"], planned.get(t["id"]), P.remaining(t))
    # Order: within a module, videos < teach-back < MCQs < TBSs < review; quizzes after their review.
    first = {}
    for iso in sorted(pl["schedule"]):
        for e in pl["schedule"][iso]:
            first.setdefault(e["task"], iso)
    for m in ("U1-M3", "U2-M1", "U2-M2"):
        seq = [first[f"{m}-{k}"] for k in ("videos", "teachback", "mcq", "tbs", "review") if f"{m}-{k}" in first]
        assert seq == sorted(seq), (m, seq)
        if f"{m}-quiz" in first:
            assert first[f"{m}-quiz"] >= (date.fromisoformat(first[f"{m}-review"]) + timedelta(days=3)).isoformat()
        elif f"{m}-review" in first:  # too close to the end for it: then it is reported
            assert f"{m}-quiz" in pl["overflow_tasks"], m


async def main():
    s = store.create_subject("Test exam", "")
    sid = s["id"]
    store._write(P.course_path(sid), COURSE)
    start = date(2027, 3, 1)  # a Monday
    exam = start + timedelta(days=30)

    pl = P.build(sid, exam.isoformat(), 120, 240, today=start, today_min=60)
    ids = [t["id"] for t in pl["tasks"]]
    # Finished modules aren't re-taught; the weak one gets a rework, the strong one doesn't.
    assert "U1-M1-videos" not in ids and "U1-M1-rework" in ids and "U1-M2-rework" not in ids, ids
    assert ids.index("U1-M1-rework") > ids.index("ME1-review")
    assert P.budget(pl, start) == 60 and P.budget(pl, start + timedelta(days=5)) == 240
    check_schedule(pl, start)
    assert pl["overflow_min"] == 0

    # Pins: the last simulated exam on a long day ~5 days out, the first a week earlier, reviews next day.
    pins = P._pin_dates(pl)
    where = {e["task"]: iso for iso, es in pl["schedule"].items() for e in es}
    assert where["SE2"] == pins["last_sim"].isoformat() and P.budget(pl, pins["last_sim"]) >= 240
    assert where["SE2-review"] == (pins["last_sim"] + timedelta(days=1)).isoformat()
    assert where["SE1"] == pins["first_sim"].isoformat()
    assert where["final-day"] == (exam - timedelta(days=1)).isoformat()
    assert pl["schedule"][where["final-day"]] == [{"task": "final-day", "minutes": 60}]

    # Today's view and completing an item.
    v = P.day_view(pl, start)
    assert v["budget"] == 60 and v["entries"] and not v["entries"][0]["done"]
    first_task = v["entries"][0]["task"]
    out = P.complete(sid, first_task, today=start)
    assert out["task"]["done"] and P.day_view(out["plan"], start)["entries"][0]["done"]
    assert P.logged_today(out["plan"], start) == out["task"]["minutes"]

    # A low first attempt at a module's MCQs adds a rework session the day after the review.
    pl = P.current(sid, today=start)
    for t in pl["tasks"]:
        if t["id"] in ("U1-M3-videos", "U1-M3-teachback"):
            P.complete(sid, t["id"], today=start)
    out = P.complete(sid, "U1-M3-mcq", correct=8, total=20, today=start)
    assert [t["id"] for t in out["added"]] == ["U1-M3-rework"], out["added"]
    assert out["task"]["result"] == {"correct": 8, "total": 20}
    pl = out["plan"]
    check_schedule(pl, start)
    where = {e["task"]: iso for iso, es in pl["schedule"].items() for e in es}
    assert where["U1-M3-rework"] > where["U1-M3-review"], where
    # A decent first attempt adds nothing.
    out = P.complete(sid, "U2-M1-mcq", correct=15, total=20, today=start)
    assert not out["added"]

    # Undo takes back today's completion.
    pl = P.undo(sid, "U2-M1-mcq", today=start)
    t = next(t for t in pl["tasks"] if t["id"] == "U2-M1-mcq")
    assert not t["done"] and t["done_min"] == 0

    # Partial progress on a split task.
    out = P.complete(sid, "U1-M3-tbs", minutes=10, today=start)
    assert not out["task"]["done"] and out["task"]["done_min"] == 10

    # Skipping days: everything still open moves forward; the past keeps nothing.
    later = start + timedelta(days=4)
    pl = P.current(sid, today=later)
    assert pl["packed_on"] == later.isoformat()
    assert min(pl["schedule"]) >= later.isoformat()
    check_schedule(pl, later)

    # A day off and a long day re-plan around them.
    pl = P.update_settings(sid, day=later.isoformat(), day_min=0, today=later)
    assert later.isoformat() not in pl["schedule"]
    pl = P.update_settings(sid, day=later.isoformat(), day_min=None, today=later)
    assert later.isoformat() in pl["schedule"]

    # The calendar: every day from the plan's first to the day before the exam, once each. The days gone by
    # hold what was ticked off on them, the days from today on what is planned, and nothing else.
    cal = P.calendar(pl, later)
    assert (cal["first"], cal["today"], cal["exam_date"]) == (start.isoformat(), later.isoformat(), exam.isoformat())
    assert [d["date"] for d in cal["days"]] == [(start + timedelta(days=i)).isoformat() for i in range(30)]
    by_date = {d["date"]: d for d in cal["days"]}
    first_day = by_date[start.isoformat()]
    assert [(e["task"], e["minutes"]) for e in first_day["entries"]] == \
        [(e["task"], e["minutes"]) for e in pl["log"] if e["date"] == start.isoformat()]
    assert first_day["entries"] and all(e["done"] for e in first_day["entries"])
    assert first_day["minutes_done"] == P.logged_today(pl, start) and first_day["minutes_left"] == 0
    assert first_day["custom"] and first_day["budget"] == 60 and not by_date[later.isoformat()]["custom"]
    for i in range(1, 4):  # the days skipped: nothing done, and nothing left planned on them
        assert by_date[(start + timedelta(days=i)).isoformat()]["entries"] == []
    for d in cal["days"]:
        if d["date"] >= later.isoformat():
            assert [(e["task"], e["minutes"]) for e in d["entries"]] == \
                [(e["task"], e["minutes"]) for e in pl["schedule"].get(d["date"], [])], d["date"]
            assert not any(e["done"] for e in d["entries"])
    # A square has room for a few words an item: the module and what it is, or the item's own short name.
    short = {e["task"]: e["short"] for d in cal["days"] for e in d["entries"]}
    assert short["U1-M3-mcq"] == "U1-M3 MCQs" and short["U2-M1-teachback"] == "U2-M1 teach-back"
    assert short["U2-M2-review"] == "U2-M2 misses" and short["U2-M1-quiz"] == "U2-M1 recall quiz"
    assert short["U1-M1-rework"] == "U1-M1 rework" and short["U2-practice-review"] == "U2 practice test misses"
    assert short["U2-practice"] == "U2 practice test" and short["SE1"] == "Simulated Exam 1"
    assert short["ME1"] == "Mini Exam 1 (U1–U2)" and short["final-day"] == "Light review and exam logistics"
    # A day whose time was set for it alone says so; the day of the exam itself isn't one of the plan's days.
    pl = P.update_settings(sid, day=(later + timedelta(days=2)).isoformat(), day_min=30, today=later)
    cal = P.calendar(pl, later)
    changed = next(d for d in cal["days"] if d["date"] == (later + timedelta(days=2)).isoformat())
    assert changed["custom"] and changed["budget"] == 30 and exam.isoformat() not in [d["date"] for d in cal["days"]]
    pl = P.update_settings(sid, day=(later + timedelta(days=2)).isoformat(), day_min=None, today=later)

    # Too little time: the plan reports what no longer fits instead of overfilling days.
    pl = P.update_settings(sid, weekday_min=20, weekend_min=30, today=later)
    s = P.summary(pl, later)
    assert s["status"] == "behind" and s["overflow_min"] > 0
    check_schedule(pl, later)
    # ...and about how much more time a day would fit it back in: that much does, and the step below doesn't.
    more = s["short_per_day"]
    assert more in P.SHORT_STEPS and more > 5, more
    assert not P._lay_out(pl, later, more)["overflow_min"]
    assert P._lay_out(pl, later, P.SHORT_STEPS[P.SHORT_STEPS.index(more) - 1])["overflow_min"]
    assert f"About {P._fmt_min(more)} more a day would fit all of it back in." in P.prompt_block(pl, later)
    assert pl["schedule"] == P._lay_out(pl, later)["schedule"], "trying more time changes nothing in the plan"
    # No amount of extra time the planner tries is enough: it says what is over and leaves the rest out.
    pl = P.update_settings(sid, exam_date=(later + timedelta(days=2)).isoformat(), today=later)
    s = P.summary(pl, later)
    assert s["status"] == "behind" and s["short_per_day"] == 0 and "more a day" not in P.prompt_block(pl, later), s
    pl = P.update_settings(sid, exam_date=exam.isoformat(), today=later)
    pl = P.update_settings(sid, weekday_min=120, weekend_min=240, today=later)
    assert P.summary(pl, later)["short_per_day"] == 0 and not pl["overflow_min"]

    # A plan that is full to its last day: a few minutes over on one item push a whole exam and its review
    # off the end. The size of what fell off (hours) is not how far behind the plan is (minutes a day), and
    # the pace line used to give only the first, so it read as a swing of hours each time an item ran a
    # little long or short.
    edge_day, edge_exam = date(2027, 5, 3), date(2027, 6, 14)
    fixture = json.loads((Path(__file__).resolve().parent / "fixtures" / "course.json").read_text(encoding="utf-8"))

    def packed(weekday):
        trial = {"exam_date": edge_exam.isoformat(), "start": edge_day.isoformat(), "weekday_min": weekday,
                 "weekend_min": 2 * weekday, "overrides": {}, "tasks": P.build_tasks(fixture, 1.25), "log": []}
        P.pack(trial, edge_day)
        return trial

    # The most weekday time with which two hours of the made-up course don't fit in six weeks: just short.
    edge = packed(max(w for w in range(20, 61) if packed(w)["overflow_min"] >= 120))
    assert edge["short_per_day"] == 5, (edge["weekday_min"], edge["overflow_min"])
    edge_summary = P.summary(edge, edge_day, days=1)
    assert edge_summary["status"] == "behind" and edge_summary["short_per_day"] == 5
    for told in (P.prompt_block(edge, edge_day), _pace_text(edge_summary)):  # the tutor, at the start and after a tick
        assert "About 5m more a day would fit all of it back in." in told, told
    edge["weekday_min"] += 5
    edge["weekend_min"] += 5
    P.pack(edge, edge_day)
    assert not edge["overflow_min"] and edge["short_per_day"] == 0, "five more minutes a day and it all fits"
    # A plan saved before this figure was worked out gets it the next time the plan is read.
    pl = P.current(sid, today=later)
    del pl["short_per_day"]
    P.save_plan(sid, pl)
    assert P.current(sid, today=later)["short_per_day"] == 0 and "short_per_day" in P.load_plan(sid)

    # A missed simulated exam moves to the next free day that fits it, its review the day after.
    pins = P._pin_dates(pl)
    after = pins["first_sim"] + timedelta(days=1)
    pl = P.current(sid, today=after)
    where = {e["task"]: iso for iso, es in pl["schedule"].items() for e in es}
    assert where["SE1"] >= after.isoformat() and where["SE1-review"] > where["SE1"], where
    assert where["SE1"] != where["SE2"]

    # Tools the tutor uses.
    ctx = ToolContext(sid, "sess-1", lambda: None, lambda: 5)
    r = await ctx.run("get_plan", {"days": 3})
    assert not r.is_error and "Pace" in r.content and "[" in r.content, r.content
    r = await ctx.run("complete_plan_task", {"task_id": "U2-M1-mcq", "correct": 30, "total": 20})
    assert r.is_error
    r = await ctx.run("complete_plan_task", {"task_id": "nope"})
    assert r.is_error
    r = await ctx.run("complete_plan_task", {"task_id": "U2-M1-mcq", "correct": 9, "total": 20})
    assert not r.is_error and "U2-M1-rework" in r.content and r.events == [{"type": "plan"}], r.content
    r = await ctx.run("set_day_time", {"date": (after + timedelta(days=1)).isoformat(), "minutes": 0})
    assert not r.is_error

    # The tutor's prompt carries the plan, the coaching rules and the course record.
    pl = P.current(sid, today=after)
    text = build_system(store.get_subject(sid), store.load_progress(sid), [], "",
                        plan_text=P.prompt_block(pl, after, task_id="U2-M2-teachback"),
                        course_text=P.course_block(COURSE))[0]["text"]
    for needle in ("# Study plan", "# Coaching the study plan", "complete_plan_task", "[U2-M2-teachback]",
                   "opened this session for planned task", "first attempt at its MCQs 3/20", "Pace:"):
        assert needle in text, needle
    plain = build_system(store.get_subject(sid), store.load_progress(sid), [], "")[0]["text"]
    assert "Coaching the study plan" not in plain

    # No day long enough to sit a simulated exam (three-hour weekends): the two exams still go near the end
    # of the plan, a week apart, on the roomiest days. They used to land on its first two days.
    day0, exam_day = date(2027, 5, 3), date(2027, 6, 14)  # Monday to Monday, six weeks
    short = {"exam_date": exam_day.isoformat(), "start": day0.isoformat(), "weekday_min": 120, "weekend_min": 180,
             "overrides": {}, "tasks": P.build_tasks(COURSE, 1.25), "log": []}
    P.pack(short, day0)
    where = {e["task"]: date.fromisoformat(d) for d, es in short["schedule"].items() for e in es}
    assert where["SE2"] == date(2027, 6, 6) and where["SE1"] == date(2027, 5, 30), (where["SE1"], where["SE2"])
    assert where["SE1"].weekday() >= 5 and where["SE2"].weekday() >= 5, "the roomiest days are the weekend days"
    assert P.summary(short, day0, days=1)["status"] == "on_track"
    # With a day that is long enough, that day is still the one chosen (as before).
    short["weekend_min"] = 240
    P.pack(short, day0)
    where = {e["task"]: date.fromisoformat(d) for d, es in short["schedule"].items() for e in es}
    assert where["SE2"] == date(2027, 6, 6) and where["SE1"] == date(2027, 5, 30), (where["SE1"], where["SE2"])
    # A plan shorter than the usual lead time still places both, on or after its first day.
    brief = {**short, "exam_date": (day0 + timedelta(days=4)).isoformat(), "tasks": P.build_tasks(COURSE, 1.25)}
    P.pack(brief, day0)
    where = {e["task"]: date.fromisoformat(d) for d, es in brief["schedule"].items() for e in es}
    assert day0 <= where["SE1"] < where["SE2"] < day0 + timedelta(days=4), where

    # An item a little longer than the day (132 minutes into 120): filling the day would leave a part too short
    # to plan, so it used to go on no weekday at all and the days filled up with weak-area sessions instead.
    # Now it stops a short part's worth early and the rest follows the next day.
    long_course = {"provider": "Test", "units": [{"code": "U1", "title": "One", "modules": [
        {"code": "U1-M1", "title": "Long videos", "videos": 6, "video_min": 150, "mcqs": 20}]}]}
    tight = {"exam_date": exam_day.isoformat(), "start": day0.isoformat(), "weekday_min": 120, "weekend_min": 240,
             "overrides": {}, "tasks": P.build_tasks(long_course, 1.25), "log": []}
    videos = next(t for t in tight["tasks"] if t["id"] == "U1-M1-videos")
    assert videos["minutes"] == 132, videos["minutes"]
    P.pack(tight, day0)
    first_day = tight["schedule"][day0.isoformat()]
    assert first_day == [{"task": "U1-M1-videos", "minutes": 132 - P.SPLIT_MIN}], first_day
    second_day = tight["schedule"][(day0 + timedelta(days=1)).isoformat()]
    assert second_day[0] == {"task": "U1-M1-videos", "minutes": P.SPLIT_MIN}, second_day

    # --- The course platform is called what the course map calls it --------------------------------------
    pl = P.current(sid, today=after)
    assert pl["provider"] == "Test" and P.summary(pl, after, days=1)["provider"] == "Test"
    labels = {e["where"]: e["label"] for dv in [P.day_view(pl, after + timedelta(days=i)) for i in range(20)]
              for e in dv["entries"]}
    assert labels["course"].startswith("Test: ") and labels["tutor"].split(":")[0] in ("Tutor", "Final light review"), labels
    assert "finished in Test" in P.course_block(COURSE)
    assert "finished in the course platform" in P.course_block({**COURSE, "provider": ""})
    # A plan built before the name was kept with it picks the name up from the course map.
    del pl["provider"]
    P.save_plan(sid, pl)
    assert P.current(sid, today=after)["provider"] == "Test"

    # --- A course map is checked before it is used --------------------------------------------------------
    assert P.check_course(COURSE) == ([], []), P.check_course(COURSE)
    assert P.check_course([])[0] == ["the file must be one JSON object"]
    assert "units" in P.check_course({"provider": "X"})[0][0]

    def broken(change):
        course = {"units": [{"code": "U1", "title": "One", "modules": [module("U1-M1", "A"), module("U1-M2", "B")]}],
                  "exams": [{"code": "ME1", "title": "Mini", "after": "U1", "minutes": 60}]}
        change(course)
        return P.check_course(course)

    m0 = lambda c: c["units"][0]["modules"][0]  # noqa: E731
    errors, _ = broken(lambda c: m0(c).update(state="started"))
    assert errors == ['module U1-M1: "state" must be "new", "partial" or "done"'], errors
    errors, _ = broken(lambda c: m0(c).update(mcqs="twenty"))
    assert errors == ['module U1-M1: "mcqs" must be a number, 0 or more'], errors
    errors, _ = broken(lambda c: m0(c).pop("title"))
    assert errors == ['module U1-M1 needs a "title"'], errors
    errors, _ = broken(lambda c: m0(c).update(first_attempt={"correct": 30, "total": 20}))
    assert len(errors) == 1 and "first_attempt" in errors[0], errors
    errors, _ = broken(lambda c: c["units"][0].pop("modules"))
    assert errors == ['unit U1 needs a "modules" list (it may be empty)'], errors
    errors, _ = broken(lambda c: c["exams"][0].pop("minutes"))
    assert errors == ['exam ME1 needs "minutes" (how long it takes)'], errors
    errors, warnings = broken(lambda c: c["exams"][0].update(after="U9"))
    assert not errors and len(warnings) == 1 and "never planned" in warnings[0], warnings
    errors, warnings = broken(lambda c: c["units"][0]["modules"][1].update(code="U1-M1"))
    assert not errors and len(warnings) == 1 and "appears twice" in warnings[0], warnings

    # One that can't be used says what is wrong with it; the app used to fail on it with a bare KeyError.
    other = store.create_subject("Broken map", "")["id"]
    bad = {"units": [{"code": "U1", "title": "One", "modules": [{**module("U1-M1", "A"), "state": "started"}]}]}
    store._write(P.course_path(other), bad)
    try:
        P.load_course(other)
        raise AssertionError("a course map with an unknown state was accepted")
    except store.DamagedFile as e:
        assert "course.json" in str(e) and '"state" must be' in str(e) and "Nothing has been changed" in str(e), str(e)
    try:
        P.build(other, exam.isoformat(), 120, 240, today=start)
        raise AssertionError("a plan was built from a course map that can't be used")
    except store.DamagedFile:
        pass
    assert P.load_plan(other) is None

    # A plain course map: module codes with no unit in them, no video counts, no exams, no platform name.
    plain_course = {"units": [{"code": "Ch1", "title": "Chapter one", "modules": [
        {"code": "Limits", "title": "Limits", "video_min": 30, "mcqs": 10},
        {"code": "Derivatives", "title": "Derivatives", "mcqs": 12, "tbss": 1}]}]}
    assert P.check_course(plain_course) == ([], [])
    tasks = P.build_tasks(plain_course, 1.25)
    detail = next(t for t in tasks if t["id"] == "Limits-videos")["detail"]
    assert detail.startswith("The course platform → Ch1 → Limits → Concept Videos (30m at 1×)"), detail
    assert not any("Becker" in t["title"] + t["detail"] for t in tasks)
    store._write(P.course_path(other), plain_course)
    pl = P.build(other, exam.isoformat(), 120, 240, today=start)
    assert pl["provider"] == "" and P.day_view(pl, start)["entries"][0]["label"].startswith("Course: ")

    # The study day runs past midnight: work at 1 a.m. still belongs to the day it was started on.
    from datetime import datetime
    assert P.study_date(datetime(2027, 5, 4, 1, 30)) == date(2027, 5, 3)
    assert P.study_date(datetime(2027, 5, 4, 4, 0)) == date(2027, 5, 4)
    assert P.study_date(datetime(2027, 5, 3, 23, 59)) == date(2027, 5, 3)

    print("Plan tests passed.")


asyncio.run(main())
