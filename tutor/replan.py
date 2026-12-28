"""A study plan follows its course map: when the map has changed since the plan was built, the plan takes the changes
over and keeps everything the learner has done.

The items are worked out anew from the map and matched with the plan's own, by module code and what the item is. A module
that seems to have a new code, or a new title under its old code, is asked about if anything has been done on it: taking
one module for another would tick off work that wasn't done. (One that had no title before is still the same with one.)
Items that were done but are no longer in the map stay in the plan as history: "gone" holds the title of their module, by
which they are known again if it comes back to the map, or True if they belong to nothing in it any more. The exam date,
the daily times and the log stay as they are.
"""

from __future__ import annotations

import copy
import difflib
import re
from collections import Counter
from datetime import date

from . import plan as P
from . import coursemap, store

# What the learner has done or decided about an item, as opposed to what the map says about it.
_OWN = ("done", "done_on", "done_min", "result", "scores", "note", "covered_on", "skipped_on", "skipped_with", "skipped_for")


class Unanswered(ValueError):
    """There are modules it can't match by itself (see follow)."""


def _words(title: str) -> list[str]:
    return re.findall(r"[^\W_]+", title.casefold())


def _alike(a: str, b: str) -> bool:
    """Whether two titles are the same but for small changes: a word added, another spelling. "Leases, part 1" and
    "Leases, part 2" are not."""
    x, y = _words(a), _words(b)
    if [w for w in x if re.fullmatch(r"\d+|[ivx]+", w)] != [w for w in y if re.fullmatch(r"\d+|[ivx]+", w)]:
        return False
    return bool(x and y) and (set(x) <= set(y) or set(y) <= set(x)
                              or difflib.SequenceMatcher(None, " ".join(x), " ".join(y)).ratio() >= 0.8)


def _fits(a: str, b: str) -> bool:
    """Whether two titles under the same code can be the same module's: they are alike, or it had none, or has none now."""
    return not _words(a) or not _words(b) or _alike(a, b)


def _touched(t: dict) -> bool:
    """Whether the learner has done or decided anything about an item."""
    return bool(t["done"] or t["done_min"] or t.get("result") or t.get("note") or t.get("covered_on") or t.get("skipped_on"))


def _titles(tasks: list[dict]) -> dict[str, str]:
    """The modules and exams that a list of items goes over: {code: title}. (Every module has a teach-back that names it,
    but for one that was finished already and is only reworked.)"""
    out = {}
    for t in tasks:
        code = _of(t)
        if not code:
            continue
        if t.get("gone"):
            out.setdefault(code, t["gone"])
        elif t["kind"] == "teachback":
            out[code] = t["title"].removeprefix(f"Teach back {code}").strip()
        elif t["kind"] == "rework" and not _from_score(t):
            out.setdefault(code, t["title"].removeprefix(f"Rework {code}").strip())
        elif t["kind"] == "exam":
            out[code] = re.sub(r" \([^()]*\)$", "", t["title"])
    return {code: "" if title == code else title for code, title in out.items()}  # (its code alone: it has no title)


def _from_score(t: dict) -> bool:
    """A rework that a low score added, not the map."""
    return t["kind"] == "rework" and t.get("after") == f"{t.get('module')}-review"


def _of(t: dict) -> str | None:
    """The module or exam an item belongs to."""
    if t.get("gone") is True:
        return None
    return t.get("module") or (t["id"] if t["kind"] == "exam" else
                               t["id"].removesuffix("-review") if t["kind"] == "exam_review" else None)


