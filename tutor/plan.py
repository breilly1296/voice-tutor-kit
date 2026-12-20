"""Study plan: a dated schedule built from a course map (the units, modules and exams of a prep course such
as Becker's CPA review) that re-packs itself.

The plan is an ordered list of tasks (watch videos, do MCQs, a tutor session...). Each day has a time
budget; tasks are packed into days in order, splitting long course tasks across days. Whenever a task
is finished, or a new day starts, everything not yet done is packed again from today, so falling behind
or getting ahead simply moves the rest of the plan. Fixed events (the last simulated exam, the final
light day) stay on their dates.

Files: data/subjects/<id>/course.json (the course map, written once) and plan.json (tasks, log, schedule).
"""

from __future__ import annotations

import json
import math
import os
import re
import threading
from datetime import date, datetime, timedelta

from . import store

# The study day a moment belongs to (it runs past midnight until the early morning): see store.study_date.
study_date = store.study_date


# where: "course" = the learner does it in the course platform (Becker, say); "tutor" = a voice session
# with the tutor. The platform's own name comes from the course map (its "provider"), never from here.
COURSE, TUTOR = "course", "tutor"
KINDS = {
    "videos": {"label": "concept videos", "where": COURSE, "split": True},
    "mcq": {"label": "MCQs", "where": COURSE, "split": True},
    "tbs": {"label": "TBSs", "where": COURSE, "split": True},
    # A book course (a course map with "kind": "book"): the learner reads and answers the chapter's own questions
    # on their own, shown under the book's title as "course" steps are, and works the rest through with the tutor.
    "read": {"label": "read", "where": COURSE, "split": True},
    "questions": {"label": "chapter questions", "where": COURSE},
    "scenarios": {"label": "misses and scenarios", "where": TUTOR},
    "unit_review": {"label": "part review", "where": TUTOR},
    "practice": {"label": "practice test", "where": COURSE},
    "flashcards": {"label": "flashcards", "where": COURSE},
    "exam": {"label": "exam", "where": COURSE},
    "teachback": {"label": "teach-back", "where": TUTOR},
    "review": {"label": "work through misses", "where": TUTOR},
    "quiz": {"label": "quick recall quiz", "where": TUTOR},
    "rework": {"label": "rework a weak module", "where": TUTOR},
    "exam_review": {"label": "exam review", "where": TUTOR},
    "weak": {"label": "weak-area session", "where": TUTOR},
    "final": {"label": "Final light review", "where": TUTOR, "whole": True},
}


def is_book(source: dict | None) -> bool:
    """A book course: a textbook worked through chapter by chapter, with no course platform and no exam. Said by
    a course map ("kind": "book"), by a plan built from one, and by that plan's summary ("book": true)."""
    s = source or {}
    return s.get("kind") == "book" or s.get("book") is True


def provider(source: dict | None) -> str:
    """The course platform's own name ("Becker"), or a book course's title, from a course map or a plan built
    from one; "" if unnamed."""
    s = source or {}
    return str(s.get("provider") or (s.get("title") if is_book(s) else "") or "").strip()


def platform(source: dict | None) -> str:
    """What to call the course platform in a sentence: its name, or plain words when it has none."""
    return provider(source) or ("the book" if is_book(source) else "the course platform")


def goal(source: dict | None) -> str:
    """What a plan runs up to, in words: "the exam", or for a book "the finish date"."""
    return "the finish date" if is_book(source) else "the exam"


def label(kind: str, source: dict | None = None) -> str:
    """A task kind as shown in lists: "Becker: MCQs", "Tutor: teach-back"."""
    k = KINDS[kind]
    if k.get("whole"):
        return k["label"]
    own = provider(source) or ("Book" if is_book(source) else "Course")
    return f"{own if k['where'] == COURSE else 'Tutor'}: {k['label']}"


def short_code(code: str) -> str:
    """A module's code without its unit ("F1-M2" -> "M2"); a code with no unit in it is used whole."""
    return code.split("-", 1)[1] if "-" in code else code

# A module's first pass: its lessons, first attempts at its questions, and the session on what was missed. When
# the last of these is done, every module has been covered once ("all the content"); practice tests, mini exams,
# recall quizzes and the final review come on top.
FIRST_PASS = ("videos", "teachback", "mcq", "tbs", "review", "read", "questions", "scenarios")


def is_first_pass(t: dict) -> bool:
    return t["kind"] in FIRST_PASS and bool(t.get("module"))


QUIZ_DELAY_DAYS = 3
WEAK_FIRST_ATTEMPT = 0.70  # a finished module below this first-attempt rate gets a rework session
REWORK_TRIGGER = 0.60      # a new module's first attempt below this adds a rework session
SPLIT_MIN = 20             # don't schedule a split part shorter than this
PAGE_MIN = 3               # a book chapter's reading time a page, when its course map gives pages but no read_min
QUESTION_MIN = 2           # a written answer to one of a book chapter's own questions
OVERRUN_OK = 10            # a task may run this many minutes past the day's budget instead of moving
# When the work doesn't fit: the amounts of extra time a day that are tried, to say how much would fit it.
SHORT_STEPS = (5, 10, 15, 20, 30, 45, 60, 90, 120, 180, 240)


# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------


def course_path(subject_id: str):
    return store.subject_dir(subject_id) / "course.json"


def plan_path(subject_id: str):
    return store.subject_dir(subject_id) / "plan.json"


def load_course(subject_id: str) -> dict | None:
    """The subject's course map, or None if it has none. One that can't be used says what is wrong with it
    (rather than failing somewhere inside the planner with a bare KeyError)."""
    path = course_path(subject_id)
    course = store._read(path, None)
    if course is None:
        return None
    errors, _ = check_course(course)
    if errors:
        more = f" (and {len(errors) - 4} more)" if len(errors) > 4 else ""
        raise store.DamagedFile(f"{path.name} in {path.parent} can't be used: {'; '.join(errors[:4])}{more}. "
                                "docs/using-it.md describes the file. Nothing has been changed.")
    return course


