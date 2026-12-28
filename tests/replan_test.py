"""Offline checks for a study plan that follows its changed course map: what is added, removed and re-timed, what is asked
about, and that nothing the learner has done is lost or passed on to another module.

    .venv\\Scripts\\python tests\\replan_test.py [courses]
"""

import copy
import json
import os
import random
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

os.environ["TUTOR_DATA_DIR"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from random_plans import MONDAY, check, random_course  # noqa: E402
from tutor import coursemap, replan, store  # noqa: E402
from tutor import plan as P  # noqa: E402

COURSES = int(sys.argv[1]) if len(sys.argv) > 1 else 40
DAY = timedelta(days=1)


def ok(what: str) -> None:
    print(f"ok  {what}", flush=True)


def refused(kind, call, *args, **kwargs) -> str:
    try:
        call(*args, **kwargs)
    except kind as e:
        return str(e)
    raise AssertionError(f"{call.__name__} should have refused {args} {kwargs}")


def module(code: str, title: str, **more) -> dict:
    return {"code": code, "title": title, "videos": 3, "video_min": 45, "mcqs": 20, "mcq_min": 40, "tbss": 2, "tbs_min": 30, **more}


COURSE = {"provider": "Bookkeeping Basics", "version": "V1", "units": [
    {"code": "U1", "title": "The books", "modules": [module("U1-M1", "Ledgers"), module("U1-M2", "Payables"),
                                                     module("U1-M3", "Receivables")]},
    {"code": "U2", "title": "The year end", "modules": [module("U2-M1", "Depreciation"), module("U2-M2", "Accruals")]}],
    "exams": [{"code": "SE1", "title": "Simulated Exam 1", "minutes": 240}]}


def learner(course: dict = COURSE, name: str = "Bookkeeping") -> str:
    """A subject with a plan, on whose first day U1-M1 was finished (its questions 8 of 20) and U1-M2 begun."""
    sid = store.create_subject(name)["id"]
    save_map(sid, course)
    P.build(sid, (MONDAY + 60 * DAY).isoformat(), 90, 180, today=MONDAY)
    for step in ("videos", "teachback", "tbs", "review"):
        P.complete(sid, f"U1-M1-{step}", today=MONDAY)
    P.complete(sid, "U1-M1-mcq", correct=8, total=20, missed=["Q3", "Q7"], note="Debits and credits swapped", today=MONDAY)
    P.complete(sid, "U1-M2-mcq", correct=6, total=10, today=MONDAY)  # half of its questions
    return sid


def save_map(sid: str, course: dict) -> str:
    text = coursemap.to_text(course)
    coursemap.save_course_text(sid, text)
    return coursemap.version(P.course_text(sid))


def changed(change) -> dict:
    course = copy.deepcopy(COURSE)
    change(course)
    return course


def follow(sid: str, course: dict | None = None, **what) -> dict:
    if course:
        save_map(sid, course)
    return replan.with_map(sid, today=MONDAY + DAY, **what)


def ids(items: list[dict]) -> list[str]:
    return [i["task"] for i in items]


def on_plan(plan: dict) -> dict[str, dict]:
    return {t["id"]: t for t in plan["tasks"]}


# --- Nothing to take over -----------------------------------------------------------------------------------------------
sid = learner()
plan = P.current(sid, MONDAY)
text = P.course_text(sid)
assert plan["map"] == coursemap.version(text), "the plan knows which map it was built from"
assert replan.differs(plan, COURSE, plan["map"], MONDAY) is None
coursemap.save_course_text(sid, json.dumps(COURSE, indent=4))  # laid out differently, and nothing else
assert replan.differs(plan, COURSE, coursemap.version(P.course_text(sid)), MONDAY) is None
plan.pop("map")  # a plan from before this was kept with it
assert replan.differs(plan, COURSE, "x", MONDAY) is None
# Such a plan has a session on misses even for a module without questions. Nobody has changed the map there.
video_only = changed(lambda c: c["units"][1]["modules"].__setitem__(1, {"code": "U2-M2", "title": "Accruals", "video_min": 45}))
plan = P.load_plan(learner(video_only, "Without questions"))
assert "U2-M2-review" not in on_plan(plan) and replan.differs(plan, video_only, "x", MONDAY) is None
plan["tasks"].insert(20, {**P._find(plan, "U2-M1-review"), "id": "U2-M2-review", "title": "Work through U2-M2 Accruals misses",
                          "module": "U2-M2"})
assert replan.differs(plan, video_only, "x", MONDAY)["removed"] == 1
plan.pop("map")
assert replan.differs(plan, video_only, "x", MONDAY) is None
# And the test of a unit that was finished before the plan once more for each exam that covers it.
finished = changed(lambda c: c["units"][0].update(modules=[
    module("U1-M1", "Ledgers", state="done", first_attempt={"correct": 5, "total": 10})]))
finished["exams"] = [{"code": f"ME{n}", "title": f"Mini exam {n}", "covers": ["U1", "U2"][:n], "after": f"U{n}", "minutes": 60}
                     for n in (1, 2)]
twice = store.create_subject("Tested twice")["id"]
save_map(twice, finished)
plan = P.build(twice, (MONDAY + 60 * DAY).isoformat(), 90, 180, today=MONDAY)
tests = [t["id"] for t in plan["tasks"] if t["kind"] in ("practice", "rework")]
assert tests == ["U1-practice", "U1-M1-rework", "U2-practice"], tests
plan["tasks"] += [{**P._find(plan, tid), "id": f"{tid}-2"} for tid in ("U1-practice", "U1-practice-review", "U1-M1-rework")]
assert replan.differs(plan, finished, "x", MONDAY)["removed"] == 3
plan.pop("map")
assert replan.differs(plan, finished, "x", MONDAY) is None
ok("a map that only looks different, or was the plan's all along, changes nothing")

# --- A module more, one fewer, more questions in a third ------------------------------------------------------------------


def edit(c):
    c["units"][0]["modules"][0]["title"] = "Ledgers and journals"  # a word more: still the same module
    c["units"][0]["modules"][2].update(mcqs=30, mcq_min=60)
    c["units"][1]["modules"][1:] = [module("U2-M3", "Stock counts")]


before = P.load_plan(sid)
seen = save_map(sid, changed(edit))
out = follow(sid, seen=seen)
assert ids(out["added"]) == [f"U2-M3-{k}" for k in ("videos", "teachback", "mcq", "tbs", "review", "quiz")], out["added"]
assert ids(out["removed"]) == [f"U2-M2-{k}" for k in ("videos", "teachback", "mcq", "tbs", "review", "quiz")], out["removed"]
assert out["retimed"] == [{"task": "U1-M3-mcq", "title": "U1-M3 Receivables MCQs, first attempt", "before": 40, "after": 60}]
assert (out["renamed"], out["questions"], out["done_but_gone"], out["done"]) == ([], [], [], 5), out
assert out["before"]["status"] == "on_track" and out["after"]["main_finish"] >= out["before"]["main_finish"]
assert replan.differs(before, changed(edit), seen, MONDAY) == {"added": 6, "removed": 6, "retimed": 1, "renamed": 0,
                                                               "moved": 0, "done_but_gone": 0, "questions": 0}
assert {**P.load_plan(sid), "packed_on": ""} == {**P.current(sid, MONDAY + DAY), "packed_on": ""}
assert "U2-M2-videos" in on_plan(P.load_plan(sid)) and not P.plan_copies(sid), "looking at it changes nothing"

out = follow(sid, seen=seen, save=True)
now, was = on_plan(P.load_plan(sid)), on_plan(before)
assert "U2-M3-videos" in now and "U2-M2-videos" not in now and now["U1-M3-mcq"]["minutes"] == 60
for tid in ("U1-M1-videos", "U1-M1-mcq", "U1-M1-review"):
    assert {k: now[tid].get(k) for k in replan._OWN} == {k: was[tid].get(k) for k in replan._OWN}, tid
assert now["U1-M1-mcq"]["result"] == {"correct": 8, "total": 20} and "Debits" in now["U1-M1-mcq"]["note"]
assert now["U1-M1-mcq"]["title"] == "U1-M1 Ledgers and journals MCQs, first attempt", "the map's own wording"
assert now["U1-M2-mcq"]["done_min"] == 20 and now["U1-M2-mcq"]["result"] == {"correct": 6, "total": 10}
assert "U1-M1-rework" in now and P.load_plan(sid)["log"] == P.current(sid, MONDAY + DAY)["log"]
assert [(e["date"], e["task"], e["minutes"]) for e in P.load_plan(sid)["log"]] == \
    [(e["date"], e["task"], e["minutes"]) for e in before["log"]]
assert (P.load_plan(sid)["exam_date"], P.load_plan(sid)["weekday_min"], P.load_plan(sid)["map"]) == \
    (before["exam_date"], 90, seen)
assert replan.differs(P.load_plan(sid), changed(edit), "another version", MONDAY) is None, "taken over: nothing left to do"
assert [c["before"] for c in P.plan_copies(sid)] == ["taking over the changed course map"]
P.restore(sid, P.plan_copies(sid)[0]["id"], today=MONDAY + DAY)
assert "U2-M2-videos" in on_plan(P.load_plan(sid)), "and the plan as it was can be put back"
ok("a changed map: what is added, removed and re-timed; everything done is kept, with its scores, notes and log")

assert "changed since you looked" in refused(coursemap.Stale, follow, sid, seen="an old version", save=True)
ok("a map that has changed since it was looked at isn't taken over")

# --- Modules that were renumbered are asked about ----------------------------------------------------------------------------


def one_first(c):
    c["units"][0]["modules"].insert(0, module("U1-M1", "What a business is"))
    for i, m in enumerate(c["units"][0]["modules"][1:], 2):
        m["code"] = f"U1-M{i}"


sid = learner(name="Renumbered")
out = follow(sid, changed(one_first))
assert [(q["old"], q["old_title"], q["new"], q["new_title"]) for q in out["questions"]] == [
    ("U1-M1", "Ledgers", "U1-M2", "Ledgers"), ("U1-M2", "Payables", "U1-M3", "Payables")], out["questions"]
assert "Watch U1-M1 Ledgers videos" in out["questions"][0]["items"] and out["questions"][0]["what"] == "module"
assert "U1-M1, U1-M2" in refused(replan.Unanswered, follow, sid, save=True)
one = follow(sid, renamed={"U1-M1": "U1-M2"})
assert [q["old"] for q in one["questions"]] == ["U1-M2"], "one answer at a time will do"

out = follow(sid, renamed={"U1-M1": "U1-M2", "U1-M2": "U1-M3"}, save=True)
now = on_plan(out["plan"])
assert now["U1-M2-videos"]["done"] and now["U1-M2-mcq"]["result"] == {"correct": 8, "total": 20} and out["done"] == 5
assert not now["U1-M1-videos"]["done"] and not now["U1-M4-videos"]["done"] and now["U1-M3-mcq"]["done_min"] == 20
assert now["U1-M2-rework"]["after"] == "U1-M2-review" and now["U1-M2-rework"]["title"].startswith("Rework U1-M2 (first attempt 40%")
assert {e["task"] for e in out["plan"]["log"]} == {f"U1-M2-{k}" for k in ("videos", "teachback", "tbs", "review", "mcq")} | {"U1-M3-mcq"}
assert {(r["old"], r["new"]) for r in out["renamed"]} == {("U1-M1", "U1-M2"), ("U1-M2", "U1-M3"), ("U1-M3", "U1-M4")}
ok("a module put in first: the others keep what was done on them, once it is clear which is which")

# The same, but they say that they are other modules: nothing is ticked off that wasn't done, and nothing done is lost.
sid = learner(name="Others")
out = follow(sid, changed(one_first), renamed={"U1-M1": None, "U1-M2": None}, save=True)
now = on_plan(out["plan"])
assert not any(now[f"U1-M{n}-{k}"]["done"] for n in (1, 2, 3, 4) for k in ("videos", "teachback", "mcq", "tbs", "review"))
assert now["U1-M1-videos-old"]["done"] and now["U1-M1-videos-old"]["gone"] is True and "module" not in now["U1-M1-videos-old"]
assert set(ids(out["done_but_gone"])) == {f"U1-M1-{k}" for k in ("videos", "teachback", "mcq", "tbs", "review")} | {"U1-M2-mcq"}
first = P.calendar(out["plan"], MONDAY + DAY)["days"][0]
assert len(first["entries"]) == 6 and all(e["done"] for e in first["entries"]), "the day they were done on still shows them"
assert not P.summary(out["plan"], MONDAY + DAY)["left_out"], "it isn't the learner who left them out"
assert "U1-M1 What a business is: 20 MCQs, 2 TBSs; not started" in P.course_block(P.load_course(sid), out["plan"])
assert follow(sid)["questions"] == [], "and it isn't asked again"
ok("a module that isn't the same after all starts afresh; what was done under its code stays as history")

# Another title under the same code: asked about, if anything has been done on it.
sid = learner(name="Retitled")
out = follow(sid, changed(lambda c: (c["units"][0]["modules"][0].update(title="Trial balances"),
                                     c["units"][1]["modules"][0].update(title="Petty cash"))))
assert [(q["old"], q["new"], q["new_title"]) for q in out["questions"]] == [("U1-M1", "U1-M1", "Trial balances")], out["questions"]
for answer, done in (("U1-M1", True), (None, False)):
    assert on_plan(follow(sid, renamed={"U1-M1": answer})["plan"])["U1-M1-videos"]["done"] is done
assert "no module U9-M9" in refused(ValueError, follow, sid, renamed={"U1-M1": "U9-M9"})
assert "no module SE1" in refused(ValueError, follow, sid, renamed={"U1-M1": "SE1"})
assert "can't both be" in refused(ValueError, follow, sid, renamed={"U1-M1": "U1-M2", "U1-M2": "U1-M2"})
ok("another title under the same code is asked about too, and answers that can't be are refused")


# A unit put in first, where every unit begins with a module of the same title: code and title fit the wrong one then.
def with_units(*units):
    return {**COURSE, "units": [{"code": f"U{n}", "title": title, "modules": [
        module(f"U{n}-M1", "Introduction"), module(f"U{n}-M2", second)]} for n, (title, second) in enumerate(units, 1)]}


sid = learner(with_units(("The books", "Ledgers"), ("The year end", "Accruals")), "Introductions")
out = follow(sid, with_units(("What a business is", "Owners"), ("The books", "Ledgers"), ("The year end", "Accruals")))
assert [(q["old"], q["new"]) for q in out["questions"]] == [("U1-M1", "U2-M1"), ("U1-M2", "U2-M2")], out["questions"]
now = on_plan(follow(sid, renamed={"U1-M1": "U2-M1", "U1-M2": "U2-M2"}, save=True)["plan"])
assert [now[f"U{n}-M1-videos"]["done"] for n in (1, 2, 3)] == [False, True, False]
assert not follow(sid, with_units(("Owners", "Owners"), ("The books", "Ledgers"), ("The year end", "Accruals")))["questions"]
ok("where every unit has a module of one title, it is the one of the unit that the others are in")

# --- Only names have changed: the plan takes them over by itself, unless it may be another module -----------------------------
sid = learner(name="Names")
seen = save_map(sid, changed(lambda c: (c.update(provider="Summit Review"), c["exams"][0].update(title="Mock exam"),
                                        c["units"][0]["modules"][0].update(title="Ledgers and journals"),
                                        c["units"][1]["modules"][0].update(title="Petty cash"))))
before = P.load_plan(sid)
assert replan.differs(before, P.load_course(sid), seen, MONDAY) is None, "nothing to ask"
assert replan.take_words(sid, MONDAY) and not replan.take_words(sid, MONDAY), "once is enough"
after = P.load_plan(sid)
now = on_plan(after)
assert now["U1-M1-videos"]["title"] == "Watch U1-M1 Ledgers and journals videos" and now["U1-M1-videos"]["done"]
assert now["U2-M1-teachback"]["title"] == "Teach back U2-M1 Petty cash" and now["SE1"]["title"] == "Mock exam"
assert (after["provider"], after["map"], after["log"]) == ("Summit Review", seen, before["log"])
assert after["schedule"] == before["schedule"] and not P.plan_copies(sid), "nothing moves, so there is nothing to put back"
save_map(sid, changed(lambda c: c["units"][0]["modules"][0].update(title="Trial balances")))
assert replan.differs(after, P.load_course(sid), "x", MONDAY) == {
    "added": 0, "removed": 0, "retimed": 0, "renamed": 0, "moved": 0, "done_but_gone": 0, "questions": 1}
assert not replan.take_words(sid, MONDAY) and on_plan(P.load_plan(sid)) == now, "they have done U1-M1: is this still that?"
save_map(sid, changed(lambda c: c["units"][0]["modules"][2].update(mcqs=30, mcq_min=60)))
assert not replan.take_words(sid, MONDAY), "this is more than a name"
ok("names put right in the map are taken over at once; what could be another module is asked about")

# --- The same modules in another order ---------------------------------------------------------------------------------------
sid = learner(name="Order")


def names(items: list[dict]) -> list[str]:
    return [i["title"] for i in items]


def in_order(change, **what) -> list[str]:
    out = follow(sid, changed(change), **what)
    assert not any(out[k] for k in ("added", "removed", "retimed", "renamed", "done_but_gone", "questions")), out
    return names(out["moved"])


def first_day(task: str) -> str:
    return next(day for day, entries in sorted(P.load_plan(sid)["schedule"].items()) if task in [e["task"] for e in entries])


assert first_day("U1-M2-videos") < first_day("U1-M3-videos")
assert in_order(lambda c: c["units"][0]["modules"].reverse()) == ["U1-M3 Receivables", "U1-M2 Payables", "U1-M1 Ledgers"], (
    "of U1-M1 there is still a quiz to do")
assert replan.differs(P.load_plan(sid), P.load_course(sid), "x", MONDAY)["moved"] == 3 and not replan.take_words(sid, MONDAY)
swap = lambda c: c["units"][0]["modules"].insert(1, c["units"][0]["modules"].pop())  # noqa: E731
assert in_order(swap) == ["U1-M3 Receivables", "U1-M2 Payables"], "only what has another place is named"
assert in_order(lambda c: c["units"].reverse())[:3] == ["U2-M1 Depreciation", "U2-M2 Accruals", "U2 practice test"]
assert in_order(lambda c: c["units"][1]["modules"].insert(0, c["units"][0]["modules"].pop())) == [
    "U1 practice test", "U1-M3 Receivables"], "the unit's test comes before the module that has left it"
assert in_order(lambda c: None) == []
assert in_order(swap, save=True) and first_day("U1-M3-videos") < first_day("U1-M2-videos")
assert replan.differs(P.load_plan(sid), P.load_course(sid), "x", MONDAY) is None and P.plan_copies(sid)
mini = changed(lambda c: c["exams"].append({"code": "ME1", "title": "Mini Exam 1", "minutes": 60, "after": "U2", "covers": ["U2"]}))
save_map(sid, mini)
P.build(sid, (MONDAY + 60 * DAY).isoformat(), 90, 180, today=MONDAY)
mini["exams"][1].update(after="U1")
assert names(follow(sid, mini)["moved"]) == [
    "Mini Exam 1 (U2)", "U2-M1 Depreciation", "U2-M2 Accruals", "U2 practice test"], "an exam that comes after another unit"
mini["exams"][1].update(after="U2", simulated=True)
assert names(follow(sid, mini)["moved"]) == ["Simulated Exam 1", "Mini Exam 1 (U2)"], "or that is kept for the last days"
ok("what comes in another order is said, and the plan follows it when it is told to")

# A map without titles, which come later: the plan goes by the codes until then, and nobody is asked whether U1-M1 is U1-M1.
nameless = changed(lambda c: [x.update(title="") for u in c["units"] for x in (u, *u["modules"])] + [c["exams"][0].update(title="")])
sid = learner(nameless, "Nameless")
said = [t["title"] + t["detail"] for t in P.load_plan(sid)["tasks"]]
assert not [x for x in said if "  " in x or " ," in x], "no gaps where a title would be"
assert {"Watch U1-M1 videos", "Recall quiz: U1-M1", "SE1", "Review SE1"} <= {t["title"] for t in P.load_plan(sid)["tasks"]}
assert "\n  - U1-M3: 20 MCQs, 2 TBSs; not started" in P.course_block(P.load_course(sid), P.load_plan(sid))
more = follow(sid, changed(lambda c: ([x.update(title="") for u in c["units"] for x in u["modules"]],
                                      c["units"][1]["modules"].append(module("U2-M3", "")))))
assert more["questions"] == more["renamed"] == [] and len(more["added"]) == 6, more["questions"]
save_map(sid, COURSE)
assert replan.take_words(sid, MONDAY) and on_plan(P.load_plan(sid))["U1-M1-videos"]["title"] == "Watch U1-M1 Ledgers videos"
assert on_plan(P.load_plan(sid))["U1-M1-videos"]["done"]
ok("a map without titles makes a plan that goes by the codes, and takes the titles when they come")

# --- Done, but no longer in the map ----------------------------------------------------------------------------------------
sid = learner(name="Taken out")
fewer = changed(lambda c: c["units"][0]["modules"].pop(0))
out = follow(sid, fewer, save=True)
now = on_plan(out["plan"])
assert len(out["done_but_gone"]) == 5 and now["U1-M1-mcq"]["done"] and now["U1-M1-mcq"]["gone"] == "Ledgers"
assert "U1-M1-quiz" not in now and "U1-M1-rework" not in now, "what was still open of it is off the plan"
assert out["plan"]["log"] and P.progress(out["plan"])["done_min"] == P.progress(before)["done_min"]
# Another module takes its code: it doesn't inherit anything. Its own module comes back: everything is as it was.
other = follow(sid, changed(lambda c: c["units"][0]["modules"].__setitem__(0, module("U1-M1", "Petty cash"))))
assert [q["old"] for q in other["questions"]] == ["U1-M1"]
now = on_plan(follow(sid, renamed={"U1-M1": None}, save=True)["plan"])
assert not now["U1-M1-videos"]["done"] and now["U1-M1-videos-old"]["done"]
sid = learner(name="Taken out by mistake")
follow(sid, fewer, save=True)
back = follow(sid, COURSE, save=True)
now = on_plan(back["plan"])
assert now["U1-M1-videos"]["done"] and "gone" not in now["U1-M1-videos"] and now["U1-M1-mcq"]["result"] == {"correct": 8, "total": 20}
assert back["done_but_gone"] == [] and "U1-M1-quiz" in ids(back["added"])
ok("what was done stays when its module leaves the map, comes back with it, and is never another module's")

# A part of an item, with other numbers: as many questions are done as before.
sid = learner(name="More questions")
out = follow(sid, changed(lambda c: c["units"][0]["modules"][1].update(mcqs=40, mcq_min=80)))
t = on_plan(out["plan"])["U1-M2-mcq"]
assert (t["minutes"], t["done_min"], t["done"]) == (80, 20, False), "10 of 40 questions, not half"
out = follow(sid, changed(lambda c: c["units"][0]["modules"][1].update(mcqs=8, mcq_min=16)))
t = on_plan(out["plan"])["U1-M2-mcq"]
assert not t["done"] and 0 < P.remaining(t) <= 10, "it is for them to say that it's finished"
# A module they have marked as finished in the map: nothing of it is planned any more, and what was done stays.
out = follow(sid, changed(lambda c: c["units"][0]["modules"][1].update(state="done")))
assert "U1-M2-videos" in ids(out["removed"]) and ids(out["done_but_gone"]) == ["U1-M2-mcq"]
assert not any(P.is_open(t) for t in out["plan"]["tasks"] if t.get("module") == "U1-M2")
assert out["questions"] == []
ok("a partly done item keeps what was done of it, and a module marked as finished has nothing more planned")

# A unit's code given to other modules: its practice test isn't ticked off for them.
sid = learner(name="Units")
P.complete(sid, "U2-practice", correct=20, total=30, today=MONDAY)
out = follow(sid, changed(lambda c: c["units"].__setitem__(1, {"code": "U2", "title": "Payroll", "modules": [
    module("U2-M7", "Wages"), module("U2-M8", "Withholding")]})))
now = on_plan(out["plan"])
assert not now["U2-practice"]["done"] and [t["gone"] for t in out["plan"]["tasks"] if t["title"] == "U2 practice test" and t["done"]] == [True]
out = follow(sid, changed(lambda c: (c["units"][1].update(code="U3"),
                                     [m.update(code=m["code"].replace("U2", "U3")) for m in c["units"][1]["modules"]])))
now = on_plan(out["plan"])
assert now["U3-practice"]["done"] and now["U3-practice"]["result"] == {"correct": 20, "total": 30} and "U2-practice" not in now
ok("a unit's practice test goes where its modules went")

# --- What can't be done ------------------------------------------------------------------------------------------------------
book = {"kind": "book", "title": "Keeping the Books", "units": [{"code": "P1", "title": "One", "modules": [
    {"code": "Ch1", "title": "Ledgers", "pages": 20, "questions": 10}]}]}
assert "Build the plan again" in refused(ValueError, follow, sid, book)
assert replan.differs(P.load_plan(sid), book, "x", MONDAY) is None
P.course_path(sid).unlink()
assert "no course map" in refused(ValueError, follow, sid)
bare = store.create_subject("Without a plan")["id"]
save_map(bare, COURSE)
assert "No study plan" in refused(ValueError, follow, bare)
ok("a book's map for a course's plan, no map, no plan: refused in words")

# Times that go by what things really take stay that way.
sid = learner(name="Timed")
plan = P.load_plan(sid)
plan["takes"] = {"mcq": 1.5}
for t in plan["tasks"]:
    if t["kind"] == "mcq" and not t["done"]:
        P._take_times(t, 1.5)
P.save_plan(sid, plan)
assert replan.differs(plan, COURSE, "x", MONDAY) is None
out = follow(sid, changed(lambda c: c["units"][1]["modules"][0].update(mcq_min=60)))
assert out["retimed"] == [{"task": "U2-M1-mcq", "title": "U2-M1 Depreciation MCQs, first attempt", "before": 60, "after": 90}]
ok("items planned by the time they really take keep their times")

# So does the order of a module's steps, which is the learner's choice and no change of the map.
sid = learner(name="Questions first")
P.update_settings(sid, questions_first=True, today=MONDAY)
assert replan.differs(P.load_plan(sid), COURSE, "x", MONDAY) is None
save_map(sid, changed(lambda c: c.update(notes="Bring a calculator.")))
assert not replan.take_words(sid, MONDAY), "nothing on the plan reads differently, whatever was done in the other order"
out = follow(sid, changed(edit), save=True)
now = ids([{"task": t["id"]} for t in out["plan"]["tasks"]])
assert out["moved"] == [] and now.index("U2-M3-tbs") < now.index("U2-M3-teachback") < now.index("U2-M3-review")
assert "Start from anything you missed" in on_plan(out["plan"])["U2-M3-teachback"]["detail"]
# Simulations that were begun and have left the map are history: the teach-back comes after the questions there still are.
sid = learner(name="Simulations taken out")
P.complete(sid, "U1-M2-tbs", minutes=10, today=MONDAY)
follow(sid, changed(lambda c: c["units"][0]["modules"][1].pop("tbss")), save=True)
now = [t["id"] for t in P.update_settings(sid, questions_first=True, today=MONDAY + DAY)["tasks"]]
assert now.index("U1-M2-teachback") == now.index("U1-M2-mcq") + 1 and now[-1] == "U1-M2-tbs"
ok("a plan with the questions first keeps that order when it follows a changed map")


# --- Made-up courses and changes, drawn at random --------------------------------------------------------------------------------


def named(rng: random.Random) -> str:
    return " ".join("".join(rng.choice("bdfgklmnprstvz") + rng.choice("aeiou") for _ in range(4)).title() for _ in range(2))


def modules(course: dict) -> dict[str, dict]:
    return {m["code"]: m for u in course["units"] for m in u["modules"]}


def shake(course: dict, rng: random.Random, new_uid) -> dict:
    """The map after a few of the things that happen to one. "_uid" says which module is really which."""
    course = copy.deepcopy(course)
    for _ in range(rng.randint(1, 4)):
        u = rng.choice(course["units"])
        mods = u["modules"]
        m = rng.choice(mods) if mods else None
        what = rng.choice(("insert", "drop", "word", "swap", "numbers", "finished", "replace", "fewer kinds"))
        renumber = rng.random() < 0.7
        if what == "insert":
            mods.insert(rng.randint(0, len(mods)), {"code": f"{u['code']}-M{len(mods) + 20}", "title": named(rng), "mcqs": 12,
                                                    "questions": 5, "pages": 9, "_uid": new_uid()})
        elif not m:
            continue
        elif what == "drop" and len(mods) > 1:
            mods.remove(m)
        elif what == "word":
            m["title"] += " explained"
        elif what == "swap":
            rng.shuffle(mods)
        elif what == "numbers":
            m.update(mcqs=rng.randint(5, 90), questions=rng.randint(3, 40), video_min=rng.randint(5, 260))
            renumber = False
        elif what == "finished":
            m["state"] = "done"
        elif what == "replace":
            mods[mods.index(m)] = {"code": m["code"], "title": named(rng), "mcqs": 30, "questions": 8, "_uid": new_uid()}
        else:
            for k in ("tbss", "video_min", "scenarios"):
                m.pop(k, None)
        if renumber:
            for i, x in enumerate(mods, 1):
                x["code"] = f"{u['code']}-M{i}"
    return course


def item_of(t: dict, code_uid: dict[str, int]) -> tuple | None:
    """What an item is, whatever its code: (its module's _uid, what is done with it)."""
    return (code_uid[t["module"]], t["id"].removeprefix(t["module"])) if t.get("module") in code_uid else None


asked = kept = histories = 0
for n in range(COURSES):
    rng = random.Random(1000 + n)
    counter = iter(range(10_000))
    course = random_course(rng)
    for m in modules(course).values():
        m.update(title=named(rng), _uid=next(counter))
    today = MONDAY
    plan = {"exam_date": (today + 90 * DAY).isoformat(), "start": today.isoformat(), "weekday_min": 120, "weekend_min": 240,
            "video_speed": 1.25, "questions_first": n % 2 == 1, "overrides": {}, "tasks": P.build_tasks(course, 1.25, n % 2 == 1),
            "log": [],
            **({"kind": "book"} if P.is_book(course) else {})}
    P.pack(plan, today)
    for step in range(3):
        for _ in range(rng.randint(0, 12)):  # some work
            t = rng.choice([t for t in plan["tasks"] if P.is_open(t)] or plan["tasks"])
            total = rng.randint(1, t.get("counts") or 30)
            try:
                P.tick(plan, t["id"], today, rng.choice(("done", "done", "done", "covered", "skipped")),
                       finished=rng.choice((True, True, None, False)), correct=rng.randint(0, total), total=total, note="Noted")
            except ValueError:
                pass
        P.pack(plan, today)
        new_map = shake(course, rng, lambda: next(counter))
        told = f"course {1000 + n}, change {step + 1}"
        uid_was = {c: m["_uid"] for c, m in modules(course).items()}
        uid_now = {c: m["_uid"] for c, m in modules(new_map).items()}
        code_now = {uid: c for c, uid in uid_now.items()}
        report, answers = {"questions": [{}]}, {}
        for _ in range(3):  # they know which module is which, and say so when asked
            new, report = replan.follow(plan, new_map, today, answers)
            asked += len(report["questions"])
            # (One that isn't in the last map any more left it earlier, and what has its code now is another.)
            answers |= {q["old"]: code_now.get(uid_was.get(q["old"])) for q in report["questions"]}
            if not report["questions"]:
                break
        assert not report["questions"], (told, report["questions"])
        P.pack(new, today)
        check(new, today, told)
        by_item = {item_of(t, uid_now): t for t in new["tasks"] if item_of(t, uid_now)}
        for t in plan["tasks"]:
            item = item_of(t, uid_was)
            if item and t["done"]:
                x = by_item.get(item)
                assert x is None or {k: x.get(k) for k in replan._OWN} == {k: t.get(k) for k in replan._OWN}, (told, t["id"], x)
                kept += x is not None
                histories += x is None
        had = {item_of(t, uid_was) for t in plan["tasks"] if replan._touched(t)}
        for item, t in by_item.items():
            assert not replan._touched(t) or t["kind"] == "rework" or item in had, f"{told}: {t['id']} was never done"
        assert sum(t["done"] for t in new["tasks"]) == sum(t["done"] for t in plan["tasks"]), f"{told}: ticks were lost or made up"
        assert [(e["date"], e["minutes"], e["progress"]) for e in new["log"]] == \
            [(e["date"], e["minutes"], e["progress"]) for e in plan["log"]], told
        assert {e["task"] for e in new["log"]} <= set(on_plan(new)) and len(on_plan(new)) == len(new["tasks"]), told
        again, nothing = replan.follow(new, new_map, today)
        assert not any(nothing[k] for k in ("added", "removed", "retimed", "renamed", "done_but_gone", "questions")), (told, nothing)
        assert [t["id"] for t in again["tasks"]] == [t["id"] for t in new["tasks"]], told
        plan, course, today = new, new_map, today + DAY
        P.pack(plan, today)
assert asked > COURSES / 2 and kept > COURSES and histories > COURSES / 10, (asked, kept, histories)
ok(f"{COURSES} made-up courses, their maps changed three times each: {kept} finished items kept, {histories} as history, "
   f"none lost or passed on ({asked} questions asked)")
