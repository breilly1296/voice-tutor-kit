"""The study plan and the course map it is built from: what the Plan and Calendar tabs and the course map ask the server for.
(The planner itself is plan.py, following a changed map replan.py, the map coursemap.py and maptable.py; ticking things
off goes through today.py.)"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import Field

from . import config, cost, coursemap, maptable, plan, reader, replan, store, today
from .shared import Sent, claude_problem, subject_or_404, tell_tutor

router = APIRouter()

# A handler that only reads and writes the data files is a plain function: FastAPI runs it on a worker thread,
# so a slow disk (on the hosted app, every file is a trip to the storage bucket) never holds up the replies and
# the voice streaming through the event loop. Handlers that use the server's own state in memory (sessions,
# the files being read in) stay async and send their file work to a thread themselves.


class PlanBuild(Sent):
    exam_date: str
    weekday_min: int = 120
    weekend_min: int = 240
    today_min: int | None = None
    questions_first: bool = False  # try each module's questions before talking it through
    replace: bool = False


class PlanPatch(Sent):
    exam_date: str | None = None
    weekday_min: int | None = None
    weekend_min: int | None = None
    day: str | None = None
    day_to: str | None = None  # with it, every day from `day` to this one gets day_min
    day_min: int | None = None
    questions_first: bool | None = None


class PlanDone(Sent):
    """What became of an item. With nothing given, all of it is done."""
    outcome: Literal["done", "covered", "skipped"] = "done"
    part: bool | None = None  # only a part was done (True), or all of it (False); not given, the rest says so
    minutes: int | None = Field(default=None, ge=1, le=plan.ONE_DAY_MOST)  # for a part: planned minutes' worth of it
    count: int | None = Field(default=None, ge=1, le=100_000)  # for a part: how many questions, videos or pages
    spent: int | None = Field(default=None, ge=1, le=plan.ONE_DAY_MOST)  # the minutes it really took
    correct: int | None = None
    total: int | None = None
    missed: list[str] = Field(default=[], max_length=300)
    note: str = Field(default="", max_length=4000)
    seen: int | None = None  # the entry's done_min as the page has it: a second tap then does nothing


class PlanScore(Sent):
    correct: int
    total: int
    missed: list[str] = Field(default=[], max_length=300)
    estimated: bool = False


class PlanTime(Sent):
    spent: int = Field(ge=1, le=plan.ONE_DAY_MOST)


class PlanUndo(Sent):
    any_day: bool = False  # take back a tick from an earlier day as well


class PlanTimer(Sent):
    task: str | None  # None: the timer goes away and its minutes don't count
    on: bool = True  # False: stop it for a while


class PlanTimes(Sent):
    kind: str
    back: bool = False  # undo: as they were before that was last done


class PlanRestore(Sent):
    id: str


class PlanFromMap(Sent):
    apply: bool = False  # without it, only say what would change
    renamed: dict[str, str | None] = {}  # {old code: new code, or null if it is another module}
    version: str | None = None  # the version of the map that was looked at


@contextmanager
def _in_words() -> Iterator[None]:
    """What the planner refuses, as an answer the page can show: 409 for what has changed under the learner's hands (or
    has to be decided first), 400 for what can't be, 404 for an item that isn't there."""
    try:
        yield
    except (today.Changed, plan.OtherDay, replan.Unanswered, coursemap.Stale) as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    except KeyError:
        raise HTTPException(404, "No such plan item")


def _course_subject(subject_id: str) -> dict:
    subject = subject_or_404(subject_id)
    if store.is_discussion(subject):
        raise HTTPException(400, "A book club has no course map or study plan. To work through a book on a schedule, make a "
                                 "new subject for it.")
    return subject


def _plan_payload(subject_id: str, pl: dict | None, full: bool = False) -> dict:
    if not pl:
        try:
            course = plan.load_course(subject_id)
        except store.DamagedFile:  # there is a map, and no plan can be built from it: the map's editor says why
            return {"exists": False, "has_course": False, "map_broken": True}
        # "book": the plan to build would be a book's, which the Plan tab words differently.
        return {"exists": False, "has_course": course is not None, **({"book": True} if plan.is_book(course) else {})}
    text = coursemap.course_text(subject_id)
    course = today.course_map(subject_id, text)
    out = {"exists": True, **plan.summary(pl, days=7), "timer": today.timer(pl),
           "map_changes": replan.differs(pl, course, coursemap.version(text), plan.study_date())}
    out["today"]["entries"] = today.with_steps(pl, out["today"]["entries"], course)
    if full:
        out["units"] = plan.units(pl, course)
    return out


@router.get("/api/subjects/{subject_id}/plan")
def get_plan(subject_id: str, full: bool = False):
    subject_or_404(subject_id)
    return _plan_payload(subject_id, plan.current(subject_id), full)


@router.get("/api/subjects/{subject_id}/plan/calendar")
def get_plan_calendar(subject_id: str):
    """The plan day by day, from its first day to the exam, for the Calendar tab."""
    subject_or_404(subject_id)
    pl = plan.current(subject_id)
    if not pl:
        return _plan_payload(subject_id, None)
    out = {"exists": True, "provider": plan.provider(pl), **plan.calendar(pl)}
    course = today.course_map(subject_id)
    for d in out["days"]:
        if d["date"] == out["today"]:
            d["entries"] = today.with_steps(pl, d["entries"], course)
    return out


@router.post("/api/subjects/{subject_id}/plan")
def build_plan(subject_id: str, body: PlanBuild):
    """Build a plan from the course map. One that is there already is only replaced when asked to, and kept as a copy."""
    _course_subject(subject_id)
    if not body.replace and plan.plan_path(subject_id).exists():
        raise HTTPException(409, "There is a plan already. A new one starts with nothing ticked off; the present one is kept, "
                                 "and you can put it back.")
    with _in_words():
        pl = plan.build(subject_id, body.exam_date, body.weekday_min, body.weekend_min, today_min=body.today_min,
                        questions_first=body.questions_first)
    tell_tutor(subject_id, "The learner has just built a new study plan. Call get_plan before you say anything about it.")
    return _plan_payload(subject_id, pl, full=True)


@router.patch("/api/subjects/{subject_id}/plan")
def patch_plan(subject_id: str, body: PlanPatch):
    subject_or_404(subject_id)
    if not plan.plan_path(subject_id).exists():
        raise HTTPException(404, "No plan yet")
    with _in_words():
        if body.day_to:
            pl = plan.set_days(subject_id, body.day or body.day_to, body.day_to, body.day_min)["plan"]
        else:
            pl = plan.update_settings(subject_id, body.exam_date, body.weekday_min, body.weekend_min, body.day, body.day_min,
                                      body.questions_first)
    _tell_changed(subject_id, pl, "The learner changed the plan's dates or study time." if body.questions_first is None else
                  f"The learner changed the plan's settings. {plan.order_text(pl)}")
    return _plan_payload(subject_id, pl, full=True)


def _tell_changed(subject_id: str, pl: dict, what: str) -> None:
    tell_tutor(subject_id, f"{what} {plan.pace_text(plan.summary(pl, days=0))} Call get_plan if you need the days.")


# (A code in the course map, and so an item's id, may have a slash in it.)
_ITEM = "/api/subjects/{subject_id}/plan/tasks/{task_id:path}"


@router.get(_ITEM)
def get_plan_item(subject_id: str, task_id: str):
    """One item, whatever day it is planned on, with where it happens and what to do: for opening it by itself."""
    subject_or_404(subject_id)
    with _in_words():
        pl = plan._needed(plan.current(subject_id))
        return today.item(pl, task_id, today.course_map(subject_id))


@router.post(_ITEM + "/done")
def plan_task_done(subject_id: str, task_id: str, body: PlanDone):
    """Tick an item off, or say what else became of it (see today.finish)."""
    subject_or_404(subject_id)
    part = body.part if body.part is not None or body.minutes or body.count or body.total else False
    with _in_words():
        out = today.finish(subject_id, task_id, part=part, minutes=body.minutes, count=body.count,
                           spent=body.spent, correct=body.correct, total=body.total, missed=body.missed, note=body.note,
                           outcome=body.outcome, seen=body.seen)
    if not out["was_done"] or body.total:
        score = f", with a score of {body.correct} out of {body.total}" if body.total else ""
        tell_tutor(subject_id, f"On the Plan tab: {today.what_became(out)}{score}.")
    return {**_plan_payload(subject_id, out["plan"]), "added": [t["title"] for t in out["added"]],
            "removed": [t["title"] for t in out["removed"]], "along": [t["title"] for t in out["along"]],
            "again": out["again"], "timer_forgotten": out["forgotten"]}


@router.post(_ITEM + "/score")
def plan_task_score(subject_id: str, task_id: str, body: PlanScore):
    """Put an item's score in, or right, for all that has been done of it so far. Ticks nothing off."""
    subject_or_404(subject_id)
    with _in_words():
        out = plan.score(subject_id, task_id, body.correct, body.total, body.estimated, body.missed)
    tell_tutor(subject_id, f"On the Plan tab, the score of {out['task']['title']} is now {body.correct} out of {body.total}.")
    return {**_plan_payload(subject_id, out["plan"]), "added": [t["title"] for t in out["added"]],
            "removed": [t["title"] for t in out["removed"]]}


