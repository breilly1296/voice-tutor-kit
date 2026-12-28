"""What is kept about the learner's work in a subject: the topic tracker, a book club's writing ideas, what is to come back
(the review list), notes on how they like to be taught, and past sessions to look back at. For the Progress tab.

The tutor of a session that is open is told of what is changed here. Most of it can be taken back: the answer then has
`undo`, the key that POST /api/subjects/{subject_id}/undo/{key} takes."""

from __future__ import annotations

import asyncio
import re
import secrets
import tempfile
from collections.abc import Callable
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import Field

from . import memory, session, store
from .ingest import read_tracker
from .log import log
from .search import listed
from .shared import Sent, forget, replies, sessions, subject_or_404, tell_tutor

router = APIRouter()


# ---------------------------------------------------------------------------
# Taking a change back
# ---------------------------------------------------------------------------

UNDO_KEPT = 50
_changes: dict[str, tuple[str, Callable[[], str]]] = {}  # the last ones made here: key -> (subject, what takes it back)


def _undo_key(subject_id: str, take_back: Callable[[], str]) -> str:
    """Remember what takes back the change just made: it puts back exactly what was there, and returns what to tell the
    tutor of it. (In memory only. Undo is offered for some seconds; for later there are the copies of upkeep.py.)"""
    key = secrets.token_hex(8)
    _changes[key] = (subject_id, take_back)
    for old in list(_changes)[:-UNDO_KEPT]:
        _changes.pop(old, None)
    return key


@router.post("/api/subjects/{subject_id}/undo/{key}")
def undo(subject_id: str, key: str):
    """Take back a change made here, unless the same thing has been changed again since."""
    subject_or_404(subject_id)
    whose, take_back = _changes.get(key, ("", None))
    if whose != subject_id:
        raise HTTPException(409, "That can't be taken back any more.")
    tell_tutor(subject_id, take_back())
    _changes.pop(key, None)
    return {"ok": True}


def _changed_since() -> HTTPException:
    return HTTPException(409, "It has been changed again since, so that can't be taken back.")


def _free(name: str, taken: list[dict]) -> str:
    """The id of something put back, or the next one if another thing has got that id meanwhile."""
    ids = {x["id"] for x in taken}
    while name in ids:
        head, number = re.fullmatch(r"(.*?)(\d+)", name).groups()
        name = f"{head}{int(number) + 1}"
    return name


# ---------------------------------------------------------------------------
# The topic tracker
# ---------------------------------------------------------------------------


class TopicEdit(Sent):
    module: str
    topic: str
    status: str
    note: str = ""
    section: str = ""


@router.put("/api/subjects/{subject_id}/topic")
def edit_topic(subject_id: str, body: TopicEdit):
    """Set a topic's status by hand."""
    subject_or_404(subject_id)
    try:
        topic, was, _ = store.set_topic(subject_id, body.module, body.topic, body.status, body.note, section=body.section)
    except ValueError as e:
        raise HTTPException(400, str(e))
    tell_tutor(subject_id, f'In the app they set {_named(topic)} to "{topic["status"]}" themselves'
                           + (f'; it was "{was["status"]}".' if was else ": a new topic."))
    return {**topic, "undo": _undo_topic(subject_id, topic, was, f'is "{was["status"]}" again.' if was
                                         else "is out of the tracker again.")}


class TopicNote(Sent):
    module: str
    topic: str
    note: str = Field(max_length=1000)  # (empty: the note goes)


@router.put("/api/subjects/{subject_id}/topic/note")
def correct_note(subject_id: str, body: TopicNote):
    """Put right what the tutor noted of a topic. The tutor goes by these notes in every session, so a wrong one that can't
    be corrected would go on being believed."""
    subject_or_404(subject_id)
    note = " ".join(body.note.split())
    try:
        topic, was = store.correct_note(subject_id, body.module, body.topic, note)
    except KeyError:
        raise HTTPException(404, "That topic isn't in the tracker any more.")
    tell_tutor(subject_id, f"In the app they put right what you had noted of {_named(topic)}. The note says now: {note}" if note
               else f"In the app they took away what you had noted of {_named(topic)}: it was wrong.")
    return {**topic, "undo": _undo_topic(subject_id, topic, was, "has the note it had before.")}


def _named(topic: dict) -> str:
    return f'"{topic["topic"]}" ({topic["module"]})'


def _undo_topic(subject_id: str, topic: dict, was: dict | None, again: str) -> str:
    """The key that puts a topic back to what it was, as long as nothing else about it has changed. again: what to tell the
    tutor of it then."""
    def take_back() -> str:
        with store._lock:
            progress = store.load_progress(subject_id)
            now = store.find_topic(progress, topic["module"], topic["topic"])
            if now is None or {k: v for k, v in now.items() if k != "history"} != topic:
                raise _changed_since()
            at = progress["topics"].index(now)
            progress["topics"][at:at + 1] = [was] if was else []
            store.save_progress(subject_id, progress)
        return f"They took that back: {_named(topic)} {again}"
    return _undo_key(subject_id, take_back)


