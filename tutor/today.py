"""The learner's day as the app runs it: today's steps in order, the one to do now, how to start it,
and finishing it.

The plan (plan.py) decides what goes on which day. This module adds the moment-to-moment part:
- which step is the current one, and the timer the learner can start on a step;
- where in the course platform each step happens (a link, and exactly what to do there);
- finishing a step: tick it off, charge the day the planned time (or what it really took, if they timed it or said
  so) and line up the next one;
- the bracketed notes the tutor gets from the app (the day starts, a step is done, the app reopened);
- which tutoring session belongs to today (one conversation per day, resumed when the app reopens).
"""

from __future__ import annotations

from datetime import date, datetime

from . import plan as P
from . import store

SCORED = {"mcq", "tbs", "practice", "exam", "questions"}


def _now(now: datetime | None) -> datetime:
    return now or datetime.now()


# ---------------------------------------------------------------------------
# Where each step happens, and how much of it to do today
# ---------------------------------------------------------------------------


def course_map(subject_id: str, text: str | None = None) -> dict | None:
    """The course map (from its text, when the caller has read that already), for links and stopping points. None if it
    can't be used just now: the day goes on without them, and the Plan tab says what is wrong with the file."""
    try:
        return P.load_course(subject_id, text)
    except store.DamagedFile:
        return None


def _module(course: dict | None, code: str | None) -> tuple[dict | None, dict | None]:
    for u in (course or {}).get("units", []):
        for m in u["modules"]:
            if m["code"] == code:
                return u, m
    return None, None


def link(course: dict | None, t: dict) -> dict | None:
    """{url, label} for a step done in the course platform, or None for a tutor step (and for a book, which
    the learner has open already)."""
    if not course or P.is_book(course) or P.KINDS[t["kind"]]["where"] != P.COURSE:
        return None
    links = {name: P.web_address(typed) for name, typed in course.get("links", {}).items()}
    home = links.get("home")
    name = P.platform(course)
    if t["kind"] in ("videos", "mcq", "tbs"):
        unit, _ = _module(course, t.get("module"))
        return {"url": P.web_address((unit or {}).get("url")) or home,
                "label": f"Open {t['unit']} in {name}" if t.get("unit") else f"Open {name}"}
    if t["kind"] == "practice":
        return {"url": links.get("practice") or home, "label": f"Open Practice Tests in {name}"}
    if t["kind"] == "flashcards":
        return {"url": links.get("flashcards") or home, "label": f"Open Flashcards in {name}"}
    if t["kind"] == "exam":
        ex = next((e for e in course.get("exams", []) if e["code"] == t["id"]), {})
        return {"url": P.web_address(ex.get("url")) or home,
                "label": f"Open {ex.get('title') or ex.get('code', 'the exam')} in {name}"}
    return {"url": home, "label": f"Open {name}"}


def steps_text(course: dict | None, t: dict, minutes_today: int, fits: bool = True) -> str:
    """Exactly what to do for a course-platform step today, including where to stop if it's only a part. fits: whether the
    rest of it is planned as well."""
    kind = t["kind"]
    unit, m = _module(course, t.get("module"))
    part = minutes_today < P.remaining(t)
    if kind in ("videos", "mcq", "tbs") and m:
        mod = P.called({**m, "code": P.short_code(t["module"])})
        what = {"videos": "Concept Videos", "mcq": "MCQs", "tbs": "TBSs"}[kind]
        count = {"videos": m.get("videos"), "mcq": m.get("mcqs"), "tbs": m.get("tbss")}[kind] or 0
        noun = {"videos": "video", "mcq": "question", "tbs": "simulation"}[kind]
        out = f"In {unit['code']}, expand {mod} and open {what}."
        if count and (part or t["done_min"]):
            a, b = P.for_today(t, count, minutes_today)
            lead = "Today" if part else "What is left"  # (all of that, on whatever day it is planned)
            out += (f" {lead}: {noun}s {a} to {b} of {count}." if a < b else f" {lead}: {noun} {a} of {count}.")
            if b < count:
                out += f" Stop after {noun} {b}" + ("; the rest is planned for another day." if fits else
                                                    ". There isn't time for all of the rest before the exam.")
        elif count == 1:
            out += f" Just the one {noun}."
        elif count:
            out += f" All {count} {noun}s."
        tips = {
            "videos": " Watch at 1.25× with the textbook open; after each video, jot the rule and one example.",
            "mcq": " First attempt, exam conditions: no notes, commit to every answer, don't retry misses yet.",
            "tbs": " Attempt each one fully before checking anything; note your score and which ones lost points.",
        }
        return out + tips[kind]
    if kind == "practice":
        return (f"Create a new test: unit {t.get('unit', '')} only, multiple choice, about 30 questions, exam mode. "
                "First attempt, no notes.")
    if kind == "flashcards":
        return f"Choose unit {t.get('unit', '')} and work through the deck."
    if kind == "exam":
        return "One sitting, timed, no notes, phone away: exactly like exam day."
    return t["detail"]


