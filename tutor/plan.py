"""Study plan: a dated schedule built from a course map (the units, modules and exams of a prep course such
as Becker's CPA review) that re-packs itself.

The plan is an ordered list of items (watch videos, do MCQs, a tutor session...). Each day has a time
budget; items are packed into days in order, splitting long course items across days. Whenever an item
is finished, or a new day starts, everything not yet done is packed again from today, so falling behind
or getting ahead simply moves the rest of the plan. Fixed events (the last simulated exam, the final
light day) stay on their dates.

An item is done when the learner has done the work. A tutor session in which it was only talked through is
"covered": the item stays open and comes round again two days later. So does a recall quiz with too few right. One they
decide against is left out, and takes along what makes no sense without it; it can be put back. So nothing has to be
ticked off just to move on.

Files: data/subjects/<id>/course.json (the course map, see coursemap.py), plan.json (tasks, log, schedule) and
plans/plan-<time>.json (what plan.json held before it was replaced, the last ten).
"""

from __future__ import annotations

import copy
import json
import math
import re
from datetime import date, datetime, timedelta

from . import store
# (The rest of the app reaches the course map's side through here: plan.load_course, plan.provider...)
from .coursemap import (called, check_course, course_path, course_summary, course_text, first_attempt_rate, goal,  # noqa: F401
                        is_book, is_simulated, load_course, platform, provider, save_course_text, short_code,
                        web_address)
from .coursemap import version as map_version

# The study day a moment belongs to (it runs past midnight until the early morning): see store.study_date.
study_date = store.study_date


# where: "course" = the learner does it in the course platform (Becker, say); "tutor" = a voice session
# with the tutor. The platform's own name comes from the course map (its "provider"), never from here.
# many: what several of them are called, in a sentence about how long they take.
COURSE, TUTOR = "course", "tutor"
KINDS = {
    "videos": {"label": "concept videos", "where": COURSE, "split": True, "many": "Concept videos"},
    "mcq": {"label": "MCQs", "where": COURSE, "split": True, "many": "Question sets"},
    "tbs": {"label": "TBSs", "where": COURSE, "split": True, "many": "Simulations"},
    # A book course (a course map with "kind": "book"): the learner reads and answers the chapter's own questions
    # on their own, shown under the book's title as "course" steps are, and works the rest through with the tutor.
    "read": {"label": "read", "where": COURSE, "split": True, "many": "Chapters to read"},
    "questions": {"label": "chapter questions", "where": COURSE, "many": "Chapter questions"},
    "scenarios": {"label": "misses and scenarios", "where": TUTOR, "many": "Sessions on misses and scenarios"},
    "unit_review": {"label": "part review", "where": TUTOR, "many": "Part reviews"},
    "practice": {"label": "practice test", "where": COURSE, "many": "Practice tests"},
    "flashcards": {"label": "flashcards", "where": COURSE, "many": "Flashcard decks"},
    "exam": {"label": "exam", "where": COURSE, "many": "Exams"},
    "teachback": {"label": "teach-back", "where": TUTOR, "many": "Teach-backs"},
    "review": {"label": "work through misses", "where": TUTOR, "many": "Sessions on misses"},
    "quiz": {"label": "quick recall quiz", "where": TUTOR, "many": "Recall quizzes"},
    "rework": {"label": "rework a weak module", "where": TUTOR, "many": "Rework sessions"},
    "exam_review": {"label": "exam review", "where": TUTOR, "many": "Exam reviews"},
    "weak": {"label": "weak-area session", "where": TUTOR, "many": "Weak-area sessions"},
    "final": {"label": "Final light review", "where": TUTOR, "whole": True, "many": "Final reviews"},
}


def label(kind: str, source: dict | None = None) -> str:
    """A task kind as shown in lists: "Becker: MCQs", "Tutor: teach-back"."""
    k = KINDS[kind]
    if k.get("whole"):
        return k["label"]
    own = provider(source) or ("Book" if is_book(source) else "Course")
    return f"{own if k['where'] == COURSE else 'Tutor'}: {k['label']}"


# A module's first pass: its lessons, first attempts at its questions, and the session on what was missed. When
# the last of these is done, every module has been covered once ("all the content"); practice tests, mini exams,
# recall quizzes and the final review come on top.
FIRST_PASS = ("videos", "teachback", "mcq", "tbs", "review", "read", "questions", "scenarios")
QUESTION_SETS = ("mcq", "tbs", "questions")  # what a module's session on misses goes over
# What an item is made of, where the course map says how many it holds: a part of it can then be counted.
MADE_OF = {"videos": "videos", "mcq": "questions", "tbs": "simulations", "read": "pages", "questions": "questions"}


def is_first_pass(t: dict) -> bool:
    return t["kind"] in FIRST_PASS and bool(t.get("module"))


def is_open(t: dict) -> bool:
    """Still to be done: neither done nor left out."""
    return not t["done"] and not t.get("skipped_on")


QUIZ_DELAY_DAYS = 3
AGAIN_DAYS = 2             # an item that was only talked through is offered again after this many days
WEAK_FIRST_ATTEMPT = 0.70  # a finished module below this first-attempt rate gets a rework session
REWORK_TRIGGER = 0.60      # a new module's first attempt below this adds a rework session; a recall quiz comes round again
SPLIT_MIN = 20             # don't schedule a split part shorter than this
SPARE_MIN = 25             # the shortest stretch left in a day that is worth filling
VIDEO_SPEED = 1.25         # how fast the videos are watched, unless a plan says otherwise
PAGE_MIN = 3               # a book chapter's reading time a page, when its course map gives pages but no read_min
QUESTION_MIN = 2           # a written answer to one of a book chapter's own questions
OVERRUN_OK = 10            # a task may run this many minutes past the day's budget instead of moving
LOOK_AHEAD = 40            # how many items past one that has to wait are looked at for something to do meanwhile
DAY_MOST, ONE_DAY_MOST = 720, 960  # the most minutes a day: as the daily time, and set for a single day
YEARS_AHEAD = 5            # how far ahead an exam can be
COPIES = 10                # how many replaced plans are kept
TIMED_ENOUGH = 5           # how many timed items of a kind it takes to say how long they really take
# When the work doesn't fit: the amounts of extra time a day that are tried, to say how much would fit it.
SHORT_STEPS = (5, 10, 15, 20, 30, 45, 60, 90, 120, 180, 240)


# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------


def plan_path(subject_id: str):
    return store.subject_dir(subject_id) / "plan.json"


def load_plan(subject_id: str) -> dict | None:
    return store._read_object(plan_path(subject_id), None)


@store.locked
def save_plan(subject_id: str, plan: dict) -> None:
    store._write(plan_path(subject_id), plan)


def _d(s: str) -> date:
    return date.fromisoformat(s)


def _typed_date(s: str) -> date:
    """A date somebody typed: one that isn't a date is said to be, in words."""
    try:
        return date.fromisoformat((s or "").strip())
    except ValueError:
        raise ValueError(f'"{s}" isn\'t a date. Write it as year-month-day, such as 2027-06-14.') from None


def _fmt_min(m: float) -> str:
    h, r = divmod(int(round(m)), 60)
    return f"{h}h {r:02d}m" if h else f"{r}m"


# ---------------------------------------------------------------------------
# Building the task list from the course map
# ---------------------------------------------------------------------------


class _Tasks:
    def __init__(self, course: dict | None = None):
        self.items: list[dict] = []
        self.ids: set[str] = set()
        self.course = course
        name = platform(course)
        self.platform = name[:1].upper() + name[1:]  # it starts each "where to click" line

    def add(self, kind: str, tid: str, title: str, detail: str, minutes: int, **extra) -> dict:
        base, n = tid, 2
        while tid in self.ids:
            tid, n = f"{base}-{n}", n + 1
        self.ids.add(tid)
        t = {"id": tid, "kind": kind, "title": title, "detail": detail, "minutes": max(5, int(math.ceil(minutes))),
             "done_min": 0, "done": False, "done_on": None, "result": None, "note": "", **extra}
        self.items.append(t)
        return t


def _items(n: int | None) -> dict:
    return {"items": int(n)} if n else {}


def holds(t: dict) -> int | None:
    """How many questions, videos, simulations or pages an item is made of, where the course map says so."""
    return t.get("counts") or t.get("items")


def minutes_today(plan: dict, task_id: str) -> int:
    """How many minutes of an item are still planned for today."""
    return sum(e["minutes"] for e in plan["schedule"].get(plan["packed_on"], []) if e["task"] == task_id)


def for_today(t: dict, count: int, minutes: int) -> tuple[int, int]:
    """The first and the last of an item's `count` questions, videos or simulations that today's minutes stand for."""
    first = min(count, math.floor(count * t["done_min"] / t["minutes"] + 1e-9) + 1)
    last = max(first, min(count, math.ceil(count * (t["done_min"] + minutes) / t["minutes"] - 1e-9)))
    if minutes < remaining(t) and last >= count:
        last = max(first, count - 1)  # more is planned for another day, so today can't take in the last one
    return first, last


def share(t: dict, minutes: int) -> str:
    """Today's part of an item in the course platform, as the page has it: "questions 21 to 40 of 60". Empty when that is
    all of them, or when the map doesn't say how many there are."""
    count = holds(t)
    if not count or t["kind"] not in ("videos", "mcq", "tbs") or not t["done_min"] and minutes >= remaining(t):
        return ""
    first, last = for_today(t, count, minutes)
    what = MADE_OF[t["kind"]]
    return f"{what} {first} to {last} of {count}" if first < last else f"{what[:-1]} {first} of {count}"


def _module_tasks(T: _Tasks, unit: dict, m: dict, speed: float) -> None:
    code, name = m["code"], called(m)
    title = m["title"].strip() or code
    where = f"{T.platform} → {unit['code']} → {called({**m, 'code': short_code(code)})}"
    done = m.get("done") or {}
    if m.get("video_min") and not done.get("videos"):
        mins = m["video_min"] / speed * 1.1
        count = f"{m['videos']} videos, " if m.get("videos") else ""
        T.add("videos", f"{code}-videos", f"Watch {name} videos",
              f"{where} → Concept Videos ({count}{_fmt_min(m['video_min'])} at 1×). Watch at "
              f"{speed:g}× with the textbook section open. After each video, write the rule and one example in your "
              "own words. Don't start the MCQs yet.", mins, module=code, unit=unit["code"], **_items(m.get("videos")))
    T.add("teachback", f"{code}-teachback", f"Teach back {name}",
          f"Voice session with the tutor (about 15 minutes): explain the main ideas of {title} in your own words and "
          "work one small example. Gaps show up here, before they cost you MCQs.", 15, module=code, unit=unit["code"])
    if m.get("mcqs") and not done.get("mcqs"):
        T.add("mcq", f"{code}-mcq", f"{name} MCQs, first attempt",
              f"{where} → MCQs (all {m['mcqs']}). Exam conditions: no notes, commit to every answer, and don't retry "
              "misses yet. Afterwards tell the tutor your first-attempt score (e.g. 18 of 25) and the IDs of the "
              "questions you missed.", m.get("mcq_min") or m["mcqs"] * 1.8, module=code, unit=unit["code"],
              counts=m["mcqs"])
    if m.get("tbss") and not done.get("tbss"):
        T.add("tbs", f"{code}-tbs", f"{name} TBSs",
              f"{where} → TBSs ({m['tbss']}). Attempt each fully before checking anything. Note your score and which ones "
              "lost points.", m.get("tbs_min") or m["tbss"] * 15, module=code, unit=unit["code"], **_items(m["tbss"]))
    after = f"{code}-teachback"
    if m.get("mcqs") or m.get("tbss"):
        after = T.add("review", f"{code}-review", f"Work through {name} misses",
                      "Voice session with the tutor (about 25 minutes): give the IDs of the MCQs and TBSs you missed and "
                      f"rework them together until you can do each alone. Then redo only those misses in {platform(T.course)}, "
                      "working every one fully (no quick re-clicking).", 25, module=code, unit=unit["code"])["id"]
    T.add("quiz", f"{code}-quiz", f"Recall quiz: {name}",
          f"Short voice quiz (about 10 minutes) on {title}, a few days after you finished it, to lock it in.", 10,
          module=code, unit=unit["code"], after=after, delay_days=QUIZ_DELAY_DAYS, drip=2)


def _unit_end(T: _Tasks, unit: dict) -> None:
    u = unit["code"]
    T.add("practice", f"{u}-practice", f"{u} practice test",
          f"{T.platform} → Practice Tests → Create new test: unit {u}, MCQs, about 30 questions, exam mode. First "
          "attempt only. Tell the tutor your score and the missed IDs.", 45, unit=u)
    T.add("review", f"{u}-practice-review", f"Work through {u} practice test misses",
          "Voice session with the tutor (about 30 minutes) on the practice test misses, grouped by module.", 30,
          unit=u)
    T.add("flashcards", f"{u}-flashcards", f"{u} flashcards",
          f"{T.platform} → {u} → Flashcards (about 20 minutes). Mark every card you hesitate on.", 20, unit=u)