def _match(old: list[dict], now: dict[str, str], unit_of: dict[str, str], exams: set[str],
           renamed: dict[str, str | None]) -> tuple[dict[str, str | None], list[dict]]:
    """Which module (or exam) of the changed map each of the plan's is: ({old code: new code, or None if it is gone}, what
    has to be asked first). now: the map's {code: title}. unit_of: its {module: its unit}. exams: which codes, the plan's
    and the map's, are an exam's."""
    was = _titles(old)
    same: dict[str, str | None] = {code: to or None for code, to in renamed.items() if code in was}

    def open_to(code: str) -> list[str]:
        taken = set(same.values())
        return [c for c in now if c not in taken and (c in exams) == (code in exams)]

    for code, to in same.items():
        olds = [c for c in same if same[c] == to]
        if to and (to not in now or (to in exams) != (code in exams)):
            raise ValueError(f"There is no {'exam' if code in exams else 'module'} {to} in the course map.")
        if to and len(olds) > 1:
            raise ValueError(f"{' and '.join(olds)} can't both be {to} now.")

    # With an "Introduction" in every unit, code and title say little once the units are numbered anew: it is the one in the
    # unit that the others of its own have gone to.
    unit = {_of(t): t.get("unit") for t in old if t.get("module")}
    called, codes, went = {code: tuple(_words(title)) for code, title in was.items() if code in unit}, {}, {}
    for code, title in now.items():
        codes.setdefault(tuple(_words(title)), []).append(code)
    often = Counter(called.values())
    for code, name in called.items():
        if name and often[name] == 1 == len(codes.get(name, [])):
            went.setdefault(unit[code], Counter())[unit_of.get(codes[name][0])] += 1
    for code, name in called.items():
        if name and code not in same and len(codes.get(name, [])) > 1 and unit[code] in went:
            there = [c for c in open_to(code) if c in codes[name] and unit_of.get(c) == went[unit[code]].most_common(1)[0][0]]
            if len(there) == 1:
                same[code] = there[0]
    for code, title in was.items():
        if code not in same and code in open_to(code) and _fits(now[code], title):
            same[code] = code
    # Not under its old code: modules get renumbered, so the same title elsewhere, or nearly the same, says more than the
    # same code with another title on it.
    for find in (lambda code, title: [c for c in open_to(code) if _words(title) and _words(now[c]) == _words(title)],
                 lambda code, title: [c for c in open_to(code) if _alike(now[c], title)],
                 lambda code, title: [c for c in open_to(code) if c == code]):
        for code, title in was.items():
            found = find(code, title) if code not in same else []
            if found:  # (of several with the same title, the first: they are asked about in any case)
                same[code] = found[0]
    ask = []
    for code, title in was.items():
        to, done = same.setdefault(code, None), [t for t in old if _of(t) == code and _touched(t)]
        if to and done and code not in renamed and not (to == code and _fits(now[code], title)):
            ask.append({"old": code, "old_title": title, "new": to, "new_title": now[to],
                        "what": "exam" if code in exams else "module", "items": [t["title"] for t in done]})
    return same, ask


def _new_ids(old: list[dict], new: list[dict], same: dict[str, str | None], unit_of: dict[str, str]) -> dict[str, str]:
    """{id of an item in the plan: its id by the changed map}, where the two are the same item. unit_of: the map's
    {module: its unit}."""
    ids = {t["id"] for t in new}
    units: dict[str, set] = {}  # a unit goes where its modules went
    for t in old:
        if t.get("module"):
            units.setdefault(t.get("unit"), set()).update(filter(None, [unit_of.get(same.get(t["module"]) or "")]))
    out, used = {}, set()
    for t in old:
        code = _of(t)
        if code is not None:
            to = same.get(code)
        elif t.get("unit"):
            code = t["unit"]
            went = units.get(code, set() if t.get("gone") else {code})  # (none of its modules is on the plan: go by the code)
            to = code if code in went else next(iter(went)) if len(went) == 1 else None
        else:
            code = to = ""
        rest = t["id"][len(code):] if t["id"].startswith(code) else None
        if to is not None and rest is not None and to + rest in ids - used:
            out[t["id"]] = to + rest
            used.add(to + rest)
    return out