# ---------------------------------------------------------------------------
# Today's steps
# ---------------------------------------------------------------------------


def current_task(plan: dict, day: date) -> str | None:
    """The step to do now: the active one if it's still open today, else the first open step."""
    todo = [e["task"] for e in plan["schedule"].get(day.isoformat(), [])]
    a = plan.get("active") or {}
    if a.get("date") == day.isoformat() and a.get("task") in todo:
        return a["task"]
    return todo[0] if todo else None


def _sync_active(plan: dict, now: datetime) -> bool:
    """Point the active step at the current one (since now, if it changed). True if it changed. A step with a timer on it
    stays, whatever day it is planned on: they may be working ahead."""
    if timer(plan, now):
        return False
    task = current_task(plan, P.study_date(now))
    a = plan.get("active") or {}
    if task and (a.get("task") != task or a.get("date") != P.study_date(now).isoformat()):
        P.set_active(plan, task, now)
        return True
    if not task and a:
        P.set_active(plan, None)
        return True
    return False


def timer(plan: dict, now: datetime | None = None) -> dict | None:
    """The timer the learner has started today: {task, title, running, elapsed_s}, or None."""
    a = plan.get("active") or {}
    t = next((t for t in plan["tasks"] if t["id"] == a.get("task") and P.is_open(t)), None)
    seconds = P.timed_seconds(plan, t["id"], _now(now)) if t else None
    return None if seconds is None else {"task": t["id"], "title": t["title"], "running": "kept" not in a, "elapsed_s": seconds}


def with_steps(plan: dict, entries: list[dict], course: dict | None) -> list[dict]:
    """A day's entries, those still to do with where each happens (link) and exactly what to do there (how). scored: it has
    a score, and out_of: of how many questions, for what is to be done now (None: the map doesn't say)."""
    by_id, over = {t["id"]: t for t in plan["tasks"]}, {o["task"] for o in plan.get("overflow", [])}
    out = []
    for e in entries:
        t = by_id[e["task"]]
        to = link(course, t) if e["state"] == "todo" else None
        out.append({**e, "link": to, "how": steps_text(course, t, e["minutes"], t["id"] not in over) if to else t["detail"],
                    "scored": t["kind"] in SCORED, **({"out_of": _out_of(t, e)} if t["kind"] in SCORED else {})})
    return out


def _out_of(t: dict, e: dict) -> int | None:
    if t["kind"] == "exam":
        return 100
    count = t.get("counts")
    if not count or e["state"] != "todo":
        return count
    if e["minutes"] < P.remaining(t):
        first, last = P.for_today(t, count, e["minutes"])
        return last - first + 1
    return count - ((t.get("result") or {}).get("total", 0) if t["done_min"] else 0) or None


