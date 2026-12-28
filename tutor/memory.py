"""What the tutor remembers from one session to the next, besides the topic tracker.

The review list (progress.json, "review"): things to bring back. A misconception that came out, a question missed or
only got with help, something the tutor promised to return to. The app keeps the dates: an item comes back after a day,
and after longer each time the learner gets it alone, until it has stuck. What is due is given to the tutor when a
session starts, a few at a time and not the same ones every day, so nothing is owed forever and nothing is forgotten.

Causes (progress.json, "causes"): why questions were missed, in the tutor's few words for it ("direction of a payable
change"), counted over the sessions. The same gap can hide behind a dozen different questions; put right one question at
a time, it stays. Counted, it shows, and goes on the review list by itself.

Notes about the learner (progress.json, "notes", for one subject; learner.json, for all of them): how they want to be
taught ("never assume I've read the chapter", "Fahrenheit first"). They don't expire. The learner can see, change and
delete them in the app.

Handing over: which sessions of a subject are open (progress.json, "open"), so that the notes of the last one are saved
before the next one starts.
"""

from __future__ import annotations

import re
from datetime import date, timedelta

from . import plan, store
from .config import DATA_DIR

KINDS = ("misconception", "question", "promise", "open")
RESULTS = ("alone", "helped", "missed", "drop")
SHOWN = 4  # how many due items a session is given
MAX_NOTES = 40
MAX_NOTE = 300


# ---------------------------------------------------------------------------
# When things come back
# ---------------------------------------------------------------------------


def days_left(subject_id: str, today: date | None = None) -> int | None:
    """Days until the exam a subject is studied for. None if there isn't one, or it has been."""
    study_plan = plan.load_plan(subject_id)
    if not study_plan or plan.is_book(study_plan):  # (a book's date is when to have finished it, not a test of it)
        return None
    days = (date.fromisoformat(study_plan["exam_date"]) - (today or store.study_date())).days
    return days if days > 0 else None


def gaps(left: int | None = None) -> tuple[int, int, int]:
    """After how many days something comes back, once it has been got alone no times, once and twice running; the third
    time, it has stuck. The longest gap is a fifth of the time left to the exam, and three weeks at most: about what
    kept best in the studies of it (Cepeda and others, 2008). Too long a gap costs far less than too short a one, so
    something nobody got to can simply wait its turn."""
    longest = 21 if left is None else max(1, min(21, round(left / 5)))
    return 1, max(1, round(longest / 3)), longest


def retention_days(left: int | None = None) -> int:
    """How long after a topic was first demonstrated getting it again shows that it has lasted: a week, or less when the
    exam is near."""
    return max(2, min(7, gaps(left)[2]))


# ---------------------------------------------------------------------------
# The review list
# ---------------------------------------------------------------------------


def _clean(text: str, limit: int = 600) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "…"


def _new_id(items: list[dict]) -> str:
    return f"r{1 + max((int(i['id'][1:]) for i in items if re.fullmatch(r'r[0-9]+', str(i.get('id')))), default=0)}"


def _due(today: date, days: int) -> str:
    return (today + timedelta(days=days)).isoformat()


def _take_in_old_lists(prog: dict, today: date) -> bool:
    """Weak spots and open items used to be two lists that every session's summary rewrote whole. Put them on the
    review list, once. (They stay where they were too, for a copy of the app from before this.)"""
    if "review" in prog:
        return False
    items = prog["review"] = []
    old = prog.get("left_off") or {}
    for kind, texts in (("question", old.get("weak_spots")), ("open", old.get("open_items"))):
        for text in texts or []:
            if _clean(text) and not _same(items, text):
                items.append({"id": _new_id(items), "kind": kind, "ask": _clean(text), "created": old.get("updated") or
                              today.isoformat(), "due": today.isoformat(), "step": 0, "tries": []})
    return bool(items)


def _alike(a: str, b: str, share: float) -> bool:
    """Whether two short texts are made of nearly the same words. One can say a little more than the other, but no word may
    stand where the other has a different one: "payable" for "receivable" makes it another question, often the opposite."""
    x, y = store.key_words(a), store.key_words(b)
    return bool(x and y) and (x <= y or y <= x) and len(x & y) >= share * max(len(x), len(y))


def _same(items: list[dict], ask: str) -> dict | None:
    """An item still on the list that asks the same thing in nearly the same words."""
    return next((i for i in items if not i.get("done") and _alike(i["ask"], ask, 0.8)), None)