def follow(plan: dict, course: dict, today: date, renamed: dict[str, str | None] | None = None) -> tuple[dict, dict]:
    """The plan as the changed map has it (still to be laid out), and a report of what that changes. The plan given stays
    as it is.

    renamed: the learner's answers to the report's questions, {old code: new code, or None if it is another module}.
    The report: {added, removed, done_but_gone: [{task, title, minutes}], retimed: [{task, title, before, after}],
    renamed: [{old, new, title}], moved: [{task, title}] (see _moved), kept, done, questions: [{old, old_title, new,
    new_title, what, items}]}."""
    if P.is_book(plan) != P.is_book(course):
        raise ValueError("The course map is " + ("a book's now, and this plan is a course's" if P.is_book(course) else
                         "a course's now, and this plan is a book's") + ". Build the plan again instead: this one is kept.")
    renamed = renamed or {}
    old, out = plan["tasks"], copy.deepcopy(plan)
    new = P.build_tasks(course, plan.get("video_speed") or P.VIDEO_SPEED, bool(plan.get("questions_first")))
    unit_of = {m["code"]: u["code"] for u in course["units"] for m in u["modules"]}
    exams = {t["id"] for t in [*old, *new] if t["kind"] == "exam"}
    now = {**{m["code"]: m["title"] for u in course["units"] for m in u["modules"]},
           **{code: title for code, title in _titles(new).items() if code in exams}}
    same, ask = _match(old, now, unit_of, exams, renamed)
    ids = _new_ids(old, new, same, unit_of)
    by_new = {ids[t["id"]]: t for t in out["tasks"] if t["id"] in ids}

    added, retimed = [], []
    for t in new:
        takes = (plan.get("takes") or {}).get(t["kind"])
        if takes:
            P._take_times(t, takes)
        was = by_new.get(t["id"])
        if was is None:
            if not t.get("flex"):
                added.append(_brief(t))
            continue
        t.update({k: was[k] for k in _OWN if k in was})
        if was.get("gone"):  # it is back in the map
            t.pop("skipped_on", None)
        if was["done"] or was.get("planned_min", was["minutes"]) == t.get("planned_min", t["minutes"]):
            t.pop("planned_min", None)
            t.update({k: was[k] for k in ("minutes", "planned_min") if k in was})
            continue
        if not t.get("flex"):
            retimed.append({"task": t["id"], "title": t["title"], "before": was["minutes"], "after": t["minutes"]})
        if was["done_min"]:  # as much of it is done as before: so many of its questions, or the same share
            share = was["done_min"] / was["minutes"]
            if P.holds(was) and P.holds(t):
                share *= P.holds(was) / P.holds(t)
            t["done_min"] = min(t["minutes"] - min(10, t["minutes"] // 2), max(1, round(share * t["minutes"])))

    # What is no longer in the map goes, unless something was done about it.
    removed, gone, history, taken = [], [], [], {t["id"] for t in new}
    logged, was_called = {e["task"] for e in out.get("log", [])}, _titles(old)
    for t in out["tasks"]:
        if t["id"] in ids:
            continue
        old_id, code = t["id"], _of(t)
        to = same.get(code) if code else None
        if _from_score(t) and to:
            _keep_rework(t, to, unit_of.get(to), new)
        elif not (t["done"] or t["done_min"] or t.get("result") or old_id in logged):
            if P.is_open(t) and not t.get("flex"):
                removed.append(_brief(t))
            continue
        else:
            if not t.get("gone"):
                gone.append(_brief(t))
                t["gone"] = was_called.get(code) or True
            if not t["done"]:  # the part that was done counts; the rest isn't planned any more
                t.setdefault("skipped_on", today.isoformat())
            if to and t.get("module"):  # its module is still there, without this item
                t.update(id=to + old_id.removeprefix(code), module=to, unit=unit_of.get(to), gone=now[to] or to,
                         title=t["title"].replace(code, to, 1))
            elif code and (code in now or code in renamed):  # its code is another module's now, which it must never pass for
                t.update(id=f"{old_id}-old", gone=True)
                t.pop("module", None)
            name, n = t["id"], 2
            while t["id"] in taken:
                t["id"], n = f"{name}{n}", n + 1
            history.append(t)
        ids[old_id] = t["id"]
        taken.add(t["id"])
    out["tasks"] = new + history

    for t in out["tasks"]:
        if t.get("skipped_with"):
            t["skipped_with"] = ids.get(t["skipped_with"], t["skipped_with"])
    out["log"] = [{**e, "task": ids[e["task"]]} for e in out.get("log", []) if e["task"] in ids]
    if (out.get("active") or {}).get("task") not in ids:
        out.pop("active", None)
    elif out.get("active"):
        out["active"]["task"] = ids[out["active"]["task"]]
    out["provider"] = P.provider(course)
    out["course"] = f"{P.provider(course)} {course.get('version', '')}".strip()

    current = {t["id"] for t in new}
    kept = [t for t in old if not t.get("flex") and ids.get(t["id"]) in current]
    return out, {"added": added, "removed": removed, "retimed": retimed, "done_but_gone": gone,
                 "renamed": [{"old": o, "new": n, "title": now[n]} for o, n in same.items() if n and n != o],
                 "moved": _moved([(t, ids[t["id"]]) for t in kept if P.is_open(t)], new, now),
                 "kept": len(kept), "done": sum(1 for t in kept if t["done"]), "questions": ask}


def _moved(was: list[tuple[dict, str]], new: list[dict], now: dict[str, str]) -> list[dict]:
    """The modules, exams and unit tests still to do in their new order, from the first to the last that has another place
    than on the plan: [] if none has. was: the plan's items that are still to do, each with its id by the changed map."""
    by_id, still = {t["id"]: t for t in new}, {to for _, to in was}
    before, after = {}, {}  # each by the first of its items, and with the day that one is pinned to
    for t, to in was:
        before.setdefault(_of(by_id[to]) or by_id[to].get("unit"), t.get("pin"))
    for t in new:
        if t["id"] in still:
            after.setdefault(_of(t) or t.get("unit"), t)
    old, order = list(before.items()), [(k, t.get("pin")) for k, t in after.items()]
    while order and old[0] == order[0]:
        del old[0], order[0]
    while order and old[-1] == order[-1]:
        del old[-1], order[-1]
    return [{"task": t["id"], "title": P.called({"code": t["module"], "title": now[t["module"]]}) if t.get("module") else
             t["title"]} for t in (after[k] for k, _ in order)]


def _brief(t: dict) -> dict:
    return {"task": t["id"], "title": t["title"], "minutes": P.remaining(t) or t["minutes"]}


def _stands(plan: dict, today: date) -> dict:
    s = P.summary(plan, today, days=0)
    return {k: s[k] for k in ("status", "overflow_min", "main_finish", "content_finish")}


def _keep_rework(t: dict, module: str, unit: str | None, new: list[dict]) -> None:
    """Put a rework that a low score added after its module's session on misses, as it was."""
    after = f"{module}-review"
    at = next((i + 1 for i, x in enumerate(new) if x["id"] == after), len(new))
    t.update(id=f"{module}-rework", module=module, unit=unit, after=after, title=t["title"].replace(t["module"], module, 1))
    if t.pop("gone", None):
        t.pop("skipped_on", None)
    new.insert(at, t)


def _to_see(plan: dict, report: dict) -> dict | None:
    """How much of a report (see follow) is for the learner to look at before the plan takes it over, in numbers: {added,
    removed, retimed, renamed, moved, done_but_gone, questions}. None if nothing is."""
    if "map" not in plan:
        # Plans used to have a session on misses for every module, even one without questions, and a finished unit's test and
        # reworks once more for each exam that covers it: no change of the map.
        asked = {t["module"] for t in plan["tasks"] if t["kind"] in P.QUESTION_SETS}
        idle = {t["id"] for t in plan["tasks"] if t["kind"] == "review" and t.get("module") and t["module"] not in asked
                or re.search(r"-(practice|practice-review|rework)-\d+$", t["id"])}
        report = {**report, **{k: [r for r in report[k] if r["task"] not in idle] for k in ("removed", "done_but_gone")}}
    n = {k: len(report[k]) for k in ("added", "removed", "retimed", "renamed", "moved", "done_but_gone", "questions")}
    return n if any(n.values()) else None


def differs(plan: dict, course: dict | None, version: str, today: date) -> dict | None:
    """How a plan differs from the course map as it is now, in numbers (see _to_see). None if there is nothing for the
    learner to look at, or no map to take it from."""
    if not course or plan.get("map") == version or P.is_book(plan) != P.is_book(course):
        return None
    return _to_see(plan, follow(plan, course, today)[1])


@store.locked
def take_words(subject_id: str, today: date | None = None) -> bool:
    """When the changed map only calls things otherwise (a title put right, another name for the platform), the plan takes
    that over by itself. Returns whether it did: not when there is anything the learner should look at first (see differs),
    nor when nothing on the plan reads differently."""
    today = today or P.study_date()
    plan, text = P.current(subject_id, today), coursemap.course_text(subject_id)
    course = P.load_course(subject_id, text)
    if not plan or not course or P.is_book(plan) != P.is_book(course):
        return False
    new, report = follow(plan, course, today)

    def reads(p: dict) -> tuple:  # (what is done keeps the place and the words of the order it was done in)
        return P.provider(p), {t["id"]: (t["title"], not t["done"] and t["detail"], P.holds(t)) for t in p["tasks"]}

    if _to_see(plan, report) or reads(new) == reads(plan):
        return False
    if "map" not in plan:  # the sessions on misses that an older plan had for nothing go with this (see _to_see)
        P.keep_copy(subject_id, "taking over the changed course map")
    new["map"] = coursemap.version(text)
    P.pack(new, today)
    P.save_plan(subject_id, new)
    return True


@store.locked
def with_map(subject_id: str, renamed: dict[str, str | None] | None = None, seen: str | None = None,
             save: bool = False, today: date | None = None) -> dict:
    """What taking the course map over would change in the plan (see follow), or, with save, do it: the plan as it was
    is kept as a copy. seen: the version of the map the learner has looked at. Returns the report, with the map's
    version, how the plan stands before and after ({status, overflow_min, main_finish, content_finish}) and the plan as it
    would be, or is, now."""
    today = today or P.study_date()
    plan = P._needed(P.current(subject_id, today))
    text = coursemap.course_text(subject_id)
    version = coursemap.version(text)
    if seen is not None and seen != version:
        raise coursemap.Stale("The course map has changed since you looked at it. Look at what would change again.")
    course = P.load_course(subject_id, text)
    if not course:
        raise ValueError("This subject has no course map any more, so the plan stays as it is.")
    new, report = follow(plan, course, today, renamed)
    new["map"] = version
    P.pack(new, today)
    if save:
        if report["questions"]:
            asked = ", ".join(q["old"] for q in report["questions"])
            raise Unanswered(f"Say first which of the map's modules these are now: {asked}.")
        P.keep_copy(subject_id, "taking over the changed course map")
        P.save_plan(subject_id, new)
    return {**report, "version": version, "before": _stands(plan, today), "after": _stands(new, today), "plan": new}