@router.post("/api/subjects/{subject_id}/import-topics")
async def import_topics(subject_id: str, file: UploadFile = File(...)):
    """Add the topics of a spreadsheet to the tracker. Says what came in: how many `rows` had a topic, how many of those
    were `added` (the rest were there already), `where` ([name of a section, or of a module without one, how many]), the
    topics that were there with another status (`changed`, which take_statuses takes as it is), and the statuses in it that
    the app doesn't know (`unknown`; a new topic with one counts as not started)."""
    await asyncio.to_thread(subject_or_404, subject_id)
    data = await file.read()
    return await asyncio.to_thread(_bring_in, subject_id, Path(file.filename or "").suffix.lower(), data)


def _bring_in(subject_id: str, suffix: str, data: bytes) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / f"tracker{suffix if suffix in ('.xlsx', '.csv') else ''}"
        path.write_bytes(data)
        try:
            rows = read_tracker(path)
        except ValueError as e:
            raise HTTPException(400, str(e).removeprefix(f"{path.name}: "))
    known = {s.lower(): s for s in store.STATUSES}
    for row in rows:
        row["status"] = known.get(row["status"].lower(), row["status"])
    with store._lock:
        before = store.load_progress(subject_id)
        had = {(t["module"], t["topic"]) for t in before["topics"]}
        changed = store.other_statuses(before, rows)
        added = store.import_topics(subject_id, rows)
        new = [t for t in store.load_progress(subject_id)["topics"] if (t["module"], t["topic"]) not in had]
    where: dict[str, int] = {}
    for t in new:
        name = t["section"] or t["module"]
        where[name] = where.get(name, 0) + 1

    def take_back() -> str:
        """Those that nobody has touched since."""
        with store._lock:
            progress = store.load_progress(subject_id)
            progress["topics"] = [t for t in progress["topics"] if t not in new]
            store.save_progress(subject_id, progress)
        return "They took back the list of topics they had brought in."
    if new:
        tell_tutor(subject_id, f"In the app they brought in a list of topics: {added} new in the tracker, in {', '.join(where)}.")
    return {"rows": len(rows), "added": added, "where": list(where.items()), "changed": changed,
            "unknown": list(dict.fromkeys(r["status"] for r in rows if r["status"] and r["status"] not in store.STATUSES)),
            "undo": _undo_key(subject_id, take_back) if new else None}


class ListedStatus(Sent):
    module: str
    topic: str
    here: str    # the status it had when the list was read
    listed: str  # the one it has in the list


@router.post("/api/subjects/{subject_id}/import-topics/statuses")
def take_statuses(subject_id: str, body: list[ListedStatus]):
    """Take over the statuses of a list of topics that was brought in, for the topics that were there already. `taken` says
    how many it was: one whose status has changed since the list was read keeps it."""
    subject_or_404(subject_id)
    taken = store.take_over(subject_id, [c.model_dump() for c in body])
    if not taken:
        return {"taken": 0, "undo": None}

    def take_back() -> str:
        """Those that nobody has touched since."""
        with store._lock:
            progress = store.load_progress(subject_id)
            back = [(progress["topics"].index(topic), was) for topic, was in taken if topic in progress["topics"]]
            if not back:
                raise _changed_since()
            for at, was in back:
                progress["topics"][at] = was
            store.save_progress(subject_id, progress)
        return "They took that back: those topics have the status they had before."
    now = [f'{_named(t)} is now "{t["status"]}"' for t, _ in taken]
    tell_tutor(subject_id, f"In the app they took over statuses from a list of their own: {listed(now, most=8, quote='')}.")
    return {"taken": len(taken), "undo": _undo_key(subject_id, take_back)}


# ---------------------------------------------------------------------------
# What is to come back, and how they like to be taught (memory.py)
# ---------------------------------------------------------------------------


class NoteText(Sent):
    text: str = Field(max_length=2000)
    everywhere: bool | None = None  # for every subject, not only this one (None, on one that is there: as it was)


class ReviewAsk(Sent):
    ask: str = Field(max_length=2000)