def course_text(subject_id: str) -> str:
    """The course map file as it is on disk ("" if there is none), usable or not: for editing it."""
    with store._lock:  # never while it is being replaced
        try:
            return course_path(subject_id).read_text(encoding="utf-8-sig")
        except FileNotFoundError:
            return ""


def course_summary(course: dict) -> str:
    """A usable course map in a line: "6 units, 31 modules, 3 exams, for Becker"."""
    units = course["units"]
    if is_book(course):
        return (f"a book{': ' + provider(course) if provider(course) else ''}, {len(units)} units, "
                f"{sum(len(u['modules']) for u in units)} chapters")
    return (f"{len(units)} units, {sum(len(u['modules']) for u in units)} modules, {len(course.get('exams', []))} exams"
            f"{', for ' + provider(course) if provider(course) else ''}")


def save_course_text(subject_id: str, text: str) -> dict:
    """Write a subject's course map as it was typed (its layout and the order of its fields are the
    learner's). One the planner couldn't use is refused (ValueError), never written. Returns the map."""
    course = json.loads(text)
    errors, _ = check_course(course)
    if errors:
        raise ValueError("; ".join(errors))
    path = course_path(subject_id)
    with store._lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f"{path.suffix}.{os.getpid()}-{threading.get_ident()}.tmp")
        store.write_durably(tmp, text.strip() + "\n", newline="\n")
        os.replace(tmp, path)
    return course


def _is_number(x, low: float = 0) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and x >= low


def is_simulated(exam: dict) -> bool:
    """A full simulated exam, sat near the end on a long day: marked "simulated", or (the usual course
    naming) coded SE1, SE2..."""
    if "simulated" in exam:
        return bool(exam["simulated"])
    return str(exam.get("code", "")).upper().startswith("SE")


def check_course(course) -> tuple[list[str], list[str]]:
    """(errors, warnings) for a course map. An error is something the planner can't work with; a warning is
    something it will quietly do nothing about (an exam it has no place for, say)."""
    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(course, dict):
        return ["the file must be one JSON object"], warnings
    units = course.get("units")
    if not isinstance(units, list) or not units:
        return ['it needs a "units" list with at least one unit'], warnings
    if "links" in course and not isinstance(course["links"], dict):
        errors.append('"links" must be an object of names and web addresses')
    if course.get("kind", "course") not in ("course", "book"):
        errors.append('"kind" must be "course" (the default) or "book"')
    book = is_book(course)
    unit_codes: set[str] = set()
    module_codes: set[str] = set()
    for i, u in enumerate(units, start=1):
        if not isinstance(u, dict) or not isinstance(u.get("code"), str) or not u["code"].strip():
            errors.append(f'unit {i} needs a "code"')
            continue
        at = f'unit {u["code"]}'
        if u["code"] in unit_codes:
            warnings.append(f"{at} appears twice")
        unit_codes.add(u["code"])
        if not isinstance(u.get("title"), str):
            errors.append(f'{at} needs a "title"')
        if not isinstance(u.get("modules"), list):
            errors.append(f'{at} needs a "modules" list (it may be empty)')
            continue
        for j, m in enumerate(u["modules"], start=1):
            if not isinstance(m, dict) or not isinstance(m.get("code"), str) or not m["code"].strip():
                errors.append(f'module {j} of {at} needs a "code"')
                continue
            mat = f'module {m["code"]}'
            if m["code"] in module_codes:
                warnings.append(f"{mat} appears twice; only the first is linked to its plan items")
            module_codes.add(m["code"])
            if not isinstance(m.get("title"), str):
                errors.append(f'{mat} needs a "title"')
            for key in ("videos", "video_min", "mcqs", "mcq_min", "tbss", "tbs_min",
                        "pages", "read_min", "questions", "questions_min", "scenarios"):
                if m.get(key) is not None and not _is_number(m[key]):
                    errors.append(f'{mat}: "{key}" must be a number, 0 or more')
            secs = m.get("sections")
            if secs is not None and not (isinstance(secs, list) and all(isinstance(s, str) for s in secs)):
                errors.append(f'{mat}: "sections" must be a list of section titles')
            if m.get("state", "new") not in ("new", "partial", "done"):
                errors.append(f'{mat}: "state" must be "new", "partial" or "done"')
            if m.get("done") is not None and not isinstance(m["done"], dict):
                errors.append(f'{mat}: "done" must be an object such as {{"videos": true}}')
            fa = m.get("first_attempt")
            if fa is not None and not (isinstance(fa, dict) and (not fa.get("total") or (
                    _is_number(fa.get("total"), 1) and _is_number(fa.get("correct")) and fa["correct"] <= fa["total"]))):
                errors.append(f'{mat}: "first_attempt" must be like {{"correct": 18, "total": 25}}')
            if book:
                if not (m.get("read_min") or m.get("pages")):
                    warnings.append(f"{mat} has no reading time (read_min or pages), so its reading isn't planned")
            elif not any(m.get(k) for k in ("video_min", "mcqs", "tbss")):
                warnings.append(f"{mat} has no videos, MCQs or TBSs, so only its tutor sessions are planned")
    exams = course.get("exams", [])
    if not isinstance(exams, list):
        errors.append('"exams" must be a list')
        exams = []
    for i, e in enumerate(exams, start=1):
        if not isinstance(e, dict) or not isinstance(e.get("code"), str) or not e["code"].strip():
            errors.append(f'exam {i} needs a "code"')
            continue
        at = f'exam {e["code"]}'
        if not isinstance(e.get("title"), str):
            errors.append(f'{at} needs a "title"')
        if not _is_number(e.get("minutes"), 1):
            errors.append(f'{at} needs "minutes" (how long it takes)')
        if e.get("covers") is not None and not (isinstance(e["covers"], list) and all(isinstance(c, str) for c in e["covers"])):
            errors.append(f'{at}: "covers" must be a list of unit codes')
        elif any(c not in unit_codes for c in e.get("covers") or []):
            warnings.append(f"{at} covers a unit that isn't in the course")
        if is_simulated(e):
            if e.get("after") is not None:
                warnings.append(f'{at} is a simulated exam, so its "after" is ignored: it goes near the exam date')
        elif e.get("after") is not None and e["after"] not in unit_codes:
            warnings.append(f'{at} comes "after" unit {e["after"]!r}, which isn\'t in the course, so it is never planned')
        elif e.get("after") is None:
            warnings.append(f'{at} has no "after" unit and isn\'t a simulated exam, so it is never planned')
    return errors, warnings


