"""The learner's day as the app runs it: today's steps in order, the one to do now, how to start it,
and finishing it.

The plan (plan.py) decides what goes on which day. This module adds the moment-to-moment part:
- which step is active, and since when, so each step is timed without the learner doing anything;
- where in the course platform each step happens (a link, and exactly what to do there);
- finishing a step: tick it off with the real time spent and line up the next one;
- the bracketed notes the tutor gets from the app (the day starts, a step is done, the app reopened);
- which tutoring session belongs to today (one conversation per day, resumed when the app reopens).
"""

from __future__ import annotations

import math
from datetime import date, datetime

from . import plan as P
from . import store

SCORED = {"mcq", "practice", "exam", "questions"}


def _now(now: datetime | None) -> datetime:
    return now or datetime.now()


# ---------------------------------------------------------------------------
# Where each step happens, and how much of it to do today
# ---------------------------------------------------------------------------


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
    links = course.get("links", {})
    home = links.get("home")
    name = P.platform(course)
    if t["kind"] in ("videos", "mcq", "tbs"):
        unit, _ = _module(course, t.get("module"))
        return {"url": (unit or {}).get("url") or home,
                "label": f"Open {t['unit']} in {name}" if t.get("unit") else f"Open {name}"}
    if t["kind"] == "practice":
        return {"url": links.get("practice") or home, "label": f"Open Practice Tests in {name}"}
    if t["kind"] == "flashcards":
        return {"url": links.get("flashcards") or home, "label": f"Open Flashcards in {name}"}
    if t["kind"] == "exam":
        ex = next((e for e in course.get("exams", []) if e["code"] == t["id"]), {})
        return {"url": ex.get("url") or home, "label": f"Open {ex.get('title', 'the exam')} in {name}"}
    return {"url": home, "label": f"Open {name}"}


def _span(count: int, done_frac: float, end_frac: float) -> tuple[int, int]:
    first = min(count, math.floor(count * done_frac + 1e-9) + 1)
    last = max(first, min(count, math.ceil(count * end_frac - 1e-9)))
    return first, last