@router.post(_ITEM + "/time")
def plan_task_time(subject_id: str, task_id: str, body: PlanTime):
    """Put right how long what was last done of an item took. Ticks nothing off."""
    subject_or_404(subject_id)
    with _in_words():
        return _plan_payload(subject_id, plan.set_time(subject_id, task_id, body.spent))


@router.post(_ITEM + "/undo")
def plan_task_undo(subject_id: str, task_id: str, body: PlanUndo | None = None):
    """Take back the last tick on an item, or put back one that was left out."""
    subject_or_404(subject_id)
    with _in_words():
        pl = today.take_back(subject_id, task_id, any_day=bool(body and body.any_day))
    t = plan._find(pl, task_id)
    tell_tutor(subject_id, f"On the Plan tab, the learner took back what they last said about {t['title']}: "
                           f"{plan._fmt_min(plan.remaining(t))} of it are still to do.")
    return _plan_payload(subject_id, pl)


@router.post(_ITEM + "/skip")
def plan_task_skip(subject_id: str, task_id: str):
    """Leave an item out of the plan, with what makes no sense without it."""
    subject_or_404(subject_id)
    with _in_words():
        out = today.finish(subject_id, task_id, outcome="skipped")
    tell_tutor(subject_id, f"On the Plan tab: {today.what_became(out)}.")
    return {**_plan_payload(subject_id, out["plan"]), "along": [t["title"] for t in out["along"]]}