def load_plan(subject_id: str) -> dict | None:
    return store._read(plan_path(subject_id), None)


@store.locked
def save_plan(subject_id: str, plan: dict) -> None:
    store._write(plan_path(subject_id), plan)


def _d(s: str) -> date:
    return date.fromisoformat(s)


def _fmt_min(m: int) -> str:
    h, r = divmod(int(round(m)), 60)
    return f"{h}h {r:02d}m" if h else f"{r}m"


def first_attempt_rate(m: dict) -> float | None:
    fa = m.get("first_attempt") or {}
    return fa["correct"] / fa["total"] if fa.get("total") else None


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


def _module_tasks(T: _Tasks, unit: dict, m: dict, speed: float) -> None:
    code, title = m["code"], m["title"]
    name = f"{code} {title}"
    where = f"{T.platform} → {unit['code']} → {short_code(code)} {title}"
    done = m.get("done") or {}
    if m.get("video_min") and not done.get("videos"):
        mins = m["video_min"] / speed * 1.1
        count = f"{m['videos']} videos, " if m.get("videos") else ""
        T.add("videos", f"{code}-videos", f"Watch {name} videos",
              f"{where} → Concept Videos ({count}{_fmt_min(m['video_min'])} at 1×). Watch at "
              f"{speed:g}× with the textbook section open. After each video, write the rule and one example in your "
              "own words. Don't start the MCQs yet.", mins, module=code, unit=unit["code"])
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
              f"{where} → TBSs ({m['tbss']}). Attempt each fully before checking anything. Note which ones lost "
              "points.", m.get("tbs_min") or m["tbss"] * 15, module=code, unit=unit["code"])
    review = T.add("review", f"{code}-review", f"Work through {name} misses",
                   "Voice session with the tutor (about 25 minutes): give the IDs of the MCQs and TBSs you missed and "
                   f"rework them together until you can do each alone. Then redo only those misses in {platform(T.course)}, "
                   "working every one fully (no quick re-clicking).", 25, module=code, unit=unit["code"])
    T.add("quiz", f"{code}-quiz", f"Recall quiz: {name}",
          f"Short voice quiz (about 10 minutes) on {title}, a few days after you finished it, to lock it in.", 10,
          module=code, unit=unit["code"], after=review["id"], delay_days=QUIZ_DELAY_DAYS, drip=2)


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
    code, title, u = m["code"], m["title"], unit["code"]
    name = f"{code} {title}"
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
              unit=u)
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
    T.add("unit_review", f"{unit['code']}-review", f"Review {unit['code']}: {unit['title']}",
          f"Voice session with the tutor (about 30 minutes): mixed questions across {span}, weakest topics first, "
          "and one longer scenario that draws on several chapters at once.", 30, unit=unit["code"])


def _rework(T: _Tasks, unit: dict, m: dict, after: str) -> None:
    fa = m.get("first_attempt") or {}
    rate = first_attempt_rate(m)
    evidence = (f": your first attempt in {platform(T.course)} was {fa['correct']} of {fa['total']} ({rate:.0%})"
                if rate is not None else "")
    T.add("rework", f"{m['code']}-rework", f"Rework {m['code']} {m['title']}",
          f"Voice session with the tutor (about 25 minutes){evidence}. The tutor gives you fresh problems from "
          "your textbook until you solve them alone.", 25, module=m["code"], unit=unit["code"], after=after,
          delay_days=1, drip=1)


def _exam(T: _Tasks, ex: dict, pin: str | None = None) -> dict:
    covers = f" ({'–'.join(ex['covers'])})" if ex.get("covers") else ""
    T.add("exam", ex["code"], f"{ex['title']}{covers}",
          f"{T.platform} → {ex['title']}{covers}. One sitting, timed, no notes, phone away: exactly like exam day.",
          ex["minutes"], **({"pin": pin} if pin else {}))
    review_min = 120 if ex["minutes"] >= 180 else 45
    return T.add("exam_review", f"{ex['code']}-review", f"Review {ex['title']}",
                 f"Voice session with the tutor (about {_fmt_min(review_min)}): go through every miss, grouped by "
                 "topic; the weakest topics become your next weak-area sessions.", review_min,
                 **({"pin": pin + "_review"} if pin else {}))


def build_tasks(course: dict, speed: float) -> list[dict]:
    T = _Tasks(course)
    units = course["units"]
    exams = {e["code"]: e for e in course.get("exams", [])}
    after_unit = {}
    for e in course.get("exams", []):
        if e.get("after") and not is_simulated(e):  # a simulated exam goes near the exam date, once
            after_unit.setdefault(e["after"], []).append(e)

    book = is_book(course)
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
            covered = [u for u in units if u["code"] in e.get("covers", [])]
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
    if len(sims) >= 2:
        _exam(T, sims[0], pin="first_sim")
        for e in sims[1:-1]:
            _exam(T, e)
        _exam(T, sims[-1], pin="last_sim")
    elif sims:
        _exam(T, sims[0], pin="last_sim")
    for i in range(1, 41):
        T.add("weak", f"weak-{i}", "Weak-area session",
              "Voice session with the tutor (about 30 minutes) on your weakest topic right now: the tutor picks it "
              + ("from your tracker and your scores on the chapters' questions." if book else
                 "from your tracker, practice-test and exam results."), 30, flex=True)
    if not book:  # a book has no exam day to be rested and ready for
        T.add("final", "final-day", "Light review and exam logistics",
              "About an hour: a few quick recall questions on your top weak spots, then stop. Confirm the test centre, "
              "ID and travel time, and sleep early.", 60, pin="last_day")
    return T.items


# ---------------------------------------------------------------------------
# Packing tasks into days
# ---------------------------------------------------------------------------