def item(plan: dict, task_id: str, course: dict | None) -> dict:
    """One item of the plan opened by itself, on whatever day it is planned: an entry (see with_steps) for all that is left
    of it, or, once it is done, for the last time something was done about it. With it: days, [{date, minutes}] it is planned
    on; on, the day it was done or talked through; last, what can be taken back of one that is still to do ("part" or
    "covered"); left_out; and why, the reason if it doesn't fit."""
    t = P._find(plan, task_id)
    last = next((e for e in reversed(plan.get("log", [])) if e["task"] == task_id), None)
    e = {"task": task_id, "minutes": P.remaining(t)}
    if t["done"]:
        e = last or {**e, "date": t["done_on"], "minutes": t["minutes"]}
    out, = with_steps(plan, [P._entry_view(plan, {task_id: t}, e)], course)
    return {**out, "on": t["done_on"] or t.get("covered_on"), "left_out": bool(t.get("skipped_on")),
            "last": last.get("outcome", "part") if last and not t["done"] else None,
            "days": [{"date": day, "minutes": x["minutes"]} for day, entries in sorted(plan["schedule"].items())
                     for x in entries if x["task"] == task_id],
            "why": next((o["why"] for o in plan.get("overflow", []) if o["task"] == task_id), None)}


@store.locked
def view(subject_id: str, now: datetime | None = None) -> dict | None:
    """Everything the app's main screen needs."""
    now = _now(now)
    pl = P.current(subject_id, P.study_date(now))
    if not pl:
        return None
    if _sync_active(pl, now):
        P.save_plan(subject_id, pl)
    return _view(subject_id, pl, now)


def _view(subject_id: str, pl: dict, now: datetime) -> dict:
    course = course_map(subject_id)
    s = P.summary(pl, P.study_date(now), days=3)
    cur = current_task(pl, P.study_date(now))
    a, timed = pl.get("active") or {}, timer(pl, now)
    steps = []
    for e in with_steps(pl, s["today"]["entries"], course):
        step = {k: e.get(k) for k in ("task", "kind", "where", "label", "title", "detail", "minutes", "partial", "task_left",
                                      "done_min", "holds", "questions", "result", "module", "covered_on", "too_few",
                                      "link", "how", "scored")}
        step["state"] = {"todo": "todo", "covered": "covered"}.get(e["state"], "done")
        if step["state"] == "todo" and e["task"] == cur:
            step["state"] = "current"
            since = a.get("since") if a.get("task") == cur else None
            step["away"] = bool(timed) and timed["task"] == cur and timed["running"]
            step["elapsed_s"] = timed["elapsed_s"] if timed and timed["task"] == cur else \
                max(0, round((now - datetime.fromisoformat(since)).total_seconds())) if since else 0
        steps.append(step)
    tomorrow = s["upcoming"][0] if s["upcoming"] else None
    return {
        "subject": store.get_subject(subject_id),
        "date": P.study_date(now).isoformat(),
        "weekday": P.study_date(now).strftime("%A"),
        "exam_date": s["exam_date"],
        "days_left": s["days_left"],
        "status": s["status"],
        "overflow_min": s["overflow_min"],
        "short_per_day": s["short_per_day"],
        "main_finish": s["main_finish"],
        "progress": s["progress"],
        "budget": s["today"]["budget"],
        "minutes_done": s["today"]["minutes_done"],
        "minutes_left": s["today"]["minutes_left"],
        "steps": steps,
        "current": cur,
        "tomorrow": {"date": tomorrow["date"], "weekday": tomorrow["weekday"],
                     "first": tomorrow["entries"][0]["title"] if tomorrow["entries"] else None,
                     "minutes": sum(e["minutes"] for e in tomorrow["entries"])} if tomorrow else None,
        "home_url": (course or {}).get("links", {}).get("home"),
        "provider": P.provider(pl),
        "book": s["book"],
    }


@store.locked
def begin(subject_id: str, now: datetime | None = None) -> dict | None:
    """The learner tapped Begin: they are on the current step from now (unless a timer is running already)."""
    now = _now(now)
    pl = P.current(subject_id, P.study_date(now))
    if not pl:
        return None
    task = current_task(pl, P.study_date(now))
    if task and timer(pl, now) is None:
        P.set_active(pl, task, now)
        P.save_plan(subject_id, pl)
    return view(subject_id, now)