def _section_ref(title: str) -> str:
    """How to point at a section: its number when it has one ("4.3 Slope angle" -> "4.3"), else its title."""
    m = re.match(r"\d+(?:\.\d+)*(?=\s)", title.strip())
    return m.group(0) if m else f'"{title.strip()}"'


def _book_module_tasks(T: _Tasks, unit: dict, m: dict) -> None:
    """A chapter of a book course: read it, teach it back, answer its own questions alone, work through the
    misses and its scenarios with the tutor, and a recall quiz a few days later."""
    code, name, u = m["code"], called(m), unit["code"]
    title = m["title"].strip() or code
    done = m.get("done") or {}
    secs = m.get("sections") or []
    n, k = m.get("questions") or 0, m.get("scenarios") or 0
    if (m.get("read_min") or m.get("pages")) and not done.get("read"):
        pages = f" ({m['pages']} pages)" if m.get("pages") else ""
        span = f", sections {_section_ref(secs[0])} to {_section_ref(secs[-1])}" if len(secs) > 1 else ""
        T.add("read", f"{code}-read", f"Read {name}",
              f"{T.platform}, {name}{pages}{span}. Read every section in order"
              + ("; leave the chapter's questions for later" if n else "") + ". After each section, say its main "
              "point to yourself in a sentence or two.", m.get("read_min") or m["pages"] * PAGE_MIN, module=code,
              unit=u, **_items(m.get("pages")))
    T.add("teachback", f"{code}-teachback", f"Teach back {name}",
          f"Voice session with the tutor (about 15 minutes): explain the main ideas of {title} in your own words and "
          "work one small example. Gaps show up here" + (", before the chapter's questions" if n else "") + ".", 15,
          module=code, unit=u)
    if n and not done.get("questions"):
        T.add("questions", f"{code}-questions", f"{name} questions, first attempt",
              f"{T.platform}, end of {code}: answer all {n} of the chapter's own questions in writing, on your own, "
              "before you look at its answers. Then mark them, and tell the tutor how many you got right and the "
              "numbers of the ones you missed.", m.get("questions_min") or n * QUESTION_MIN, module=code, unit=u,
              counts=n)
    after = f"{code}-teachback"
    if n or k:
        sc = f"{k} scenario{'s' if k != 1 else ''}, talked through as real decisions (what you would do, and why)"
        if n and k:
            what, which = f"the questions you missed, then the chapter's {sc}", "misses and scenarios"
        elif k:  # a book with no questions of its own: the tutor sets the scenarios from the chapter
            what, which = f"{sc}, set by the tutor from the chapter and its examples", "scenarios"
        else:
            what, which = "the questions you missed, reworked until you can answer each alone", "misses"
        minutes = min(45, 15 + 5 * k) if k else 20
        after = T.add("scenarios", f"{code}-review", f"Work through {name} {which}",
                      f"Voice session with the tutor (about {minutes} minutes): {what}.", minutes, module=code,
                      unit=u)["id"]
    T.add("quiz", f"{code}-quiz", f"Recall quiz: {name}",
          f"Short voice quiz (about 10 minutes) on {title}, a few days after you finished it, to lock it in.", 10,
          module=code, unit=u, after=after, delay_days=QUIZ_DELAY_DAYS, drip=2)


def _book_unit_end(T: _Tasks, unit: dict) -> None:
    """After a part of a book: one tutor session across its chapters, where a course has a practice test."""
    mods = unit["modules"]
    span = f"{mods[0]['code']} to {mods[-1]['code']}" if len(mods) > 1 else mods[0]["code"]
    title = unit["title"].strip()
    T.add("unit_review", f"{unit['code']}-review", f"Review {unit['code']}" + (f": {title}" if title else ""),
          f"Voice session with the tutor (about 30 minutes): mixed questions across {span}, weakest topics first, "
          "and one longer scenario that draws on several chapters at once.", 30, unit=unit["code"])


def _rework(T: _Tasks, unit: dict, m: dict, after: str) -> None:
    fa = m.get("first_attempt") or {}
    rate = first_attempt_rate(m)
    evidence = (f": your first attempt in {platform(T.course)} was {fa['correct']} of {fa['total']} ({rate:.0%})"
                if rate is not None else "")
    T.add("rework", f"{m['code']}-rework", f"Rework {called(m)}",
          f"Voice session with the tutor (about 25 minutes){evidence}. The tutor gives you fresh problems from "
          "your textbook until you solve them alone.", 25, module=m["code"], unit=unit["code"], after=after,
          delay_days=1, drip=1)


def _exam(T: _Tasks, ex: dict, pin: str | None = None) -> dict:
    title, covers = ex["title"].strip() or ex["code"], f" ({'–'.join(ex['covers'])})" if ex.get("covers") else ""
    T.add("exam", ex["code"], f"{title}{covers}",
          f"{T.platform} → {title}{covers}. One sitting, timed, no notes, phone away: exactly like exam day.",
          ex["minutes"], **({"pin": pin} if pin else {}))
    review_min = 120 if ex["minutes"] >= 180 else 45
    return T.add("exam_review", f"{ex['code']}-review", f"Review {title}",
                 f"Voice session with the tutor (about {_fmt_min(review_min)}): go through every miss, grouped by "
                 "topic; the weakest topics become your next weak-area sessions.", review_min,
                 **({"pin": pin + "_review"} if pin else {}))


def build_tasks(course: dict, speed: float, questions_first: bool = False) -> list[dict]:
    T = _Tasks(course)
    units = course["units"]
    exams = {e["code"]: e for e in course.get("exams", [])}
    after_unit = {}
    for e in course.get("exams", []):
        if e.get("after") and not is_simulated(e):  # a simulated exam goes near the exam date, once
            after_unit.setdefault(e["after"], []).append(e)

    book = is_book(course)
    examined: set[str] = set()  # units an exam has covered already: for a later one they aren't tested and reworked again
    for unit in units:
        new = [m for m in unit["modules"] if m.get("state", "new") != "done"]
        for m in new:
            if book:
                _book_module_tasks(T, unit, m)
            else:
                _module_tasks(T, unit, m, speed)
        if new:
            (_book_unit_end if book else _unit_end)(T, unit)
        # Finished modules with a weak first attempt get rework sessions before the unit's mini exam.
        for e in after_unit.get(unit["code"], []):
            covered = [u for u in units if u["code"] in e.get("covers", []) and u["code"] not in examined]
            examined.update(u["code"] for u in covered)
            weak = [(first_attempt_rate(m), u, m) for u in covered for m in u["modules"]
                    if m.get("state") == "done" and first_attempt_rate(m) is not None
                    and first_attempt_rate(m) < WEAK_FIRST_ATTEMPT]
            for u in covered:
                if not book and not any(m.get("state", "new") != "done" for m in u["modules"]):
                    # A fully finished unit still gets an honest first-attempt practice test.
                    T.add("practice", f"{u['code']}-practice", f"{u['code']} practice test",
                          f"{T.platform} → Practice Tests → Create new test: unit {u['code']}, MCQs, about 30 questions, "
                          "exam mode. First attempt only. Tell the tutor your score and the missed IDs.", 45,
                          unit=u["code"])
                    T.add("review", f"{u['code']}-practice-review",
                          f"Work through {u['code']} practice test misses",
                          "Voice session with the tutor (about 30 minutes) on the practice test misses.", 30,
                          unit=u["code"])
            exam_review = _exam(T, e)
            # Then one rework session a day for each weak finished module, weakest first.
            for _, u, m in sorted(weak, key=lambda x: x[0]):
                _rework(T, u, m, after=exam_review["id"])

    sims = [e for e in course.get("exams", []) if is_simulated(e)]
    for i, e in enumerate(sims):
        _exam(T, e, pin=sim_pin(len(sims) - 1 - i))
    for i in range(1, 41):
        T.add("weak", f"weak-{i}", "Weak-area session",
              "Voice session with the tutor (about 30 minutes) on your weakest topic right now: the tutor picks it "
              + ("from your tracker and your scores on the chapters' questions." if book else
                 "from your tracker, practice-test and exam results."), 30, flex=True)
    if not book:  # a book has no exam day to be rested and ready for
        T.add("final", "final-day", "Light review and exam logistics",
              "About an hour: a few quick recall questions on your top weak spots, then stop. Confirm the test centre, "
              "ID and travel time, and sleep early.", 60, pin="last_day")
    if questions_first:
        _order_steps(T.items, True)
    return T.items


# A module is talked through before its questions. With "questions_first" on the plan the teach-back comes after them instead,
# when what was missed shows what there is to talk through, and before the session on the misses. What the items say in the
# one order, and in the other:
_ORDER_SAID = (
    ("Don't start the MCQs yet.", "The questions come next."),
    ("Gaps show up here, before they cost you MCQs.",
     "Start from anything you missed in the questions: that is where the gaps are."),
    ("Gaps show up here, before the chapter's questions.",
     "Start from anything you missed in the chapter's questions: that is where the gaps are."))


def _order_steps(tasks: list[dict], questions_first: bool) -> None:
    """Put each module's teach-back before its questions, or after them. What is done stays where it is, as it is."""
    live = [t for t in tasks if t.get("module") and not t.get("gone")]
    sets: dict[str, list[dict]] = {}
    for t in live:
        if t["kind"] in QUESTION_SETS:
            sets.setdefault(t["module"], []).append(t)
    for t in live:
        if t["done"] or t["module"] not in sets:
            continue
        for usual, other in _ORDER_SAID:
            t["detail"] = t["detail"].replace(usual, other) if questions_first else t["detail"].replace(other, usual)
        if t["kind"] == "teachback":
            tasks.remove(t)
            its = sets[t["module"]]
            tasks.insert(tasks.index(its[-1]) + 1 if questions_first else tasks.index(its[0]), t)


# ---------------------------------------------------------------------------
# Packing tasks into days
# ---------------------------------------------------------------------------


def budget(plan: dict, day: date) -> int:
    o = plan.get("overrides", {}).get(day.isoformat())
    if o is not None:
        return int(o)
    return plan["weekend_min"] if day.weekday() >= 5 else plan["weekday_min"]


SIM_EXAM_MIN = 240  # a simulated exam is sat in one go, so it wants a day with this much time


def is_sitting(t: dict) -> bool:
    """A full simulated exam: hours in one go, so never two on a day."""
    return t["kind"] == "exam" and (bool(t.get("pin")) or t["minutes"] >= 180)


def _long_day_on_or_before(plan: dict, d: date) -> date:
    """The nearest of the last seven study days up to d with room for a simulated exam. If none of them is long
    enough, the roomiest (the latest, on a tie): the exam stays near its date rather than sliding back to the
    start of the plan."""
    start = _d(plan["start"])
    week: list[date] = []
    day = d
    while day >= start and len(week) < 7:
        if budget(plan, day) > 0:
            week.append(day)
        day -= timedelta(days=1)
    if not week:
        return d  # before the plan starts, or nothing but days off: placing it is left to _Layout
    long = [x for x in week if budget(plan, x) >= SIM_EXAM_MIN]
    return max(long or week, key=lambda x: (0 if long else budget(plan, x), x))


def sim_pin(weeks: int) -> str:
    """What the date of a simulated exam is called, by how many weeks it comes before the last one."""
    return "last_sim" if weeks == 0 else "first_sim" if weeks == 1 else f"sim_{weeks}"


def _pin_dates(plan: dict) -> dict[str, date]:
    """Fixed dates: the last simulated exam about five days out (on a long day), one a week before that for each of
    the others, and a light final day before the exam."""
    exam = _d(plan["exam_date"])
    dates = {"last_day": exam - timedelta(days=1)}
    pins = {t["pin"] for t in plan["tasks"] if t.get("pin")}
    day, weeks = exam - timedelta(days=5), 0
    while weeks < 2 or sim_pin(weeks) in pins:
        dates[sim_pin(weeks)] = day = _long_day_on_or_before(plan, day)
        day, weeks = day - timedelta(days=7), weeks + 1
    return dates


def remaining(t: dict) -> int:
    return max(0, t["minutes"] - t["done_min"])


def logged_today(plan: dict, day: date) -> int:
    return sum(e["minutes"] for e in plan.get("log", []) if e["date"] == day.isoformat())


def _follows(t: dict, w: dict) -> bool:
    """Whether an item has to wait for another one that comes before it in the plan: a module's steps go in order,
    what ends a unit comes after the unit's modules, and an exam after everything before it."""
    if t["kind"] == "exam":
        return True
    if t["kind"] == "exam_review":
        return t["id"] == f"{w['id']}-review"
    if t.get("module"):
        return t["module"] == w.get("module")
    return t.get("unit") == w.get("unit")


