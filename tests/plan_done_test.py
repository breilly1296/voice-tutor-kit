"""Offline checks for what can become of a plan's item: done (all of it or a part), only talked through, or left out; its
score, kept in parts; the time it took; and taking any of it back.

    .venv\\Scripts\\python tests\\plan_done_test.py
"""

import json
import os
import sys
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path

os.environ["TUTOR_DATA_DIR"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tutor import plan as P  # noqa: E402
from tutor import store  # noqa: E402
from tutor import today as T  # noqa: E402

D0 = date(2026, 12, 28)  # a Monday
DAY = timedelta(days=1)


def at(hour: int, minute: int = 0, day: date = D0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute)


def ok(what: str) -> None:
    print(f"ok  {what}", flush=True)


def refused(kind, call, *args, **kwargs) -> str:
    try:
        call(*args, **kwargs)
    except kind as e:
        return str(e)
    raise AssertionError(f"{call.__name__} should have refused {args} {kwargs}")


def module(code: str, title: str, **more) -> dict:
    return {"code": code, "title": title, "videos": 3, "video_min": 25, "mcqs": 60, "mcq_min": 120, "tbss": 1, "tbs_min": 15,
            **more}


COURSE = {"provider": "Bookkeeping Basics", "units": [
    {"code": "U1", "title": "The books", "modules": [module("U1-M1", "Ledgers"), module("U1-M2", "Payables", mcqs=14, mcq_min=25)]},
    {"code": "U2", "title": "The year end", "modules": [module("U2-M1", "Accruals", mcqs=14, mcq_min=25),
                                                        module("U2-M2", "Stock counts", mcqs=14, mcq_min=25)]}],
    "exams": [{"code": "ME1", "title": "Mini Exam 1", "covers": ["U1"], "after": "U1", "minutes": 60}]}


def planned(name: str, weekday: int = 120, weekend: int = 240, days: int = 60) -> str:
    sid = store.create_subject(name)["id"]
    store._write(P.course_path(sid), COURSE)
    P.build(sid, (D0 + days * DAY).isoformat(), weekday, weekend, today=D0)
    return sid


def item(sid: str, tid: str) -> dict:
    return P._find(P.load_plan(sid), tid)


def today_of(sid: str, day: date = D0) -> list[str]:
    return [e["task"] for e in P.current(sid, day)["schedule"].get(day.isoformat(), [])]


# --- The day is charged the planned time, not the time since the last tick -----------------------------------------------
sid = planned("Ticked off in a row")
todo = P.load_plan(sid)["schedule"][D0.isoformat()]
for n, e in enumerate(todo):  # the work was done away from the app; then everything is ticked off within half a minute
    T.finish(sid, e["task"], now=at(19) + timedelta(seconds=5 * n))
log = P.load_plan(sid)["log"]
assert [(e["task"], e["minutes"]) for e in log] == [(e["task"], e["minutes"]) for e in todo], (log, todo)
assert today_of(sid) == [], "nothing more is pulled into a day whose time is used up"
assert not any(e.get("timed") for e in log)

sid = planned("In between")
first, second = today_of(sid)[:2]
T.finish(sid, first, now=at(9))
out = T.finish(sid, second, now=at(18))  # at work in between
assert out["spent"] is None and P.load_plan(sid)["log"][-1]["minutes"] == item(sid, second)["minutes"] == 15
ok("a tick is charged the planned time, however long after the last one it comes")

# A second tap, or a screen that still shows how things stood before: nothing is counted twice.
sid = planned("Tapped twice")
step = next(s for s in T.view(sid, at(9))["steps"] if s["task"] == "U1-M1-mcq")
assert (step["done_min"], step["holds"]) == (0, {"number": 60, "what": "questions"}), step
T.finish(sid, "U1-M1-mcq", count=5, seen=step["done_min"], now=at(9))
was = P.load_plan(sid)
assert "10m of it are done now" in refused(T.Changed, T.finish, sid, "U1-M1-mcq", count=5, seen=0, now=at(9, 1))
assert P.load_plan(sid) == was and item(sid, "U1-M1-mcq")["done_min"] == 10
T.finish(sid, "U1-M1-mcq", part=False, seen=10, now=at(9, 2))
was = P.load_plan(sid)
again = T.finish(sid, "U1-M1-mcq", part=False, seen=10, now=at(9, 3))
assert again["was_done"] and P.load_plan(sid)["log"] == was["log"]
ok("a second tap on a tick doesn't count it again")

# --- More time today, once today's work is done --------------------------------------------------------------------------------------
sid = planned("A longer day after all", 60, 60)
for task in ("U1-M1-videos", "U1-M1-teachback", "U1-M1-mcq"):
    T.finish(sid, task, now=at(10))
assert not item(sid, "U1-M1-mcq")["done"] and today_of(sid) == [], "today's part of the questions was the last thing today"
done = P.load_plan(sid)
P.update_settings(sid, day=D0.isoformat(), day_min=180, today=D0)
assert today_of(sid) == ["U1-M1-mcq", "U1-M1-tbs"], "it goes on with them, not with an optional session"
P.update_settings(sid, day=D0.isoformat(), day_min=None, today=D0)
assert P.load_plan(sid) == done, "and with the usual time again, the rest of them is for tomorrow"
ok("more time today goes to the work that was begun")

# --- The learner's own timer, and time they give ----------------------------------------------------------------------------
sid = planned("Timed")
videos = today_of(sid)[0]
T.time_step(sid, videos, now=at(9))
assert T.timer(P.load_plan(sid), at(9, 10)) == {"task": videos, "title": item(sid, videos)["title"], "running": True, "elapsed_s": 600}
T.time_step(sid, videos, False, now=at(9, 10))  # a break of an hour
pl = P.load_plan(sid)
assert T.timer(pl, at(10, 10)) == {"task": videos, "title": item(sid, videos)["title"], "running": False, "elapsed_s": 600}
T.time_step(sid, videos, False, now=at(10, 5))  # stopped already
T.time_step(sid, videos, now=at(10, 10))
T.time_step(sid, videos, now=at(10, 12))  # running already
assert T.view(sid, at(10, 20))["steps"][0]["elapsed_s"] == 1200
out = T.finish(sid, videos, now=at(10, 25))
entry = P.load_plan(sid)["log"][-1]
assert out["spent"] == 25 and entry["minutes"] == 25 and entry["timed"] is True and entry["progress"] == item(sid, videos)["minutes"]
assert T.timer(P.load_plan(sid), at(10, 26)) is None

second = today_of(sid)[0]
T.time_step(sid, second, now=at(11))
out = T.finish(sid, second, now=at(18))  # nobody spends seven hours on a teach-back
assert (out["spent"], out["forgotten"]) == (None, 420) and P.load_plan(sid)["log"][-1]["minutes"] == 15
assert "7h" not in T.finish_note(out)
P.complete(sid, second, D0, spent=40)  # they say what it really was
assert P.load_plan(sid)["log"][-1]["minutes"] == 40 and P.load_plan(sid)["log"][-1]["timed"] and len(P.load_plan(sid)["log"]) == 2

third = today_of(sid)[0]
T.time_step(sid, third, now=at(19))
T.time_step(sid, None, now=at(19, 5))  # they don't want it timed after all
assert T.timer(P.load_plan(sid), at(19, 6)) is None and P.load_plan(sid)["active"]["task"] == third
T.time_step(sid, third, now=at(23))
assert T.timer(P.load_plan(sid), at(12, day=D0 + DAY)) is None, "one left running overnight counts for nothing"
assert T.finish(sid, third, now=at(12, day=D0 + DAY))["spent"] is None
assert "nothing to time" in refused(ValueError, T.time_step, sid, third, now=at(13, day=D0 + DAY))
later = next(t["id"] for t in P.load_plan(sid)["tasks"] if t.get("module") == "U2-M2")  # not today's: working ahead
T.time_step(sid, later, now=at(13, day=D0 + DAY))
T.view(sid, at(13, 1, day=D0 + DAY)), T.begin(sid, at(13, 2, day=D0 + DAY))
assert T.timer(P.load_plan(sid), at(13, 30, day=D0 + DAY))["task"] == later, "looking at the day doesn't stop a timer"
ok("a timer the learner starts says how long an item took, unless it was left running")

# --- What things really take -------------------------------------------------------------------------------------------------
sid = planned("Slower", 480, 480)
pl = P.load_plan(sid)
backs = [t["id"] for t in pl["tasks"] if t["kind"] == "teachback"]
for n, tid in enumerate(backs):
    assert P.time_hints(P.load_plan(sid)) == [], n
    P.complete(sid, tid, D0, spent=24)
quizzes = [t["id"] for t in pl["tasks"] if t["kind"] == "quiz"]
assert len(backs) == 4 and P.time_hints(P.load_plan(sid)) == [], "four aren't enough, and no teach-back is left either"
sets = [t["id"] for t in pl["tasks"] if t["kind"] == "mcq"]
P.complete(sid, sets[1], D0, minutes=5, spent=8)
P.complete(sid, sets[1], D0, minutes=10, spent=15)
P.complete(sid, sets[1], D0, minutes=5, spent=7)
P.complete(sid, sets[2], D0, minutes=5, spent=8)
assert P.time_hints(P.load_plan(sid)) == []
P.complete(sid, sets[2], D0)  # not timed: says nothing about how long they take
assert P.time_hints(P.load_plan(sid)) == []
P.complete(sid, sets[3], D0, minutes=5, spent=7)
hint, = P.time_hints(P.load_plan(sid))
assert hint == {"kind": "mcq", "what": "Question sets", "ratio": 1.5, "timed": 5, "open": 3,
                "minutes": round((120 + 5 + 20) * 0.5)}, hint
assert P.summary(P.load_plan(sid), D0)["time_hints"] == [hint]
before = {tid: item(sid, tid) for tid in sets}
pl = P.go_by_times(sid, "mcq", today=D0)
now = {tid: P._find(pl, tid) for tid in sets}
assert [now[tid]["minutes"] for tid in sets] == [180, 38, 25, 38], "the open ones take half as long again; the done one stays"
assert now[sets[1]]["done_min"] == 30 and P.remaining(now[sets[1]]) == 8, "and as much of each is done as before"
assert P.time_hints(pl) == [], "what has been applied isn't suggested again"
assert "nothing to go by" in refused(ValueError, P.go_by_times, sid, "mcq", today=D0)
pl = P.go_by_times(sid, "mcq", back=True, today=D0)
assert [P._find(pl, tid)["minutes"] for tid in sets] == [before[tid]["minutes"] for tid in sets] and pl["takes"] == {}
assert P._find(pl, sets[1])["done_min"] == 20 and not any("planned_min" in t for t in pl["tasks"])
assert P.time_hints(pl) == [hint], "taken back, it can be done again"
once = P.go_by_times(sid, "mcq", today=D0)
for _ in range(5):
    P.complete(sid, sets[0], D0, minutes=10, spent=20)
part = [item(sid, tid)["done_min"] for tid in sets]
twice = P.go_by_times(sid, "mcq", today=D0)
assert twice["takes"] == {"mcq": 3} and [P._find(twice, tid)["minutes"] for tid in sets] == [360, 75, 25, 75]
pl = P.go_by_times(sid, "mcq", back=True, today=D0)
assert pl["takes"] == once["takes"] and [P._find(pl, tid)["minutes"] for tid in sets] == [180, 38, 25, 38], "one step back, not two"
assert [P._find(pl, tid)["done_min"] for tid in sets] == part and P.time_hints(pl)[0]["ratio"] == 2
ok("five timed items of a kind say how long they really take, and the plan can go by that, and back")

# --- A set of questions done over two days ------------------------------------------------------------------------------------
sid = planned("Two parts", 75, 75)
mcq = "U1-M1-mcq"
T.finish(sid, "U1-M1-videos", now=at(17)), T.finish(sid, "U1-M1-teachback", now=at(17, 30))
out = T.finish(sid, mcq, part=True, minutes=60, correct=9, total=30, note="Counted live: 9/30", now=at(19))
t = out["task"]
assert not t["done"] and t["done_min"] == 60 and t["result"] == {"correct": 9, "total": 30} and out["part"]
assert "tapped Done on today's part of U1-M1 Ledgers MCQs, first attempt; the rest (1h 00m) is on a later day." in T.finish_note(out)
assert out["added"] == [], "even with all the rest right it would come to 65%: too early to add a rework"
block = P.prompt_block(P.load_plan(sid), D0)
assert "9/30 (30%), 30 of its 60 questions so far on 2026-12-28" in block and "None" not in block, block
out = T.finish(sid, mcq, part=False, correct=27, total=30, note="Counted live: 27/30", now=at(18, day=D0 + DAY))
t = out["task"]
assert t["done"] and t["result"] == {"correct": 36, "total": 60}, t["result"]
assert [(p["date"], p["correct"], p["total"]) for p in t["scores"]] == [("2026-12-28", 9, 30), ("2026-12-29", 27, 30)]
assert t["note"] == "Counted live: 9/30\nCounted live: 27/30" and out["added"] == [], "60% of the whole set: no rework"
assert "U1-M1 Ledgers MCQs, first attempt: 36/60 (60%, in 2 parts) on 2026-12-29" in P.prompt_block(P.load_plan(sid), D0 + DAY)


def set_done(name: str, *parts, **more) -> tuple[str, dict]:
    """A 60-question set done in parts: (right, of), one a day; the last one finishes it."""
    sid = planned(name)
    for n, (right, of) in enumerate(parts):
        out = T.finish(sid, mcq, part=n < len(parts) - 1, correct=right, total=of, now=at(18, day=D0 + n * DAY), **more)
    return sid, out


# A rework is decided on the whole set, and only once it can be told.
sid, out = set_done("Hopeless", (3, 20), (2, 20), (20, 20))
assert out["task"]["result"] == {"correct": 25, "total": 60} and any(t["id"] == "U1-M1-rework" for t in P.load_plan(sid)["tasks"])
sid = planned("Half of it")
out = T.finish(sid, mcq, part=True, correct=3, total=30, now=at(18))
assert [a["id"] for a in out["added"]] == ["U1-M1-rework"], "33 of 60 at best: that is clear already"
assert out["added"][0]["title"] == "Rework U1-M1 (first attempt 10%)"
out = T.finish(sid, mcq, part=False, correct=30, total=30, now=at(18, day=D0 + DAY))
assert out["added"] == [] and P._find(P.load_plan(sid), "U1-M1-rework")["title"] == "Rework U1-M1 (first attempt 55%)"
sid, out = set_done("A few of it", (1, 10), (3, 5))
assert out["task"]["done"] and out["added"] == [], "all of it is ticked off, but a quarter of a score says too little"

# How much of it is done goes by the questions, not by the minutes.
sid = planned("By the count")
out = T.finish(sid, mcq, correct=5, total=20, now=at(18))
assert not out["task"]["done"] and out["task"]["done_min"] == 40 and out["part"], "20 of 60 questions: a third of 120 minutes"
out = T.finish(sid, mcq, count=10, now=at(19))
assert out["task"]["done_min"] == 60 and out["task"]["result"] == {"correct": 5, "total": 20}
out = T.finish(sid, mcq, correct=30, total=38, now=at(20))
assert out["task"]["done"] and out["task"]["result"] == {"correct": 35, "total": 58}, "two questions fewer than the map says: finished"
sid = planned("By the count, no score")
out = T.finish(sid, "U1-M1-videos", count=2, now=at(18))
assert out["part"] and out["task"]["done_min"] == round(out["task"]["minutes"] * 2 / 3)
said = T.finish_note(out)
assert out["next"] == "U1-M1-videos" and "tapped Done on a part of Watch U1-M1" in said and "the rest (7m) is still on today's " \
    "list." in said, said
out = T.finish(sid, "U1-M1-videos", count=1, now=at(18))
assert out["task"]["done"], "the third of three videos"
out = T.finish(sid, "U1-M1-tbs", part=True, now=at(18, 30))
assert not out["task"]["done"] and P.remaining(out["task"]) > 0, "a part never finishes an item by itself"

# A score that comes after the tick, one that is put right, and one of the whole set.
sid = planned("Scores")
T.finish(sid, mcq, part=True, count=30, correct=9, total=30, now=at(18))
T.finish(sid, mcq, part=False, now=at(19))
P.complete(sid, mcq, D0, correct=27, total=30)
assert item(sid, mcq)["result"] == {"correct": 36, "total": 60}, "as many questions again, that had no score yet"
P.complete(sid, mcq, D0, correct=26, total=30)
assert item(sid, mcq)["result"] == {"correct": 35, "total": 60}, "the same ones once more: a correction"
P.complete(sid, mcq, D0, correct=40, total=60)
assert item(sid, mcq)["result"] == {"correct": 40, "total": 60} and len(item(sid, mcq)["scores"]) == 1
assert len(P.load_plan(sid)["log"]) == 2 and item(sid, mcq)["done"], "none of these is time spent"
out = P.score(sid, mcq, 20, 60, missed=["Q1", "Q2"], today=D0)
assert item(sid, mcq)["result"] == {"correct": 20, "total": 60} and [a["id"] for a in out["added"]] == ["U1-M1-rework"]
assert "] to do: Tutor: work through misses: Work through U1-M1 Ledgers misses (25m; missed: Q1, Q2)." in P.prompt_block(out["plan"], D0)
out = P.score(sid, mcq, 50, 60, today=D0)
assert [r["id"] for r in out["removed"]] == ["U1-M1-rework"], "put right: the rework isn't called for"
P.score(sid, "U1-M2-mcq", 7, 14, today=D0)
assert not item(sid, "U1-M2-mcq")["done"] and item(sid, "U1-M2-mcq")["done_min"] == 0, "a score alone ticks nothing off"
for wrong in ((5, 0), (-1, 20), (21, 20)):
    refused(ValueError, P.score, sid, mcq, *wrong, today=D0), refused(ValueError, P.complete, sid, mcq, D0, correct=wrong[0], total=wrong[1] or -1)
ok("a set done in parts has a score for each, which add up; the rework goes by the whole set")

# Simulations have a score as well, asked for wherever a set's is. How many answers they hold isn't known beforehand, so what
# they have done of them just adds up; and if they don't know the score, that is fine.
sid = planned("Simulations", 300, 300)
tbs = "U1-M1-tbs"
assert next(s for s in T.view(sid, at(9))["steps"] if s["task"] == tbs)["scored"] and T.item(P.load_plan(sid), tbs, None)["out_of"] is None
T.time_step(sid, tbs, now=at(17, 52))
out = T.finish(sid, tbs, part=True, correct=7, total=10, now=at(18))
assert out["spent"] == 8, "ten answers in eight minutes: that isn't ten simulations, so the clock is believed"
assert out["part"] and out["task"]["result"] == {"correct": 7, "total": 10}
out = T.finish(sid, tbs, part=False, correct=8, total=14, missed=["TBS 2"], now=at(18, 30))
assert out["task"]["done"] and out["task"]["result"] == {"correct": 15, "total": 24} and not out["added"]
P.complete(sid, tbs, D0, correct=9, total=15)
assert item(sid, tbs)["result"] == {"correct": 16, "total": 25}, "the second part's, put right"
P.complete(sid, tbs, D0 + DAY, correct=8, total=15)
assert item(sid, tbs)["result"] == {"correct": 15, "total": 25}, "and once more, a day later"
P.complete(sid, tbs, D0 + DAY, correct=9, total=15)
assert "misses (25m; missed: TBS 2)" not in P.prompt_block(P.load_plan(sid), D0) and "16/25 (64%, in 2 parts)" in P.prompt_block(
    P.load_plan(sid), D0)
out = T.finish(sid, "U1-M2-tbs", now=at(19))
said = T.finish_note(out)
assert out["task"]["done"] and "if they know it" in said and "(task_id U1-M2-tbs)" in said, said
ok("simulations are asked for their score like a set of questions, and done without one if they don't know it")

# Answers counted live: the count of a session goes on growing, and takes the place of what the same session counted before.
sid = planned("Counted live")
out = T.finish(sid, mcq, correct=7, total=10, missed=["Q2"], session="s1", now=at(18))
assert out["part"] and out["task"]["done_min"] == 20
seven = item(sid, mcq)
out = T.finish(sid, mcq, correct=14, total=25, missed=["Q2", "Q11"], session="s1", now=at(19))
assert out["task"]["result"] == {"correct": 14, "total": 25} and out["task"]["done_min"] == 50 and out["part"]
assert [e["minutes"] for e in P.load_plan(sid)["log"]] == [20, 30], "fifteen questions more"
assert P.summary(P.load_plan(sid), D0)["today"]["entries"][0]["missed"] == ["Q2", "Q11"]
P.undo(sid, mcq, D0)
assert item(sid, mcq) == seven
T.finish(sid, mcq, correct=14, total=25, session="s1", now=at(20))
out = T.finish(sid, mcq, correct=9, total=10, session="s2", now=at(18, day=D0 + DAY))
assert out["task"]["result"] == {"correct": 23, "total": 35} and out["part"], "another session's count is added"
out = T.finish(sid, mcq, correct=9, total=10, session="s2", now=at(19, day=D0 + DAY))
assert out["task"]["done"] and out["task"]["result"] == {"correct": 23, "total": 35}, "nothing new was counted: all of it, then"
ok("answers a session counts live are never counted twice")

# A plan from before scores were kept in parts.
sid = planned("Older plan")
pl = P.load_plan(sid)
P._find(pl, mcq).update(done_min=60, result={"correct": 9, "total": 30})
pl["log"].append({"date": (D0 - DAY).isoformat(), "task": mcq, "minutes": 60, "progress": 60})
P.save_plan(sid, pl)
P.complete(sid, mcq, D0, finished=True, correct=27, total=30)
assert item(sid, mcq)["result"] == {"correct": 36, "total": 60}
assert "36/60 (60%, in 2 parts)" in P.prompt_block(P.load_plan(sid), D0)
ok("the score an older plan holds counts as the first part")

# --- Only talked through ----------------------------------------------------------------------------------------------------------
sid = planned("Covered")
back = "U1-M1-teachback"
T.finish(sid, "U1-M1-videos", now=at(17))
out = T.finish(sid, back, outcome="covered", note="Mixes up payables and accruals", now=at(18))
t = out["task"]
assert not t["done"] and t["done_min"] == 0 and t["covered_on"] == D0.isoformat() and out["again"] == (D0 + 2 * DAY).isoformat()
pl = P.load_plan(sid)
assert back not in today_of(sid) and back not in [e["task"] for e in pl["schedule"].get((D0 + DAY).isoformat(), [])]
assert today_of(sid)[0] == "U1-M1-mcq", "the module goes on meanwhile"
s = P.summary(pl, D0)
e = next(e for e in s["today"]["entries"] if e["task"] == back)
assert (e["state"], e["done"], e["minutes"], e["label"]) == ("covered", False, 15, "Tutor: teach-back (covered, not done alone yet)"), e
assert s["progress"]["done_min"] == item(sid, "U1-M1-videos")["minutes"] and s["today"]["minutes_done"] == s["progress"]["done_min"] + 15
assert [(c["task"], c["since"], c["again"]) for c in s["covered"]] == [(back, D0.isoformat(), (D0 + 2 * DAY).isoformat())]
said = T.finish_note(out)
assert "is marked as covered: talked through, not done alone yet. It stays on the plan and comes round again on Wednesday, " \
       "December 30." in said, said
assert next(x["state"] for x in T.view(sid, at(18))["steps"] if x["task"] == back) == "covered"
T.finish(sid, back, outcome="covered", now=at(18, 5))
assert len([e for e in P.load_plan(sid)["log"] if e["task"] == back]) == 1, "said twice"
# Two days later it opens the day, marked as what it is; done alone, it is done.
pl = P.current(sid, D0 + 2 * DAY)
assert pl["schedule"][(D0 + 2 * DAY).isoformat()][0]["task"] == back
assert "talked through on 2026-12-28: this time they do it alone" in P.prompt_block(pl, D0 + 2 * DAY)
assert "[U1-M1-teachback]" in T.start_note(sid, at(18, day=D0 + 2 * DAY)) and "this time they do it alone" in T.start_note(
    sid, at(18, day=D0 + 2 * DAY))
out = T.finish(sid, back, now=at(18, 30, day=D0 + 2 * DAY))
assert out["task"]["done"] and "covered_on" not in out["task"] and P.summary(out["plan"], D0 + 2 * DAY)["covered"] == []
# Ticked off by mistake, and then it turns out that they didn't do it alone.
P.complete(sid, "U1-M1-review", D0 + 2 * DAY, note="Two misses left")
out = P.complete(sid, "U1-M1-review", D0 + 2 * DAY, outcome="covered", note="Talked it through")
assert not out["task"]["done"] and out["task"]["note"] == "Two misses left\nTalked it through"
assert len([e for e in out["plan"]["log"] if e["task"] == "U1-M1-review"]) == 1
# The work isn't done by the day of the last other item, but by the day it is planned to be done alone.
for t in P.load_plan(sid)["tasks"]:
    if t["id"] != "U1-M1-review" and not any(t.get(k) for k in ("flex", "drip", "pin")):
        P.complete(sid, t["id"], D0 + 2 * DAY)
s = P.summary(P.load_plan(sid), D0 + 2 * DAY)
assert s["main_left"] and s["main_finish"] == s["content_finish"] == (D0 + 4 * DAY).isoformat(), s["main_finish"]
ok("an item that was only talked through isn't done: it shows as covered, and comes round again two days later")

# --- A recall quiz with too few right ------------------------------------------------------------------------------------------
sid = planned("Forgotten", 300, 300)
quiz = "U1-M1-quiz"
before = P.load_plan(sid)
out = T.finish(sid, quiz, correct=1, total=5, missed=["Accrual or payable"], now=at(18))
t = out["task"]
assert (t["done"], t["covered_on"], out["outcome"], out["part"]) == (False, D0.isoformat(), "covered", False), out["outcome"]
assert out["again"] == (D0 + 2 * DAY).isoformat() and t["result"] == {"correct": 1, "total": 5}
assert "marked as covered: too few of its questions were right. It stays on the plan and comes round again on Wednesday, " \
       "December 30" in T.what_became(out), T.what_became(out)
assert T.take_back(sid, quiz, at(18, 1))["tasks"] == before["tasks"] and P.load_plan(sid)["log"] == before["log"], "undone, it was never asked"
# The score may come after the tick, the same day. Asked again and known, it is done; one from another day stays done.
T.finish(sid, quiz, now=at(18, 2))
assert T.finish(sid, quiz, correct=2, total=4, now=at(18, 5))["outcome"] == "covered" and not item(sid, quiz)["done"]
assert len([e for e in P.load_plan(sid)["log"] if e["task"] == quiz]) == 1
# Nobody has talked it through with them, and nobody is told so: not that day, nor when it comes round again.
assert "covered, too few right: " in P.prompt_block(P.load_plan(sid), D0)
pl = P.current(sid, D0 + 2 * DAY)
for said in (P.prompt_block(pl, D0 + 2 * DAY), T.start_note(sid, at(17, day=D0 + 2 * DAY)), T.describe(P._find(pl, quiz))):
    assert "too few" in said.lower() and "talked" not in said.lower(), said
T.finish(sid, quiz, outcome="covered", now=at(17, day=D0 + 2 * DAY))  # (this time it was)
assert "covered, not done alone yet: " in P.prompt_block(P.load_plan(sid), D0 + 2 * DAY)
out = T.finish(sid, quiz, correct=3, total=5, now=at(18, day=D0 + 2 * DAY))
assert out["outcome"] == "done" and out["task"]["done"] and "covered_on" not in out["task"], out["task"]
said = [(e["state"], e.get("too_few")) for n in (0, 2) for e in P.day_view(out["plan"], D0 + n * DAY)["entries"] if e["task"] == quiz]
assert said == [("covered", True), ("covered", None), ("done", None)], f"what the calendar says of the days gone by: {said}"
P.current(sid, D0 + 3 * DAY)
assert T.finish(sid, quiz, correct=1, total=5, now=at(18, day=D0 + 3 * DAY))["outcome"] == "done"
assert item(sid, quiz)["done_on"] == (D0 + 2 * DAY).isoformat()
# Ticked off by themselves when it has come round, it is done without a score: the poor one isn't of that day.
quiz = "U1-M2-quiz"
T.finish(sid, quiz, correct=1, total=5, now=at(18))
pl = T.finish(sid, quiz, now=at(18, day=D0 + 2 * DAY))["plan"]
rows = [e["result"] for n in (0, 2) for e in P.day_view(pl, D0 + n * DAY)["entries"] if e["task"] == quiz]
assert item(sid, quiz)["done"] and rows == [None, None] and "U1-M2 Payables: 1/5 (20%)" in P.prompt_block(pl, D0 + 2 * DAY), rows
ok("a recall quiz with fewer than six in ten right isn't done with: it comes round again two days later")

# --- Left out -----------------------------------------------------------------------------------------------------------------------
sid = planned("Left out")
whole = P.progress(P.load_plan(sid))["total_min"]
out = T.finish(sid, "ME1", outcome="skipped", now=at(18))
assert [t["id"] for t in out["along"]] == ["ME1-review"], "an exam that isn't sat needs no review"
pl = out["plan"]
assert not {"ME1", "ME1-review"} & {e["task"] for es in pl["schedule"].values() for e in es}
assert P.progress(pl)["total_min"] == whole - 60 - 45 and pl["log"] == [], "it isn't in the pace any more, and took no time"
s = P.summary(pl, D0)
assert [(x["task"], x["since"], x["with"]) for x in s["left_out"]] == [("ME1", D0.isoformat(), None), ("ME1-review", D0.isoformat(), "ME1")]
assert "Left out by the learner, so don't bring them up unless they do: [ME1] Mini Exam 1 (U1)" in P.prompt_block(pl, D0)
assert "is left out of the plan, and with it Review Mini Exam 1; it can be put back at any time" in T.finish_note(out)
out = P.skip(sid, "ME1", D0, back=True)
assert [t["id"] for t in out["along"]] == ["ME1-review"] and P.progress(out["plan"])["total_min"] == whole
assert P.summary(out["plan"], D0)["left_out"] == []
# A module's session on misses goes when none of its questions are being done, and its quiz with that.
assert P.skip(sid, "U1-M2-mcq", D0)["along"] == [], "there is a simulation still"
assert [t["id"] for t in P.skip(sid, "U1-M2-tbs", D0)["along"]] == ["U1-M2-review", "U1-M2-quiz"]
assert "first pass" in P.content_text(P.summary(P.load_plan(sid), D0)) and "U1-M2" not in str(
    [e for es in P.load_plan(sid)["schedule"].values() for e in es if "review" in e["task"]])
P.skip(sid, "U1-M2-mcq", D0, back=True)
assert item(sid, "U1-M2-review").get("skipped_on"), "it went with the simulation, and comes back with that"
P.skip(sid, "U1-M2-tbs", D0, back=True)
assert P.summary(P.load_plan(sid), D0)["left_out"] == []
# A part that was done stays in the count; a done item can't be left out; doing one that was left out puts it back.
P.complete(sid, "U1-M1-mcq", D0, finished=False, count=15, correct=10, total=15)
P.skip(sid, "U1-M1-mcq", D0)
assert P.progress(P.load_plan(sid)) == {"done_min": 30, "total_min": whole - 90, "pct": round(3000 / (whole - 90))}
P.complete(sid, "U1-M1-videos", D0)
assert "ticked off already" in refused(ValueError, P.skip, sid, "U1-M1-videos", D0)
P.complete(sid, "U1-M1-mcq", D0, finished=True)
assert item(sid, "U1-M1-mcq")["done"] and "skipped_on" not in item(sid, "U1-M1-mcq")
refused(KeyError, P.skip, sid, "nope", D0), refused(ValueError, P.complete, sid, "U1-M1-tbs", D0, outcome="postponed")
# An optional session that is left out isn't replaced by the next one that same day.
sid = planned("A free day", 60, 60, days=100)
day, extra = next((d, es[-1]["task"]) for d, es in sorted(P.load_plan(sid)["schedule"].items()) if es[-1]["task"] == "weak-1")
pl = P.skip(sid, extra, D0)["plan"]
assert not [e for e in pl["schedule"].get(day, []) if e["task"].startswith("weak")], pl["schedule"].get(day)
assert any(e["task"] == "weak-2" for es in pl["schedule"].values() for e in es)
ok("an item can be left out, with what makes no sense without it, and put back")

# --- Taking it back -------------------------------------------------------------------------------------------------------------------
sid = planned("Undone")
before = P.load_plan(sid)
out = P.complete(sid, "U1-M2-mcq", D0, correct=3, total=14, note="Typed on the wrong row")
assert out["added"] and P.load_plan(sid)["log"]
pl = P.undo(sid, "U1-M2-mcq", D0)
assert pl["tasks"] == before["tasks"] and pl["log"] == [] and pl["schedule"] == before["schedule"], "score, note and rework are gone too"
P.undo(sid, "U1-M2-mcq", D0)  # a second tap on Undo
assert P.load_plan(sid)["tasks"] == before["tasks"]
# Only the last of two ticks, and the score of the part before stays.
P.complete(sid, mcq, D0, finished=False, count=30, correct=20, total=30, note="First half")
half = item(sid, mcq)
P.complete(sid, mcq, D0, correct=5, total=30, note="Second half")
assert item(sid, mcq)["result"] == {"correct": 25, "total": 60}
P.undo(sid, mcq, D0)
assert item(sid, mcq) == half
# Yesterday's tick isn't touched by mistake.
later = D0 + DAY
P.current(sid, later)
assert "was ticked off on Monday, December 28, not today" in refused(P.OtherDay, P.undo, sid, mcq, later)
assert item(sid, mcq) == half
pl = P.undo(sid, mcq, later, any_day=True)
t = P._find(pl, mcq)
assert (t["done"], t["done_min"]) == (False, 0) and not pl["log"]
assert t["result"] is None and P.complete(sid, mcq, later, count=30, correct=24, total=30)["task"]["result"] == {
    "correct": 24, "total": 30}, "its score has gone too, and isn't added to that of the next try"
P.complete(sid, mcq, later, finished=False, count=10, correct=9, total=10)
P.current(sid, later + DAY)
assert P._find(P.undo(sid, mcq, later + DAY, any_day=True), mcq)["result"] == {"correct": 24, "total": 30}, "only the last part's"
P.undo(sid, mcq, later + DAY, any_day=True)
P.current(sid, later)
P.complete(sid, "U1-M2-mcq", later, correct=3, total=14)
P.current(sid, later + DAY)
pl = P.undo(sid, "U1-M2-mcq", later + DAY, any_day=True)
assert P._find(pl, "U1-M2-mcq")["result"] is None and not any(t["id"] == "U1-M2-rework" for t in pl["tasks"])
# Covered and left out are taken back the same way.
now = P.load_plan(sid)["tasks"]
P.complete(sid, back, later + DAY, outcome="covered"), P.undo(sid, back, later + DAY)
P.skip(sid, "ME1", later + DAY), P.undo(sid, "ME1", later + DAY)
assert P.load_plan(sid)["tasks"] == now
bare = store.create_subject("No plan")["id"]
for call in (lambda: P.undo(bare, "x"), lambda: P.complete(bare, "x"), lambda: P.skip(bare, "x"), lambda: T.finish(bare, "x"),
             lambda: T.go_away(bare, "x"), lambda: P.score(bare, "x", 1, 2), lambda: P.go_by_times(bare, "mcq")):
    assert "No study plan" in refused(ValueError, call)
ok("undo takes back the last tick whole, and one from an earlier day only when that is meant")

# --- The questions first, and then the teach-back -----------------------------------------------------------------------------------
sid = planned("Questions first", 60, 60)
USUAL = ["videos", "teachback", "mcq", "tbs", "review", "quiz"]
QUESTIONS_FIRST = ["videos", "mcq", "tbs", "teachback", "review", "quiz"]


def steps(module: str) -> list[str]:
    return [t["kind"] for t in P.load_plan(sid)["tasks"] if t.get("module") == module]


def but_words(plan: dict) -> dict:
    """The items, whatever their order and what they say to do."""
    return {t["id"]: {k: v for k, v in t.items() if k != "detail"} for t in plan["tasks"]}


for step in ("videos", "teachback"):
    T.finish(sid, f"U1-M1-{step}", now=at(9))
T.finish(sid, "U1-M1-mcq", correct=20, total=60, missed=["Q3", "Q7"], note="Rushed", now=at(10))
T.finish(sid, "U1-M2-teachback", outcome="covered", now=at(11))
P.complete(sid, "U1-M2-mcq", D0, count=5, correct=4, total=5, missed=["Q9"])
P.skip(sid, "U2-M1-teachback", D0)
was = P.load_plan(sid)
assert steps("U1-M1") == [*USUAL[:5], "rework", "quiz"] and steps("U1-M2") == steps("U2-M1") == steps("U2-M2") == USUAL
assert "Their choice" not in P.prompt_block(was, D0) and P.summary(was, D0)["questions_first"] is False
pl = P.update_settings(sid, questions_first=True, today=D0)
assert steps("U1-M1") == [*USUAL[:5], "rework", "quiz"], "what is done stays where it is"
assert steps("U1-M2") == steps("U2-M1") == steps("U2-M2") == QUESTIONS_FIRST
assert but_words(pl) == but_words(was) and pl["log"] == was["log"] and not P.plan_copies(sid)
assert [t for t in pl["tasks"] if t["done"]] == [t for t in was["tasks"] if t["done"]]
day = {e["task"]: d for d, es in sorted(pl["schedule"].items()) for e in es}  # (the last day of each)
assert day["U2-M2-videos"] <= day["U2-M2-mcq"] <= day["U2-M2-tbs"] <= day["U2-M2-teachback"] <= day["U2-M2-review"]
assert day["U2-M2-quiz"] >= (date.fromisoformat(day["U2-M2-review"]) + 3 * DAY).isoformat()
assert item(sid, "U2-M2-videos")["detail"].endswith("one example in your own words. The questions come next.")
assert item(sid, "U2-M2-teachback")["detail"].endswith("Start from anything you missed in the questions: that is where the gaps are.")
said = P.prompt_block(pl, D0)
assert "Their choice: each module's questions first, then its teach-back, which starts from what they missed" in said, said
later = P.current(sid, D0 + 2 * DAY)  # the one they only talked through is back, and by now there is something to start from
assert "Teach back U1-M2 Payables (15m; talked through on 2026-12-28: this time they do it alone; missed: Q9)" in P.prompt_block(
    later, D0 + 2 * DAY)
P.save_plan(sid, pl)
back_again = P.update_settings(sid, questions_first=False, today=D0)
assert (back_again["tasks"], back_again["schedule"]) == (was["tasks"], was["schedule"]), "and back: the plan as it was"
assert "Their choice" not in P.prompt_block(back_again, D0)
# Done before the change and taken back after it: it goes where such items are now.
P.update_settings(sid, questions_first=True, today=D0)
T.take_back(sid, "U1-M1-teachback", at(12))
assert steps("U1-M1") == ["videos", "mcq", "tbs", "teachback", "review", "rework", "quiz"]
assert "Start from anything you missed" in item(sid, "U1-M1-teachback")["detail"]
# One that was talked through before its questions were tried has nothing to start from until they are done, however long that takes.
sid = planned("Talked through first", 60, 60)
for step, became in (("videos", "done"), ("teachback", "covered")):
    T.finish(sid, f"U1-M1-{step}", outcome=became, now=at(9))
pl = P.update_settings(sid, questions_first=True, today=D0)
day = {e["task"]: d for d, es in sorted(pl["schedule"].items()) for e in es}
assert (D0 + 2 * DAY).isoformat() == day["U1-M1-tbs"] < day["U1-M1-teachback"] == (D0 + 3 * DAY).isoformat(), pl["schedule"]
assert "[U1-M1-teachback]" not in P.day_text(pl, P.day_view(P.current(sid, D0 + 2 * DAY), D0 + 2 * DAY), today=True)
pl = P.update_settings(sid, questions_first=False, today=D0)
assert "U1-M1-teachback" in [e["task"] for e in pl["schedule"][(D0 + 2 * DAY).isoformat()]], "in the usual order it waits for nothing"
# The step to do now is the first of the new order, unless they are timing one.
sid = planned("In the middle of it", 300, 300)
T.finish(sid, "U1-M1-videos", now=at(9))
assert "Current step: [U1-M1-teachback]" in T.resume_note(sid, at(9, 1))
P.update_settings(sid, questions_first=True, today=D0)
assert "U1-M1-teachback" in today_of(sid) and "Current step: [U1-M1-mcq]" in T.resume_note(sid, at(9, 2))
T.time_step(sid, "U1-M1-mcq", now=at(9, 3))
P.update_settings(sid, questions_first=False, today=D0)
assert T.timer(P.load_plan(sid), at(9, 13))["elapsed_s"] == 600
# A plan from before there was a choice has the usual order, and keeps it from day to day; starting over takes the choice along.
old = P.load_plan(sid)
del old["questions_first"]
P.save_plan(sid, old)
assert "questions_first" not in P.current(sid, D0 + DAY) and steps("U1-M2") == USUAL
P.build(sid, (D0 + 60 * DAY).isoformat(), 60, 60, today=D0, questions_first=True)
new = P.load_plan(sid)["tasks"]
assert steps("U1-M1") == steps("U2-M2") == QUESTIONS_FIRST
P.build(sid, (D0 + 60 * DAY).isoformat(), 60, 60, today=D0)
assert P.update_settings(sid, questions_first=True, today=D0)["tasks"] == new, "chosen later or from the start, it is the same"
ok("a module's questions can come before its teach-back: only what is still to do moves, and back again it is as it was")

# --- Another file that is damaged -------------------------------------------------------------------------------------------------------
sid = planned("Damaged map")
good = P.course_path(sid).read_text(encoding="utf-8")
P.course_path(sid).write_text(good[:-20], encoding="utf-8")
first = today_of(sid)[0]
out = T.finish(sid, first, now=at(18))
assert item(sid, first)["done"] and out["view"]["current"] == today_of(sid)[0] and out["view"]["home_url"] is None
assert all(s["link"] is None for s in out["view"]["steps"]), "without the map there are no links, and that is all"
P.course_path(sid).write_text(good, encoding="utf-8")
# And with the plan itself damaged nothing is written over it.
P.plan_path(sid).write_text('{"tasks": [', encoding="utf-8")
refused(store.DamagedFile, T.finish, sid, first, now=at(18))
assert P.plan_path(sid).read_text(encoding="utf-8") == '{"tasks": ['
assert json.loads(P.course_path(sid).read_text(encoding="utf-8")) == COURSE
ok("a tick is saved whole or not at all, even when the course map is damaged")