@store.locked
def time_step(subject_id: str, task_id: str | None, on: bool = True, now: datetime | None = None) -> dict:
    """Start the timer on a step (or go on with it), or with on=False stop it for a while: its minutes are kept. Without
    a step, the timer there is goes away and its minutes don't count. Returns the plan."""
    now = _now(now)
    pl = P._needed(P.current(subject_id, P.study_date(now)))
    if task_id is None:
        P.set_active(pl, None)
    elif not P.is_open(P._find(pl, task_id)):  # KeyError if unknown
        raise ValueError("That item is done or left out, so there is nothing to time.")
    else:
        P.run_timer(pl, task_id, now, on)
    _sync_active(pl, now)
    P.save_plan(subject_id, pl)
    return pl


@store.locked
def go_away(subject_id: str, task_id: str, now: datetime | None = None) -> dict:
    """The learner opened the course platform for a step: time it from now (unless they are only looking at one that is
    done)."""
    now = _now(now)
    if P.is_open(P._find(P._needed(P.current(subject_id, P.study_date(now))), task_id)):
        time_step(subject_id, task_id, now=now)
    return view(subject_id, now)


class Changed(ValueError):
    """The item has changed since the learner's screen showed it: a second tap, or another device."""


@store.locked
def finish(subject_id: str, task_id: str, part: bool | None = None, minutes: int | None = None,
           correct: int | None = None, total: int | None = None, note: str = "", spent: int | None = None,
           outcome: str = "done", missed=(), count: int | None = None, estimated: bool = False, session: str = "",
           seen: int | None = None, now: datetime | None = None) -> dict:
    """Record what became of a step, and line up the next one.

    outcome: "done"; "covered" (talked through together, not done alone: it stays on the plan and comes round again in
        two days); or "skipped" (left out of the plan, with what makes no sense without it).
    part: whether only a part of it was done (True), or all of it (False, whatever the score covers). None: what else is
        given says so, or today's plan (a part, when it holds less than what is left of the item).
    minutes, count: for a part, how much of it: in planned minutes, or in questions, videos or pages.
    spent: the minutes it really took. None: what the timer says, if they started one on this step; else the day is
        charged the planned time.
    correct, total, estimated, missed, session, note: see plan.tick.
    seen: how many minutes of it were done when their screen last showed it. If that has changed since, nothing is
        recorded a second time (Changed).
    Returns {task, outcome, too_few, part, spent, forgotten, was_done, added, removed, along, again, next, next_task,
    platform, plan, view}. too_few: it was given as done, but is covered: a recall quiz with too few right. spent: None
    unless timed or told. forgotten: the minutes on a timer that can't be right (it was left running, or had hardly
    started), which were not counted. along: what was left out with it. again: the day a covered or partly done step is
    planned next (today, if less of it was done than today's plan holds)."""
    now = _now(now)
    day = P.study_date(now)
    pl = P._needed(P.current(subject_id, day))
    t = P._find(pl, task_id)
    was_done, before = t["done"], {x["id"] for x in pl["tasks"] if x.get("skipped_on")}
    if seen is not None and seen != t["done_min"] and not was_done:
        raise Changed(f"{t['title']} has changed since: {P._fmt_min(t['done_min'])} of it are done now. Look again before you "
                      "tick it off.")
    today_part = sum(e["minutes"] for e in pl["schedule"].get(day.isoformat(), []) if e["task"] == task_id)
    if part is None and not (minutes or count or total):
        part = 0 < today_part < P.remaining(t)
    timed, forgotten = P.timed_seconds(pl, task_id, now), None
    if timed is not None and spent is None and not was_done and outcome != "skipped":
        answered = total or 0 if t.get("counts") else 0  # (the answers in simulations don't say how many of those it was)
        timed, some, of = max(1, round(timed / 60)), max(count or 0, answered), P.holds(t)
        planned = minutes or (t["minutes"] * some / of if some and of else today_part or P.remaining(t))
        if timed > max(60, 3 * planned) or 5 * timed < planned:
            forgotten = timed
        else:
            spent = timed
    out = P.tick(pl, task_id, day, outcome, finished=None if part is None else not part, minutes=minutes, count=count,
                 spent=spent, correct=correct, total=total, estimated=estimated, missed=missed, session=session, note=note)
    if (pl.get("active") or {}).get("task") == task_id:
        P.set_active(pl, None)
    P.pack(pl, day)
    _sync_active(pl, now)
    P.save_plan(subject_id, pl)
    nxt, became = current_task(pl, day), out["outcome"]
    return {"task": t, "outcome": became, "too_few": became != outcome, "part": became == "done" and not t["done"],
            "spent": spent, "forgotten": forgotten, "was_done": was_done, "added": out["added"], "removed": out["removed"],
            "along": [x for x in pl["tasks"] if x.get("skipped_on") and x["id"] not in before and x is not t],
            "again": P.next_day(pl, task_id), "next": nxt, "next_task": P._find(pl, nxt) if nxt else None,
            "platform": P.platform(pl), "plan": pl, "view": _view(subject_id, pl, now)}