class _Layout:
    """The open items laid out over the days from today on, and what is left over. Changes nothing in the plan.

    Items go in the plan's order. One that can't be split waits for a day that is long enough; if none of the next
    seven is, it gets the roomiest of them to itself. While it waits, items that don't depend on it go ahead."""

    def __init__(self, plan: dict, today: date, extra: int = 0, close: bool = False, own: bool = False):
        """extra: minutes added to every study day, to see what more time would do. A day off stays off, and a day whose
        time was set for it alone keeps that, unless own says otherwise.
        close: go on with the next module when a day has no room for the next item of this one, rather than fill the
        day with an optional session."""
        self.plan, self.today, self.extra, self.close, self.own = plan, today, extra, close, own
        self.tasks = {t["id"]: t for t in plan["tasks"]}
        self.last = _d(plan["exam_date"]) - timedelta(days=1)
        # The day before an exam holds its light review and nothing else (a book has no exam to be rested for).
        self.light = None if is_book(plan) else self.last
        self.final = self.last if self.light is None else self.last - timedelta(days=1)
        open_ = [t for t in plan["tasks"] if is_open(t)]
        self.rem = {t["id"]: max(1, remaining(t)) for t in open_}
        log = [e for e in plan.get("log", []) if e["date"] == today.isoformat()]
        # An item the learner has done today's part of waits for tomorrow, even if time is left over ("more": they did
        # less of it than today's plan held, so the rest of that is still for today). Not if today has more time by now.
        time = budget(plan, today)
        self.rested = {e["task"] for e in log if not e.get("more") and time <= e.get("day_min", time)}
        self.flex = [t for t in open_ if t.get("flex") and t["id"] not in self.rested]
        # Short items (recall quizzes, reworks, what was only talked through) open the day, a few at a time, once
        # what they follow is done.
        self.short = sorted((t for t in open_ if (t.get("drip") or t.get("covered_on")) and not t.get("flex")),
                            key=lambda t: (not t.get("covered_on"), t["kind"] != "quiz"))
        self.queue = [t for t in open_ if not (t.get("flex") or t.get("drip") or t.get("covered_on") or t.get("pin"))]
        self.main = [t["id"] for t in open_ if not (t.get("flex") or t.get("drip") or t.get("pin"))]
        self.sat_today = any(is_sitting(self.tasks[e["task"]]) for e in log if e["task"] in self.tasks)
        # Left out of a day: its weak-area sessions, so that the next one doesn't take the place of the one left out.
        self.no_flex = {t["skipped_for"] for t in plan["tasks"] if t.get("skipped_for") and t.get("skipped_on")}
        self.on: dict[str, date] = {}     # the last day each item is planned on
        self.alone: dict[date, dict] = {}  # days that belong to one item, longer than any day near it
        self.booked: set[str] = set()      # and those items
        self.over: list[dict] = []        # items that take more than their day has
        self.why: dict[str, str] = {}     # for an item with a date of its own that gets no day: the reason
        self.schedule: dict[str, list] = {}
        self.pins = self._place_pins([t for t in open_ if t.get("pin") and not t.get("covered_on")])

    def run(self) -> dict:
        self.day = self.today
        while self.day <= self.last:
            self.entries: list[dict] = []
            self.cap = self._free(self.day)
            for t in self.pins.get(self.day, []):
                self._put(t, self.rem[t["id"]])
            if self.day != self.light and self.cap > 0:
                if self.day in self.alone:
                    self._give_day(self.alone[self.day])
                else:
                    self._short_items()
                    self._main_items()
                    while self.cap >= SPARE_MIN and self.flex and self.day.isoformat() not in self.no_flex:
                        t = self.flex.pop(0)  # what the day's own work can't use goes to weak areas
                        self._put(t, self.rem[t["id"]])
            if self.entries:
                self.schedule[self.day.isoformat()] = self.entries
            self.day += timedelta(days=1)
        self._squeeze_in()
        return self._result()

    def room(self, day: date) -> int:
        """A day's study time."""
        base = budget(self.plan, day)
        fixed = not base or not self.own and day.isoformat() in self.plan.get("overrides", {})
        return base if fixed else base + self.extra

    def _free(self, day: date) -> int:
        """What is left of it: today, what has been done comes off."""
        return self.room(day) - (logged_today(self.plan, day) if day == self.today else 0)

    def _put(self, t: dict, minutes: int) -> None:
        self.entries.append({"task": t["id"], "minutes": minutes})
        self.rem[t["id"]] -= minutes
        self.cap -= minutes
        self.on[t["id"]] = self.day
        if minutes > self.room(self.day) + OVERRUN_OK and t.get("pin") != "last_day":
            self.over.append({"task": t["id"], "date": self.day.isoformat(), "minutes": minutes,
                              "day_min": self.room(self.day)})

    def _roomiest(self, days: list[date], need: int) -> date | None:
        """The first day with room for something, or else the roomiest of the first seven."""
        fits = next((d for d in days if self._free(d) + OVERRUN_OK >= need), None)
        return fits or max(days[:7], key=lambda d: (self._free(d), -d.toordinal()), default=None)

    def _place_pins(self, pinned: list[dict]) -> dict[date, list[dict]]:
        """The items with dates of their own: the simulated exams (in order, never two on a day, the last one first in
        line for one), the review of each soon after it, and the light last day. One whose date has passed gets the
        next day that is free for it; one that gets none is reported with the reason."""
        placed: dict[date, list[dict]] = {}
        given: dict[str, date] = {}
        by_pin = {t["pin"]: t for t in pinned}
        dates = _pin_dates(self.plan)
        sims = [by_pin[pin] for pin in dates if pin in by_pin and pin != "last_day"]  # the last one first
        study = [d for d in (self.today + timedelta(days=i) for i in range((self.final - self.today).days + 1))
                 if self.room(d) > 0]
        free = [d for d in study if not (self.sat_today and d == self.today)]
        till = goal(self.plan)

        def give(t: dict, day: date | None, why: str) -> None:
            if day is None:
                self.why[t["id"]] = why
            else:
                placed.setdefault(day, []).append(t)
                given[t["id"]] = day

        days, why = free, f"no free day left before {till}"
        for i, t in enumerate(sims):
            day, need, before = dates[t["pin"]], self.rem[t["id"]], len(sims) - 1 - i
            # With time for all of them, those before it keep a day each.
            open_to = days[before:] if len(days) >= before + 2 else days
            if day not in open_to:
                day = self._roomiest(open_to, need)
            elif self._free(day) + OVERRUN_OK < need:
                # No day before it is long enough. One after it may be, if that leaves time to go over it.
                both = need + self.rem.get(f"{t['id']}-review", 0)
                day = next((d for d in open_to if d > day and self._free(d) + OVERRUN_OK >= (
                    need if d < study[-1] else both)), day)
            give(t, day, why)
            days, why = [d for d in days if day and d < day], f"no free day left before {short_title(t)}"
        for review in (t for pin, t in by_pin.items() if pin.endswith("_review")):
            exam = self.tasks.get(review["id"].removesuffix("-review")) or {"id": "", "done": False}
            if exam["id"] in self.why:
                give(review, None, f"follows {short_title(exam)}, which doesn't fit")
                continue
            since = given.get(exam["id"]) or (_d(exam["done_on"]) if exam.get("done_on") else
                                              dates.get(review["pin"].removesuffix("_review"), self.today))
            days = [d for d in study if d > since][:3]
            need = self.rem[review["id"]]
            busy = {d: sum(self.rem[t["id"]] for t in placed.get(d, [])) for d in [*days, since]}
            # On one of the next days if it fits there; else on the day itself, if that is long enough for both.
            day = next((d for d in [*days, *([since] if since in study else [])]
                        if self._free(d) - busy[d] + OVERRUN_OK >= need), None) or self._roomiest(
                [d for d in days if not busy[d]], need)
            give(review, day, f"no study day left after {short_title(exam) if exam['id'] else 'the exam it goes over'}")
        light = by_pin.get("last_day")
        if light:
            day = self.light if self.light and self.room(self.light) > 0 else study[-1] if study else None
            give(light, day, f"the day before {till} is a day off")
        return placed

    def _due(self, t: dict) -> tuple[date, date] | None:
        """For a short item: the day what it follows is done (or it was talked through itself), and the day it is due, so
        long after that. None as long as what it follows has no day."""
        after = self.tasks.get(t.get("after") or "")
        wait = timedelta(days=t.get("delay_days", 0))
        if t.get("covered_on"):
            since = _d(t["covered_on"])
            due = since + timedelta(days=AGAIN_DAYS)
            if t["kind"] == "teachback" and self.plan.get("questions_first"):  # it starts from what they miss in these
                sets = [q["id"] for q in self.tasks.values() if q["id"] in self.rem and q["kind"] in QUESTION_SETS
                        and q.get("module") == t["module"] and not q.get("covered_on")]
                if any(self.rem[q] > 0 for q in sets):
                    return None
                since = max([since, *(self.on[q] for q in sets)])
            return since, max(since, due)
        elif after is None or after.get("skipped_on") or after["done"] and not after["done_on"]:
            return self.today - timedelta(days=1), self.today
        elif after["done"]:
            since = _d(after["done_on"])
        elif self.rem[after["id"]] <= 0:
            since = self.on[after["id"]]
        else:
            return None
        return since, since + wait

    def _ready(self, t: dict) -> bool:
        since, due = self._due(t) or (date.max, date.max)
        # So close to the end that it would never be due, the next day is better than never.
        return self.day >= due or due > self.final and self.day > since

    def _short_items(self) -> None:
        # The next item that can't be split keeps the time it needs today: else a quiz or two a day could put it off.
        head = next(iter(self.queue), None)
        keep = 0
        if head and not KINDS[head["kind"]].get("split") and not self._done_for_today(head):
            need = max(0, self.rem[head["id"]] - OVERRUN_OK)
            keep = need if need <= self.cap else 0
        used: dict[str, int] = {}
        for t in self.short:
            need = self.rem[t["id"]]
            if need <= 0 or used.get(t["kind"], 0) >= t.get("drip", 1) or not self._ready(t) or self._done_for_today(t):
                continue
            if is_sitting(t) and self._sat():
                continue
            if need <= self.cap - keep or not self.entries and not keep and need <= self.cap + OVERRUN_OK:
                self._put(t, need)
                used[t["kind"]] = used.get(t["kind"], 0) + 1
            elif need > self.room(self.day) + OVERRUN_OK and self._own_day(t):
                return

    def _squeeze_in(self) -> None:
        """A short item that found no day (only so many go on one, and not too soon after what they follow) takes time that
        is left over, or that of an optional session, as late as there is any."""
        optional = {t["id"] for t in self.plan["tasks"] if t.get("flex")}
        for t in self.short:
            need, due = self.rem[t["id"]], self._due(t)
            if need <= 0 or not due or is_sitting(t):
                continue
            day = self.final
            while day > due[0] and day >= self.today:
                entries = self.schedule.get(day.isoformat(), [])
                left = self._free(day) - sum(e["minutes"] for e in entries)
                spare = [e for e in entries if e["task"] in optional]
                if self.room(day) > 0 and day not in self.alone and left + sum(e["minutes"] for e in spare) >= need \
                        and not (day == self.today and t["id"] in self.rested):
                    while left < need:
                        left += spare[-1]["minutes"]
                        entries.remove(spare.pop())
                    self.schedule[day.isoformat()] = [{"task": t["id"], "minutes": need}, *entries]
                    self.rem[t["id"]], self.on[t["id"]] = 0, day
                    break
                day -= timedelta(days=1)

    def _main_items(self) -> None:
        """The course's own items, in order. What can't be done today keeps back what depends on it; if a good part of
        the day would be left empty, items that don't go ahead."""
        waiting: list[dict] = []
        i = 0
        while i < len(self.queue) and self.cap > 0 and (not waiting or self.cap >= SPARE_MIN and i < LOOK_AHEAD):
            t, need = self.queue[i], self.rem[self.queue[i]["id"]]
            if t["id"] in self.booked or any(_follows(t, w) for w in waiting) or is_sitting(t) and self._sat():
                waiting.append(t)
                i += 1
                continue
            if self._done_for_today(t):
                return
            if need <= self.cap + OVERRUN_OK:
                self._put(t, need)
                self.queue.pop(i)
                continue
            if KINDS[t["kind"]].get("split"):
                part = self._part(need)
                if part:
                    self._put(t, part)
                return
            too_long = need > self.room(self.day) + OVERRUN_OK
            if too_long and self._own_day(t):
                return
            if t.get("module") and not too_long and not self.close:
                return  # it goes first thing on the next day: no need to start another module meanwhile
            waiting.append(t)
            i += 1

    def _done_for_today(self, t: dict) -> bool:
        return self.day == self.today and t["id"] in self.rested

    def _sat(self) -> bool:
        """Whether the day has a simulated exam already."""
        return self.day == self.today and self.sat_today or any(is_sitting(self.tasks[e["task"]]) for e in self.entries)

    def _part(self, need: int) -> int:
        """How much of a long item to do today (0: not worth starting). No part is shorter than SPLIT_MIN, or than the
        day, if that is shorter still."""
        least = min(SPLIT_MIN, self.room(self.day))
        if self.cap < least:
            return 0
        if need - self.cap >= least:
            return self.cap
        # A little too long for the day, and filling the day would leave a part too short to plan (132 minutes into a
        # 120-minute day leaves 12). Stop a short part's worth early instead; otherwise the item fits no day of this
        # length and waits, day after day, for a longer one.
        return need - least if need - least >= least else 0

    def _own_day(self, t: dict) -> bool:
        """Find a day for an item that is longer than a day like this one and can't be split. True if it has just been
        given today."""
        need = self.rem[t["id"]]
        week = [d for d in (self.day + timedelta(days=i) for i in range(7))
                if d <= self.final and self.room(d) > 0 and d not in self.alone and d not in self.pins]
        if t["id"] in self.booked or any(self.room(d) + OVERRUN_OK >= need for d in week):
            return False  # it has its day, or can wait for one that is long enough
        untouched = [d for d in week if d != self.day or not self.entries and self._free(d) == self.room(d)]
        best = max(untouched, key=lambda d: (self.room(d), -d.toordinal()), default=None)
        if best is None:
            return False
        self.alone[best] = t
        self.booked.add(t["id"])
        if best != self.day:
            return False
        self._give_day(t)
        return True

    def _give_day(self, t: dict) -> None:
        """An item longer than its day has it to itself."""
        self._put(t, self.rem[t["id"]])
        self.queue = [x for x in self.queue if x is not t]
        self.cap = 0

    def _result(self) -> dict:
        left = [t for t in self.plan["tasks"] if self.rem.get(t["id"], 0) > 0 and not t.get("flex")]
        ids = {t["id"] for t in left}
        overflow = []
        for t in left:
            before = self.tasks.get(t.get("after") or t["id"].removesuffix("-review"))
            why = self.why.get(t["id"])
            if not why and before and before["id"] != t["id"] and before["id"] in ids:
                why = f"follows {short_title(before)}, which doesn't fit"
            overflow.append({"task": t["id"], "minutes": self.rem[t["id"]],
                             "why": why or f"no time left before {goal(self.plan)}"})
        first_pass = [t["id"] for t in self.plan["tasks"] if is_open(t) and is_first_pass(t)]
        content = [self.on[i] for i in first_pass if i in self.on]
        main = [self.on[i] for i in self.main if i in self.on]
        return {"schedule": self.schedule,
                "overflow_min": sum(self.rem[t["id"]] for t in left),
                "overflow_tasks": [t["id"] for t in left],
                "overflow": overflow,
                "long_items": self.over,
                # The last day of the course's own items; None if they don't all fit. (With none left, today.)
                "main_finish": None if ids & set(self.main) or self.last < self.today else
                max(main, default=self.today).isoformat(),
                # The same for every module's first pass alone; None too when there is none left to do.
                "content_finish": None if ids & set(first_pass) or not content else max(content).isoformat()}