@store.locked
def add_review(subject_id: str, kind: str, ask: str, belief: str = "", topic: str = "", in_days: int = 1,
               session_id: str = "", sure: bool = False) -> tuple[dict, bool]:
    """Put something on the list, to come back in so many days. sure: they were sure of it, and wrong: the kind of
    mistake that is likeliest to return, so it comes back first. Returns (item, whether it is new)."""
    if kind not in KINDS:
        raise ValueError(f"kind must be one of: {', '.join(KINDS)}")
    if not _clean(ask):
        raise ValueError("Say what to ask or check when it comes back.")
    today, prog = store.study_date(), store.load_progress(subject_id)
    _take_in_old_lists(prog, today)
    item = _same(prog["review"], ask)
    due = _due(today, max(0, min(int(in_days), 60)))
    if item:
        item["due"], item["step"], item["from"] = min(item["due"], due), 0, session_id
        if kind == "promise":
            item["promised"] = today.isoformat()
        if _clean(belief):
            item["belief"] = _clean(belief)
        if sure:
            item["sure"] = True
        fresh = False
    else:
        item = {"id": _new_id(prog["review"]), "kind": kind, "ask": _clean(ask), "created": today.isoformat(),
                "due": due, "step": 0, "tries": [], "from": session_id}
        for key, value in (("belief", _clean(belief)), ("topic", _clean(topic, 160)), ("sure", sure)):
            if value:
                item[key] = value
        prog["review"].append(item)
        fresh = True
    store.save_progress(subject_id, prog)
    return dict(item), fresh


@store.locked
def record_review(subject_id: str, item_id: str, result: str, session_id: str = "") -> dict:
    """What became of an item when it was brought back. Got alone, it returns after longer each time (see gaps) and in the
    end is done. Got with help, or by a guess, it returns after the same gap as before; so does one that was put on the list
    in this same session. Missed, it starts again."""
    if result not in RESULTS:
        raise ValueError(f"result must be one of: {', '.join(RESULTS)}")
    today, prog = store.study_date(), store.load_progress(subject_id)
    _take_in_old_lists(prog, today)
    item = next((i for i in prog["review"] if i["id"] == (item_id or "").strip()), None)
    if item is None:
        raise ValueError(f"Nothing on the review list has the id {item_id!r}.")
    tries = item.setdefault("tries", [])
    if result == "drop":
        item["done"] = today.isoformat()
    else:
        # Asked twice in one session it counts once: missed or helped the first time, getting it a few minutes later
        # shows only that they were listening.
        earlier = next((t for t in tries if session_id and t.get("session") == session_id), None)
        step = earlier.get("step", 0) if earlier else item.get("step", 0)  # where it stood before this session
        if earlier:
            tries.remove(earlier)
            result = max(result, earlier["result"], key=RESULTS.index)
        tries.append({"date": today.isoformat(), "session": session_id, "result": result, "step": step})
        spacing = gaps(days_left(subject_id, today))
        fresh = bool(session_id) and item.get("from") == session_id
        item["step"] = step = {"alone": step if fresh else step + 1, "helped": step, "missed": 0}[result]
        item.pop("promised", None)
        if step >= len(spacing) or item.get("removed"):  # (what they took off the list themselves stays off it)
            item["done"] = today.isoformat()
        else:
            item.pop("done", None)  # it had stuck, and hasn't after all
            item["due"] = _due(today, spacing[step])
    store.save_progress(subject_id, prog)
    return dict(item)


@store.locked
def remove_review(subject_id: str, item_id: str) -> None:
    """The learner took it off the list."""
    prog = store.load_progress(subject_id)
    item = next((i for i in prog.get("review", []) if i["id"] == item_id and not i.get("done")), None)
    if item is None:
        raise KeyError(item_id)
    item["done"], item["removed"] = store.study_date().isoformat(), True
    store.save_progress(subject_id, prog)


def _order(item: dict, today: date) -> tuple:
    """Which due item comes first: what the tutor promised, then the ones not just passed over; what they were sure of and
    had wrong, a misconception, a missed question, loose ends; and the longest overdue."""
    late = (today - date.fromisoformat(item["due"])).days
    return (not promised(item), item.get("passed", 0), not item.get("sure"), KINDS.index(item["kind"]), -late)


def promised(item: dict) -> str:
    """The day on which the tutor said it would come back to this, as long as it hasn't. Once it has, this is an item like
    any other, and nothing is owed any more."""
    return item.get("promised") or (item.get("created", "") if item["kind"] == "promise" and not item.get("tries") else "")


def _is_due(item: dict, today: date, session_id: str) -> bool:
    if item["due"] <= today.isoformat():
        return True
    # "Next time" is the next session, also when that is an hour later on the same day.
    return (bool(promised(item)) and item.get("from", "") not in ("", session_id)
            and item["due"] <= _due(date.fromisoformat(promised(item)), 1))