QUIZ = 3  # with this many questions answered, a recall quiz has been done


@store.locked
def take_answers(subject_id: str, sets: dict[str, list[dict]], session: str, on: date, now: datetime | None = None) -> list[dict]:
    """The answers a session has counted for items of the plan and never recorded: it ended in the middle of a set, say. Keep
    their score, and count the questions answered as a part of the item. Without this, the set's score would be that of
    its last part, and a weak first half would go unseen.

    sets: item id -> its answers, as log_answer counts them (names that are no item's are passed over, and so are simulations:
    a few of their rows don't say how much of them was done). on: the session's study day. Returns the items this has
    changed."""
    now = _now(now)
    pl = P.current(subject_id, P.study_date(now))
    changed = []
    for t in pl["tasks"] if pl else ():
        answers = sets.get(t["id"]) or []
        quiz = t["kind"] == "quiz"
        if len(answers) < (QUIZ if quiz else 1) or not (quiz or t["kind"] in SCORED - {"tbs"}) or t.get("skipped_on"):
            continue
        scores = t.get("scores") or []
        if (t["done"] and t.get("result") or t.get("covered_on") == on.isoformat()
                or any(s["date"] >= on.isoformat() and not s.get("session") for s in scores)  # they, or the tutor, said it
                or len(answers) <= sum(s["total"] for s in scores if s.get("session") == session)):
            continue
        right, missed = sum(1 for a in answers if a["correct"]), [a["question"] for a in answers if not a["correct"]]
        if quiz and t["done"]:  # they ticked it off themselves, and nobody could tell them that too few were right: that stands
            P._take_score(t, on, right, len(answers), False, missed, session, False)
        else:
            P.tick(pl, t["id"], on, finished=True if quiz else None if P.holds(t) else False, correct=right,
                   total=len(answers), missed=missed, session=session)
        changed.append(t)
    if changed:
        P.pack(pl, P.study_date(now))
        _sync_active(pl, now)
        P.save_plan(subject_id, pl)
    return changed


@store.locked
def take_back(subject_id: str, task_id: str, now: datetime | None = None, any_day: bool = False) -> dict:
    """Take back today's tick on a step (a mis-tap), or put back one that was left out, and make it the current step
    again if it is on today's list. Returns the plan."""
    now = _now(now)
    day = P.study_date(now)
    pl = P._needed(P.current(subject_id, day))
    P.take_back(pl, P._find(pl, task_id), day, any_day)
    P.pack(pl, day)
    if timer(pl, now) is None and any(e["task"] == task_id for e in pl["schedule"].get(day.isoformat(), [])):
        P.set_active(pl, task_id, now)
    _sync_active(pl, now)
    P.save_plan(subject_id, pl)
    return pl


def undo(subject_id: str, task_id: str, now: datetime | None = None) -> dict:
    """take_back, for the day's own screen: returns its new view."""
    now = _now(now)
    return _view(subject_id, take_back(subject_id, task_id, now), now)


# ---------------------------------------------------------------------------
# Notes from the app to the tutor
# ---------------------------------------------------------------------------