@router.post(_ITEM + "/unskip")
def plan_task_unskip(subject_id: str, task_id: str):
    """Put an item back on the plan, with what was left out along with it."""
    subject_or_404(subject_id)
    with _in_words():
        out = plan.skip(subject_id, task_id, back=True)
    back = ", ".join(t["title"] for t in [out["task"], *out["along"]])
    tell_tutor(subject_id, f"On the Plan tab, the learner put back on the plan: {back}.")
    return {**_plan_payload(subject_id, out["plan"]), "along": [t["title"] for t in out["along"]]}


@router.post("/api/subjects/{subject_id}/plan/timer")
def plan_timer(subject_id: str, body: PlanTimer):
    """The learner's own timer on an item: what it says is what the item took, when it is ticked off."""
    subject_or_404(subject_id)
    with _in_words():
        return _plan_payload(subject_id, today.time_step(subject_id, body.task, body.on))


@router.post("/api/subjects/{subject_id}/plan/times")
def plan_times(subject_id: str, body: PlanTimes):
    """Plan the rest of a kind of item by the time such items have really taken (see "time_hints")."""
    subject_or_404(subject_id)
    with _in_words():
        pl = plan.go_by_times(subject_id, body.kind, body.back)
    _tell_changed(subject_id, pl, "The learner had the plan's times changed to what things really take them.")
    return _plan_payload(subject_id, pl, full=True)


@router.get("/api/subjects/{subject_id}/plan/versions")
def plan_versions(subject_id: str):
    """The plans that were replaced and kept, newest first."""
    subject_or_404(subject_id)
    return plan.plan_copies(subject_id)


@router.post("/api/subjects/{subject_id}/plan/restore")
def plan_restore(subject_id: str, body: PlanRestore):
    """Put a kept plan back. The one it replaces is kept in turn."""
    _course_subject(subject_id)
    try:
        pl = plan.restore(subject_id, body.id)
    except KeyError:
        raise HTTPException(404, "That plan isn't kept any more")
    _tell_changed(subject_id, pl, f"The learner put an earlier study plan back. {plan.order_text(pl)}".rstrip())
    return _plan_payload(subject_id, pl, full=True)