def steps_text(course: dict | None, t: dict, minutes_today: int) -> str:
    """Exactly what to do for a course-platform step today, including where to stop if it's only a part."""
    kind = t["kind"]
    unit, m = _module(course, t.get("module"))
    left = P.remaining(t)
    part = minutes_today < left
    done_frac = t["done_min"] / t["minutes"] if t["minutes"] else 0
    end_frac = min(1.0, (t["done_min"] + minutes_today) / t["minutes"]) if t["minutes"] else 1
    if kind in ("videos", "mcq", "tbs") and m:
        mod = f"{P.short_code(t['module'])} {m['title']}"
        what = {"videos": "Concept Videos", "mcq": "MCQs", "tbs": "TBSs"}[kind]
        count = {"videos": m.get("videos"), "mcq": m.get("mcqs"), "tbs": m.get("tbss")}[kind] or 0
        noun = {"videos": "video", "mcq": "question", "tbs": "simulation"}[kind]
        out = f"In {unit['code']}, expand {mod} and open {what}."
        if count and (part or t["done_min"]):
            a, b = _span(count, done_frac, end_frac)
            if part and b >= count:
                b = max(a, count - 1)  # more is planned for another day, so today can't take in the last one
            out += (f" Today: {noun}s {a} to {b} of {count}." if a < b else f" Today: {noun} {a} of {count}.")
            if b < count:
                out += f" Stop after {noun} {b}; the rest is planned for another day."
        elif count == 1:
            out += f" Just the one {noun}."
        elif count:
            out += f" All {count} {noun}s."
        tips = {
            "videos": " Watch at 1.25× with the textbook open; after each video, jot the rule and one example.",
            "mcq": " First attempt, exam conditions: no notes, commit to every answer, don't retry misses yet.",
            "tbs": " Attempt each one fully before checking anything; note which ones lost points.",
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
    """Point the active step at the current one (timed from now if it changed). True if it changed."""
    task = current_task(plan, P.study_date(now))
    a = plan.get("active") or {}
    if task and (a.get("task") != task or a.get("date") != P.study_date(now).isoformat()):
        P.set_active(plan, task, now)
        return True
    if not task and a:
        P.set_active(plan, None)
        return True
    return False


@store.locked
def view(subject_id: str, now: datetime | None = None) -> dict | None:
    """Everything the app's main screen needs."""
    now = _now(now)
    pl = P.current(subject_id, P.study_date(now))
    if not pl:
        return None
    if _sync_active(pl, now):
        P.save_plan(subject_id, pl)
    course = P.load_course(subject_id)
    s = P.summary(pl, P.study_date(now), days=3)
    cur = current_task(pl, P.study_date(now))
    a = pl.get("active") or {}
    by_id = {t["id"]: t for t in pl["tasks"]}
    steps = []
    for e in s["today"]["entries"]:
        t = by_id[e["task"]]
        step = {k: e.get(k) for k in ("task", "kind", "where", "label", "title", "detail", "minutes", "partial",
                                      "task_left", "questions", "result", "module")}
        step["scored"] = t["kind"] in SCORED
        if e["done"]:
            step["state"] = "done"
        elif e["task"] == cur and not any(x["state"] == "current" for x in steps):
            step["state"] = "current"
            since = a.get("since") if a.get("task") == cur else None
            step["elapsed_s"] = max(0, round((now - datetime.fromisoformat(since)).total_seconds())) if since else 0
            step["away"] = bool(a.get("away")) and a.get("task") == cur
        else:
            step["state"] = "todo"
        step["link"] = link(course, t) if not e["done"] else None
        step["how"] = steps_text(course, t, e["minutes"]) if step["link"] else t["detail"]
        steps.append(step)
    tomorrow = s["upcoming"][0] if s["upcoming"] else None
    return {
        "subject": store.get_subject(subject_id),
        "date": P.study_date(now).isoformat(),
        "weekday": now.strftime("%A"),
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
    }


@store.locked
def begin(subject_id: str, now: datetime | None = None) -> dict | None:
    """The learner tapped Begin: time the current step from now (unless they're already out working on it)."""
    now = _now(now)
    pl = P.current(subject_id, P.study_date(now))
    if not pl:
        return None
    a = pl.get("active") or {}
    task = current_task(pl, P.study_date(now))
    if task and not (a.get("task") == task and a.get("away") and a.get("date") == P.study_date(now).isoformat()):
        P.set_active(pl, task, now)
        P.save_plan(subject_id, pl)
    return view(subject_id, now)


@store.locked
def go_away(subject_id: str, task_id: str, now: datetime | None = None) -> dict:
    """The learner opened the course platform for a step: time it from now."""
    now = _now(now)
    pl = P.current(subject_id, P.study_date(now))
    if not pl:
        raise ValueError("No study plan yet.")
    P._find(pl, task_id)  # KeyError if unknown
    a = pl.get("active") or {}
    if not (a.get("task") == task_id and a.get("away") and a.get("date") == P.study_date(now).isoformat()):
        P.set_active(pl, task_id, now)
        pl["active"]["away"] = True
        P.save_plan(subject_id, pl)
    return view(subject_id, now)


@store.locked
def finish(subject_id: str, task_id: str, part: bool | None = None, correct: int | None = None,
           total: int | None = None, minutes: int | None = None, note: str = "",
           now: datetime | None = None, estimated: bool = False) -> dict:
    """Tick off a step (or today's part of it), timed from when it became active, and line up the next one.

    part: None decides from the plan (it's a part when today holds less than what's left of the task).
    minutes: for a part, how much of the task was done (default: what today's plan held).
    Returns {task, added, spent, part, next, next_task, view}.
    """
    now = _now(now)
    pl = P.current(subject_id, P.study_date(now))
    if not pl:
        raise ValueError("No study plan has been built yet.")
    t = P._find(pl, task_id)
    was_done = t["done"]
    today_part = next((e["minutes"] for e in pl["schedule"].get(P.study_date(now).isoformat(), []) if e["task"] == task_id),
                      None)
    if part is None:
        part = (not t["done"]) and today_part is not None and today_part < P.remaining(t)
    spent = P.active_minutes(pl, task_id, now)
    if part:
        out = P.complete(subject_id, task_id, minutes=minutes or today_part or spent, spent=spent, finished=False,
                         correct=correct, total=total, note=note, today=P.study_date(now), estimated=estimated)
    else:
        out = P.complete(subject_id, task_id, minutes=minutes, spent=spent if minutes is None else None,
                         correct=correct, total=total, note=note, today=P.study_date(now), estimated=estimated)
    pl = out["plan"]
    if _sync_active(pl, now):
        P.save_plan(subject_id, pl)
    nxt = current_task(pl, P.study_date(now))
    by_id = {x["id"]: x for x in pl["tasks"]}
    return {"task": out["task"], "added": out["added"], "spent": spent, "part": part, "next": nxt,
            "next_task": by_id.get(nxt), "was_done": was_done, "platform": P.platform(pl),
            "view": view(subject_id, now)}


@store.locked
def undo(subject_id: str, task_id: str, now: datetime | None = None) -> dict:
    """Take back today's tick on a step (a mis-tap) and make it the current step again."""
    now = _now(now)
    P.undo(subject_id, task_id, today=P.study_date(now))
    pl = P.current(subject_id, P.study_date(now))
    if any(e["task"] == task_id for e in pl["schedule"].get(P.study_date(now).isoformat(), [])):
        P.set_active(pl, task_id, now)
        P.save_plan(subject_id, pl)
    return view(subject_id, now)


# ---------------------------------------------------------------------------
# Notes from the app to the tutor
# ---------------------------------------------------------------------------


def describe(t: dict, platform: str = "the course platform") -> str:
    where = f"in {platform}" if P.KINDS[t["kind"]]["where"] == P.COURSE else "with you"
    return f"[{t['id']}] {t['title']} ({where}, about {P._fmt_min(P.remaining(t) or t['minutes'])} left)"


def score_ask(t: dict, platform: str = "the course platform") -> str:
    if t["kind"] == "exam":
        return (f"ask for the score {platform} gave (a percentage) and the topics that went worst, and record it with "
                f"complete_plan_task (task_id {t['id']}, correct = the score, total = 100)")
    qs = f" out of {t['counts']}" if t.get("counts") else " out of how many"
    which = ("the numbers of the ones they missed" if t["kind"] == "questions"
             else "the IDs of any missed questions if they have them handy")
    return (f"ask for the first-attempt score (number right{qs}) and {which}, and record it with complete_plan_task "
            f"(task_id {t['id']})")


def finish_note(out: dict) -> str:
    """What the tutor is told when the learner taps Done on a step in the course platform."""
    t = out["task"]
    platform = out.get("platform") or "the course platform"
    took = f" after {P._fmt_min(out['spent'])}" if out.get("spent") else ""
    if out["part"]:
        lines = [f"[App: the learner tapped Done on today's part of {t['title']}{took}; the rest "
                 f"({P._fmt_min(P.remaining(t))}) is on a later day. If they say they actually finished all of it, "
                 f"call complete_plan_task for [{t['id']}]."]
    elif P.KINDS[t["kind"]]["where"] != P.COURSE:
        lines = [f"[App: the learner ticked off {t['title']} themselves{took}."]
    else:
        lines = [f"[App: the learner tapped Done on {t['title']} in {platform}{took}; it's ticked off."]
    if t["kind"] in SCORED and not out["part"] and not t.get("result"):
        lines.append(f"It was a first attempt: {score_ask(t, platform)}, then go on.")
    else:
        lines.append("At most a one-line check-in, then go on.")
    for n in out.get("added", []):
        lines.append(f"Added to the plan: [{n['id']}] {n['title']}.")
    if out.get("next_task"):
        lines.append(f"Next step: {describe(out['next_task'], platform)}.")
    else:
        lines.append("That was the last step planned for today: wrap up the day.")
    return " ".join(lines) + "]"


def start_note(subject_id: str, now: datetime | None = None) -> str:
    """The first message of the day's session."""
    v = view(subject_id, now)
    if not v:
        return "[App: the learner tapped Begin. There's no study plan; pick up from where you left off.]"
    todo = [s for s in v["steps"] if s["state"] != "done"]
    if not todo:
        return ("[App: the learner tapped Begin, but today's planned steps are all done. Say so in a sentence and "
                "offer a short weak-area session (if they want more time today, use set_day_time).]")
    cur = next(s for s in todo if s["state"] == "current")
    outline = "; ".join(f"{s['title']} ({P._fmt_min(s['minutes'])})" for s in todo)
    now = _now(now)
    clock = now.strftime("%I:%M %p").lstrip("0")
    return (f"[App: the learner tapped Begin for today's study ({v['weekday']}, {clock}). Today's steps: {outline}. Current "
            f"step: [{cur['task']}] {cur['title']}. Greet them in a few words and give today's outline in one short "
            "sentence. If something from last time is a weak spot, ask one quick retrieval question on it and wait "
            "for the answer; otherwise start the current step right away.]")


def resume_note(subject_id: str, now: datetime | None = None) -> str:
    v = view(subject_id, now)
    cur = next((s for s in (v or {}).get("steps", []) if s["state"] == "current"), None)
    if not cur:
        return "[App: the learner reopened the app; today's steps are all done. Say so in a sentence.]"
    away = (f" They had opened it in {v.get('provider') or 'the course platform'} before the app closed; ask whether "
            "they've finished it.") if cur.get("away") else ""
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