def _lay_out(plan: dict, today: date, extra: int = 0, own: bool = False) -> dict:
    out = _Layout(plan, today, extra, own=own).run()
    if out["overflow_min"]:  # modules that overlap a little are better than work left over beside optional sessions
        closer = _Layout(plan, today, extra, close=True, own=own).run()
        if closer["overflow_min"] < out["overflow_min"]:
            return closer
    return out


LAID_OUT = ("schedule", "overflow", "long_items", "main_finish", "content_finish", "short_per_day", "short_own")


def pack(plan: dict, today: date) -> None:
    """Lay the open tasks out over the days from today, and note what doesn't fit and by how much."""
    plan.update(_lay_out(plan, today))
    plan["short_per_day"], plan["short_own"] = _short_per_day(plan, today) if plan["overflow_min"] else (0, False)
    plan["packed_on"] = today.isoformat()
    for e in plan.get("log", []):
        if e["date"] != today.isoformat():
            e.pop("was", None)  # only what was ticked off today can be taken back whole


def _short_per_day(plan: dict, today: date) -> tuple[int, bool]:
    """When the planned work doesn't fit: about how many more minutes a day would fit all of it (0 if no
    amount up to four hours a day would), and whether the days with a time of their own need them too: they are
    left as they were set as long as more on the others is enough.

    What falls off the end of a full plan is whole items, so its size says little about how much time is
    missing: a plan five minutes short loses a 75-minute exam and the review after it. This is the figure
    that says how far behind the plan is. Packing is lumpy (a little more time can fit where a little more
    than that doesn't), so the answer is the smallest step from which every larger step fits too.
    """
    for own in (False, True):
        enough = 0
        for extra in reversed(SHORT_STEPS):
            if _lay_out(plan, today, extra, own)["overflow_min"]:
                break
            enough = extra
        if enough:
            return enough, own
    return 0, False


# ---------------------------------------------------------------------------
# Building and settings
# ---------------------------------------------------------------------------


def _check_times(weekday: int | None = None, weekend: int | None = None, day: int | None = None) -> None:
    for name, v in (("weekday", weekday), ("weekend", weekend)):
        if v is not None and not 0 <= int(v) <= DAY_MOST:
            raise ValueError(f"The {name} time must be between 0 and {DAY_MOST // 60} hours ({DAY_MOST} minutes) a day.")
    if day is not None and not 0 <= int(day) <= ONE_DAY_MOST:
        raise ValueError(f"A single day's time must be between 0 and {ONE_DAY_MOST // 60} hours ({ONE_DAY_MOST} minutes).")


def _check_goal(typed: str, today: date, book: bool) -> date:
    """The exam date somebody typed (for a book, the date to finish it by), if a plan can run up to it."""
    what = "The finish date" if book else "The exam date"
    exam = _typed_date(typed)
    if exam <= today:
        raise ValueError(f"{what} must be in the future.")
    if (exam - today).days > YEARS_AHEAD * 366:
        raise ValueError(f"{what} can be at most {YEARS_AHEAD} years ahead. Check the year.")
    return exam


@store.locked
def build(subject_id: str, exam_date: str, weekday_min: int, weekend_min: int, today: date | None = None,
          today_min: int | None = None, video_speed: float = VIDEO_SPEED, questions_first: bool = False) -> dict:
    """A new plan from the course map. One there already is kept as a copy (see plan_copies)."""
    text = course_text(subject_id)
    course = load_course(subject_id, text)
    if not course:
        raise ValueError("This subject has no course map (course.json) to plan from.")
    today = today or study_date()
    exam = _check_goal(exam_date, today, is_book(course))
    _check_times(weekday_min, weekend_min, today_min)
    if not 0.5 <= video_speed <= 4:
        raise ValueError("The video speed must be between 0.5 and 4 times normal.")
    plan = {
        "version": 1,
        # A book's plan runs up to the date the learner wants to have finished it by, kept as its "exam_date".
        **({"kind": "book"} if is_book(course) else {}),
        "course": f"{provider(course)} {course.get('version', '')}".strip(),
        "provider": provider(course),
        "map": map_version(text),  # which state of the course map it was built from
        "exam_date": exam.isoformat(),
        "start": today.isoformat(),
        "weekday_min": int(weekday_min),
        "weekend_min": int(weekend_min),
        "video_speed": video_speed,
        "questions_first": questions_first,
        "overrides": {today.isoformat(): int(today_min)} if today_min is not None else {},
        "tasks": build_tasks(course, video_speed, questions_first),
        "log": [],
    }
    pack(plan, today)
    keep_copy(subject_id, "building the plan again")
    save_plan(subject_id, plan)
    return plan


@store.locked
def current(subject_id: str, today: date | None = None) -> dict | None:
    """The plan, re-packed if a new day has started since it was last packed."""
    plan = load_plan(subject_id)
    if not plan:
        return None
    if bring_up_to(plan, subject_id, today or study_date()):
        save_plan(subject_id, plan)
    return plan


def bring_up_to(plan: dict, subject_id: str, today: date) -> bool:
    """Lay a plan that was read out again, in memory only, if a new day has started since that was last done. Returns whether
    it was. (Who may only read, like link.py, uses this by itself.)"""
    older = any(k not in plan for k in ("provider", *LAID_OUT))  # from before one of these was kept with a plan
    if older:
        _from_map(plan, subject_id)
    if not older and plan.get("packed_on") == today.isoformat():
        return False
    pack(plan, today)
    return True


def _from_map(plan: dict, subject_id: str) -> None:
    """Give an older plan what wasn't kept with a plan then: the platform's name, and how many videos, simulations or
    pages its items hold."""
    try:
        course = load_course(subject_id)
    except store.DamagedFile:
        course = None
    plan.setdefault("provider", provider(course))
    held = {t["id"]: t["items"] for t in build_tasks(course, VIDEO_SPEED) if t.get("items")} if course else {}
    for t in plan["tasks"]:
        if t["id"] in held:
            t.setdefault("items", held[t["id"]])


def _needed(plan: dict | None) -> dict:
    if not plan:
        raise ValueError("No study plan has been built yet.")
    return plan


def _find(plan: dict, task_id: str) -> dict:
    for t in plan["tasks"]:
        if t["id"] == task_id:
            return t
    raise KeyError(task_id)


@store.locked
def update_settings(subject_id: str, exam_date: str | None = None, weekday_min: int | None = None,
                    weekend_min: int | None = None, day: str | None = None, day_min: int | None = None,
                    questions_first: bool | None = None, today: date | None = None) -> dict:
    plan = _needed(current(subject_id, today))
    today = today or study_date()
    _check_times(weekday_min, weekend_min, day_min)
    if exam_date:
        plan["exam_date"] = _check_goal(exam_date, today, is_book(plan)).isoformat()
    if day:
        d = _typed_date(day)
        if not today <= d < _d(plan["exam_date"]):
            raise ValueError(f"That day isn't between today and {goal(plan)}.")
        day = d.isoformat()
    if weekday_min is not None:
        plan["weekday_min"] = int(weekday_min)
    if weekend_min is not None:
        plan["weekend_min"] = int(weekend_min)
    if day:
        if day_min is None:
            plan.get("overrides", {}).pop(day, None)
        else:
            plan.setdefault("overrides", {})[day] = int(day_min)
    if questions_first is not None:
        plan["questions_first"] = questions_first
        _order_steps(plan["tasks"], questions_first)
        a = plan.get("active") or {}
        if not (a.get("away") or "kept" in a):  # unless they are timing one, the step to do now is the first again
            set_active(plan, None)
    pack(plan, today)
    save_plan(subject_id, plan)
    return plan


@store.locked
def set_days(subject_id: str, start: str, end: str | None, minutes: int | None, weekend_minutes: int | None = None,
             today: date | None = None) -> dict:
    """Give a run of days (start to end, inclusive) their own study time: `minutes` on each, or `weekend_minutes`
    on its Saturdays and Sundays when given. minutes None returns the days to the normal weekday or weekend time.
    Returns {plan, days} with the number of days changed."""
    plan = _needed(current(subject_id, today))
    today = today or study_date()
    first = _typed_date(start)
    last = _typed_date(end) if end else first
    exam = _d(plan["exam_date"])
    if last < first:
        raise ValueError("The last day comes before the first.")
    if first < today or last >= exam:
        raise ValueError(f"The days must run from today ({today.isoformat()}) to the day before {goal(plan)} "
                         f"({(exam - timedelta(days=1)).isoformat()}).")
    _check_times(day=minutes)
    _check_times(day=weekend_minutes)
    overrides = plan.setdefault("overrides", {})
    n = 0
    day = first
    while day <= last:
        m = weekend_minutes if weekend_minutes is not None and day.weekday() >= 5 else minutes
        if m is None:
            overrides.pop(day.isoformat(), None)
        else:
            overrides[day.isoformat()] = int(m)
        n += 1
        day += timedelta(days=1)
    pack(plan, today)
    save_plan(subject_id, plan)
    return {"plan": plan, "days": n}


def holidays(first: date, last: date) -> list[tuple[date, str]]:
    """Common (US) holidays from first to last: days a learner may not study as usual, worth asking about."""
    out = []
    for year in range(first.year, last.year + 1):
        nov1 = date(year, 11, 1)
        thanksgiving = nov1 + timedelta(days=(3 - nov1.weekday()) % 7 + 21)
        for d, name in ((date(year, 1, 1), "New Year's Day"), (date(year, 7, 4), "Independence Day"),
                        (thanksgiving, "Thanksgiving"), (date(year, 12, 24), "Christmas Eve"),
                        (date(year, 12, 25), "Christmas Day"), (date(year, 12, 31), "New Year's Eve")):
            if first <= d <= last:
                out.append((d, name))
    return sorted(out)


# ---------------------------------------------------------------------------
# What became of an item: done, covered or left out
# ---------------------------------------------------------------------------


class OtherDay(ValueError):
    """What was asked to be taken back wasn't done today."""


# What a tick can change on an item: kept with its entry in the log, to be put back by Undo.
_CHANGED = ("done", "done_on", "done_min", "result", "scores", "note", "covered_on")


@store.locked
def complete(subject_id: str, task_id: str, today: date | None = None, **what) -> dict:
    """Record what became of an item (see tick, which says what `what` can hold) and lay the plan out again.
    Returns {task, outcome, added, removed, entry, plan}."""
    plan = _needed(current(subject_id, today))
    today = today or study_date()
    out = tick(plan, task_id, today, **what)
    pack(plan, today)
    save_plan(subject_id, plan)
    return {**out, "plan": plan}