def budget(plan: dict, day: date) -> int:
    o = plan.get("overrides", {}).get(day.isoformat())
    if o is not None:
        return int(o)
    return plan["weekend_min"] if day.weekday() >= 5 else plan["weekday_min"]


SIM_EXAM_MIN = 240  # a simulated exam is sat in one go, so it wants a day with this much time


def _long_day_on_or_before(plan: dict, d: date) -> date:
    """The nearest day up to a week before d with room for a simulated exam. If no day that week is long
    enough, the roomiest of them (the latest, on a tie): the exam stays near its date rather than sliding
    back to the start of the plan."""
    start = _d(plan["start"])
    week = [x for x in (d - timedelta(days=i) for i in range(7)) if x >= start]
    if not week:
        return d  # before the plan starts: placing it is left to _place_pins
    for x in week:
        if budget(plan, x) >= SIM_EXAM_MIN:
            return x
    return max(week, key=lambda x: (budget(plan, x), x))


def _pin_dates(plan: dict) -> dict[str, date]:
    """Fixed dates: the last simulated exam about five days out (on a long day), the first a week before it,
    each reviewed the next day, and a light final day before the exam."""
    exam = _d(plan["exam_date"])
    last_sim = _long_day_on_or_before(plan, exam - timedelta(days=5))
    first_sim = _long_day_on_or_before(plan, last_sim - timedelta(days=7))
    return {"last_day": exam - timedelta(days=1),
            "last_sim": last_sim, "last_sim_review": last_sim + timedelta(days=1),
            "first_sim": first_sim, "first_sim_review": first_sim + timedelta(days=1)}


def remaining(t: dict) -> int:
    return max(0, t["minutes"] - t["done_min"])


def logged_today(plan: dict, day: date) -> int:
    return sum(e["minutes"] for e in plan.get("log", []) if e["date"] == day.isoformat())


def _place_pins(plan: dict, pinned: list[dict], pins: dict, today: date, exam: date) -> dict[str, date]:
    """Dates for pinned tasks. A simulated exam whose date has passed moves to the next free long day
    (or the next free day), and its review to the day after it."""
    out: dict[str, date] = {}
    taken: set[date] = set()
    reviews = [t for t in pinned if t["pin"].endswith("_review")]
    for t in sorted([t for t in pinned if not t["pin"].endswith("_review")], key=lambda t: pins[t["pin"]]):
        d = pins[t["pin"]]
        if d < today or d in taken:
            days = [today + timedelta(days=i) for i in range((exam - today).days)]
            free = [x for x in days if x not in taken and x >= d and x < pins["last_day"]]
            long_ = [x for x in free if budget(plan, x) >= t["minutes"]]
            d = (long_ or free or [today])[0]
        out[t["id"]] = d
        taken.add(d)
    for t in reviews:
        exam_task = next((x for x in pinned if x.get("pin") == t["pin"][: -len("_review")]), None)
        d = max(pins[t["pin"]], today)
        if exam_task:
            d = max(d, out[exam_task["id"]] + timedelta(days=1))
        out[t["id"]] = min(d, pins["last_day"] - timedelta(days=1)) if d >= pins["last_day"] else d
    return out


def pack(plan: dict, today: date) -> None:
    """Lay the open tasks out over the days from today, and note what doesn't fit and by how much."""
    plan.update(_lay_out(plan, today))
    plan["short_per_day"] = _short_per_day(plan, today) if plan["overflow_min"] else 0
    plan["packed_on"] = today.isoformat()


def _short_per_day(plan: dict, today: date) -> int:
    """When the planned work doesn't fit: about how many more minutes a day would fit all of it (0 if no
    amount up to four hours a day would).

    What falls off the end of a full plan is whole items, so its size says little about how much time is
    missing: a plan five minutes short loses a 75-minute exam and the review after it. This is the figure
    that says how far behind the plan is. Packing is lumpy (a little more time can fit where a little more
    than that doesn't), so the answer is the smallest step from which every larger step fits too.
    """
    enough = 0
    for extra in reversed(SHORT_STEPS):
        if _lay_out(plan, today, extra)["overflow_min"]:
            break
        enough = extra
    return enough