@router.post("/api/subjects/{subject_id}/plan/from-map")
def plan_from_map(subject_id: str, body: PlanFromMap):
    """What the changed course map would change in the plan, or, with "apply", change it. Everything done is kept."""
    subject_or_404(subject_id)
    with _in_words():
        out = replan.with_map(subject_id, body.renamed, body.version, save=body.apply)
    pl = out.pop("plan")
    if not body.apply:
        return {"applied": False, **out}
    _tell_changed(subject_id, pl, f"The plan now follows the changed course map: {len(out['added'])} items added, "
                                  f"{len(out['removed'])} removed, {len(out['retimed'])} with other times.")
    return {"applied": True, **out, "plan": _plan_payload(subject_id, pl, full=True)}


# ---------------------------------------------------------------------------
# The course map (course.json), which a plan is built from
# ---------------------------------------------------------------------------


class CourseEdit(Sent):
    """A map as text, saved exactly as typed, or as data (from the table editor), with codes filled in where they lack."""
    text: str | None = Field(default=None, max_length=2_000_000)
    course: dict | None = None
    version: str | None = None  # the version the edit started from: a map changed since isn't overwritten


class CourseTable(Sent):
    text: str = Field(max_length=2_000_000)
    kind: Literal["course", "book"] | None = None
    columns: list[str | None] | None = Field(default=None, max_length=200)  # what each column is, if the learner says so


class CourseDraft(Sent):
    source: str = Field(default="", max_length=400_000)
    material_id: str | None = None


def _course_report(course: dict | None, problems: list[dict]) -> dict:
    """What to tell the learner about a map: errors keep the planner from using it, warnings don't."""
    def said(level: str) -> list[str]:
        return [f"{p['message']}. {p['suggestion']}".strip() if p["suggestion"] and level == "warning" else p["message"]
                for p in problems if p["level"] == level]
    errors = said("error")
    usable = course is not None and not errors
    return {"errors": errors, "warnings": said("warning"), "problems": problems,
            "summary": plan.course_summary(course) if usable else "",
            # The minutes of work that a plan from this map would hold: a mistake in the numbers shows here first.
            "work_min": sum(t["minutes"] for t in plan.build_tasks(course, plan.VIDEO_SPEED) if not t.get("flex"))
            if usable else None}


def _map_state(subject_id: str, text: str, course: dict | None, problems: list[dict]) -> dict:
    """A saved map as the page's editor needs it: as data, with its version, and what it would change in the plan."""
    usable = course if course is not None and not any(p["level"] == "error" for p in problems) else None
    version = coursemap.version(text)
    try:
        pl = plan.load_plan(subject_id)
        changes = replan.differs(pl, usable, version, plan.study_date()) if pl else None
    except store.DamagedFile:  # the map can be edited all the same: the Plan tab says what is wrong with the plan
        changes = None
    return {"text": text, "course": course, "version": version, **_course_report(course, problems),
            "has_plan": plan.plan_path(subject_id).exists(), "map_changes": changes}


@router.get("/api/subjects/{subject_id}/course")
def get_course(subject_id: str):
    subject_or_404(subject_id)
    text = plan.course_text(subject_id)
    if not text.strip():
        return {"exists": False, "text": "", "errors": [], "warnings": [], "summary": "",
                "has_plan": plan.plan_path(subject_id).exists()}
    return {"exists": True, **_map_state(subject_id, text, *coursemap.read_text(text))}


