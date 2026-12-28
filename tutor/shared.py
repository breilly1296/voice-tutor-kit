"""What the parts of the server share: the sessions in memory, background work, looking a subject up, and a word to the
tutor from outside."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from fastapi import HTTPException
from pydantic import BaseModel, model_validator

from . import reader, store
from .claude import problem

if TYPE_CHECKING:
    from .server import Reply
    from .session import TutorSession

sessions: dict[str, TutorSession] = {}  # the sessions in memory, by id
session_locks: dict[str, asyncio.Lock] = {}
replies: dict[str, Reply] = {}  # session id -> the reply to its last turn
held: dict[str, str] = {}  # session id -> the page (a browser tab, on whichever device) that is in it now
KEEP_LAST_S = 600   # how long the last reply of a session that has ended can still be fetched
_background: set[asyncio.Task] = set()


def lock_for(session_id: str) -> asyncio.Lock:
    """The lock a session's replies take turns on. (A request that holds a session can outlast its place in
    memory, see forget: it asks for the lock by this, never by indexing session_locks.)"""
    return session_locks.setdefault(session_id, asyncio.Lock())


def forget(s: TutorSession) -> None:
    """Let go of a session that has ended, once no reply is being written in it. Everything about it is on disk,
    and a request for it later reads it back from there. (Otherwise every session ended stayed in memory until
    the idle sweep, which never runs with TUTOR_IDLE_CLOSE_HOURS=0.)"""
    lock = session_locks.get(s.id)
    if s.ended and not (lock and lock.locked()) and sessions.get(s.id) is s:
        sessions.pop(s.id, None)
        session_locks.pop(s.id, None)
        held.pop(s.id, None)
        asyncio.get_running_loop().call_later(KEEP_LAST_S, _drop_reply, s.id, replies.get(s.id))


def _drop_reply(session_id: str, reply: Reply | None) -> None:
    if reply is not None and replies.get(session_id) is reply:
        del replies[session_id]


async def in_session(subject_id: str) -> bool:
    """Whether a session is open in a subject that is to be deleted or replaced. One they have ended already, whose summary
    Claude has still to write, doesn't count: it is let go of here, and the summary goes with the subject."""
    for s in [s for s in sessions.values() if s.subject_id == subject_id and not s.ended and s.closing]:
        async with lock_for(s.id):
            if s.closing and not s.ended:
                await s.give_up()
        forget(s)
    return any(s.subject_id == subject_id and not s.ended for s in sessions.values())


def spawn(coro) -> asyncio.Task:
    """Run something in the background, kept from being forgotten half-way."""
    task = asyncio.create_task(coro)
    _background.add(task)
    task.add_done_callback(_background.discard)
    return task


class Sent(BaseModel):
    """What the page sends. In a browser an emoji, or a slanted letter in a formula, is two halves; a text cut between them
    could be neither written down nor sent on to Claude, and kept a session from going on. What is left of such a letter
    becomes the sign for one that is missing."""

    @model_validator(mode="before")
    @classmethod
    def _whole_letters(cls, data):
        return _whole(data)


def _whole(data):
    if isinstance(data, str):
        return data if data.isascii() else data.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
    if isinstance(data, list):
        return [_whole(x) for x in data]
    if isinstance(data, dict):
        return {_whole(k): _whole(v) for k, v in data.items()}
    return data


def subject_or_404(subject_id: str) -> dict:
    try:
        return store.get_subject(subject_id)
    except KeyError:
        raise HTTPException(404, "No such subject")


def tell_tutor(subject_id: str, note: str, but: str = "") -> bool:
    """Let the tutor know, in every session open in a subject (but one), of something that happened outside the
    conversation. Says whether there was one to tell."""
    open_ones = [s for s in list(sessions.values())
                 if s.subject_id == subject_id and not s.ended and not s.closing and s.id != but]
    for s in open_ones:
        s.tell(note)
    return bool(open_ones)


def claude_problem(e: Exception) -> str:
    """Why a request to Claude outside a session didn't work, in words for the learner."""
    return str(e) if isinstance(e, reader.ReaderError) else problem(e).message