def _lay_out(plan: dict, today: date, extra: int = 0) -> dict:
    """The schedule from today on, and what is left over. Changes nothing in the plan.

    extra: minutes added to every study day (a day off stays off), to see what more time would do.
    """
    tasks = plan["tasks"]
    by_id = {t["id"]: t for t in tasks}
    exam = _d(plan["exam_date"])
    pins = _pin_dates(plan)
    open_tasks = [t for t in tasks if not t["done"]]
    queue = [t for t in open_tasks if not t.get("drip") and not t.get("flex") and not t.get("pin")]
    pinned = [t for t in open_tasks if t.get("pin")]
    flex = [t for t in open_tasks if t.get("flex")]
    # Drip tasks (recall quizzes, reworks) open the day, a few at a time, once their prerequisite is done.
    drips = sorted([t for t in open_tasks if t.get("drip")], key=lambda t: t["kind"] != "quiz")
    planned_on: dict[str, date] = {}
    pin_day = _place_pins(plan, pinned, pins, today, exam)

    def ready(q: dict, day: date) -> bool:
        src = by_id.get(q.get("after"))
        if src is None:
            return True
        if src["done"] and src["done_on"]:
            return day >= _d(src["done_on"]) + timedelta(days=q.get("delay_days", 0))
        d = planned_on.get(src["id"])
        return d is not None and day >= d + timedelta(days=q.get("delay_days", 0))

    schedule: dict[str, list] = {}
    rem = {t["id"]: remaining(t) for t in open_tasks}
    # A task the learner already did today's part of waits for tomorrow, even if time is left over.
    rested = {e["task"] for e in plan.get("log", []) if e["date"] == today.isoformat()
              and e["task"] in by_id and not by_id[e["task"]]["done"]}
    day, last = today, exam - timedelta(days=1)
    finish_main = None
    finish_content = None  # the last day a module's first-pass work is planned on
    while day <= last:
        base = budget(plan, day)
        cap = base + (extra if base > 0 else 0) - (logged_today(plan, day) if day == today else 0)
        entries: list[dict] = []

        def put(t: dict, minutes: int) -> None:
            nonlocal cap, finish_content
            entries.append({"task": t["id"], "minutes": minutes})
            rem[t["id"]] -= minutes
            cap -= minutes
            planned_on[t["id"]] = day
            if is_first_pass(t):
                finish_content = day

        for t in [p for p in pinned if pin_day[p["id"]] == day]:
            put(t, rem[t["id"]])
        if day == pins["last_day"] and not is_book(plan):
            cap = min(cap, 0)  # the day before the exam holds only its light review
        used: dict[str, int] = {}
        for q in drips:
            if (rem[q["id"]] > 0 and used.get(q["kind"], 0) < q["drip"] and cap >= rem[q["id"]]
                    and ready(q, day) and q["id"] not in planned_on):
                put(q, rem[q["id"]])
                used[q["kind"]] = used.get(q["kind"], 0) + 1
        while queue and cap > 0:
            t = queue[0]
            if day == today and t["id"] in rested:
                break
            need = rem[t["id"]]
            if need <= cap + OVERRUN_OK:
                put(t, need)
                queue.pop(0)
            elif KINDS[t["kind"]].get("split") and cap >= SPLIT_MIN and need - cap >= SPLIT_MIN:
                put(t, cap)
            elif KINDS[t["kind"]].get("split") and cap >= SPLIT_MIN and need - SPLIT_MIN >= SPLIT_MIN:
                # A little too long for the day, and filling the day would leave a part too short to plan (132
                # minutes into a 120-minute day leaves 12). Stop a short part's worth early instead; otherwise
                # the item fits no day of this length and waits, day after day, for a longer one.
                put(t, need - SPLIT_MIN)
                break
            else:
                break
        if not queue and finish_main is None:
            finish_main = day
        # Leftover time goes to weak-area sessions (only once the day's main work can't use it).
        while cap >= 25 and flex:
            t = flex.pop(0)
            put(t, rem[t["id"]])
        if entries:
            schedule[day.isoformat()] = entries
        day += timedelta(days=1)

    left = queue + [t for t in drips if rem[t["id"]] > 0]
    return {"schedule": schedule, "overflow_min": sum(rem[t["id"]] for t in left),
            "overflow_tasks": [t["id"] for t in left],
            "main_finish": finish_main.isoformat() if finish_main else None,
            "content_finish": finish_content.isoformat() if finish_content else None}


# ---------------------------------------------------------------------------
# Public operations
# ---------------------------------------------------------------------------


@store.locked
def build(subject_id: str, exam_date: str, weekday_min: int, weekend_min: int, today: date | None = None,
          today_min: int | None = None, video_speed: float = 1.25) -> dict:
    course = load_course(subject_id)
    if not course:
        raise ValueError("This subject has no course map (course.json) to plan from.")
    today = today or study_date()
    exam = _d(exam_date)
    if exam <= today:
        raise ValueError(f"{'The finish date' if is_book(course) else 'The exam date'} must be in the future.")
    plan = {
        "version": 1,
        # A book's plan runs up to the date the learner wants to have finished it by, kept as its "exam_date".
        **({"kind": "book"} if is_book(course) else {}),
        "course": f"{provider(course)} {course.get('version', '')}".strip(),
        "provider": provider(course),
        "exam_date": exam.isoformat(),
        "start": today.isoformat(),
        "weekday_min": int(weekday_min),
        "weekend_min": int(weekend_min),
        "video_speed": video_speed,
        "overrides": {today.isoformat(): int(today_min)} if today_min is not None else {},
        "tasks": build_tasks(course, video_speed),
        "log": [],
    }
    pack(plan, today)
    save_plan(subject_id, plan)
    return plan


@store.locked
def current(subject_id: str, today: date | None = None) -> dict | None:
    """The plan, re-packed if a new day has started since it was last packed."""
    plan = load_plan(subject_id)
    if not plan:
        return None
    today = today or study_date()
    changed = False
    if "provider" not in plan:  # a plan built before the platform's name was kept with it
        try:
            plan["provider"] = provider(load_course(subject_id))
        except store.DamagedFile:
            plan["provider"] = ""
        changed = True
    # (A plan packed before "how much more time a day would fit it", or when the modules' first pass finishes,
    # was worked out is packed again for it.)
    if plan.get("packed_on") != today.isoformat() or "short_per_day" not in plan or "content_finish" not in plan:
        pack(plan, today)
        changed = True
    if changed:
        save_plan(subject_id, plan)
    return plan


def _find(plan: dict, task_id: str) -> dict:
    for t in plan["tasks"]:
        if t["id"] == task_id:
            return t
    raise KeyError(task_id)