def due(progress: dict, today: date | None = None, session_id: str = "") -> list[dict]:
    """What there is to bring back, in the order for it. session_id: the session asking, if it is under way: what it has
    promised for next time isn't due in that one."""
    today = today or store.study_date()
    items = [i for i in progress.get("review", []) if not i.get("done") and _is_due(i, today, session_id)]
    return sorted(items, key=lambda i: _order(i, today))


def waiting(progress: dict, today: date | None = None, session_id: str = "") -> list[dict]:
    """On the list, not due yet: soonest first."""
    today = today or store.study_date()
    return sorted((i for i in progress.get("review", []) if not i.get("done") and not _is_due(i, today, session_id)),
                  key=lambda i: i["due"])


LONG_AGO = 365  # days, for a topic nobody knows the day of: from a list that was brought in


def days_since(topic: dict, today: date | None = None) -> int | None:
    """How many days ago a topic was first demonstrated, or else last worked on."""
    day = topic.get("demonstrated") or topic.get("updated")
    try:
        return ((today or store.study_date()) - date.fromisoformat(day)).days if day else LONG_AGO
    except (TypeError, ValueError):
        return None


def topics_due(progress: dict, limit: int = 4, today: date | None = None, left: int | None = None) -> list[dict]:
    """Topics worth checking again: practised with help and due a problem solved alone, or solved alone long enough ago to
    see whether it has lasted. The ones left longest, against how soon each should come back, first."""
    today, found = today or store.study_date(), []
    check_after = {"Practised with support": 1, "Demonstrated": retention_days(left), "Retention confirmed": 30}
    for t in progress.get("topics", []):
        wait = check_after.get(t.get("status"))
        if not wait or t.get("updated") == today.isoformat():
            continue
        # (One that has lasted counts from the last time it was shown again, not from the first.)
        days = days_since({"updated": t.get("updated")} if t["status"] == "Retention confirmed" else t, today)
        if days is not None and days >= wait:
            found.append((days / wait, t))
    return [t for _, t in sorted(found, key=lambda x: -x[0])[:limit]]


# ---------------------------------------------------------------------------
# Why questions are missed
# ---------------------------------------------------------------------------


def find_cause(kept: list[dict], name: str) -> dict | None:
    """The cause already known by this name, or by nearly the same words."""
    return next((c for c in kept if c["name"].lower() == name.strip().lower()), None) or next(
        (c for c in kept if _alike(c["name"], name, 0.6)), None)


def causes(progress: dict) -> list[dict]:
    """The kinds of mistake that keep coming back, the most frequent first: {name, count, last}. Not one that hasn't been
    made again since its fresh cases on the review list were got alone often enough."""
    stuck = {i["cause"]: i["done"] for i in progress.get("review", []) if i.get("cause") and i.get("done")}
    found = [{"name": c["name"], "count": len(c["times"]), "last": c["times"][-1]["date"]}
             for c in progress.get("causes", []) if len(c["times"]) > 1]
    return sorted((c for c in found if c["last"] >= stuck.get(c["name"], "")), key=lambda c: (-c["count"], c["name"]))


def kinds(progress: dict, limit: int = 10) -> list[dict]:
    """The kinds of mistake there have been, for the tutor to name the next one by: those that have come back, then those
    seen once so far, the latest first. (Whether a mistake is of a kind already there is for the tutor to judge: words
    alone don't tell.)"""
    once = [{"name": c["name"], "count": 1, "last": c["times"][-1]["date"]}
            for c in progress.get("causes", []) if len(c["times"]) == 1]
    return (causes(progress) + sorted(once, key=lambda c: c["last"], reverse=True))[:limit]


def _add_causes(prog: dict, session_id: str, missed: list[tuple[str, str]], today: date) -> bool:
    """Count a session's misses by their cause: (cause, question) each. A cause that has come up before goes on the review
    list by itself, as a few fresh cases of it. Adding a session again replaces what it had added."""
    kept, day = prog.setdefault("causes", []), store.session_date(session_id) or today.isoformat()
    changed = False
    for c in kept:
        n = len(c["times"])
        c["times"] = [t for t in c["times"] if t.get("session") != session_id]
        changed = changed or len(c["times"]) != n
    for name, question in missed:
        name = _clean(name, 120)
        if not name:
            continue
        cause = find_cause(kept, name)
        if cause is None:
            cause = {"name": name, "times": []}
            kept.append(cause)
        cause["times"].append({"date": day, "session": session_id, "question": _clean(question, 160)})
        changed = True
        if len(cause["times"]) > 1:
            item = next((i for i in prog["review"] if i.get("cause") == cause["name"] and not i.get("done")), None)
            if item is None:
                item = {"id": _new_id(prog["review"]), "kind": "misconception", "cause": cause["name"],
                        "ask": f"Two or three quick fresh cases on this, with the simplest numbers there are: {cause['name']}.",
                        "created": today.isoformat(), "tries": [], "from": session_id}
                prog["review"].append(item)
            item["step"], item["due"] = 0, _due(today, 1)
    prog["causes"] = [c for c in kept if c["times"]]
    return changed


