"""Offline checks for a study plan at its edges: too much work for the time, items longer than any day, the last days
before the exam, the exam's day and after, a plan built again, and plans written by earlier versions of the app.

    .venv\\Scripts\\python tests\\plan_fit_test.py
"""

import copy
import json
import os
import sys
import tempfile
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

os.environ["TUTOR_DATA_DIR"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from random_plans import check  # noqa: E402
from tutor import plan as P  # noqa: E402
from tutor import store  # noqa: E402
from tutor import today as T  # noqa: E402

D0 = date(2026, 12, 28)  # a Monday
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


def course(units: int = 2, modules: int = 2, mini: int = 60, sims: int = 2) -> dict:
    names = ["Ledgers", "Payables", "Receivables", "Payroll", "Accruals", "Stock counts", "Petty cash", "Depreciation"]
    return {"provider": "Bookkeeping Basics", "units": [
        {"code": f"U{u}", "title": f"Part {u}", "modules": [module(f"U{u}-M{m}", names[(u * modules + m) % 8])
                                                            for m in range(1, modules + 1)]} for u in range(1, units + 1)],
        "exams": [{"code": "ME1", "title": "Mini Exam 1", "covers": ["U1"], "after": "U1", "minutes": mini},
                  *({"code": f"SE{n}", "title": f"Simulated Exam {n}", "minutes": 240} for n in range(1, sims + 1))]}


def planned(name: str, days: int, weekday: int, weekend: int, what: dict | None = None) -> dict:
    sid = store.create_subject(name)["id"]
    store._write(P.course_path(sid), what or course())
    P.build(sid, (D0 + days * DAY).isoformat(), weekday, weekend, today=D0)
    pl = P.load_plan(sid)
    check(pl, D0, name)
    return pl | {"sid": sid}


def where(pl: dict) -> dict[str, date]:
    """The last day each item is planned on."""
    return {e["task"]: P._d(d) for d, es in sorted(pl["schedule"].items()) for e in es}


# --- More work than time: said so, item by item -------------------------------------------------------------------------
pl = planned("Behind", 30, 60, 60, course(3, 4))
s = P.summary(pl, D0)
over = {o["task"]: o for o in s["overflow"]}
assert s["status"] == "behind" and pl["content_finish"] is None and pl["main_finish"] is None, (pl["content_finish"], pl["main_finish"])
assert any(P.is_first_pass(P._find(pl, tid)) for tid in over), "some modules don't get their first pass"
assert P.content_text(s) == "Not every module's first pass fits before the exam at the current daily times."
assert sum(o["minutes"] for o in over.values()) == s["overflow_min"] > 0
assert over["U3-M4-videos"]["why"] == "no time left before the exam" and over["U3-M4-videos"]["short"] == "U3-M4 videos"
assert over["U3-M4-quiz"]["why"] == "follows U3-M4 misses, which doesn't fit"
said = P.prompt_block(pl, D0)
first = s["overflow"][0]
assert "Pace: BEHIND." in said and f"[{first['task']}] {first['title']} (" in said and f"and {len(over) - 5} more." in said, said
assert "help them choose: more time on the coming days, or something they leave out" in said
# Leaving something out is a way to make it fit.
sid, left = pl["sid"], pl["overflow_min"]
for tid in ("U3-practice", "ME1", "U3-flashcards"):
    pl = P.skip(sid, tid, D0)["plan"]
assert pl["overflow_min"] < left and not {"U3-practice", "U3-practice-review", "ME1", "ME1-review"} & set(pl["overflow_tasks"])
check(pl, D0, "with less to do")
# Of an item that is planned in part only the rest is over, and it isn't said to be planned for another day.
pl = planned("Cut short", 2, 75, 75, course(sims=0))
s = P.summary(pl, D0)
cut = s["overflow"][0]
assert (cut["task"], cut["minutes"], cut["task_left"]) == ("U1-M1-mcq", 20, 40), cut
assert sum(o["minutes"] for o in s["overflow"]) == s["overflow_min"]
assert f"{cut['title']} (20m of it)" in P.pace_text(s), P.pace_text(s)
how = T.view(pl["sid"], datetime(2026, 12, 28, 10))["steps"][-1]["how"]
assert "questions 1 to 10 of 20. Stop after question 10. There isn't time for all of the rest before the exam." in how, how
ok("work that doesn't fit is named with the reason, and no finishing date is promised for it")

# --- An item longer than any day ------------------------------------------------------------------------------------------
pl = planned("Short days", 60, 60, 60, course(mini=130, sims=0))
at = where(pl)
alone, = pl["long_items"]
assert (alone["task"], alone["minutes"], alone["day_min"]) == ("ME1", 130, 60) and P._d(alone["date"]) == at["ME1"], alone
assert pl["schedule"][alone["date"]] == [{"task": "ME1", "minutes": 130}] and not pl["overflow_min"]
assert at["U1-flashcards"] < at["ME1"] < at["ME1-review"]
planned_days = {P._d(d) for d in pl["schedule"]}
assert all(D0 + i * DAY in planned_days for i in range((P._d(pl["main_finish"]) - D0).days)), "and no day before the end stays empty"
s = P.summary(pl, D0)
assert s["status"] == "on_track" and [(o["title"], o["day_min"]) for o in s["long_items"]] == [("Mini Exam 1 (U1)", 60)]
assert "it needs one sitting, longer than the 1h 00m of that day" in P.prompt_block(pl, at["ME1"])
# Whether that day has a time of its own already is said too: that, and not the usual time, is what an Undo puts back.
own = P.set_days(pl["sid"], alone["date"], None, 70, today=D0)["plan"]
assert [o["custom"] for o in s["long_items"]] == [False]
assert [(o["date"], o["day_min"], o["custom"]) for o in P.summary(own, D0)["long_items"]] == [(alone["date"], 70, True)]
# With longer days in the week ahead it goes on the longest, and waits for one that is long enough.
pl = planned("Longer weekends", 60, 60, 90, course(mini=130, sims=0))
assert where(pl)["ME1"].weekday() >= 5 and len(pl["long_items"]) == 1
pl = planned("Long weekends", 60, 60, 130, course(mini=130, sims=0))
assert where(pl)["ME1"].weekday() >= 5 and pl["long_items"] == []
meanwhile = [e["task"] for d, es in pl["schedule"].items() for e in es if P._d(d) < where(pl)["ME1"]]
assert any(t.startswith("U2-") for t in meanwhile), "while it waits, the next unit goes on"
ok("an item longer than any day has the roomiest day of the week ahead to itself, and is named")

# --- The last days before the exam --------------------------------------------------------------------------------------------
for days in range(1, 15):
    for times in ((60, 120), (180, 300), (0, 240)):
        pl = planned(f"{days} days, {times}", days, *times, course(sims=3))
        sims = Counter(d for tid, d in where(pl).items() if tid.startswith("SE") and not tid.endswith("review"))
        assert not sims or max(sims.values()) == 1, (days, times, sims)
        named = {o["task"]: o["why"] for o in pl["overflow"]}
        for t in pl["tasks"]:
            assert t.get("flex") or t["id"] in where(pl) or len(named[t["id"]]) > 10, (days, times, t["id"])
pl = planned("Two days", 2, 60, 120, course(sims=3))
assert where(pl) == {"SE3": D0, "final-day": D0 + DAY}
why = {o["task"]: o["why"] for o in pl["overflow"]}
assert why["SE3-review"] == "no study day left after Simulated Exam 3", why
assert why["SE2"] == "no free day left before Simulated Exam 3" and why["SE2-review"] == "follows Simulated Exam 2, which doesn't fit"
assert "there is no longer time for all of it, so help them pick what matters most" in P.prompt_block(pl, D0)
# With a week and more, a simulated exam a week, the last one five days or so before the exam.
pl = planned("Seven weeks", 49, 120, 300, course(sims=4))
at = where(pl)
assert [(at["SE4"] - at[f"SE{n}"]).days for n in (3, 2, 1)] == [7, 14, 21] and 5 <= (P._d(pl["exam_date"]) - at["SE4"]).days <= 11
assert all(at[f"SE{n}-review"] > at[f"SE{n}"] for n in (1, 2, 3, 4)) and not pl["overflow_min"]
# The day before the exam is a day off: the last light review moves up, or is reported.
sid = pl["sid"]
last = D0 + 48 * DAY
pl = P.update_settings(sid, day=last.isoformat(), day_min=0, today=D0)
assert last.isoformat() not in pl["schedule"] and where(pl)["final-day"] == last - DAY
pl = P.set_days(sid, D0.isoformat(), last.isoformat(), 0, today=D0)["plan"]
assert pl["schedule"] == {} and {o["task"]: o["why"] for o in pl["overflow"]}["final-day"] == "the day before the exam is a day off"
ok("days before the exam: one simulated exam a day at most, and whatever finds no day is reported")

# "About so much more a day would fit it in" is worked out from what the learner can then set with a press: the usual times. A
# day off stays off, and a day whose time was set for it alone keeps that.
pl = planned("A short week", 24, 60, 0)
sid = pl["sid"]
pl = P.set_days(sid, D0.isoformat(), (D0 + 4 * DAY).isoformat(), 20, today=D0)["plan"]
s = P.summary(pl, D0)
assert s["status"] == "behind" and s["short_per_day"] and not s["short_own"], s
pl = P.update_settings(sid, weekday_min=60 + s["short_per_day"], today=D0)
assert not pl["overflow_min"] and P.budget(pl, D0) == 20 and not P.budget(pl, D0 + 5 * DAY), (s["short_per_day"], pl["overflow_min"])
# With a time of its own on every day, it is those that need it, and that is said.
pl = P.update_settings(sid, weekday_min=60, today=D0)
pl = P.set_days(sid, D0.isoformat(), (D0 + 23 * DAY).isoformat(), 60, 0, today=D0)["plan"]
s = P.summary(pl, D0)
assert s["status"] == "behind" and s["short_per_day"] and s["short_own"], s
more = s["short_per_day"]
assert f"About {P._fmt_min(more)} more a day, also on the days with a time of their own, would fit" in P.prompt_block(pl, D0)
pl = P.set_days(sid, D0.isoformat(), (D0 + 23 * DAY).isoformat(), 60 + more, 0, today=D0)["plan"]
assert not pl["overflow_min"] and not P.summary(pl, D0)["short_own"]
ok("the extra time a day that would do is said for the days it can be set on")

# --- The day of the exam, and after ----------------------------------------------------------------------------------------------
pl = planned("Exam day", 10, 90, 180)
sid = pl["sid"]
T.finish(sid, "U1-M1-videos", now=datetime(2026, 12, 28, 18))
assert P.summary(P.current(sid, D0 + 9 * DAY), D0 + 9 * DAY)["status"] == "behind"
for n, status, told in ((10, "exam_today", "Pace: the exam is today. Nothing is planned"),
                        (11, "exam_passed", "Pace: the exam was 1 day ago, so nothing more is planned."),
                        (31, "exam_passed", "Pace: the exam was 21 days ago")):
    day = D0 + n * DAY
    pl = P.current(sid, day)
    s = P.summary(pl, day)
    assert (s["status"], s["overflow_min"], s["overflow"], s["short_per_day"]) == (status, 0, [], 0), s
    block = P.prompt_block(pl, day)
    assert told in block and "BEHIND" not in block and "more a day" not in block and "None" not in block, block
    assert "## " not in block and "to do:" not in block
    for note in (T.start_note(sid, datetime(day.year, day.month, day.day, 9)), T.resume_note(sid, datetime(day.year, day.month, day.day, 9))):
        assert ("exam is today" if n == 10 else "days ago" if n > 11 else "1 day ago") in note and "all done" not in note, note
    P.calendar(pl, day), P.units(pl)
    out = P.complete(sid, f"U1-M{1 if n == 10 else 2}-teachback", day)  # ticking things off still works
    assert out["task"]["done"]
P.undo(sid, "U1-M2-teachback", D0 + 31 * DAY, any_day=True)
pl = P.update_settings(sid, exam_date=(D0 + 90 * DAY).isoformat(), today=D0 + 31 * DAY)  # a second attempt
assert P.summary(pl, D0 + 31 * DAY)["status"] == "on_track" and P._find(pl, "U1-M1-videos")["done"]
check(pl, D0 + 31 * DAY, "a second attempt")

# Everything is done; and a book, which has a finish date instead.
for t in pl["tasks"]:
    if not t.get("flex"):
        almost = P.progress(P.complete(sid, t["id"], D0 + 31 * DAY, minutes=t["minutes"] - 1, finished=False)["plan"])
        P.complete(sid, t["id"], D0 + 31 * DAY)
assert almost["total_min"] - almost["done_min"] == 1 and almost["pct"] == 99, "a minute left isn't nothing left"
P.skip(sid, "weak-1", D0 + 32 * DAY)
s = P.summary(P.current(sid, D0 + 32 * DAY), D0 + 32 * DAY)
assert s["status"] == "done" and s["progress"]["pct"] == 100
assert "Pace: everything on the plan is done, apart from what was left out." in P.prompt_block(P.load_plan(sid), D0 + 32 * DAY)
book = {"kind": "book", "title": "Keeping the Books", "units": [{"code": "P1", "title": "The basics", "modules": [
    {"code": "Ch1", "title": "Ledgers", "pages": 20, "questions": 10}]}]}
pl = planned("A book", 10, 60, 60, book)
s = P.summary(P.current(pl["sid"], D0 + 10 * DAY), D0 + 10 * DAY)
assert P.pace_text(s) == "Pace: today is the finish date, so nothing more is planned."
assert "Ask whether it is finished" in T.start_note(pl["sid"], datetime(2027, 1, 7, 9))
ok("on the day of the exam and after it, nobody is told to make up time")

# --- A day off, a day whose steps are done, nothing planned: the opening says which -----------------------------------------------
pl = planned("Days off", 60, 90, 180)
sid = pl["sid"]
P.update_settings(sid, day=D0.isoformat(), day_min=0, today=D0)
assert "today is a day off on the plan" in T.start_note(sid, datetime(2026, 12, 28, 9))
P.update_settings(sid, day=D0.isoformat(), day_min=20, today=D0)
for e in P.load_plan(sid)["schedule"][D0.isoformat()]:
    T.finish(sid, e["task"], now=datetime(2026, 12, 28, 9))
assert "today's planned steps are all done" in T.start_note(sid, datetime(2026, 12, 28, 10))
bare = store.create_subject("Nothing yet")["id"]
assert "no study plan" in T.start_note(bare).lower() and "there is no study plan" in T.resume_note(bare)
ok("the opening tells a day off from a day whose work is done")

# --- Building: what is refused, and the plan that was there ------------------------------------------------------------------------
pl = planned("Ranges", 60, 90, 180)
sid = pl.pop("sid")
soon = (D0 + 60 * DAY).isoformat()
for args, words in (((soon, -50, 60), "between 0 and 12 hours"), ((soon, 100000, 60), "weekday time"), ((soon, 60, 721), "weekend time"),
                    (("9999-12-31", 60, 60), "at most 5 years ahead"), (("next June", 60, 60), "isn't a date"),
                    ((D0.isoformat(), 60, 60), "must be in the future"), (("", 60, 60), "isn't a date")):
    assert words in refused(ValueError, P.build, sid, *args, today=D0), (args, words)
assert "between 0 and 16 hours" in refused(ValueError, P.build, sid, soon, 60, 60, today=D0, today_min=-500)
assert "at most 5 years ahead" in refused(ValueError, P.update_settings, sid, exam_date="2090-01-01", today=D0)
assert P.load_plan(sid) == pl and P.plan_copies(sid) == [], "nothing was changed"
P.build(sid, (D0 + 5 * 365 * DAY).isoformat(), 0, 720, today=D0, today_min=960)  # as much as it takes
P.restore(sid, P.plan_copies(sid)[0]["id"], today=D0)
P.complete(sid, "U1-M1-videos", D0, note="Good")
P.build(sid, soon, 60, 60, today=D0)
assert not P._find(P.load_plan(sid), "U1-M1-videos")["done"]
newest = P.plan_copies(sid)[0]
assert (newest["done"], newest["before"], newest["exam_date"]) == (1, "building the plan again", soon) and newest["pct"] > 0
pl = P.restore(sid, newest["id"], today=D0)
assert P._find(pl, "U1-M1-videos")["note"] == "Good" and pl["weekday_min"] == 90 and "kept_before" not in P.load_plan(sid)
assert P.plan_copies(sid)[0]["before"] == "putting an earlier plan back", "so that this can be taken back too"
refused(KeyError, P.restore, sid, "20200101-000000"), refused(KeyError, P.restore, sid, "../plan")


class Stopped(datetime):
    moment = datetime.now()

    @classmethod
    def now(cls, tz=None):
        return cls.moment


P.datetime = Stopped  # a fast computer: all of it within a second
later = [(D0 + (61 + n) * DAY).isoformat() for n in range(P.COPIES + 5)]
for exam in later:
    P.build(sid, exam, 60, 60, today=D0)
P.datetime = datetime
assert [c["exam_date"] for c in P.plan_copies(sid)] == later[-2:3:-1], "newest first, and the oldest are the ones that went"
assert len(list((store.subject_dir(sid) / "plans").iterdir())) == P.COPIES
# A plan that can't be read is kept as it is, and a new one can be built.
P.plan_path(sid).write_text('{"tasks": [{"id": "U1-M1-vid', encoding="utf-8")
P.build(sid, soon, 60, 60, today=D0)
assert any(p.read_text(encoding="utf-8") == '{"tasks": [{"id": "U1-M1-vid' for p in (store.subject_dir(sid) / "plans").iterdir())
assert P.load_plan(sid)["tasks"] and len(P.plan_copies(sid)) == P.COPIES - 1, "one that can't be put back isn't offered"
ok("building a plan checks what it is given, and keeps the plan that was there")

# --- A plan written weeks ago, by an earlier version of the app --------------------------------------------------------------------------
OLD_KEYS = {"id", "kind", "title", "detail", "minutes", "done_min", "done", "done_on", "result", "note", "module", "unit", "after",
            "delay_days", "drip", "flex", "pin", "counts"}
pl = planned("Older", 80, 90, 180, course(sims=3))
sid = pl.pop("sid")
old = copy.deepcopy(pl)
for key in ("map", "overflow", "long_items", "takes"):
    old.pop(key, None)
old["content_finish"] = "2027-01-20"  # (it used to be the date of whatever did fit)
old["tasks"] = [{k: v for k, v in t.items() if k in OLD_KEYS} for t in old["tasks"]]
for t in old["tasks"]:
    if t.get("pin", "").startswith("sim_"):
        del t["pin"]
for tid in ("U1-M1-videos", "U1-M1-teachback"):
    P._find(old, tid).update(done=True, done_on="2026-12-29", done_min=P._find(old, tid)["minutes"])
    old["log"].append({"date": "2026-12-29", "task": tid, "minutes": 9, "progress": P._find(old, tid)["minutes"]})
P._find(old, "U1-M1-mcq").update(done_min=20, result={"correct": 4, "total": 10})
old["log"].append({"date": "2026-12-29", "task": "U1-M1-mcq", "minutes": 25, "progress": 20})
old["active"] = {"task": "U1-M1-mcq", "since": "2026-12-29T18:00:00", "date": "2026-12-29", "away": True}
P.plan_path(sid).write_text(json.dumps(old), encoding="utf-8")
day = D0 + 24 * DAY
pl = P.current(sid, day)
check(pl, day, "an older plan")
assert [t["id"] for t in pl["tasks"]] == [t["id"] for t in old["tasks"]] and pl["log"] == old["log"]
held = {t["id"]: P.holds(t) for t in P.build_tasks(P.load_course(sid), 1.25)}
assert held["U1-M2-videos"] and {t["id"]: P.holds(t) for t in pl["tasks"]} == held, "a part of its videos can be counted now"
assert P.summary(pl, day)["status"] == "on_track" and pl["content_finish"] != "2027-01-20"
assert T.timer(pl, datetime(2027, 1, 21, 9)) is None, "a timer from weeks ago is long over"
v = T.view(sid, datetime(2027, 1, 21, 9))
assert v["current"] == "U1-M1-mcq" and v["steps"][0]["elapsed_s"] == 0
out = T.finish(sid, "U1-M1-mcq", correct=9, total=10, now=datetime(2027, 1, 21, 9, 30))
assert out["task"]["done"] and out["task"]["result"] == {"correct": 13, "total": 20} and out["spent"] is None
assert "2026-12-28" not in P.prompt_block(P.load_plan(sid), day)
P.undo(sid, "U1-M1-mcq", day)
assert P._find(P.load_plan(sid), "U1-M1-mcq")["result"] == {"correct": 4, "total": 10}
assert P.undo(sid, "U1-M1-teachback", day, any_day=True) and not P._find(P.load_plan(sid), "U1-M1-teachback")["done"]
ok("a plan from an earlier version, weeks old, goes on from where it was")