@store.locked
def complete(subject_id: str, task_id: str, minutes: int | None = None, correct: int | None = None,
             total: int | None = None, note: str = "", today: date | None = None, spent: int | None = None,
             finished: bool | None = None, estimated: bool = False) -> dict:
    """Mark a task (or part of it) done. Returns {task, added, plan}; added lists any new tasks.

    minutes: how much of the task's planned work was done, when only part of it was (None = all of it).
    spent: the minutes it actually took, for the day's time budget (None = the planned minutes).
    finished: force the task to count as finished (True) or as one part (False).
    estimated: the score is an estimate (the platform's figure counted retries, say), and is kept marked as one.
    A score for an already finished task is still recorded (it often comes right after the step is ticked off).
    """
    plan = current(subject_id, today)
    if not plan:
        raise ValueError("No study plan has been built yet.")
    today = today or study_date()
    t = _find(plan, task_id)
    if t["done"]:
        if not total:
            return {"task": t, "added": [], "plan": plan}
    else:
        left = remaining(t)
        if finished is None:
            finished = minutes is None or int(minutes) >= left
        progress = left if finished else max(1, min(int(minutes if minutes is not None else spent or left), left))
        if not finished and progress >= left:
            progress = max(0, left - 1)  # a part never finishes the task by itself
        t["done_min"] += progress
        used = max(1, int(spent)) if spent is not None else progress
        plan.setdefault("log", []).append({"date": today.isoformat(), "task": task_id, "minutes": used,
                                           "progress": progress})
        if finished:
            t["done"], t["done_on"] = True, today.isoformat()
    if note:
        t["note"] = note.strip()
    added = []
    if total:
        t["result"] = {"correct": int(correct or 0), "total": int(total), **({"estimated": True} if estimated else {})}
        rate = (correct or 0) / total
        if t["kind"] in ("mcq", "questions") and rate < REWORK_TRIGGER and t.get("module"):
            rid = f"{t['module']}-rework"
            if not any(x["id"] == rid for x in plan["tasks"]):
                # Straight after the module's review session.
                idx = next((i for i, x in enumerate(plan["tasks"]) if x["id"] == f"{t['module']}-review"), None)
                new = {"id": rid, "kind": "rework", "title": f"Rework {t['module']} (first attempt {rate:.0%})",
                       "detail": f"Voice session with the tutor (about 25 minutes): your first attempt was {correct} of "
                       f"{total}. Fresh problems from the textbook until you solve them alone.",
                       "minutes": 25, "done_min": 0, "done": False, "done_on": None, "result": None, "note": "",
                       "module": t["module"], "unit": t.get("unit"), "after": f"{t['module']}-review",
                       "delay_days": 1, "drip": 1}
                plan["tasks"].insert(idx + 1 if idx is not None else len(plan["tasks"]), new)
                added.append(new)
    pack(plan, today)
    save_plan(subject_id, plan)
    return {"task": t, "added": added, "plan": plan}


def set_active(plan: dict, task_id: str | None, when: datetime | None = None) -> None:
    """Note which step the learner is on and since when (for timing it). Saved with the plan."""
    if task_id is None:
        plan.pop("active", None)
    else:
        when = when or datetime.now()
        plan["active"] = {"task": task_id, "since": when.isoformat(timespec="seconds"), "date": study_date(when).isoformat()}


def active_minutes(plan: dict, task_id: str, now: datetime | None = None) -> int | None:
    """Minutes since the learner started this step, if it's the active one today (capped at twice the plan)."""
    a = plan.get("active") or {}
    now = now or datetime.now()
    if a.get("task") != task_id or a.get("date") != study_date(now).isoformat():
        return None
    t = next((x for x in plan["tasks"] if x["id"] == task_id), None)
    elapsed = (now - datetime.fromisoformat(a["since"])).total_seconds() / 60
    cap = max(60, 2 * (t["minutes"] if t else 30))
    return max(1, min(round(elapsed), cap))


@store.locked
def skip_time(subject_id: str, start: datetime, end: datetime) -> None:
    """The learner was away from `start` to `end` (their session was paused): don't count that against the
    step being timed. A step they were on when they left is timed as if it began that much later; one that
    became the current step while they were away is timed from when they came back."""
    plan = load_plan(subject_id)
    a = (plan or {}).get("active") or {}
    if not a.get("since") or end <= start:
        return
    since = datetime.fromisoformat(a["since"])
    if since >= end:
        return
    a["since"] = (since + (end - max(start, since))).isoformat(timespec="seconds")
    save_plan(subject_id, plan)


@store.locked
def undo(subject_id: str, task_id: str, today: date | None = None) -> dict:
    """Take back today's completion of a task (a mis-click)."""
    plan = current(subject_id, today)
    today = today or study_date()
    t = _find(plan, task_id)
    log = plan.get("log", [])
    for i in range(len(log) - 1, -1, -1):
        if log[i]["task"] == task_id and log[i]["date"] == today.isoformat():
            t["done_min"] = max(0, t["done_min"] - log[i].get("progress", log[i]["minutes"]))
            t["done"], t["done_on"] = False, None
            del log[i]
            break
    pack(plan, today)
    save_plan(subject_id, plan)
    return plan


@store.locked
def update_settings(subject_id: str, exam_date: str | None = None, weekday_min: int | None = None,
                    weekend_min: int | None = None, day: str | None = None, day_min: int | None = None,
                    today: date | None = None) -> dict:
    plan = current(subject_id, today)
    today = today or study_date()
    for name, v in (("weekday", weekday_min), ("weekend", weekend_min)):
        if v is not None and not 0 <= int(v) <= 720:
            raise ValueError(f"The {name} time must be between 0 and 720 minutes.")
    if day_min is not None and not 0 <= int(day_min) <= 960:
        raise ValueError("A day's time must be between 0 and 960 minutes.")
    if exam_date:
        if _d(exam_date) <= today:
            raise ValueError(f"{'The finish date' if is_book(plan) else 'The exam date'} must be in the future.")
        plan["exam_date"] = exam_date
    if day:
        d = _d(day)  # ValueError if it isn't a date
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
    pack(plan, today)
    save_plan(subject_id, plan)
    return plan


@store.locked
def set_days(subject_id: str, start: str, end: str | None, minutes: int | None, weekend_minutes: int | None = None,
             today: date | None = None) -> dict:
    """Give a run of days (start to end, inclusive) their own study time: `minutes` on each, or `weekend_minutes`
    on its Saturdays and Sundays when given. minutes None returns the days to the normal weekday or weekend time.
    Returns {plan, days} with the number of days changed."""
    plan = current(subject_id, today)
    if not plan:
        raise ValueError("No study plan has been built yet.")
    today = today or study_date()
    first, last = _d(start), _d(end) if end else _d(start)  # ValueError if either isn't a date
    exam = _d(plan["exam_date"])
    if last < first:
        raise ValueError("The last day comes before the first.")
    if first < today or last >= exam:
        raise ValueError(f"The days must run from today ({today.isoformat()}) to the day before {goal(plan)} "
                         f"({(exam - timedelta(days=1)).isoformat()}).")
    for v in (minutes, weekend_minutes):
        if v is not None and not 0 <= int(v) <= 960:
            raise ValueError("A day's time must be between 0 and 960 minutes.")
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


