"""Offline checks for the study plan on made-up courses, daily times and learners, drawn at random (always the same ones):
whatever happens to a plan, every open item is planned in full or reported, nothing is planned twice, what an item builds
on comes first, and no ordinary day holds more than its time.

    .venv\\Scripts\\python tests\\plan_random_test.py [courses]
"""

import json
import os
import random
import sys
import tempfile
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

os.environ["TUTOR_DATA_DIR"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from random_plans import MONDAY, check, random_course  # noqa: E402
from tutor import plan as P  # noqa: E402
from tutor import store  # noqa: E402

COURSES = int(sys.argv[1]) if len(sys.argv) > 1 else 15


def change_order(plan: dict) -> None:
    plan["questions_first"] = not plan["questions_first"]
    P._order_steps(plan["tasks"], plan["questions_first"])


def live(plan: dict, rng: random.Random, today: date, told: str, days: int) -> Counter:
    """A learner who ticks things off, talks things through, leaves things out, changes their mind and has days off."""
    did = Counter()
    for _ in range(days):
        if today >= P._d(plan["exam_date"]):
            break
        for _ in range(rng.randint(0, 5)):
            todo = [e["task"] for e in plan["schedule"].get(today.isoformat(), [])]
            tid = rng.choice(todo) if todo and rng.random() < 0.85 else rng.choice(plan["tasks"])["id"]
            t = P._find(plan, tid)
            what = rng.choices(("done", "part", "score", "covered", "skip", "back", "undo", "day", "order"),
                               (8, 3, 3, 2, 2, 1, 2, 1, 1))[0]
            shape = (t["done"], t["done_min"], t.get("result"), t["note"], [x["id"] for x in plan["tasks"]])
            twice = what == "covered" and t.get("covered_on") == today.isoformat()  # (that is one tick, taken back as one)
            try:
                if what == "done":
                    P.tick(plan, tid, today, spent=rng.choice((None, None, 5, 200)))
                elif what == "part":
                    P.tick(plan, tid, today, finished=False, minutes=rng.choice((None, 5, 30)))
                elif what == "score":
                    total = rng.randint(1, t.get("counts") or 30)
                    P.tick(plan, tid, today, finished=rng.choice((None, False)), correct=rng.randint(0, total), total=total)
                elif what == "covered":
                    P.tick(plan, tid, today, "covered", note="Talked it through")
                elif what == "skip":
                    P.leave_out(plan, t, today)
                elif what == "back":
                    P.put_back(plan, t)
                elif what == "undo":
                    P.take_back(plan, t, today)
                elif what == "order":
                    change_order(plan)
                    back = json.loads(json.dumps(plan))
                    change_order(back)
                    change_order(back)
                    assert back == plan, f"{told}: the order of the steps, there and back"
                else:
                    day = today + timedelta(days=rng.randint(0, 9))
                    plan["overrides"][day.isoformat()] = rng.choice((0, 0, 30, 90, 300))
            except ValueError:
                continue  # an item that is done already can't be left out, and only today's ticks can be taken back
            did[what] += 1
            P.pack(plan, today)
            check(plan, today, f"{told}, {today}: {what} {tid}")
            # A tick that is taken back at once leaves the plan as it was.
            if what in ("done", "part", "score", "covered") and not shape[0] and not twice:
                again = json.loads(json.dumps(plan))
                P.take_back(again, P._find(again, tid), today)
                u = P._find(again, tid)
                assert (u["done"], u["done_min"], u.get("result"), u["note"], [x["id"] for x in again["tasks"]]) == shape, \
                    f"{told}: undoing {what} {tid}"
        today += timedelta(days=rng.choice((1, 1, 1, 2, 9)))
        P.pack(plan, today)
        check(plan, today, f"{told}, {today}: a new day")
    return did


layouts, did, states = 0, Counter(), Counter()
subject = store.create_subject("Bookkeeping Basics")["id"]
for n in range(COURSES):
    rng = random.Random(n)
    course = random_course(rng)
    assert P.check_course(course)[0] == [], course
    times = rng.choice((0, 20, 45, 60, 90, 120, 240)), rng.choice((0, 30, 60, 120, 240, 480))
    start = MONDAY + timedelta(days=rng.randint(0, 6))
    exam = start + timedelta(days=rng.choice((1, 2, 3, 5, 8, 13, 21, 40, 90, 200)))
    store._write(P.course_path(subject), course)
    plan = P.build(subject, exam.isoformat(), *times, today=start)
    told = f"course {n}, {times[0]}/{times[1]} minutes a day, {(exam - start).days} days"
    if rng.random() < 0.3:  # as plans were built before every simulated exam had a week of its own
        told += ", an older plan"
        for t in plan["tasks"]:
            if t.get("pin", "").startswith("sim_"):
                del t["pin"]
        P.pack(plan, start)
    check(plan, start, told)
    states[P.summary(plan, start)["status"]] += 1
    did += live(plan, rng, start, told, days=8)
assert COURSES < 15 or {"behind", "tight", "on_track"} <= set(states) and min(did.values()) > 5, (states, did)
print(f"ok  {COURSES} made-up courses, {sum(did.values())} things done to them: every item is planned in full or reported, once,")
print("    after what it builds on, within the day's time, and the dates promised are the ones planned")
print(f"    ({', '.join(f'{v} {k}' for k, v in states.most_common())} at the start; {', '.join(f'{v} {k}' for k, v in did.most_common())})")