# ---------------------------------------------------------------------------
# Notes about the learner
# ---------------------------------------------------------------------------


def _learner_path():
    return DATA_DIR / "learner.json"


def everywhere() -> list[dict]:
    """The notes that hold for every subject."""
    return (store._read_object(_learner_path(), None) or {}).get("notes", [])


def notes(progress: dict) -> list[dict]:
    """Every note the tutor of a subject goes by: the learner's own first, then the subject's."""
    return [{**n, "scope": "all"} for n in everywhere()] + [{**n, "scope": "subject"} for n in progress.get("notes", [])]


@store.locked
def save_note(subject_id: str | None, text: str, note_id: str = "", by: str = "tutor") -> dict:
    """Add a note, or change the one with this id. subject_id None: for every subject."""
    text = _clean(text, MAX_NOTE)
    if not text:
        raise ValueError("The note is empty.")
    prog = store.load_progress(subject_id) if subject_id else {"notes": list(everywhere())}
    kept = prog.setdefault("notes", [])
    note = next((n for n in kept if n["id"] == note_id), None) if note_id else None
    if note_id and note is None:
        raise KeyError(note_id)
    if note is None:
        note = next((n for n in kept if n["text"].lower() == text.lower()), None)
    if note is None:
        if len(kept) >= MAX_NOTES:
            raise ValueError(f"There are {MAX_NOTES} notes already: change one of them instead.")
        prefix = "n" if subject_id else "a"
        n = 1 + max((int(x["id"][1:]) for x in kept if re.fullmatch(rf"{prefix}[0-9]+", x["id"])), default=0)
        note = {"id": f"{prefix}{n}"}
        kept.append(note)
    note.update({"text": text, "by": by, "updated": store.study_date().isoformat()})
    _save_notes(subject_id, prog)
    return dict(note)


@store.locked
def delete_note(subject_id: str | None, note_id: str) -> None:
    prog = store.load_progress(subject_id) if subject_id else {"notes": list(everywhere())}
    left = [n for n in prog.get("notes", []) if n["id"] != note_id]
    if len(left) == len(prog.get("notes", [])):
        raise KeyError(note_id)
    prog["notes"] = left
    _save_notes(subject_id, prog)


def _save_notes(subject_id: str | None, prog: dict) -> None:
    if subject_id:
        store.save_progress(subject_id, prog)
    else:
        store._write(_learner_path(), {"notes": prog["notes"]})


# ---------------------------------------------------------------------------
# Handing over from one session to the next
# ---------------------------------------------------------------------------


@store.locked
def at_start(subject_id: str) -> dict:
    """The subject's progress for a session that is about to begin. (Also the moment the old lists become review items: the
    first session after that change.)"""
    prog = store.load_progress(subject_id)
    if _take_in_old_lists(prog, store.study_date()):
        store.save_progress(subject_id, prog)
    return prog


@store.locked
def opened(subject_id: str, session_id: str) -> None:
    """A session has begun."""
    prog = store.load_progress(subject_id)
    prog.setdefault("open", {})[session_id] = store._now()
    store.save_progress(subject_id, prog)


@store.locked
def closed(subject_id: str, session_id: str, given: list[str] = (), missed: list[tuple[str, str]] | None = None) -> None:
    """A session has ended. given: the review items it started with. The ones it didn't get to go behind the others next
    time, so that the same question doesn't open every session. missed: the questions missed in it, as (cause, question);
    None if that isn't known here, and what was counted before stays."""
    today, prog = store.study_date(), store.load_progress(subject_id)
    changed = _take_in_old_lists(prog, today)
    changed = prog.get("open", {}).pop(session_id, None) is not None or changed
    for i in prog.get("review", []):
        if i["id"] in given and not i.get("done"):
            i["passed"] = 0 if any(t.get("session") == session_id for t in i.get("tries", [])) else i.get("passed", 0) + 1
            changed = True
    if missed is not None:
        changed = _add_causes(prog, session_id, list(missed), today) or changed
    if changed:
        store.save_progress(subject_id, prog)


def open_sessions(subject_id: str) -> list[str]:
    """The subject's sessions that began and haven't ended, oldest first."""
    there = store.load_progress(subject_id).get("open")
    return sorted(there) if isinstance(there, dict) else []  # (every subject is asked: an odd one mustn't stop that)