def describe(t: dict, platform: str = "the course platform", plan: dict | None = None) -> str:
    """An item in a line. plan: the plan it is a step of today, to say how much of it is for today."""
    where = f"in {platform}" if P.KINDS[t["kind"]]["where"] == P.COURSE else "with you"
    again = ("; too few right last time, so it is asked again" if P.too_few(t) else
             "; talked through before, so this time they do it alone" if t.get("covered_on") else "")
    left = P.remaining(t) or t["minutes"]
    today = P.minutes_today(plan, t["id"]) if plan else left
    part = f"{P._fmt_min(today)} today, of the " if 0 < today < left else ""
    share = P.share(t, today)
    return f"[{t['id']}] {t['title']} ({where}, about {part}{P._fmt_min(left)} left{f'; {share}' if share else ''}{again})"


def score_ask(t: dict, platform: str = "the course platform") -> str:
    if t["kind"] == "exam":
        return (f"ask for the score {platform} gave (a percentage) and the topics that went worst, and record it with "
                f"complete_plan_task (task_id {t['id']}, correct = the score, total = 100)")
    if t["kind"] == "tbs":
        return (f"ask for the score {platform} gave, if they know it (answers right out of how many, of all the simulations "
                f"together), and which ones lost points, and record it with complete_plan_task (task_id {t['id']})")
    scored = (t.get("result") or {}).get("total", 0)
    qs = (f" of the {t['counts'] - scored} that have no score yet" if scored else f" out of {t['counts']}") if t.get("counts") \
        else " out of how many"
    which = ("the numbers of the ones they missed" if t["kind"] == "questions"
             else "the IDs of any missed questions if they have them handy")
    return (f"ask for the first-attempt score (number right{qs}) and {which}, and record it with complete_plan_task "
            f"(task_id {t['id']})")


def _wants_score(t: dict) -> bool:
    """Whether a finished step still lacks the score of a good part of its questions."""
    scored = (t.get("result") or {}).get("total", 0)
    return t["kind"] in SCORED and (not scored or bool(t.get("counts")) and scored < 0.9 * t["counts"])


def what_became(out: dict) -> str:
    """What finish() did, as a sentence for the tutor (without a full stop)."""
    t, took = out["task"], f" after {P._fmt_min(out['spent'])}" if out.get("spent") else ""
    if out["outcome"] == "skipped":
        along = f", and with it {', '.join(x['title'] for x in out['along'])}" if out.get("along") else ""
        return f"{t['title']} is left out of the plan{along}; it can be put back at any time"
    if out["outcome"] == "covered":
        why = "too few of its questions were right" if out.get("too_few") else "talked through, not done alone yet"
        again = f"round again on {P.long_date(P._d(out['again']))}" if out.get("again") else "round again if there is time"
        return f"{t['title']} is marked as covered{took}: {why}. It stays on the plan and comes {again}"
    if out["part"]:
        return f"a part of {t['title']} is ticked off{took}; {_rest(out)}"
    return f"{t['title']} is ticked off{took}"


def _rest(out: dict) -> str:
    """When the rest of a partly done step comes."""
    left, again, plan = P._fmt_min(P.remaining(out["task"])), out.get("again"), out["plan"]
    return (f"the rest ({left}) " + (f"no longer fits before {P.goal(plan)}" if not again else
                                     "is still on today's list" if again == plan["packed_on"] else "is on a later day"))


def finish_note(out: dict) -> str:
    """What the tutor is told when the learner says what became of a step (see finish)."""
    t = out["task"]
    platform = out.get("platform") or "the course platform"
    took = f" after {P._fmt_min(out['spent'])}" if out.get("spent") else ""
    if out["outcome"] != "done":
        lines = [f"[App: the learner's choice on the page: {what_became(out)}."]
    elif out["part"]:
        what = "a part of" if out["again"] == out["plan"]["packed_on"] else "today's part of"
        lines = [f"[App: the learner tapped Done on {what} {t['title']}{took}; {_rest(out)}. If they say they actually "
                 f"finished all of it, call complete_plan_task for [{t['id']}]."]
    elif P.KINDS[t["kind"]]["where"] != P.COURSE:
        lines = [f"[App: the learner ticked off {t['title']} themselves{took}."]
    else:
        lines = [f"[App: the learner tapped Done on {t['title']} in {platform}{took}; it's ticked off."]
    if out["outcome"] == "done" and not out["part"] and _wants_score(t):
        lines.append(f"It was a first attempt: {score_ask(t, platform)}, then go on.")
    else:
        lines.append("At most a one-line check-in, then go on.")
    for n in out.get("added", []):
        lines.append(f"Added to the plan: [{n['id']}] {n['title']}.")
    if out.get("next_task"):
        lines.append(f"Next step: {describe(out['next_task'], platform, out['plan'])}.")
    else:
        lines.append("That was the last step planned for today: wrap up the day.")
    return " ".join(lines) + "]"