def remembered(subject_id: str, progress: dict) -> dict:
    """What the Progress tab shows of what the tutor remembers. Topics due for a check have no entry of their own on the
    review list: the tracker says when each was last worked on. (The first few, and how many there are.) With it goes what
    is needed to say when and why: the study day it is (`today`), how many items a session is given (`each_time`), and after
    how many days one comes back (`gaps`)."""
    today, left = store.study_date(), memory.days_left(subject_id)
    memory._take_in_old_lists(progress, today)  # a subject not studied since there is a review list: as its next session will
    again = memory.topics_due(progress, limit=len(progress["topics"]), today=today, left=left)
    return {"today": today.isoformat(), "notes": memory.notes(progress),
            "due": memory.due(progress, today), "waiting": memory.waiting(progress, today),
            "each_time": memory.SHOWN, "gaps": memory.gaps(left),
            "topics_due": again[:8], "topics_due_all": len(again),
            "causes": memory.causes(progress)}


def _where(subject_id: str, note_id: str) -> str | None:
    """Which list a note is on, by its id: a subject's own ("n3"), or the one for all of them ("a2")."""
    return None if note_id.startswith("a") else subject_id


@router.post("/api/subjects/{subject_id}/notes")
def add_note(subject_id: str, body: NoteText):
    subject_or_404(subject_id)
    try:
        note = memory.save_note(None if body.everywhere else subject_id, body.text, by="learner")
    except ValueError as e:
        raise HTTPException(400, str(e))
    tell_tutor(subject_id, f"In the app they wrote a note on how to work with them, {note['id']}. Go by it from now on: "
                           f"{note['text']}")
    return note


@router.patch("/api/subjects/{subject_id}/notes/{note_id}")
def change_note(subject_id: str, note_id: str, body: NoteText):
    """Change what a note says, and whether it holds in every subject. (Then it moves to the other list, under a new id.)"""
    subject_or_404(subject_id)
    where = _where(subject_id, note_id)
    to = where if body.everywhere is None else None if body.everywhere else subject_id
    try:
        with store._lock:
            note = memory.save_note(where, body.text, note_id, by="learner")
            if to != where:
                note = memory.save_note(to, body.text, by="learner")
                memory.delete_note(where, note_id)
    except KeyError:
        raise HTTPException(404, "That note isn't there any more.")
    except ValueError as e:
        raise HTTPException(400, str(e))
    tell_tutor(subject_id, f"In the app they changed the note {note_id} on how to work with them. It says now: {note['text']}")
    return note


@router.delete("/api/subjects/{subject_id}/notes/{note_id}")
def remove_note(subject_id: str, note_id: str):
    subject_or_404(subject_id)
    where = _where(subject_id, note_id)

    def kept() -> dict:
        return store.load_progress(where) if where else {"notes": list(memory.everywhere())}

    with store._lock:
        there = kept().get("notes", [])
        at = next((i for i, n in enumerate(there) if n["id"] == note_id), None)
        if at is None:
            raise HTTPException(404, "That note isn't there any more.")
        note = there[at]
        memory.delete_note(where, note_id)
    tell_tutor(subject_id, f"In the app they deleted a note on how to work with them, so it no longer holds: {note['text']}")

    def take_back() -> str:
        with store._lock:
            holder = kept()
            notes = holder.setdefault("notes", [])
            notes.insert(at, {**note, "id": _free(note_id, notes)})
            memory._save_notes(where, holder)
        return f"They put that note back, so it holds again: {note['text']}"
    return {"ok": True, "undo": _undo_key(subject_id, take_back)}


@router.post("/api/subjects/{subject_id}/review")
def ask_me_later(subject_id: str, body: ReviewAsk):
    """The learner puts something on the list themselves: the tutor asks about it in the next session, or the one that is on."""
    subject_or_404(subject_id)
    try:
        item = memory.add_review(subject_id, "promise", body.ask, in_days=0)[0]
    except ValueError as e:
        raise HTTPException(400, str(e))
    tell_tutor(subject_id, f"In the app they asked you to ask them about this. It is on the review list as {item['id']}: "
                           f"{item['ask']}")
    return item


@router.delete("/api/subjects/{subject_id}/review/{item_id}")
def remove_review(subject_id: str, item_id: str):
    subject_or_404(subject_id)
    with store._lock:
        progress = store.load_progress(subject_id)
        if memory._take_in_old_lists(progress, store.study_date()):  # what remembered only showed as taken in
            store.save_progress(subject_id, progress)
        try:
            memory.remove_review(subject_id, item_id)
        except KeyError:
            raise HTTPException(404, "That isn't on the list any more.")
    tell_tutor(subject_id, f"In the app they took {item_id} off the review list, so don't bring it back.")

    def take_back() -> str:
        with store._lock:
            progress = store.load_progress(subject_id)
            item = next((i for i in progress["review"] if i["id"] == item_id and i.get("removed")), None)
            if item is None:
                raise _changed_since()
            del item["done"], item["removed"]
            store.save_progress(subject_id, progress)
        return f"They put {item_id} back on the review list."
    return {"ok": True, "undo": _undo_key(subject_id, take_back)}