@router.put("/api/subjects/{subject_id}/course")
def put_course(subject_id: str, body: CourseEdit, check: bool = False):
    """Save the course map, or with ?check=1 only say what is wrong with it. One the planner can't use is
    never saved: the answer lists what to fix. names_taken: the plan has taken the change over by itself, because it is
    only one of names. What else would change in the plan is in map_changes, and waits for the learner."""
    _course_subject(subject_id)
    if body.course is not None:
        text = coursemap.to_text(coursemap.tidy(body.course))
    elif body.text is not None:
        text = body.text
    else:
        raise HTTPException(400, "There is no course map in the request.")
    course, problems = coursemap.read_text(text)
    report = _course_report(course, problems)
    if check or course is None or report["errors"]:
        return {"saved": False, "text": text, "course": course, **report}
    with _in_words():
        coursemap.save_course_text(subject_id, text, body.version)
    out = {"saved": True, "names_taken": False, **_map_state(subject_id, plan.course_text(subject_id), course, problems)}
    if out["has_plan"] and not out["map_changes"]:
        try:
            out["names_taken"] = replan.take_words(subject_id)
        except store.DamagedFile:  # (the Plan tab says what is wrong with the plan)
            pass
    if out["map_changes"] or out["names_taken"]:
        tell_tutor(subject_id, "The learner has changed the course map. " + (
            "The study plan has taken that over." if out["names_taken"] else
            "The study plan doesn't follow it yet: that is on the Plan tab."))
    return out


@router.post("/api/subjects/{subject_id}/course/table")
def read_table(subject_id: str, body: CourseTable):
    """Units and modules out of a pasted table or list, for the learner to check. Nothing is saved."""
    _course_subject(subject_id)
    with _in_words():
        got = maptable.read_table(body.text, body.kind, body.columns)
    course = got["course"]
    return {"course": course, "columns": got["columns"], "fields": maptable.SAID, "rows": got["rows"],
            "not_understood": got["problems"], **_course_report(course, coursemap.problems(course) if course else [])}


def _material_outline(rec: dict) -> str:
    """What a material says about how its course is laid out: its contents page and its running headers."""
    lines = [f"From the study material {rec['name']} ({rec['page_count']} pages)."]
    if rec.get("contents"):
        lines += ["Its contents page:", rec["contents"]]
    sections = [s for s in rec.get("sections") or [] if s.get("label")][:400]
    if sections:
        lines += ["Its running page headers, with the pages each covers:"]
        lines += [f"- {s['label']} (pages {s['start']} to {s['end']})" for s in sections]
    return "\n".join(lines)


# For the cost shown before a draft: about how many tokens the instructions take, and Claude's thinking and the frame of its
# answer; how many characters there are to a token; and what it writes for a line of the source, which is a module at most.
DRAFT_IN, DRAFT_OUT, CHARS_A_TOKEN, LINE_OUT = 1_500, 1_500, 3.5, 70


def _draft_estimate(source: str) -> dict:
    """About what a draft from this source costs. dollars: None for a model with no price listed in cost.py."""
    lines = sum(1 for line in source.splitlines() if line.strip())
    dollars = cost.price(config.MODEL, DRAFT_IN + int(len(source) / CHARS_A_TOKEN),
                         min(reader.MAX_REPLY_TOKENS, DRAFT_OUT + LINE_OUT * lines))
    return {"dollars": None if dollars is None else round(dollars, 3)}


@router.post("/api/subjects/{subject_id}/course/draft")
async def draft_course(subject_id: str, body: CourseDraft, estimate: bool = False):
    """Have Claude draft a course map from the course's own description, or with ?estimate=1 only say about what that would
    cost. Nothing is saved: the draft goes back to the page for the learner to check, correct and save."""
    await asyncio.to_thread(_course_subject, subject_id)
    parts = [body.source.strip()] if body.source.strip() else []
    if body.material_id:
        # The contents page and running headers are all it needs: not the pages themselves.
        records = await asyncio.to_thread(store.material_summaries, subject_id)
        rec = next((r for r in records if r["id"] == body.material_id), None)
        if rec is None:
            raise HTTPException(404, "No such material")
        parts.append(_material_outline(rec))
    if not parts:
        raise HTTPException(400, "Paste the course's contents page or syllabus, or choose a material, to draft from.")
    if estimate:
        return _draft_estimate("\n\n".join(parts))
    try:
        course, left_out, usage = await reader.draft_course("\n\n".join(parts))
    except Exception as e:  # noqa: BLE001 - the learner is told why
        raise HTTPException(422 if isinstance(e, reader.ReaderError) else 502, claude_problem(e))
    await asyncio.to_thread(cost.record, "draft", subject_id, "course map", usage)
    return {"text": coursemap.to_text(course), "course": course, "note": left_out, "cost": round(usage["cost"], 4),
            **_course_report(course, coursemap.problems(course))}