def _parts(plan: dict) -> dict[str, int]:
    """How many days each task is planned on, from today on."""
    counts: dict[str, int] = {}
    for entries in plan["schedule"].values():
        for x in entries:
            counts[x["task"]] = counts.get(x["task"], 0) + 1
    return counts


def _entry_view(plan: dict, by_id: dict, e: dict, parts: dict[str, int] | None = None) -> dict:
    """parts: _parts(plan), when the caller shows many entries (counted once, not once per entry)."""
    t = by_id[e["task"]]
    n_parts = (parts if parts is not None else _parts(plan)).get(t["id"], 0)
    k = KINDS[t["kind"]]
    done = e.get("done", False)
    v = {"task": t["id"], "kind": t["kind"], "label": label(t["kind"], plan), "where": k["where"], "title": t["title"],
         "short": short_title(t), "detail": t["detail"], "minutes": e["minutes"], "done": done, "task_done": t["done"],
         "task_minutes": t["minutes"], "task_left": remaining(t), "module": t.get("module"),
         "result": t.get("result"), "questions": t.get("counts")}
    # partial: this entry is only part of the task (more of it is done on other days).
    v["partial"] = (not t["done"]) if done else (remaining(t) > e["minutes"] or t["done_min"] > 0)
    if n_parts > 1:
        v["parts_left"] = n_parts
    return v


def day_view(plan: dict, day: date, by_id: dict | None = None, parts: dict[str, int] | None = None) -> dict:
    """by_id, parts: worked out once by a caller that shows many days."""
    by_id = by_id if by_id is not None else {t["id"]: t for t in plan["tasks"]}
    parts = parts if parts is not None else _parts(plan)
    iso = day.isoformat()
    done = [{"task": e["task"], "minutes": e["minutes"], "done": True} for e in plan.get("log", []) if e["date"] == iso]
    todo = plan["schedule"].get(iso, [])
    entries = [_entry_view(plan, by_id, e, parts) for e in done + todo]
    return {"date": iso, "weekday": day.strftime("%A"), "budget": budget(plan, day), "entries": entries,
            "minutes_done": sum(e["minutes"] for e in done), "minutes_left": sum(e["minutes"] for e in todo)}


def summary(plan: dict, today: date | None = None, days: int = 7) -> dict:
    today = today or study_date()
    exam = _d(plan["exam_date"])
    tasks = plan["tasks"]
    core = [t for t in tasks if not t.get("flex")]
    total = sum(t["minutes"] for t in core)
    done = sum(min(t["done_min"], t["minutes"]) for t in core)
    by_id, parts = {t["id"]: t for t in tasks}, _parts(plan)
    upcoming = [day_view(plan, today + timedelta(days=i), by_id, parts) for i in range(1, days + 1)
                if today + timedelta(days=i) < exam]
    pins = _pin_dates(plan)
    # A course wants its work done before the simulated exams; a book, a week before its finish date.
    slack_from = exam - timedelta(days=7) if is_book(plan) else pins["last_sim"]
    status = "on_track"
    if plan.get("overflow_min"):
        status = "behind"
    elif plan.get("main_finish") and _d(plan["main_finish"]) > slack_from - timedelta(days=1):
        status = "tight"
    return {
        "course": plan.get("course"),
        "provider": provider(plan),
        "book": is_book(plan),
        "exam_date": plan["exam_date"],
        "days_left": (exam - today).days,
        "weekday_min": plan["weekday_min"],
        "weekend_min": plan["weekend_min"],
        "status": status,
        "overflow_min": plan.get("overflow_min", 0),
        # About how many more minutes a day would fit the work that is over (0: nothing is over, or no
        # amount up to four hours a day would do).
        "short_per_day": plan.get("short_per_day") or 0,
        "main_finish": plan.get("main_finish"),
        # The last day of the modules' first pass (None: all done, or it doesn't all fit before the exam).
        "content_finish": plan.get("content_finish"),
        "content_left": any(is_first_pass(t) and not t["done"] for t in tasks),
        "last_sim": pins["last_sim"].isoformat(),
        "progress": {"done_min": done, "total_min": total, "pct": round(100 * done / total) if total else 0},
        "today": day_view(plan, today, by_id, parts),
        "upcoming": upcoming,
    }


def content_text(s: dict) -> str:
    """When the modules' first pass finishes, as a sentence: what a learner means by "finishing the content",
    as opposed to the whole plan with its practice tests, mini exams and reviews."""
    if is_book(s):
        unit, what, extra = "chapter", "reading, questions, misses and scenarios", "part reviews and recall quizzes"
    else:
        unit, what, extra = "module", "lessons, questions and misses", "practice tests, mini exams and reviews"
    if not s.get("content_left"):
        return f"Every {unit} has had its first pass ({what})."
    if s.get("content_finish"):
        d = _d(s["content_finish"])
        return (f"Every {unit}'s first pass ({what}) finishes {d.isoformat()} ({d.strftime('%A')}); "
                f"{extra} come on top of that.")
    return f"Not every {unit}'s first pass fits before {goal(s)} at the current daily times."


def short_text(s: dict) -> str:
    """For a plan that is behind (given its summary): how much more time a day would fit the work back in,
    as a sentence with a space before it; "" when that isn't known."""
    n = s.get("short_per_day")
    return f" About {_fmt_min(n)} more a day would fit all of it back in." if n else ""


def weeks(plan: dict, today: date | None = None) -> list[dict]:
    """The whole schedule grouped by week (Monday start), for the overview."""
    today = today or study_date()
    by_id, parts = {t["id"]: t for t in plan["tasks"]}, _parts(plan)
    out: dict[str, dict] = {}
    for iso, entries in sorted(plan["schedule"].items()):
        d = _d(iso)
        monday = d - timedelta(days=d.weekday())
        w = out.setdefault(monday.isoformat(), {"week_of": monday.isoformat(), "days": []})
        w["days"].append({"date": iso, "weekday": d.strftime("%a"),
                          "entries": [_entry_view(plan, by_id, e, parts) for e in entries]})
    return list(out.values())