# ---------------------------------------------------------------------------
# A book club's writing ideas
# ---------------------------------------------------------------------------


class IdeaEdit(Sent):
    title: str | None = Field(None, max_length=300)
    draft: str | None = Field(None, max_length=200_000)
    # What the page thinks the notebook has of the draft: the text it last saw there, and after it any it has sent without
    # hearing whether they arrived. Without it, the draft sent simply takes the place of the one there.
    was: list[str] | None = Field(None, max_length=6)


def _drafts_joined(sent: str, was: list[str], there: str) -> str:
    """The draft to keep, when the page sends one it began on before the notebook's was changed by somebody else. Lines that
    the tutor has added at the end stay, and a version written on another device goes below this one: no words are lost.
    What was sent stays as it is, to the last space: they may be typing on at its end."""
    if there in (sent, *was):
        return sent
    for known in filter(None, (w.rstrip() for w in reversed(was))):
        added = there.removeprefix(known).lstrip(" ")
        if there.startswith(known) and added[:1] in ("", "\n"):
            return "\n".join(x for x in (sent, added.strip("\n")) if x)
    if there.startswith(sent.rstrip()):  # this one did arrive, and has been written on from there since
        return there
    return f"{sent}\n{there}" if "" in was else f"{sent}\n\n* * *\n\n{there.strip()}"


@router.patch("/api/subjects/{subject_id}/ideas/{idea_id}")
def edit_idea(subject_id: str, idea_id: str, body: IdeaEdit):
    """The reader's own title or draft. The answer's draft can have more in it than was sent (see _drafts_joined)."""
    subject_or_404(subject_id)
    with store._lock:
        draft = body.draft
        if draft is not None and body.was is not None:
            there = next((i.get("draft") or "" for i in store.load_ideas(subject_id) if i["id"] == idea_id), "")
            draft = _drafts_joined(draft, body.was, there)
        try:
            return store.edit_idea(subject_id, idea_id, body.title, draft)
        except KeyError:
            raise HTTPException(404, "That idea isn't in the notebook any more.")


@router.delete("/api/subjects/{subject_id}/ideas/{idea_id}")
def remove_idea(subject_id: str, idea_id: str):
    subject_or_404(subject_id)
    with store._lock:
        ideas = store.load_ideas(subject_id)
        at = next((n for n, i in enumerate(ideas) if i["id"] == idea_id), None)
        if at is None:
            raise HTTPException(404, "That idea isn't in the notebook any more.")
        idea = ideas[at]
        store.delete_idea(subject_id, idea_id)
    tell_tutor(subject_id, f'In the app they removed {idea_id}, "{idea["title"]}", from the notebook.')

    def take_back() -> str:
        with store._lock:
            now = store.load_ideas(subject_id)
            back = {**idea, "id": _free(idea_id, now)}
            now.insert(at, back)
            store._write(store._ideas_path(subject_id), {"ideas": now})
        return f'They put "{idea["title"]}" back in the notebook, as {back["id"]}.'
    return {"ok": True, "undo": _undo_key(subject_id, take_back)}


@router.get("/api/subjects/{subject_id}/ideas.md")
def ideas_file(subject_id: str):
    """A book club's writing ideas as one Markdown file, to take into a writing app."""
    subject_or_404(subject_id)
    text = store.ideas_markdown(subject_id)
    return Response(text, media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{subject_id}-writing-ideas.md"',
                             "Cache-Control": "no-store"})


# ---------------------------------------------------------------------------
# Past sessions
# ---------------------------------------------------------------------------


@router.get("/api/sessions/{session_id}/record")
def session_record(session_id: str):
    """A past session to look back at: what was said and what was on the board. Nothing in it can be carried on."""
    record = session.record(session_id)
    if record is None:
        raise HTTPException(404, "That session's record isn't here any more.")
    return record


@router.delete("/api/sessions/{session_id}/record")
async def delete_record(session_id: str):
    """Delete a past conversation for good (they confirmed it on the page). What came of the session stays: its entry in the
    log, the tracker, the review list."""
    subject_id = await asyncio.to_thread(store.session_subject, session_id)
    if not subject_id:
        raise HTTPException(404, "That conversation isn't here any more.")
    s = sessions.get(session_id)
    if s and not s.ended or session_id in memory.open_sessions(subject_id):
        raise HTTPException(409, "That session isn't closed yet. End it first, or wait until its summary has been written.")
    await asyncio.to_thread(store.erase_session, subject_id, session_id)
    replies.pop(session_id, None)
    if s:
        forget(s)
    log.info(f"The conversation of session {session_id} was deleted.")
    return {"ok": True}