def _nothing_today(v: dict) -> str:
    """Why there is nothing to do today, as a sentence or two for the tutor."""
    to = P.goal(v)
    if v["days_left"] == 0:
        return ("today is the day they wanted to finish the book by. Ask whether it is finished" if v["book"] else
                "the exam is today, so nothing is planned. Wish them well; a few light recall questions at most")
    if v["days_left"] < 0:
        return (f"{to} was {-v['days_left']} day{'s' if v['days_left'] < -1 else ''} ago, so nothing is planned. "
                + ("Ask whether the book is finished" if v["book"] else "Ask how it went")
                + "; a new date goes under Plan settings on the Plan tab")
    if v["minutes_done"]:
        return ("today's planned steps are all done. Say so in a sentence and offer a short weak-area session (if they want "
                "more time today, use set_day_time)")
    if v["status"] == "done":
        return "everything on the plan is done. Say so in a sentence and offer a short weak-area session"
    if not v["budget"]:
        return ("today is a day off on the plan. Ask what they would like to do; if they want to study, set_day_time gives "
                "today its time and the plan fills it")
    return "nothing is planned for today. Say so in a sentence and offer a short weak-area session"


def start_note(subject_id: str, now: datetime | None = None) -> str:
    """The first message of the day's session."""
    v = view(subject_id, now)
    if not v:
        return "[App: the learner tapped Begin. There's no study plan; pick up from where you left off.]"
    todo = [s for s in v["steps"] if s["state"] in ("current", "todo")]
    if not todo:
        return f"[App: the learner tapped Begin, but {_nothing_today(v)}.]"
    cur = next(s for s in todo if s["state"] == "current")
    outline = "; ".join(f"{s['title']} ({P._fmt_min(s['minutes'])})" for s in todo)
    again = (" Too few of its questions were right last time, so they get it again." if cur["too_few"] else
             " They have talked it through with you before: this time they do it alone." if cur["covered_on"] else "")
    now = _now(now)
    clock = now.strftime("%I:%M %p").lstrip("0")
    return (f"[App: the learner tapped Begin for today's study ({v['weekday']}, {clock}). Today's steps: {outline}. Current "
            f"step: [{cur['task']}] {cur['title']}.{again} Greet them in a few words and give today's outline in one short "
            "sentence. If something from last time is a weak spot, ask one quick retrieval question on it and wait "
            "for the answer; otherwise start the current step right away.]")


def resume_note(subject_id: str, now: datetime | None = None) -> str:
    v = view(subject_id, now)
    cur = next((s for s in (v or {}).get("steps", []) if s["state"] == "current"), None)
    if not cur:
        return f"[App: the learner reopened the app; {_nothing_today(v) if v else 'there is no study plan'}.]"
    away = (f" They had opened it in {v.get('provider') or 'the course platform'} before the app closed; ask whether "
            "they've finished it.") if cur.get("away") and cur["where"] == P.COURSE else ""
    return (f"[App: the learner reopened the app and is back. Current step: [{cur['task']}] {cur['title']}.{away} "
            "Re-orient them in one sentence and carry on.]")


# ---------------------------------------------------------------------------
# Today's tutoring session
# ---------------------------------------------------------------------------


def _day_path(subject_id: str):
    return store.subject_dir(subject_id) / "today.json"


def day_session(subject_id: str) -> dict:
    """{date, session_id} of the latest day's session (may be from an earlier day)."""
    return store._read(_day_path(subject_id), {}) or {}


@store.locked
def set_day_session(subject_id: str, session_id: str, day: date | None = None) -> None:
    store._write(_day_path(subject_id), {"date": (day or P.study_date()).isoformat(), "session_id": session_id})