def calendar(plan: dict, today: date | None = None) -> dict:
    """The plan day by day, for the calendar: every day from its first to the day before the exam. A day
    gone by holds what was ticked off on it (from the log), a day ahead what is planned for it, and today
    both. "custom" marks a day whose time was set for that day alone."""
    today = today or study_date()
    exam = _d(plan["exam_date"])
    first = min([today, _d(plan["start"])] + [_d(e["date"]) for e in plan.get("log", [])])
    by_id, parts = {t["id"]: t for t in plan["tasks"]}, _parts(plan)
    days = []
    for i in range(max(0, (exam - first).days)):
        day = first + timedelta(days=i)
        days.append({**day_view(plan, day, by_id, parts), "custom": day.isoformat() in plan.get("overrides", {})})
    return {"first": first.isoformat(), "today": today.isoformat(), "exam_date": plan["exam_date"],
            "book": is_book(plan), "days": days}


def prompt_block(plan: dict, today: date | None = None, task_id: str | None = None) -> str:
    """The plan as the tutor sees it at the start of a session."""
    today = today or study_date()
    s = summary(plan, today, days=2)
    by_id = {t["id"]: t for t in plan["tasks"]}
    exam = _d(plan["exam_date"])
    book = is_book(plan)
    lines = [
        f"# Study plan ({s['course'] or 'course'}{', a book worked through chapter by chapter' if book else ''})",
        "",
        f"{'Finish the book by' if book else 'Exam'}: {exam.strftime('%A, %B')} {exam.day}, {exam.year}, "
        f"{s['days_left']} days from today. Daily time: "
        f"{_fmt_min(plan['weekday_min'])} on weekdays, {_fmt_min(plan['weekend_min'])} on weekends.",
    ]
    if s["status"] == "behind":
        lines.append(f"Pace: BEHIND. {_fmt_min(s['overflow_min'])} of planned work no longer fits before {goal(plan)}."
                     f"{short_text(s)} Say so plainly when it matters and suggest adding time on the coming days.")
    elif s["status"] == "tight":
        lines.append(f"Pace: tight. Everything fits, but the planned work runs to {s['main_finish']} with little "
                     "slack, so a missed day has to be made up.")
    else:
        lines.append(f"Pace: on track. The planned work finishes {s['main_finish']}.")
    lines.append(content_text(s))
    lines.append(f"Overall: {s['progress']['pct']}% of the planned work is done.")

    def entry_line(e: dict) -> str:
        t = by_id[e["task"]]
        state = "DONE" if e["done"] else "to do"
        part = f", part of {_fmt_min(e['task_left'])} still to do" if e.get("partial") and not e["done"] else ""
        res = (f", result {t['result']['correct']}/{t['result']['total']}"
               + (" (an estimate)" if t["result"].get("estimated") else "")) if t.get("result") else ""
        return (f"- [{t['id']}] {state}: {label(t['kind'], plan)}: {t['title']} ({_fmt_min(e['minutes'])}{part}{res}). "
                f"{t['detail']}")

    lines += ["", f"Today ({s['today']['weekday']}, {_fmt_min(s['today']['budget'])} planned):"]
    lines += [entry_line(e) for e in s["today"]["entries"]] or ["- Nothing scheduled."]
    for dv in s["upcoming"][:2]:
        lines += ["", f"{dv['weekday']} {dv['date']}:"]
        lines += [entry_line(e) for e in dv["entries"]] or ["- Nothing scheduled."]

    results = [t for t in plan["tasks"] if t.get("result")]
    if results:
        lines += ["", "First-attempt scores recorded in this plan:"]
        for t in results[-12:]:
            r = t["result"]
            est = ", an estimate" if r.get("estimated") else ""
            lines.append(f"- {t['title']}: {r['correct']}/{r['total']} ({r['correct'] / r['total']:.0%}{est}) on {t['done_on']}")

    if task_id and task_id in by_id:
        t = by_id[task_id]
        lines += ["", f"The learner opened this session for planned task [{t['id']}]: {t['title']}. {t['detail']}"]
    return "\n".join(lines) + "\n"


def course_block(course: dict) -> str:
    """The course platform's per-module record from before the plan, for the tutor's context."""
    if is_book(course):
        return _book_block(course)
    lines = [f"# Course map: {course.get('provider', '')} {course.get('version', '')}".rstrip(), ""]
    if course.get("notes"):
        lines += [course["notes"], ""]
    for u in course["units"]:
        lines.append(f"{u['code']} {u['title']}")
        for m in u["modules"]:
            fa = m.get("first_attempt")
            st = {"done": f"finished in {platform(course)}", "partial": "partly done",
                  "new": "not started"}[m.get("state", "new")]
            extra = ""
            if fa and fa.get("total"):
                extra = f"; first attempt at its MCQs {fa['correct']}/{fa['total']} ({fa['correct'] / fa['total']:.0%})"
                if fa.get("note"):
                    extra += f" ({fa['note']})"
            lines.append(f"  - {m['code']} {m['title']}: {m.get('mcqs', 0)} MCQs, {m.get('tbss', 0)} TBSs; {st}{extra}")
    return "\n".join(lines) + "\n"


def _book_block(course: dict) -> str:
    """A book course's chapters as the tutor sees them: what each holds, and how far the learner had got."""
    title = provider(course)
    lines = [f"# Course map: {title + ', ' if title else ''}a book worked through chapter by chapter", ""]
    if course.get("notes"):
        lines += [course["notes"], ""]
    for u in course["units"]:
        lines.append(f"{u['code']} {u['title']}")
        for m in u["modules"]:
            holds = [f"{m[k]} {k}" for k in ("pages", "questions", "scenarios") if m.get(k)]
            st = {"done": "finished", "partial": "partly done", "new": "not started"}[m.get("state", "new")]
            fa = m.get("first_attempt")
            if fa and fa.get("total"):
                st += f"; first attempt at its questions {fa['correct']}/{fa['total']} ({fa['correct'] / fa['total']:.0%})"
            lines.append(f"  - {m['code']} {m['title']}: {', '.join(holds) or 'no counts given'}; {st}")
    return "\n".join(lines) + "\n"