def tick(plan: dict, task_id: str, today: date, outcome: str = "done", finished: bool | None = None,
         minutes: int | None = None, count: int | None = None, spent: int | None = None,
         correct: int | None = None, total: int | None = None, estimated: bool = False, missed=(), note: str = "",
         session: str = "") -> dict:
    """Record what became of an item, in the plan in memory: the caller lays it out again and saves it.

    outcome: "done"; "covered" for a session in which it was talked through but not done alone (it stays open and
        comes round again); or "skipped" to leave it out of the plan. A recall quiz that is "done" with too few right
        becomes "covered": what it found missing is asked again.
    finished: whether all of it is done now (True) or a part (False). None: a part if `minutes`, `count` or the score
        says so.
    minutes: for a part, how much of the planned time it stands for (None: what today's plan held of it).
    count: for a part, how many of its questions, videos, simulations or pages were done now: surer than minutes.
    spent: the minutes it really took, when somebody timed it or said so. None: the day is charged the planned ones.
    correct, total: the score of what was done now; a set done in parts has one for each part, and they add up.
    estimated: the score is an estimate, and is kept marked as one. missed: the ids of the questions missed.
    session: the session that counts the score, answer by answer. Such a count goes on growing, so it takes the place of
        what the same session counted before.
    note: added to the item's notes.
    A score (or the minutes) for an item that is done already is still taken: it often comes right after the tick.
    Returns {task, outcome, added, removed, entry}: what became of it, the reworks a score put on the plan or took off
    it, and the log's entry."""
    if outcome not in ("done", "covered", "skipped"):
        raise ValueError(f'"{outcome}" isn\'t something that can become of an item: it is done, covered or skipped.')
    _check_score(correct, total)
    minutes = minutes or None
    t = _find(plan, task_id)
    log = plan.setdefault("log", [])
    badly = bool(outcome == "done" and t["kind"] == "quiz" and total and correct / total < REWORK_TRIGGER
                 and (not t["done"] or t["done_on"] == today.isoformat()))
    if badly:
        outcome = "covered"
    if outcome == "covered" and t["done"]:  # ticked off a moment ago, and it turns out they didn't do it alone
        note = "\n".join(x for x in (t.get("note", ""), note) if x)
        take_back(plan, t, today)
    was = {k: copy.deepcopy(t[k]) for k in _CHANGED if k in t}
    said_before = outcome == "covered" and t.get("covered_on") == today.isoformat()
    new_work = not t["done"] and outcome != "skipped" and not said_before
    if outcome == "skipped":
        leave_out(plan, t, today)
    elif t.get("skipped_on"):
        put_back(plan, t)  # done after all
    answered = _take_score(t, today, correct, total, estimated, missed, session, new_work) if total else 0
    entry = None
    if new_work:
        left = remaining(t)
        planned = sum(e["minutes"] for e in plan.get("schedule", {}).get(today.isoformat(), []) if e["task"] == task_id)
        if outcome == "covered":
            progress = 0
            t["covered_on"] = today.isoformat()
        else:
            progress = left if finished else _part_done(t, finished is False, minutes, count, answered, planned, spent)
            finished = progress >= left
            t["done_min"] += progress
            if finished:
                t["done"], t["done_on"] = True, today.isoformat()
                t.pop("covered_on", None)
        used = spent if spent is not None else minutes if minutes is not None else progress or planned or left
        entry = {"date": today.isoformat(), "task": task_id, "minutes": max(1, int(used)), "progress": progress,
                 "day_min": budget(plan, today), "was": was}  # (day_min: the time the day had then)
        if spent is not None:
            entry["timed"] = True
        if outcome == "covered":
            entry["outcome"] = "covered"
            if badly:
                entry["too_few"] = True
        elif not finished and progress < planned:
            entry["more"] = True  # today's plan held more of it than this: the rest of that stays on today's list
        log.append(entry)
    elif spent is not None:
        entry = _took(plan, task_id, spent)
    note = note.strip()
    if note and note not in t.get("note", ""):
        t["note"] = "\n".join(x for x in (t.get("note", ""), note) if x)
    added, removed = settle_rework(plan, t)
    return {"task": t, "outcome": outcome, "added": added, "removed": removed, "entry": entry}


def too_few(t: dict) -> bool:
    """Whether what comes round again is a recall quiz that went badly, and not something that was only talked through."""
    last = t["scores"][-1] if t["kind"] == "quiz" and t.get("covered_on") and t.get("scores") else None
    return bool(last) and last["date"] == t["covered_on"] and last["correct"] / last["total"] < REWORK_TRIGGER


def _check_score(correct: int | None, total: int | None) -> None:
    if total is not None and not (total > 0 and correct is not None and 0 <= correct <= total):
        raise ValueError("The score needs a number correct between 0 and the number of questions.")


def _part_done(t: dict, part: bool, minutes: int | None, count: int | None, answered: int, planned: int,
               spent: int | None) -> int:
    """How many of an item's planned minutes what was done of it now stands for: all that are left, if it turns out to
    be finished. What was answered or watched says it better than the time it took: 6 of 54 questions in 25 minutes
    are a ninth of the set, not a third. part: they said themselves that it is only a part."""
    left, questions = remaining(t), t.get("counts") if answered else None
    if questions and t["result"]["total"] >= questions * (1 if part else 0.9):
        return left  # (a set can hold a question or two fewer than the course map says)
    done, of = max(count or 0, answered if questions else 0), holds(t)
    if done and of:
        progress = round(t["minutes"] * done / of)
        finished = progress >= left - 1  # give or take the rounding of the parts before
    else:
        # Not told how much (or how many of an unknown number): what today's plan held of it, the time it took, or half.
        progress = int(minutes or next((m for m in (planned, spent) if m and m < left), left // 2))
        finished = progress >= left if minutes else not count
    if finished and not part:
        return left
    if progress >= left:  # all the time that was planned for it is gone, and it isn't finished
        progress = left - min(10, left // 2)
    return max(1, progress)


def _take_score(t: dict, today: date, correct: int, total: int, estimated: bool, missed, session: str, new_work: bool) -> int:
    """Keep a score with the item's earlier ones and add them up: a set done over several days has one for each part.
    One that goes over questions counted before takes their place instead. (How many answers there are in simulations isn't
    known: what is new work adds up, and another score without any puts the last one right.) Returns how many questions it
    adds."""
    part = _scored(today, correct, total, estimated, missed, session)
    parts = t.get("scores") or ([{"date": t.get("done_on"), **t["result"]}] if t.get("result") else [])
    questions, scored, simulations = t.get("counts") or 0, sum(p["total"] for p in parts), t["kind"] == "tbs"
    if session:
        parts = [p for p in parts if p.get("session") != session]
    elif parts and not new_work and (simulations or parts[-1]["date"] == part["date"] and parts[-1]["total"] == total
                                     and questions * t["done_min"] / t["minutes"] - scored < total / 2):
        parts = parts[:-1]  # the same questions once more (nothing else has been done that lacks a score): a correction
    while parts and not simulations and sum(p["total"] for p in parts) + total > questions:
        parts = parts[:-1]
    _set_scores(t, [*parts, part])
    return max(0, t["result"]["total"] - scored)


def _scored(today: date, correct: int, total: int, estimated: bool, missed, session: str = "") -> dict:
    return {"date": today.isoformat(), "correct": int(correct), "total": int(total),
            **({"estimated": True} if estimated else {}), **({"missed": list(missed)} if missed else {}),
            **({"session": session} if session else {})}


def _set_scores(t: dict, parts: list[dict]) -> None:
    t["scores"] = parts
    t["result"] = {"correct": sum(p["correct"] for p in parts), "total": sum(p["total"] for p in parts),
                   **({"estimated": True} if any(p.get("estimated") for p in parts) else {})} if parts else None


@store.locked
def score(subject_id: str, task_id: str, correct: int, total: int, estimated: bool = False, missed=(),
          today: date | None = None) -> dict:
    """Put in, or put right, the score of what has been done of an item so far, without ticking anything off. It takes the
    place of what was recorded before. Returns {task, added, removed, plan}."""
    _check_score(correct, total)
    plan = _needed(current(subject_id, today))
    today = today or study_date()
    t = _find(plan, task_id)
    _set_scores(t, [_scored(today, correct, total, estimated, missed)])
    added, removed = settle_rework(plan, t)
    pack(plan, today)
    save_plan(subject_id, plan)
    return {"task": t, "added": added, "removed": removed, "plan": plan}


def _took(plan: dict, task_id: str, spent: int) -> dict | None:
    """Put right how long the last tick on an item took. Returns its entry in the log, None if there is none."""
    entry = next((e for e in reversed(plan.get("log", [])) if e["task"] == task_id), None)
    if entry:
        entry.update(minutes=max(1, int(spent)), timed=True)
    return entry


@store.locked
def set_time(subject_id: str, task_id: str, spent: int, today: date | None = None) -> dict:
    """Say how long what was last done of an item took, all of it or a part. Ticks nothing off. Returns the plan."""
    plan = _needed(current(subject_id, today))
    if not _took(plan, _find(plan, task_id)["id"], spent):
        raise ValueError("Nothing has been done of that item yet, so there is no time to put right.")
    pack(plan, today or study_date())
    save_plan(subject_id, plan)
    return plan


def settle_rework(plan: dict, t: dict) -> tuple[list[dict], list[dict]]:
    """Put a rework of a module on the plan when the first attempt at its questions came out low, and take it off again
    if the score turns out not to call for it. Decided on the whole set: once at least half of it is scored, and before
    the end only if even getting all the rest right wouldn't do. Returns (added, removed)."""
    if t["kind"] not in ("mcq", "questions") or not t.get("module"):
        return [], []
    rid, after = f"{t['module']}-rework", f"{t['module']}-review"
    old = next((x for x in plan["tasks"] if x["id"] == rid), None)
    r = t.get("result") or {"correct": 0, "total": 0}
    questions = max(t.get("counts") or 0, r["total"])
    low = False
    if r["total"] and 2 * r["total"] >= questions:
        still = questions - r["total"] if is_open(t) else 0
        low = (r["correct"] + still) / (r["total"] + still) < REWORK_TRIGGER
    if old and (old.get("after") != after or old["done_min"] or not is_open(old) or old.get("covered_on")):
        return [], []  # it comes from the course map, or something has been done about it already
    if not low:
        if old:
            plan["tasks"].remove(old)
        return [], [old] if old else []
    said = {"title": f"Rework {t['module']} (first attempt {r['correct'] / r['total']:.0%})",
            "detail": f"Voice session with the tutor (about 25 minutes): your first attempt was {r['correct']} of "
                      f"{r['total']}. Fresh problems from the textbook until you solve them alone."}
    if old:
        old.update(said)
        return [], []
    # Straight after the module's review session.
    at = next((i + 1 for i, x in enumerate(plan["tasks"]) if x["id"] == after), len(plan["tasks"]))
    new = {"id": rid, "kind": "rework", **said, "minutes": 25, "done_min": 0, "done": False, "done_on": None,
           "result": None, "note": "", "module": t["module"], "unit": t.get("unit"), "after": after, "delay_days": 1,
           "drip": 1}
    plan["tasks"].insert(at, new)
    return [new], []


@store.locked
def undo(subject_id: str, task_id: str, today: date | None = None, any_day: bool = False) -> dict:
    """Take back the last thing said about an item (see take_back), and lay the plan out again. Returns the plan."""
    plan = _needed(current(subject_id, today))
    today = today or study_date()
    take_back(plan, _find(plan, task_id), today, any_day)
    pack(plan, today)
    save_plan(subject_id, plan)
    return plan


def take_back(plan: dict, t: dict, today: date, any_day: bool = False) -> None:
    """Undo the last tick on an item, with the score, the note and the rework that came with it, or put it back on the
    plan if it was left out. A tick from an earlier day is only taken back when any_day says so (OtherDay otherwise)."""
    if t.get("skipped_on"):
        put_back(plan, t)
        settle_rework(plan, t)
        return
    log = plan.get("log", [])
    entry = next((e for e in reversed(log) if e["task"] == t["id"]), None)
    if entry is None and not t["done"]:
        return  # nothing has been ticked off: a second tap on Undo
    on = _d(entry["date"]) if entry else _d(t["done_on"]) if t["done_on"] else None
    if on != today and not any_day:
        raise OtherDay(f"{t['title']} was ticked off on {long_date(on) if on else 'an earlier day'}, not today.")
    was = (entry or {}).get("was")
    if was:
        for k in _CHANGED:
            if k in was:
                t[k] = was[k]
            else:
                t.pop(k, None)
    else:  # from before a tick kept what it changed, or from an earlier day
        t["done_min"] = max(0, t["done_min"] - (entry.get("progress", entry["minutes"]) if entry else t["minutes"]))
        if t.get("scores") or t["done"] and t.get("result"):  # the score of that day goes with it
            day, scores = entry["date"] if entry else t["done_on"], t.get("scores") or []
            its = [p for p in scores if p["date"] == day]
            if sum(e["task"] == t["id"] and e["date"] == day for e in log) > 1:
                its = its[-1:]  # another part was done that day as well
            _set_scores(t, [p for p in scores if all(p is not x for x in its)])
        t["done"], t["done_on"] = False, None
        t.pop("covered_on", None)
    if entry:
        log.remove(entry)
    settle_rework(plan, t)
    _order_steps(plan["tasks"], bool(plan.get("questions_first")))  # (the order may have been changed while it was done)


def _goes_with(plan: dict, t: dict) -> list[dict]:
    """The open items that make no sense without this one: the review of an exam or practice test, the session on a
    module's misses once none of its questions are being done, and the recall quiz after that session."""
    out = []
    for x in plan["tasks"]:
        if x is t or not is_open(x):
            continue
        if x["kind"] == "quiz" and x.get("after") == t["id"]:
            out.append(x)
        elif t["kind"] in ("exam", "practice") and x["id"] == f"{t['id']}-review":
            out.append(x)
        elif x["id"] == f"{t.get('module')}-review" and x["title"].endswith(" misses") and t["kind"] in QUESTION_SETS:
            sets = [q for q in plan["tasks"] if q["kind"] in QUESTION_SETS and q.get("module") == t["module"]]
            if not any(q["done_min"] or is_open(q) and q is not t for q in sets):
                out.append(x)
    return out


def leave_out(plan: dict, t: dict, today: date) -> list[dict]:
    """Leave an item out of the plan, with what makes no sense without it. Returns those that went along."""
    if t["done"]:
        raise ValueError(f"{t['title']} is ticked off already, so there is nothing to leave out.")
    iso = today.isoformat()
    if t.get("flex"):  # its place in the day stays empty, or the next weak-area session would take it
        t["skipped_for"] = next((d for d, es in sorted(plan.get("schedule", {}).items())
                                 if any(e["task"] == t["id"] for e in es)), iso)
    t["skipped_on"] = iso
    t.pop("skipped_with", None)
    along, look = [], [t]
    while look:
        for x in _goes_with(plan, look.pop()):
            x.update(skipped_on=iso, skipped_with=t["id"])
            along.append(x)
            look.append(x)
    return along


def put_back(plan: dict, t: dict) -> list[dict]:
    """Put an item back on the plan, with what went along when it was left out. Returns those."""
    along = [x for x in plan["tasks"] if x.get("skipped_with") == t["id"]]
    for x in [t, *along]:
        for k in ("skipped_on", "skipped_with", "skipped_for"):
            x.pop(k, None)
    return along


@store.locked
def skip(subject_id: str, task_id: str, today: date | None = None, back: bool = False) -> dict:
    """Leave an item out of the plan, or put it back. Returns {task, along, plan}: along, the items that went with it."""
    plan = _needed(current(subject_id, today))
    today = today or study_date()
    t = _find(plan, task_id)
    along = put_back(plan, t) if back else leave_out(plan, t, today)
    settle_rework(plan, t)
    pack(plan, today)
    save_plan(subject_id, plan)
    return {"task": t, "along": along, "plan": plan}


# ---------------------------------------------------------------------------
# How long things really take
# ---------------------------------------------------------------------------


def set_active(plan: dict, task_id: str | None, when: datetime | None = None, away: bool = False) -> None:
    """Note which step the learner is on and since when. Saved with the plan. away: they started a timer on it (or
    opened it in the course platform), so the time since then is what it took; without it, it only marks the step."""
    if task_id is None:
        plan.pop("active", None)
    else:
        when = when or datetime.now()
        plan["active"] = {"task": task_id, "since": when.isoformat(timespec="seconds"), "date": study_date(when).isoformat(),
                          **({"away": True} if away else {})}


def active_minutes(plan: dict, task_id: str, now: datetime | None = None) -> int | None:
    """Minutes since this step became the current one, if it is that today. How long they have really worked on it is
    another matter: see timed_seconds."""
    a = plan.get("active") or {}
    now = now or datetime.now()
    if a.get("task") != task_id or a.get("date") != study_date(now).isoformat():
        return None
    return max(1, round((now - datetime.fromisoformat(a["since"])).total_seconds() / 60))


def run_timer(plan: dict, task_id: str, now: datetime, on: bool = True) -> None:
    """Start the timer on an item, or go on with it; or stop it for a while and keep its time."""
    seconds = timed_seconds(plan, task_id, now)
    if on and (seconds is None or "kept" in plan["active"]):
        set_active(plan, task_id, now - timedelta(seconds=seconds or 0), away=True)
    elif not on and seconds is not None:
        set_active(plan, task_id, now)
        plan["active"]["kept"] = seconds
    else:
        return
    plan["active"]["date"] = study_date(now).isoformat()


def timed_seconds(plan: dict, task_id: str, now: datetime) -> int | None:
    """The time on the timer they started on this item today, running or stopped. None if they started none."""
    a = plan.get("active") or {}
    if a.get("task") != task_id or a.get("date") != study_date(now).isoformat() or not (a.get("away") or "kept" in a):
        return None
    return a["kept"] if "kept" in a else max(0, round((now - datetime.fromisoformat(a["since"])).total_seconds()))


@store.locked
def skip_time(subject_id: str, start: datetime, end: datetime) -> None:
    """The learner was away from `start` to `end` (their session was paused): don't count that against the
    step being timed. A step they were on when they left is timed as if it began that much later; one that
    became the current step while they were away is timed from when they came back. A timer they started on an
    item of the course platform runs on: they may well have paused the session to do it."""
    plan = load_plan(subject_id)
    a = (plan or {}).get("active") or {}
    if not a.get("since") or a.get("away") or "kept" in a or end <= start:
        return
    since = datetime.fromisoformat(a["since"])
    if since >= end:
        return
    a["since"] = (since + (end - max(start, since))).isoformat(timespec="seconds")
    save_plan(subject_id, plan)


def time_hints(plan: dict) -> list[dict]:
    """The kinds of item that take the learner clearly more or less time than planned, once enough of a kind have been
    timed: [{kind, what, ratio, timed, open, minutes}], minutes being what going by it would add to the plan."""
    by_id = {t["id"]: t for t in plan["tasks"]}
    timed: dict[str, list[dict]] = {}
    for e in plan.get("log", []):
        if e.get("timed") and not e.get("counted") and e.get("progress") and e["task"] in by_id:
            timed.setdefault(by_id[e["task"]]["kind"], []).append(e)
    out = []
    for kind, entries in timed.items():
        ratio = round(sum(e["minutes"] for e in entries) / sum(e["progress"] for e in entries), 1)
        still = [t for t in plan["tasks"] if t["kind"] == kind and is_open(t)]
        if len(entries) >= TIMED_ENOUGH and ratio not in (0, 1) and still:
            out.append({"kind": kind, "what": KINDS[kind]["many"], "ratio": ratio, "timed": len(entries), "open": len(still),
                        "minutes": round(sum(map(remaining, still)) * (ratio - 1))})
    return out


def _take_times(t: dict, ratio: float) -> None:
    """Plan an item as taking `ratio` times what it does now. What is done of it stays the same share of it."""
    t.setdefault("planned_min", t["minutes"])
    was, t["minutes"] = t["minutes"], max(5, round(t["minutes"] * ratio))
    if t["done_min"]:
        t["done_min"] = min(t["minutes"] - 1, max(1, round(t["done_min"] * t["minutes"] / was)))


@store.locked
def go_by_times(subject_id: str, kind: str, back: bool = False, today: date | None = None) -> dict:
    """Plan the open items of a kind by the time such items have really taken (see time_hints), or, with back, as they were
    before that was last done."""
    plan = _needed(current(subject_id, today))
    today = today or study_date()
    items = {t["id"]: t for t in plan["tasks"] if t["kind"] == kind}
    timed = [e for e in plan["log"] if e.get("timed") and e["task"] in items]
    takes = plan.setdefault("takes", {})
    was = takes.pop(kind, 1)
    if back:
        for e in timed:
            if e.get("counted") == was:
                del e["counted"]  # so it can be offered again
        now = next((e["counted"] for e in reversed(timed) if "counted" in e), 1)
    else:
        hint = next((h for h in time_hints(plan) if h["kind"] == kind), None)
        if hint is None:
            raise ValueError(f"There is nothing to go by yet: it takes {TIMED_ENOUGH} timed items of a kind.")
        now = round(was * hint["ratio"], 2)
        for e in timed:
            e.setdefault("counted", now)  # the next hint goes by what is timed from now on
    if now != 1:
        takes[kind] = now
    for t in (t for t in items.values() if not t["done"]):
        _take_times(t, t.get("planned_min", t["minutes"]) * now / t["minutes"])
        if now == 1:
            t["minutes"] = t.pop("planned_min")
    pack(plan, today)
    save_plan(subject_id, plan)
    return plan


# ---------------------------------------------------------------------------
# Copies of replaced plans
# ---------------------------------------------------------------------------


def _copies_dir(subject_id: str):
    return store.subject_dir(subject_id) / "plans"


def _copies(subject_id: str) -> list:
    """The files, newest first (plan-20270614-181500-2.json is the second of that second)."""
    return sorted(_copies_dir(subject_id).glob("plan-*.json"), key=lambda p: (p.stem[:20], len(p.stem), p.stem), reverse=True)


@store.locked
def keep_copy(subject_id: str, before: str) -> str | None:
    """Keep the plan as it is on disk under plans/, before something replaces it. before: what is about to happen
    ("building the plan again"). Returns the copy's id, None if there is no plan. A plan that can't be read is kept too,
    as it is: whatever could still be saved from it would be gone otherwise."""
    folder = _copies_dir(subject_id)
    try:
        plan = load_plan(subject_id)
        if plan is None:
            return None
        text = json.dumps({**plan, "kept_before": before}, ensure_ascii=False, indent=1)
    except ValueError:
        text = plan_path(subject_id).read_bytes().decode("utf-8", errors="replace")
    folder.mkdir(exist_ok=True)
    name = stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    newest = next((p.stem.removeprefix("plan-") for p in _copies(subject_id)), "")
    if newest.startswith(stamp):  # made in the same second
        name = f"{stamp}-{int(newest[len(stamp) + 1:] or 1) + 1}"
    store.write_durably(folder / f"plan-{name}.json", text)
    for old in _copies(subject_id)[COPIES:]:
        old.unlink(missing_ok=True)
    return name


def plan_copies(subject_id: str) -> list[dict]:
    """The replaced plans that were kept, newest first: [{id, saved, before, exam_date, pct, done, items}]."""
    out = []
    for path in _copies(subject_id):
        name = path.stem.removeprefix("plan-")
        try:
            plan = store._read(path, None)
            tasks = [t for t in plan["tasks"] if not t.get("flex")]
            saved = datetime.strptime(name[:15], "%Y%m%d-%H%M%S")
            out.append({"id": name, "saved": saved.isoformat(), "before": plan.get("kept_before", ""),
                        "exam_date": plan["exam_date"], "pct": progress(plan)["pct"],
                        "done": sum(1 for t in tasks if t["done"]), "items": len(tasks)})
        except (ValueError, KeyError, TypeError):
            continue  # not a plan that could be put back
    return out


@store.locked
def restore(subject_id: str, copy_id: str, today: date | None = None) -> dict:
    """Put a kept plan back in place. The one it replaces is kept in turn."""
    if not any(c["id"] == copy_id for c in plan_copies(subject_id)):
        raise KeyError(copy_id)
    plan = store._read(_copies_dir(subject_id) / f"plan-{copy_id}.json", None)
    plan.pop("kept_before", None)
    keep_copy(subject_id, "putting an earlier plan back")
    pack(plan, today or study_date())
    save_plan(subject_id, plan)
    return plan


# ---------------------------------------------------------------------------
# Views
# ---------------------------------------------------------------------------


SHORT_NAMES = {"videos": "videos", "teachback": "teach-back", "mcq": "MCQs", "tbs": "TBSs", "review": "misses",
               "quiz": "recall quiz", "rework": "rework", "read": "read", "questions": "questions",
               "scenarios": "scenarios"}


def short_title(t: dict) -> str:
    """A task in a few words, for a day's square on the calendar: "F2-M7 MCQs", "F2 practice test"."""
    name = SHORT_NAMES.get(t["kind"])
    if name and t.get("module"):
        return f"{t['module']} {name}"
    return t["title"].removeprefix("Work through ")


def long_date(d: date) -> str:
    return f"{d.strftime('%A, %B')} {d.day}"


def next_day(plan: dict, task_id: str, after: date | None = None) -> str | None:
    """The first day an item is planned on (later than `after`, if given), or None."""
    return next((d for d, entries in sorted(plan["schedule"].items()) if (after is None or d > after.isoformat())
                 and any(e["task"] == task_id for e in entries)), None)


def _parts(plan: dict) -> dict[str, int]:
    """How many days each task is planned on, from today on."""
    counts: dict[str, int] = {}
    for entries in plan["schedule"].values():
        for x in entries:
            counts[x["task"]] = counts.get(x["task"], 0) + 1
    return counts


def _entry_view(plan: dict, by_id: dict, e: dict, parts: dict[str, int] | None = None) -> dict:
    """One line of a day. e: an entry of the schedule, or of the log (which is dated).

    state: "todo"; "done"; "part" (only a part of it was done that day); or "covered" (talked through, not done alone).
    parts: _parts(plan), when the caller shows many entries (counted once, not once per entry)."""
    t = by_id[e["task"]]
    n_parts = (parts if parts is not None else _parts(plan)).get(t["id"], 0)
    k = KINDS[t["kind"]]
    logged = "date" in e
    covered = logged and e.get("outcome") == "covered"
    done = logged and not covered
    # A recall quiz has the score of the last time it was asked: that isn't of a day when it was only covered, if it has been
    # done since, nor of a later day when nobody counted.
    not_then = logged and t["kind"] == "quiz" and (covered and t["done"] or (_scored_on(t) or "") < e["date"])
    v = {"task": t["id"], "kind": t["kind"],
         "label": label(t["kind"], plan) + (" (covered, not done alone yet)" if covered else ""),
         "where": k["where"], "title": t["title"],
         "short": short_title(t), "detail": t["detail"], "minutes": e["minutes"], "done": done, "task_done": t["done"],
         "task_minutes": t["minutes"], "task_left": remaining(t), "module": t.get("module"),
         "result": None if not_then else t.get("result"), "questions": t.get("counts"),
         "state": "covered" if covered else "todo" if not logged else "done" if t["done"] else "part",
         # How much of it had been done when this was sent: a tick sends it back, so that a repeat isn't counted twice.
         "done_min": t["done_min"]}
    # partial: this entry is only part of the task (more of it is done on other days).
    v["partial"] = (not t["done"]) if done else (remaining(t) > e["minutes"] or t["done_min"] > 0)
    if n_parts > 1:
        v["parts_left"] = n_parts
    if t["kind"] in MADE_OF:  # what a part of it is counted in (a single video, or no number in the map: its minutes)
        n, what = holds(t) or 0, MADE_OF[t["kind"]]
        v["holds"] = {"number": n, "what": what} if n > 1 or t.get("counts") else {"number": t["minutes"], "what": "minutes"}
    if t.get("flex"):
        v["optional"] = True  # it fills time left over, and isn't counted in the plan's work
    if not logged and t.get("covered_on"):
        v["covered_on"] = t["covered_on"]
    if e.get("too_few") if logged else too_few(t):
        v["too_few"] = True
    if e.get("timed"):
        v["timed"] = True
    if _missed_in(t):
        v["missed"] = _missed_in(t)
    if t.get("note"):
        v["note"] = t["note"]
    return v


def day_view(plan: dict, day: date, by_id: dict | None = None, parts: dict[str, int] | None = None) -> dict:
    """by_id, parts: worked out once by a caller that shows many days."""
    by_id = by_id if by_id is not None else {t["id"]: t for t in plan["tasks"]}
    parts = parts if parts is not None else _parts(plan)
    iso = day.isoformat()
    done = [e for e in plan.get("log", []) if e["date"] == iso and e["task"] in by_id]
    todo = plan["schedule"].get(iso, [])
    entries = [_entry_view(plan, by_id, e, parts) for e in done + todo]
    return {"date": iso, "weekday": day.strftime("%A"), "budget": budget(plan, day), "entries": entries,
            "minutes_done": sum(e["minutes"] for e in done), "minutes_left": sum(e["minutes"] for e in todo),
            "custom": iso in plan.get("overrides", {})}  # its time was set for this day alone


def progress(plan: dict) -> dict:
    """How much of the planned work is done."""
    core = _work([t for t in plan["tasks"] if not t.get("flex")])
    pct = round(100 * core["done_min"] / core["total_min"]) if core["total_min"] else 0
    return {**core, "pct": min(pct, 99) if core["done_min"] < core["total_min"] else pct}  # 100 is for when nothing is left


def _work(tasks: list[dict]) -> dict:
    """The minutes of some items, done and in all. What was left out doesn't count, but for the part of it that was done."""
    return {"done_min": sum(min(t["done_min"], t["minutes"]) for t in tasks),
            "total_min": sum(min(t["done_min"], t["minutes"]) if t.get("skipped_on") else t["minutes"] for t in tasks)}


def _brief(t: dict) -> dict:
    return {"task": t["id"], "kind": t["kind"], "title": t["title"], "short": short_title(t), "minutes": remaining(t),
            "module": t.get("module")}


def summary(plan: dict, today: date | None = None, days: int = 7) -> dict:
    """status: "exam_passed", "exam_today", "done" (nothing is left but optional weak-area sessions), "behind" (some of
    it doesn't fit), "tight" (all of it fits, with no slack) or "on_track"."""
    today = today or study_date()
    exam = _d(plan["exam_date"])
    tasks = plan["tasks"]
    by_id, parts = {t["id"]: t for t in tasks}, _parts(plan)
    upcoming = [day_view(plan, today + timedelta(days=i), by_id, parts) for i in range(1, days + 1)
                if today + timedelta(days=i) < exam]
    pins = _pin_dates(plan)
    # A course wants its work done before the simulated exams; a book, a week before its finish date.
    slack_from = exam - timedelta(days=7) if is_book(plan) else pins["last_sim"]
    left = [t for t in tasks if is_open(t) and not t.get("flex")]
    main_left = any(not t.get("drip") and not t.get("pin") for t in left)
    finish = _d(plan["main_finish"]) if plan.get("main_finish") else None
    if exam <= today:
        status = "exam_today" if exam == today else "exam_passed"
    elif not left:
        status = "done"
    elif plan.get("overflow_min"):
        status = "behind"
    else:
        status = "tight" if main_left and finish and finish >= slack_from else "on_track"
    skipped = [t for t in tasks if t.get("skipped_on") and not t.get("gone")]
    return {
        "course": plan.get("course"),
        "provider": provider(plan),
        "book": is_book(plan),
        "exam_date": plan["exam_date"],
        "days_left": (exam - today).days,
        "weekday_min": plan["weekday_min"],
        "weekend_min": plan["weekend_min"],
        # Whether a module's questions come before its teach-back (None: no module has any).
        "questions_first": bool(plan.get("questions_first")) if any(t["kind"] in QUESTION_SETS for t in tasks) else None,
        "status": status,
        # What doesn't fit, all told and item by item with the reason (nothing any more once the day itself has come).
        # minutes: of an item that is planned in part, only the rest (task_left: all that is still to do of it).
        "overflow_min": plan.get("overflow_min", 0) if exam > today else 0,
        "overflow": [{**_brief(by_id[o["task"]]), "task_left": remaining(by_id[o["task"]]), **o}
                     for o in plan.get("overflow", []) if exam > today],
        # About how many more minutes a day would fit the work that is over (0: nothing is over, or no
        # amount up to four hours a day would do).
        "short_per_day": plan.get("short_per_day") or 0,
        "short_own": bool(plan.get("short_own")),  # ...on the days with a time of their own as well
        "main_finish": plan.get("main_finish"),
        # Whether there is any of the course's own work left, apart from quizzes and what has a date of its own.
        "main_left": main_left,
        # How many days there are between that work and the last simulated exam (or a book's last week).
        "spare_days": (slack_from - finish).days - 1 if status == "on_track" and main_left and finish else 0,
        # The last day of the modules' first pass (None: all done, or it doesn't all fit before the exam).
        "content_finish": plan.get("content_finish"),
        "content_left": any(is_first_pass(t) for t in left),
        "content_skipped": sum(1 for t in skipped if is_first_pass(t)),
        "last_sim": pins["last_sim"].isoformat(),
        "progress": progress(plan),
        # Items that can't be split and take longer than any day near them: each has a day to itself.
        "long_items": [{**_brief(by_id[o["task"]]), "date": o["date"], "day_min": o["day_min"],
                        "custom": o["date"] in plan.get("overrides", {})} for o in plan.get("long_items", [])],
        "left_out": [{**_brief(t), "since": t["skipped_on"], "with": t.get("skipped_with")} for t in skipped],
        # Talked through but not done alone yet, and when each comes round again.
        "covered": [{**_brief(t), "since": t["covered_on"], "again": next_day(plan, t["id"])}
                    for t in left if t.get("covered_on")],
        "time_hints": time_hints(plan),
        "today": day_view(plan, today, by_id, parts),
        "upcoming": upcoming,
    }


# What a step is called beside the name of its module, unit or exam.
STEP_NAMES = {**SHORT_NAMES, "practice": "practice test", "unit_review": "review", "exam": "exam", "exam_review": "review"}


def units(plan: dict, course: dict | None = None) -> list[dict]:
    """The whole plan, unit by unit: [{code, title, done_min, total_min, until, rows: [{code, title, items}]}]. A row holds
    the steps of a module, or, with no code, what belongs to the unit as a whole. The exams and the last light day are a
    group of their own at the end, with no code and a row for each. Optional weak-area sessions are left out.

    An item: {task, kind, where, step, title, minutes (still to do, or in all once it is done), state, too_few, on, until?}.
    state: "todo", "part" (some of it is done), "covered", "done", "left_out" or "no_room" (it doesn't fit before the exam).
    on: the day it was done, or the first day it is planned on; until: the last one, if there are more. course: the map, for
    the names of the units and modules."""
    known = (course or {}).get("units", [])
    names = {u["code"]: u["title"] for u in known}
    modules = {m["code"]: m["title"] for u in known for m in u["modules"]}
    no_room = {o["task"] for o in plan.get("overflow", [])}
    days: dict[str, list[str]] = {}
    for iso, entries in sorted(plan["schedule"].items()):
        for e in entries:
            days.setdefault(e["task"], []).append(iso)
    groups: dict[str | None, dict] = {}
    for t in plan["tasks"]:
        if t.get("flex"):
            continue
        unit, on = t.get("unit"), [t["done_on"]] if t["done"] else days.get(t["id"], [])
        state = ("done" if t["done"] else "left_out" if t.get("skipped_on") else "no_room" if t["id"] in no_room else
                 "covered" if t.get("covered_on") else "part" if t["done_min"] else "todo")
        g = groups.setdefault(unit, {"code": unit, "title": names.get(unit, ""), "tasks": [], "until": None, "rows": {}})
        g["tasks"].append(t)
        if on and on[-1]:
            g["until"] = max(g["until"] or "", on[-1])
        code = t.get("module") or (None if unit else t["id"].removesuffix("-review"))
        title = modules.get(code, "") if t.get("module") else "" if unit else t["title"].removeprefix("Review ")
        row = g["rows"].setdefault(code, {"code": t.get("module"), "title": title, "items": []})
        row["items"].append({"task": t["id"], "kind": t["kind"], "where": KINDS[t["kind"]]["where"],
                             "step": STEP_NAMES.get(t["kind"], KINDS[t["kind"]]["label"]), "title": t["title"],
                             "minutes": t["minutes"] if t["done"] else remaining(t), "state": state, "too_few": too_few(t),
                             "on": on[0] if on else None, **({"until": on[-1]} if len(on) > 1 else {})})
    order = {u["code"]: i for i, u in enumerate(known)}
    out = sorted(groups.values(), key=lambda g: (g["code"] is None, order.get(g["code"], len(order))))
    return [{**{k: g[k] for k in ("code", "title", "until")}, **_work(g["tasks"]),
             "rows": sorted(g["rows"].values(), key=lambda r: bool(g["code"]) and r["code"] is None)} for g in out]


def calendar(plan: dict, today: date | None = None) -> dict:
    """The plan day by day, for the calendar: every day from its first to the day before the exam. A day
    gone by holds what was ticked off on it (from the log), a day ahead what is planned for it, and today
    both."""
    today = today or study_date()
    exam = _d(plan["exam_date"])
    first = min([today, _d(plan["start"])] + [_d(e["date"]) for e in plan.get("log", [])])
    by_id, parts = {t["id"]: t for t in plan["tasks"]}, _parts(plan)
    days = [day_view(plan, first + timedelta(days=i), by_id, parts) for i in range(max(0, (exam - first).days))]
    return {"first": first.isoformat(), "today": today.isoformat(), "exam_date": plan["exam_date"],
            "book": is_book(plan), "days": days}


# ---------------------------------------------------------------------------
# What the tutor is told
# ---------------------------------------------------------------------------


def content_text(s: dict) -> str:
    """When the modules' first pass finishes, as a sentence: what a learner means by "finishing the content",
    as opposed to the whole plan with its practice tests, mini exams and reviews."""
    if is_book(s):
        unit, what, extra = "chapter", "reading, questions, misses and scenarios", "part reviews and recall quizzes"
    else:
        unit, what, extra = "module", "lessons, questions and misses", "practice tests, mini exams and reviews"
    if not s.get("content_left"):
        but = ", but for what was left out" if s.get("content_skipped") else ""
        return f"Every {unit} has had its first pass ({what}){but}."
    if s["days_left"] <= 0:
        return f"Not every {unit} has had its first pass ({what})."
    if s.get("content_finish"):
        d = _d(s["content_finish"])
        return (f"Every {unit}'s first pass ({what}) finishes {d.isoformat()} ({d.strftime('%A')}); "
                f"{extra} come on top of that.")
    return f"Not every {unit}'s first pass fits before {goal(s)} at the current daily times."


def short_text(s: dict) -> str:
    """For a plan that is behind (given its summary): how much more time a day would fit the work back in,
    as a sentence with a space before it; "" when that isn't known."""
    n, own = s.get("short_per_day"), ", also on the days with a time of their own," if s.get("short_own") else ""
    return f" About {_fmt_min(n)} more a day{own} would fit all of it back in." if n else ""


def due_text(s: dict) -> str:
    """The date it all leads up to (given a summary): "Exam: Monday, March 1, 2027, 60 days from today."."""
    n, d = s["days_left"], _d(s["exam_date"])
    when = "today" if n == 0 else f"{abs(n)} day{'s' if abs(n) != 1 else ''} {'from today' if n > 0 else 'ago'}"
    return f"{'Finish the book by' if s['book'] else 'Exam'}: {long_date(d)}, {d.year}, {when}."


def _listed(items: list[dict], most: int = 5) -> str:
    more = f" and {len(items) - most} more" if len(items) > most else ""
    return ", ".join(f"[{i['task']}] {i['title']} ({_fmt_min(i['minutes'])}"
                     f"{' of it' if i['minutes'] < i.get('task_left', 0) else ''})" for i in items[:most]) + more


def pace_text(s: dict) -> str:
    """How the plan stands (given its summary), in a sentence or two for the tutor: true on the day of the exam and
    after it as well."""
    to = goal(s)
    if s["status"] == "exam_today":
        if s["book"]:
            return "Pace: today is the finish date, so nothing more is planned."
        return "Pace: the exam is today. Nothing is planned, and what wasn't done no longer matters."
    if s["status"] == "exam_passed":
        n = -s["days_left"]
        return f"Pace: {to} was {n} day{'s' if n != 1 else ''} ago, so nothing more is planned."
    if s["status"] == "done":
        return ("Pace: everything on the plan is done" + (", apart from what was left out" if s["left_out"] else "")
                + f". Until {to} there are only optional weak-area sessions.")
    if s["status"] == "behind":
        return (f"Pace: BEHIND. {_fmt_min(s['overflow_min'])} of planned work no longer fits before {to}:"
                f" {_listed(s['overflow'])}.{short_text(s)}")
    if not s["main_left"]:
        return "Pace: on track. " + ("The chapters are done; what is left are short recall sessions." if s["book"] else
                                     "The course's own work is done; what is left are recall sessions and what has a date of "
                                     "its own, such as the simulated exams and the last light review.")
    if s["status"] == "tight":
        return (f"Pace: tight. Everything fits, but the planned work runs to {s['main_finish']} with little slack, so a "
                "missed day has to be made up.")
    n = s["spare_days"]
    return f"Pace: on track. The planned work finishes {s['main_finish']}" + (
        f", {n} day{'s' if n != 1 else ''} sooner than it has to." if n > 0 else ".")


def _pace_advice(s: dict) -> str:
    """What to do about the pace, for the tutor's instructions."""
    settings = "Plan settings on the Plan tab"
    if s["status"] == "exam_today":
        return (f"If they need longer, they can set a new date under {settings}." if s["book"] else
                "Wish them well. If they want anything, keep it to a few light recall questions; bring up nothing new.")
    if s["status"] == "exam_passed":
        return (("Ask whether the book is finished." if s["book"] else "Ask how it went before anything else.")
                + f" A new date goes under {settings}; what is still open is then planned up to it.")
    if s["status"] == "behind" and s["short_per_day"]:
        return ("Say so plainly when it matters, and help them choose: more time on the coming days, or something they leave "
                "out.")
    if s["status"] == "behind":
        return ("Say so plainly when it matters: there is no longer time for all of it, so help them pick what matters most "
                "and leave the rest out.")
    return ""


DONE_MEANS = ("What \"done\" means: the learner did it themselves. A teach-back, review or quiz in which you did the "
              f"explaining is covered, not done: it stays on the plan and comes round again in {AGAIN_DAYS} days. What they "
              "decide against is left out. Nothing has to be ticked off just to move on.")


def day_text(plan: dict, dv: dict, today: bool = False) -> str:
    """A day of the plan (a day_view) as the tutor reads it. today: that day is today, so say what to do for each item."""
    by_id = {t["id"]: t for t in plan["tasks"]}
    time = f"{_fmt_min(dv['budget'])} planned" if dv["budget"] else "a day off"
    return "\n".join([f"{'Today' if today else dv['date']} ({dv['weekday']}, {time}):",
                      *([_said_of(plan, by_id, e, today) for e in dv["entries"]] or ["- Nothing scheduled."])])


def _said_of(plan: dict, by_id: dict, e: dict, detail: bool) -> str:
    """One line of a day, for the tutor."""
    t = by_id[e["task"]]
    state = {"todo": "to do", "done": "DONE", "part": "part DONE",
             "covered": f"covered, {'too few right' if e.get('too_few') else 'not done alone yet'}"}[e["state"]]
    notes = [_fmt_min(e["minutes"])]
    if e["state"] == "todo":
        if e["task_left"] > e["minutes"]:
            notes[0] += f", part of {_fmt_min(e['task_left'])} still to do"
        if detail and share(t, e["minutes"]):
            notes.append(share(t, e["minutes"]))
        if e.get("optional"):
            notes.append("optional")
        if e.get("covered_on"):
            notes.append(f"too few right on {e['covered_on']}: ask it again" if e.get("too_few") else
                         f"talked through on {e['covered_on']}: this time they do it alone")
        over = next((o for o in plan.get("long_items", []) if o["task"] == t["id"]), None)
        if over:
            notes.append(f"it needs one sitting, longer than the {_fmt_min(over['day_min'])} of that day")
        missed = _missed(plan, t)
        if missed:
            notes.append(f"missed: {missed}")
    if e["result"]:
        r = e["result"]
        notes.append(f"result {r['correct']}/{r['total']}" + (" (an estimate)" if r.get("estimated") else ""))
    return (f"- [{t['id']}] {state}: {label(t['kind'], plan)}: {t['title']} ({'; '.join(notes)})."
            + (f" {t['detail']}" if detail and e["state"] == "todo" else ""))


def _missed_in(t: dict) -> list[str]:
    """The questions missed in a set, by the ids the learner or the tutor gave."""
    return [q for p in t.get("scores") or [] for q in p.get("missed", [])]


def _missed(plan: dict, review: dict, most: int = 15) -> str:
    """The questions a session on misses goes over, or a teach-back that comes after them, as text."""
    if review["kind"] in ("review", "scenarios", "teachback") and review.get("module"):
        sets = [t for t in plan["tasks"] if t.get("module") == review["module"] and t["kind"] in QUESTION_SETS]
    elif review["kind"] in ("review", "exam_review"):
        sets = [t for t in plan["tasks"] if review["id"] == f"{t['id']}-review"]
    else:
        return ""
    ids = [q for t in sets for q in _missed_in(t)]
    return ", ".join(ids[:most]) + (f" and {len(ids) - most} more" if len(ids) > most else "")


def order_text(plan: dict) -> str:
    """What comes first in each module, as the learner has chosen ("" if none has questions)."""
    if not any(t["kind"] in QUESTION_SETS for t in plan["tasks"]):
        return ""
    each = f"each {'chapter' if is_book(plan) else 'module'}"
    if plan.get("questions_first"):
        return (f"Their choice: {each}'s questions first, then its teach-back, which starts from what they missed, then the "
                "session on the misses.")
    return f"Their choice: {each}'s teach-back first, then its questions."


def prompt_block(plan: dict, today: date | None = None, task_id: str | None = None) -> str:
    """The plan as the tutor sees it at the start of a session."""
    today = today or study_date()
    s = summary(plan, today, days=2)
    lines = [
        f"# Study plan ({s['course'] or 'course'}{', a book worked through chapter by chapter' if s['book'] else ''})",
        "",
        f"{due_text(s)} Daily time: {_fmt_min(plan['weekday_min'])} on weekdays, {_fmt_min(plan['weekend_min'])} on weekends.",
        f"{pace_text(s)} {_pace_advice(s)}".rstrip(),
    ]
    if s["days_left"] > 0:
        lines.append(content_text(s))
    lines.append(f"Overall: {s['progress']['pct']}% of the planned work is done.")
    if s["questions_first"]:
        lines.append(order_text(plan))
    if s["days_left"] > 0:
        lines += [DONE_MEANS, "", day_text(plan, s["today"], today=True)]
        for dv in s["upcoming"]:
            lines += ["", day_text(plan, dv)]
    shown = {e["task"] for dv in (s["today"], *s["upcoming"]) for e in dv["entries"]}
    again = [t for t in s["covered"] if t["task"] not in shown]
    if again:
        lines += ["", f"Covered but not done yet, and planned again later: {_listed(again)}."]
    if s["left_out"]:
        lines += ["", f"Left out by the learner, so don't bring them up unless they do: {_listed(s['left_out'])}."]
    results = sorted((t for t in plan["tasks"] if t.get("result")), key=lambda t: _scored_on(t) or "")
    if results:
        lines += ["", "First-attempt scores recorded in this plan:"]
        for t in results[-12:]:
            r = t["result"]
            parts = t.get("scores") or []
            said = [f"{r['correct'] / r['total']:.0%}", *(["an estimate"] if r.get("estimated") else []),
                    *([f"in {len(parts)} parts"] if len(parts) > 1 else [])]
            so_far = f", {r['total']} of its {t['counts']} questions so far" if not t["done"] and t.get("counts") else ""
            on = f" on {_scored_on(t)}" if _scored_on(t) else ""
            lines.append(f"- {t['title']}: {r['correct']}/{r['total']} ({', '.join(said)}){so_far}{on}")

    opened = next((t for t in plan["tasks"] if t["id"] == task_id), None)
    if opened:
        lines += ["", f"The learner opened this session for planned task [{task_id}]: {opened['title']}. {opened['detail']}"]
    return "\n".join(lines) + "\n"


def _scored_on(t: dict) -> str | None:
    return (t.get("scores") or [{}])[-1].get("date") or t.get("done_on")


def _module_stands(plan: dict | None) -> dict[str, str]:
    """Where each module on the plan stands now: "first pass done", "under way: videos done"..."""
    steps: dict[str, list[dict]] = {}
    for t in (plan or {}).get("tasks", []):
        if is_first_pass(t):
            steps.setdefault(t["module"], []).append(t)
    out = {}
    for code, items in steps.items():
        done = [SHORT_NAMES[t["kind"]] for t in items if t["done"]]
        if not any(is_open(t) for t in items):
            out[code] = "first pass done" if len(done) == len(items) else \
                f"{', '.join(done)} done, the rest left out" if done else "left out"
        elif done:
            out[code] = f"under way: {', '.join(done)} done"
        elif any(t["done_min"] or t.get("covered_on") for t in items):
            out[code] = "under way"
    return out


def course_block(course: dict, plan: dict | None = None) -> str:
    """The course's modules for the tutor's context: what each holds and how far the learner is with it. The map says
    how things stood when the plan was built, the plan how they stand now."""
    if is_book(course):
        return _book_block(course, plan)
    lines = [f"# Course map: {course.get('provider', '')} {course.get('version', '')}".rstrip(), ""]
    if course.get("notes"):
        lines += [course["notes"], ""]
    now = _module_stands(plan)
    for u in course["units"]:
        lines.append(called(u))
        for m in u["modules"]:
            fa = m.get("first_attempt")
            st = now.get(m["code"]) or {"done": f"finished in {platform(course)}", "partial": "partly done",
                                        "new": "not started"}[m.get("state", "new")]
            extra = ""
            if fa and fa.get("total"):
                extra = f"; first attempt at its MCQs {fa['correct']}/{fa['total']} ({fa['correct'] / fa['total']:.0%})"
                if fa.get("note"):
                    extra += f" ({fa['note']})"
            lines.append(f"  - {called(m)}: {m.get('mcqs', 0)} MCQs, {m.get('tbss', 0)} TBSs; {st}{extra}")
    return "\n".join(lines) + "\n"


def _book_block(course: dict, plan: dict | None) -> str:
    """A book course's chapters as the tutor sees them: what each holds, and how far the learner has got."""
    title = provider(course)
    lines = [f"# Course map: {title + ', ' if title else ''}a book worked through chapter by chapter", ""]
    if course.get("notes"):
        lines += [course["notes"], ""]
    now = _module_stands(plan)
    for u in course["units"]:
        lines.append(called(u))
        for m in u["modules"]:
            holds = [f"{m[k]} {k}" for k in ("pages", "questions", "scenarios") if m.get(k)]
            st = now.get(m["code"]) or {"done": "finished", "partial": "partly done",
                                        "new": "not started"}[m.get("state", "new")]
            fa = m.get("first_attempt")
            if fa and fa.get("total"):
                st += f"; first attempt at its questions {fa['correct']}/{fa['total']} ({fa['correct'] / fa['total']:.0%})"
            lines.append(f"  - {called(m)}: {', '.join(holds) or 'no counts given'}; {st}")
    return "\n".join(lines) + "\n"
