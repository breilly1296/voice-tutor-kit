"""A tutoring session: the conversation with Claude, streamed to the browser.

Each learner turn runs a manual tool loop on the Messages API so the reply text can
stream to the browser (and into text-to-speech) as it is generated. History is
append-only: assistant turns go back exactly as the API returned them, thinking
blocks included.

A reply can stop before it is whole: the learner stops it, or the connection to Claude breaks. What they have heard of
it by then stays in the history as the tutor's words. What it was still thinking, writing or about to record does not:
half a tool call is never run. After a break the tutor is asked for the rest, without the learner having to do anything.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, AsyncIterator

import httpx2

from . import attachments, config, cost, live, memory, plan, shown, store, today
from .claude import PASSING, BrokenOff, client, close_client, load, sdk  # noqa: F401 - (close_client: for the command line)
from .log import log
from .prompts import (ALREADY_HEARD, ALREADY_SAID, AWAY_NOTE, BROKEN_OFF_NOTE, CALL_LOST_NOTE, CLOSE_NOTE, DAY_LEFT, DISCUSSION_END_NOTE,
                      DISCUSSION_START_NOTE, DISCUSSION_WRAP_NOTE, FIRST_START_NOTE, LONG_PROBLEM_NOTE, OVERLAP_NOTE, OWED,
                      PROMISE_NOTE, SESSION_END_NOTE, SESSION_START_NOTE, SILENCE_NOTE, STUCK_NOTE, TIME_NOTE, WRAP_UP_NOTE,
                      build_system, first_session)
from .search import FileIndex, MaterialIndex
from .tools import (DISCUSSION_TOOLS, LASTING_TOOLS, PAUSE, PLAN_TOOLS, QUIET_TOOLS, TOOL_STATUS, TOOLS, ToolContext,
                    tally_event)

if TYPE_CHECKING:
    import anthropic

MAX_STEPS_PER_TURN = 14
# Claude sends something every few seconds even while it thinks. Silence for this long means the connection has gone.
STALL_S = 120
# A reply that breaks off before they have heard anything of it is asked for again without a word, after so many seconds.
AGAIN_AFTER = (1.0, 3.0)
CARRY_ON = 2  # how often in one turn the tutor is asked for the rest of a reply that broke off after its first words
# How the API's 400 says that thinking it is being sent back was written after different content. The docs
# give this sentence as the one thing to match on (the rest of the message can change):
# https://platform.claude.com/docs/en/build-with-claude/preserved-thinking/fix-bound-to-a-different-conversation
STALE_THINKING = "The block is bound to a different conversation"
# Said in passing after the summary was saved ("okay, thanks, bye"): not worth another summary and a second goodbye.
SMALL_TALK_WORDS = 15
MINUTES_NOTE = 10  # the tutor is told how long the session has been going every so many minutes
AWAY_S = 600       # away for this long, they are reminded where they were
# A silence of this many seconds wasn't time worked: they had left without pressing Pause. A long problem done on paper takes
# a quarter of an hour, sometimes twenty minutes, and that is study; a meal or an errand takes longer. (A shorter absence can't
# be told from work, and counting it does little harm. What they did on the course platform meanwhile counts on the plan.)
GONE_S = 1500
LONG_PROBLEM = 7   # replies on one problem after which the tutor is told to show the rest of it
# What shows that a problem is over, for that count. (So does a board with another title.)
SETTLES = ("log_answer", "record_progress", "record_review", "complete_plan_task")
# What an item is ticked off for may stand after it in the same reply, so it comes after the other calls, and what looks at the
# plan after that.
LATER = {"complete_plan_task": 1, "get_plan": 2, "set_day_time": 2}
# What sees to it that something comes back on another day, and how often in a session the tutor hears that it only said so.
BRINGS_BACK = ("schedule_review", "record_review", "complete_plan_task", "set_day_time", "save_session_summary")
PROMISES = 2
CLOSE_AGAIN = (60, 600, 3600)  # closing a session has failed: seconds until it is tried again
# A learner saying they are stuck. Once is thinking; twice running, the tutor is told that its approach isn't working.
STUCK = re.compile(r"\b(not (really |quite |so )?sure|do ?n['o’]?t (really |even )?(know|remember|understand|get (it|this|that))|"
                   r"no (idea|clue)|(i['’]?m|i am) (so |really |totally |completely |just )?(lost|stuck|confused)|help me|"
                   r"(just|can you|please) tell me|what do you mean|makes? no sense|not making (this|sense|it))\b", re.I)
# The tutor saying that it will come back to something: on another day ("I'll ask you that again tomorrow"), or without saying
# when ("we'll come back to that"). Not in a minute or once something else is done, which it does by itself; nor what somebody
# in a problem does next week. Some of what is left is for this very problem all the same: the note leaves that to the tutor.
_WILL = re.compile(r"\b(?:we|i)(?:['’]ll| will|(?:['’]re|['’]m| are| am) going to)\b", re.I)
_WOULD = re.compile(_WILL.pattern + r"|\b(?:let['’]s(?! (?:say|assume|suppose|imagine))|let me|i want to|i['’]d like to)\b",
                    re.I)
_BACK = re.compile(r"\b(?:(?:come|get|circle) back to|revisit)\b", re.I)
_AGAIN = re.compile(_BACK.pattern + r"|\b(?:return to|(?:ask|test|quiz|remind) you|go (?:over|back to)|have another|put\b.*\bto you|"
                    r"(?:save|keep)\b.*\bfor|(?:start|begin|open)\b.*\b(?:with|by)|"
                    r"(?:bring|pick|take|look at|try|do|see|check|give you|show you)\b.*\b(?:back(?! to\b)|up|again|more|fresh|"
                    r"another|of th[eo]se))\b", re.I)
_ANOTHER_DAY = re.compile(r"\b(?:tomorrow|(?:next|another) (?:time(?! (?:you|they|he|she|it)\b)|session|week|day)|"
                          r"in (?:a|two|three|a few|a couple of) (?:days?|weeks?)|later this week)\b(?!['’]s)", re.I)
_SOON = re.compile(r"\b(?:in (?:a|one|just a) (?:minute|moment|second|bit|while)|shortly|now|today|first|once|until|after|when|"
                   r"as soon as|before (?:we|you)|at the end|by the end|later in (?:this|the(?! week))|said)\b", re.I)


def promises(said: str) -> bool:
    """Whether the tutor says here that it will come back to something. (Asking whether to, or an "if", is no promise.)"""
    for part in re.split(r"(?<=[.!?;:…])\s+|\n+", said.strip()):
        if len(part) > 300 or re.search(r"\?$|\bif\b", part, re.I):
            continue
        would, will = _WOULD.search(part), _WILL.search(part)
        if would and _AGAIN.search(part, would.end()) and _ANOTHER_DAY.search(part):
            return True
        if will and _BACK.search(part, will.end()) and not _SOON.search(part):
            return True
    return False


# One search index per subject, made of one part per material: a material's part is made again only when its
# file changes. subject id -> ({record file name: (its time and size, its part, or None for an empty record)},
# the index)
_indexes: dict[str, tuple[dict[str, tuple[tuple[int, int], FileIndex | None]], MaterialIndex]] = {}
_index_locks: dict[str, threading.Lock] = {}
_index_locks_guard = threading.Lock()


def forget_index(subject_id: str) -> None:
    """Drop a subject's search index (the subject was deleted: a new one may take its name)."""
    _indexes.pop(subject_id, None)


def subject_index(subject_id: str) -> MaterialIndex:
    """The subject's search index. Each material's part of it is made anew when that material changes, and the others
    are kept as they were. The words of a file are read in when it is first searched, or in the background as a session
    starts (_warm_index): see FileIndex.build."""
    with _index_locks_guard:
        lock = _index_locks.setdefault(subject_id, threading.Lock())
    with lock:
        d = store.materials_dir(subject_id)
        stamps = {}
        for f in sorted(d.glob("*.json")) if d.exists() else ():
            try:
                st = f.stat()
            except FileNotFoundError:  # removed while this was looking
                continue
            stamps[f.name] = (st.st_mtime_ns, st.st_size)
        parts, index = _indexes.get(subject_id, ({}, None))
        if index is not None and stamps == {name: part[0] for name, part in parts.items()}:
            return index
        kept, fetched = {}, store.fetch([d / name for name, stamp in stamps.items() if name not in parts or parts[name][0] != stamp])
        for name, stamp in stamps.items():
            part = parts.get(name)
            if part is None or part[0] != stamp:
                stamp, data = fetched.pop(d / name, (stamp, None))
                record = store.load_material_record(d / name, data)
                part = (stamp, FileIndex(record) if record else None)
            kept[name] = part
        index = MaterialIndex([part[1] for part in kept.values() if part[1]], reader=store.is_discussion(store.get_subject(subject_id)))
        _indexes[subject_id] = (kept, index)
        return index


def _warm_index(subject_id: str) -> None:
    """Read the subject's files into its search index in the background, so that it is ready by the tutor's first search
    without holding up the start of the session."""
    def build() -> None:
        try:
            for f in subject_index(subject_id).files:
                f.build(gently=True)
        except Exception as e:  # noqa: BLE001 - the first search builds it then, and says what is wrong
            log.warning(f"Building the search index for {subject_id} in advance failed ({type(e).__name__}).")
    threading.Thread(target=build, name=f"index-{subject_id}", daemon=True).start()


def _plain(content):
    """Message content as JSON-ready data: API response blocks become the dicts the API sent."""
    if isinstance(content, list):
        # by_alias: under the API's own field names. (A fallback marker's "from" is `from_` in Python; saved
        # under that name, a session picked back up would send a field the API doesn't know.)
        return [b.model_dump(mode="json", exclude_unset=True, by_alias=True) if hasattr(b, "model_dump") else b
                for b in content]
    return content


def _blocks(message: dict) -> list[dict]:
    """A message as a list of blocks, however its content is written."""
    content = _plain(message["content"])
    return content if isinstance(content, list) else [{"type": "text", "text": content}]


@dataclass
class _Begun:
    """The turn being answered, and what it takes to undo it: see TutorSession._take_back."""

    id: str                  # the page's name for the turn
    kind: str
    at: int                  # where its message is in the history
    joined: list | None      # what that message held before (the results waiting there), if it joined one
    before: dict             # the session's counts and the app's notes as they were then: see TutorSession._counts
    tally: dict              # ...and the answer counts
    logged: int              # how many entries were waiting for the transcript
    acted: bool = False      # its reply has changed something for good (the tracker, the plan...): it stands
    whole: str = ""          # what they said, as the page sent it: with what they had said before, if it carries on from that
    quoted: dict = field(default_factory=dict)  # the lines the tutor had been told of by then: see ToolContext.quoted


@dataclass
class _Asked:
    """One request to Claude, and how it ended."""

    before: int                      # how many pieces of speech there were before it
    response: object = None          # the reply, if it came whole
    unread: bool = False             # it broke off because a tool call in it couldn't be read
    error: Exception | None = None   # ...or the connection failed: this is how
    drafted: bool = False            # part of a board has been shown


LISTENING = "Listening."  # what a keep_listening call is answered with

# What the app itself puts into a learner's message, before what they said, each on lines of its own.
_NOTES = ("[App:", "[The learner ", "[The reader ")


def _learner_text(blocks: list) -> str:
    """What the learner said in one of their messages, without the app's notes in square brackets."""
    said = []
    for b in blocks:
        if b.get("type") != "text":
            continue
        text = b["text"].strip()
        while text.startswith(_NOTES):
            text = text.split("]\n", 1)[1].strip() if "]\n" in text else ""
        if text:
            said.append(text)
    return "\n".join(said)


def _carries_on(blocks: list) -> bool:
    """Whether this message asked the tutor for the rest of a sentence that had broken off."""
    return any(b.get("type") == "text" and b["text"] == BROKEN_OFF_NOTE for b in blocks)


def _only_results(content) -> bool:
    """Whether a message holds the results of tool calls and nothing else."""
    return (isinstance(content, list) and bool(content)
            and all(isinstance(b, dict) and b.get("type") == "tool_result" for b in content))


def _board_calls(messages: list) -> list[tuple[int, str, dict]]:
    """Every time the tutor wrote on the board: (the message it was in, the call's id, its input). A call that never ran
    (the reply was cut off there, say) put nothing up."""
    failed = {b.get("tool_use_id") for m in messages if m["role"] == "user" for b in _blocks(m)
              if b.get("type") == "tool_result" and b.get("is_error")}
    return [(i, call_id, inp) for i, m in enumerate(messages) if m["role"] == "assistant"
            for call_id, inp in shown.calls_in(_blocks(m), live.BOARD_TOOL) if call_id not in failed]


def _boards(messages: list, since: int = 0) -> dict[int, list[dict]]:
    """The boards put up from this message on, drawn again: what the page got for each, by the message that made it."""
    now, out = shown.Board(), {}
    for i, call_id, inp in _board_calls(messages):
        try:
            put = shown.put(now, inp, call_id) if i >= since else shown.Put(shown.after(now, inp))
        except Exception:  # noqa: BLE001 - one board that won't draw mustn't lose the rest
            continue
        now = put.now
        if put.event:
            out.setdefault(i, []).append(put.event)
    return out


def _on_show(messages: list) -> shown.Board:
    """What stands on the board after these messages."""
    now = shown.Board()
    for _, _, inp in _board_calls(messages):
        now = shown.after(now, inp)
    return now


def _after_fallback(content: list) -> list:
    """What to keep of a reply in which a fallback model took over part-way through.

    The API marks each handoff with a `fallback` block. Thinking and tool calls the declining model
    produced before the last handoff must not be sent back, and those tool calls must not run; its
    text, the marker itself and everything after it stay exactly where they were.
    """
    last = max((i for i, b in enumerate(content) if b.type == "fallback"), default=-1)
    if last < 0:
        return content
    dropped = ("thinking", "redacted_thinking", "connector_text", "tool_use")
    return [b for i, b in enumerate(content) if i >= last or b.type not in dropped]


def _worth_keeping(content: list) -> list:
    """A reply as it goes into the history: without empty text, and nothing of it if only thinking is left. The API refuses
    both when they come back to it, in every request from then on."""
    kept = [b for b in content if b.type != "text" or b.text.strip()]
    return kept if any(b.type not in ("thinking", "redacted_thinking") for b in kept) else []


def _written(stream):
    """What has come of a reply that is still being written, or broke off; None if not even its beginning came."""
    try:
        return stream.current_message_snapshot if stream is not None else None
    except AssertionError:
        return None


def _span(seconds: float) -> str:
    minutes = round(seconds / 60)
    return f"{minutes} minutes" if minutes < 90 else f"about {round(minutes / 60)} hours"


class TutorSession:
    def __init__(self, subject_id: str, focus: str = "", task_id: str | None = None):
        self.subject_id = subject_id
        self.id = datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
        self.started = time.time()
        self.last_active = self.started  # when the learner last did anything in it
        # The session clock: the time spent in the session, not counting the time it was paused.
        self.active_s = 0.0                               # counted up to the last time the clock was stopped
        self.running_since: float | None = self.started   # when it was last started; None while it is stopped
        self.stopped_at: float | None = None              # when it was stopped, while it is
        self.said_at = 0.0    # what it showed when either side last said something
        self.not_work = 0.0   # how much of it were long silences
        self.focus = focus
        self.messages: list[dict] = []
        self.ended = False
        self.ending = False  # an End-session turn has been asked for and hasn't finished yet
        self.closing: dict | None = None  # closing it has failed and will be tried again: see put_off_closing
        self.drop_stale_thinking = False  # the API refused earlier thinking once; ask it to leave that out
        self.answered = False  # there is nothing more to ask Claude for, though the history doesn't end with its words:
                               # its tools' results wait there for the learner's next ones, or they stopped the reply
        self.broken_off = False  # the last reply broke off after its first words, and the rest hasn't been asked for
        self.turn_id = ""        # the page's name for the last turn, and where in the history its message is
        self.turn_at: int | None = None
        self.usage = cost.blank()

        self.unsaved = 0  # words of the learner's since the session's summary was last saved (or since it began)
        self.stuck = 0    # how many times running they have said they are stuck
        self.promised = 0  # how many times the tutor was told that it had only said it would come back to something
        self.on_one = 0   # how many times they have answered on the problem they are at
        self.board_title = ""  # ...which a board with another title ends
        self.marks = 0    # how many MINUTES_NOTEs the tutor has had
        self.notes: list[str] = []  # what the tutor is to hear with the learner's next words (see tell)
        self.idle_from = self.started  # when the last reply was over
        self._entries: list[dict] = []  # what is still to be written to the transcript
        self._at_rest()

        subject = store.get_subject(subject_id)
        progress = memory.at_start(subject_id)
        # What the tutor is told about each material. The search index (every page) isn't needed for that: it
        # is built in the background, and is ready by the first search.
        materials = store.material_summaries(subject_id)
        # A book club is talked about, not tutored: no plan, tracker or answer counts, and its writing ideas.
        self.discussion = store.is_discussion(subject)
        self.first = not self.discussion and first_session(progress)
        study_plan = None if self.discussion else plan.current(subject_id)
        course = None if self.discussion else plan.load_course(subject_id)
        self.task_id = task_id
        # What it is about, in a few words: the plan item it was started from, or the focus they gave it.
        item = next((t["title"] for t in (study_plan or {}).get("tasks", ()) if t["id"] == task_id), "")
        self.about = item or focus.strip()
        self.plan_tools = bool(study_plan)
        # The system prompt and the tool definitions are fixed for the whole session, and saved with it:
        # the prompt cache and the tutor's earlier thinking are both tied to them staying exactly the same.
        if self.discussion:
            self.tool_defs = DISCUSSION_TOOLS
        else:
            self.tool_defs = TOOLS + PLAN_TOOLS if study_plan else TOOLS
        self.system = build_system(
            subject, progress, materials, focus,
            plan_text=plan.prompt_block(study_plan, task_id=task_id) if study_plan else "",
            course_text=plan.course_block(course, study_plan) if course else "",
            book=plan.is_book(study_plan),
            discussion=self.discussion,
            item=f"[{task_id}] {item}" if item else "",
            ideas=store.load_ideas(subject_id) if self.discussion else None,
            exam_in=None if self.discussion else memory.days_left(subject_id),
        )
        # The review items it was given to ask about: see memory.closed.
        self.given = [] if self.discussion else [i["id"] for i in memory.due(progress)[:memory.SHOWN]]
        self.tools = self._tool_context()
        store.append_transcript(subject_id, self.id, {"event": "start", "focus": focus, "task": task_id,
                                                      "model": config.MODEL})
        self.save()
        memory.opened(subject_id, self.id)
        if materials:
            _warm_index(subject_id)

    def _at_rest(self) -> None:
        """What a session is only while it is in memory: no reply is being written, and none can be undone."""
        # Of what they are saying: where in the history it begins, the part that has a reply which stands, though they haven't
        # heard it, and the turn that it is the reply to.
        self._stands: tuple[int, str, str] | None = None
        self.writing = False                # Claude's reply is being written (not: saved)
        self._begun: _Begun | None = None   # the turn being answered, or the last one that was
        # The turns since the tutor last spoke that it only listened to, with what each has in the transcript: they can still be
        # thrown away (see throw_away). Then what is yet to go out of the transcript, and the ids of the turns that were thrown
        # away and the page may not have heard of.
        self._listened: list[tuple[_Begun, list[dict]]] = []
        self._gone: list[dict] = []
        self.overheard: list[str] = []
        self._cut: asyncio.Timeout | None = None  # what stops the request that is on its way
        self._saving: asyncio.Task | None = None  # a save on its way
        # About the turn being answered: it can still be stopped; they pressed Stop; all its words are out; Stop cut it
        # short; it saved the session's summary; the attached files had to be sent again.
        self._stoppable = self._stopped = self._all_said = self._cut_short = self._summed_up = self._files_resent = False

    def _tool_context(self, **kept) -> ToolContext:
        subject_id = self.subject_id
        return ToolContext(subject_id=subject_id, session_id=self.id, get_index=lambda: subject_index(subject_id),
                           minutes_elapsed=self.minutes, said=self.said, attached=self.attached,
                           last_active=lambda: self.last_active, **kept)

    def warm(self) -> None:
        """Have the search index ready for a session picked up from disk, as for a new one."""
        if not self.ended and any(store.materials_dir(self.subject_id).glob("*.json")):
            _warm_index(self.subject_id)

    def said(self) -> list[str]:
        """What the learner has said in the session, message by message."""
        out = []
        for m in self.messages:
            if m["role"] == "user":
                text = _learner_text(_blocks(m))
                if text:
                    out.append(text)
        return out

    def attached(self) -> bool:
        """Whether the learner has sent a file with anything they have said."""
        return any(b.get("type") == "attachment" for m in self.messages for b in _blocks(m))

    # ------------------------------------------------------------------
    # Saved state, so a session survives a server restart (e.g. a cloud host stopping an idle server
    # while the learner works in another tab for a while). It is saved when a turn begins, so that what the learner
    # said is never lost, and again when it is over.

    def _state(self) -> dict:
        return {
            "subject_id": self.subject_id, "id": self.id, "started": self.started, "focus": self.focus,
            "task_id": self.task_id, "about": self.about, "plan_tools": self.plan_tools, "discussion": self.discussion, "first": self.first,
            "system": self.system,
            "tools": self.tool_defs,
            "messages": [{**m, "content": _plain(m["content"])} for m in self.messages],
            "ended": self.ended, "ending": self.ending, "closing": self.closing, "usage": dict(self.usage),
            "summary_saved": self.tools.summary_saved, "last_active": self.last_active,
            "drop_stale_thinking": self.drop_stale_thinking, "tally": copy.deepcopy(self.tools.tally),
            "answered": self.answered, "broken_off": self.broken_off, "turn": self.turn_id, "turn_at": self.turn_at,
            "unsaved": self.unsaved, "stuck": self.stuck, "on_one": self.on_one, "board_title": self.board_title,
            "promised": self.promised,
            "marks": self.marks, "given": self.given, "notes": self.notes, "idle_from": self.idle_from,
            "entries": list(self._entries), "begun": copy.deepcopy(vars(self._begun)) if self._begun else None,
            "stands": self._stands, "listened": [[copy.deepcopy(vars(b)), entries] for b, entries in self._listened],
            "gone": list(self._gone), "overheard": self.overheard,
            "moved": [[*k, *v] for k, v in self.tools.moved.items()], "ticked": list(self.tools.ticked),
            "ideas_touched": list(self.tools.ideas_touched),
            "viewed": [[*k, {x: y for x, y in meta.items() if x != "path"}] for k, meta in self.tools.viewed.items()],
            "clock": {"active_s": self.active_s, "running_since": self.running_since, "stopped_at": self.stopped_at,
                      "said_at": self.said_at, "not_work": self.not_work},
        }

    def save(self) -> None:
        store.save_session_state(self.subject_id, self.id, self._state())

    async def _save(self) -> None:
        """Save without holding up the server: on a cloud disk, writing the file is a network upload."""
        state, before, self._saving = self._state(), self._saving, None
        if before:
            await before  # an older state must not land on top of this one
        await asyncio.to_thread(store.save_session_state, self.subject_id, self.id, state)

    def _save_meanwhile(self) -> None:
        """Save while Claude is being asked: it adds no wait, and what the learner just said is safe from now on."""
        state, before = self._state(), self._saving

        async def write() -> None:
            if before:
                await before
            try:
                await asyncio.to_thread(store.save_session_state, self.subject_id, self.id, state)
            except Exception as e:  # noqa: BLE001 - the save at the end of the turn says so, if it still can't
                log.warning(f"Session {self.id} couldn't be saved at the start of a turn ({type(e).__name__}).")
        self._saving = asyncio.create_task(write())

    def _keep(self, *entries: dict) -> None:
        """Entries for the session's transcript. Those of a turn are written together (on a cloud disk each write is a network
        upload) once the next turn is over, or the session, and go with the saved state until then: a turn can still be
        taken back when it is over."""
        self._entries += [{"t": store._now(), **e} for e in entries]

    async def _log(self, *entries: dict, but_last: bool = False) -> None:
        """Write what is waiting for the transcript, and these, and take out what is to go. If that can't be done now it goes on
        waiting. but_last: not what belongs to the last turn, which may still be taken back."""
        self._keep(*entries)
        b = self._begun
        before = b.logged if b else 0
        n = before if but_last and b else len(self._entries)
        waiting, self._entries = self._entries[:n], self._entries[n:]
        gone, self._gone = self._gone, []
        if b:
            b.logged = max(0, before - n)
        try:
            await asyncio.to_thread(store.append_transcript, self.subject_id, self.id, *waiting, without=gone)
        except OSError as e:
            self._entries, self._gone = waiting + self._entries, gone + self._gone
            if b:
                b.logged = before
            log.warning(f"Session {self.id}: the transcript couldn't be written ({type(e).__name__}); trying again later.")

    @classmethod
    def restore(cls, session_id: str) -> "TutorSession | None":
        state = store.find_session_state(session_id)
        if state is None:
            return None
        self = cls.__new__(cls)
        self.subject_id, self.id, self.started = state["subject_id"], state["id"], state["started"]
        self.focus, self.task_id, self.system = state["focus"], state.get("task_id"), state["system"]
        self.about = state.get("about", self.focus)
        self.messages, self.ended = state["messages"], state["ended"]
        self.usage = {**cost.blank(), **state["usage"]}  # sessions saved before costs were counted lack some keys
        self.ending, self.closing = state.get("ending", False), state.get("closing")
        self.drop_stale_thinking = bool(state.get("drop_stale_thinking"))
        self.answered, self.broken_off = bool(state.get("answered")), bool(state.get("broken_off"))
        self.turn_id, self.turn_at = state.get("turn") or "", state.get("turn_at")
        self._at_rest()
        self.last_active = state.get("last_active") or self.started
        self.idle_from = state.get("idle_from") or self.last_active
        clock = state.get("clock") or {}
        if clock:
            self.active_s, self.running_since = float(clock.get("active_s") or 0.0), clock.get("running_since")
            self.stopped_at = clock.get("stopped_at")
        elif self.ended:  # saved before sessions had a clock: it ran until the last thing done in the session
            self.active_s, self.running_since, self.stopped_at = self.last_active - self.started, None, self.last_active
        else:             # ...or has been running since the session began
            self.active_s, self.running_since, self.stopped_at = 0.0, self.started, None
        self.said_at, self.not_work = clock.get("said_at", self.elapsed()), clock.get("not_work", 0.0)
        self.plan_tools, self.discussion = bool(state.get("plan_tools")), bool(state.get("discussion"))
        self.first = bool(state.get("first"))
        # Sessions saved before tool definitions were kept with them fall back to today's definitions.
        self.tool_defs = state.get("tools") or (TOOLS + PLAN_TOOLS if self.plan_tools else TOOLS)
        self.tools = self._tool_context(summary_saved=state.get("summary_saved", False), tally=state.get("tally") or {},
                                        moved={(m, t): (a, b) for m, t, a, b in state.get("moved") or []},
                                        viewed={(m, p): meta for m, p, meta in state.get("viewed") or []},
                                        ticked=list(state.get("ticked") or []),
                                        ideas_touched=list(state.get("ideas_touched") or []))
        self.tools.whiteboard = _on_show(self.messages)
        self._entries = list(state.get("entries") or [])
        self._begun = _Begun(**state["begun"]) if state.get("begun") else None
        self._listened = [(_Begun(**b), entries) for b, entries in state.get("listened") or []]
        self._gone, self.overheard = list(state.get("gone") or []), list(state.get("overheard") or [])
        # The server may have been stopped between writing some of them to the transcript and saving that it had.
        there = store.read_lines(store.session_log_path(self.subject_id, self.id)) if self._entries else []
        while self._entries and self._entries[0] in there[-200:]:
            del self._entries[0]
            if self._begun:
                self._begun.logged = max(0, self._begun.logged - 1)
        self._stands = tuple(state["stands"]) if state.get("stands") else None
        self.stuck, self.promised = int(state.get("stuck") or 0), int(state.get("promised") or 0)
        self.marks = int(state["marks"]) if "marks" in state else self.minutes() // MINUTES_NOTE
        self.on_one, self.board_title = int(state.get("on_one") or 0), state.get("board_title") or ""
        self.given, self.notes = list(state.get("given") or []), list(state.get("notes") or [])
        # Saved before this was counted: all of it, if there is no summary yet.
        self.unsaved = int(state["unsaved"]) if "unsaved" in state else (
            0 if self.tools.summary_saved else sum(len(x.split()) for x in self.said()))
        return self

    # ------------------------------------------------------------------
    # The session clock. It runs from the start of the session, stops while the session is paused, and
    # stops for good when the session ends. It is kept here, and saved with the session, so the time the
    # app shows is the same after the page is reloaded or the server restarted.

    def elapsed(self) -> float:
        """Seconds spent in the session so far, not counting the time it was paused."""
        running = time.time() - self.running_since if self.running_since is not None else 0.0
        return max(0.0, self.active_s + running)

    def _long_silence(self) -> float:
        """How long neither side has said anything, if that is too long for them to have been working."""
        silence = self.elapsed() - self.said_at
        return silence if silence >= GONE_S else 0.0

    def _end_silence(self) -> None:
        """Somebody says something, or has just finished: what was a long silence until now stays out of the time worked."""
        self.not_work += self._long_silence()
        self.said_at = self.elapsed()

    def minutes(self) -> int:
        """The minutes worked: those of the clock, without the long silences. The tutor is told these, and they go in the log."""
        return round((self.elapsed() - self.not_work - self._long_silence()) / 60)

    def clock(self) -> dict:
        """The clock as the app shows it. (A session that has ended is over, not paused.)"""
        return {"elapsed_s": round(self.elapsed()), "paused": self.running_since is None and not self.ended}

    def stop_clock(self, at: float | None = None) -> bool:
        """Stop the clock: now, or as of an earlier moment (`at`) if the learner had already walked away by
        then. False if it was already stopped."""
        if self.running_since is None:
            return False
        now = time.time()
        end = now if at is None else min(now, max(self.running_since, at))
        self.active_s += end - self.running_since
        self.running_since, self.stopped_at = None, end
        return True

    async def pause(self) -> bool:
        """The learner pressed Pause. Nothing is said to the tutor: the conversation simply waits."""
        if self.ended or not self.stop_clock():
            return False
        self._end_silence()  # (they are there to press it: what they do in silence after it counts by itself)
        self._keep({"event": "pause"})
        return True

    async def carry_on(self) -> bool:
        """The learner is back: start the clock again. The time away isn't counted against the plan item
        being timed either (it would otherwise come out of the day's study time)."""
        if self.ended or self.running_since is not None:
            return False
        now = time.time()
        away_from, self.stopped_at, self.running_since = self.stopped_at or now, None, now
        self._keep({"event": "resume", "paused_s": round(now - away_from)})
        if self.plan_tools and now > away_from:
            try:
                await asyncio.to_thread(plan.skip_time, self.subject_id, datetime.fromtimestamp(away_from),
                                        datetime.fromtimestamp(now))
            except Exception as e:  # noqa: BLE001 - the session carries on whatever became of the plan's timing
                log.warning(f"Session {self.id}: the pause wasn't taken off the plan item's time ({type(e).__name__}).")
        return True

    def history(self, before: int | None = None) -> list[dict]:
        """The conversation so far as the app shows it: learner and tutor turns and the boards.
        before: only what comes before this message."""
        out: list[dict] = []
        rest = False  # what comes next is the rest of what broke off
        boards = _boards(self.messages[:before])
        turns = {b.at: b.id for b, _ in self._listened if b.id}  # (they may still have to go: see throw_away)
        for i, m in enumerate(self.messages[:before]):
            blocks = _blocks(m)
            if m["role"] == "user":
                rest = _carries_on(blocks)
                files = [{k: v for k, v in b.items() if k != "type"} for b in blocks if b.get("type") == "attachment"]
                said = _learner_text(blocks)
                if said or files:
                    out.append({"kind": "learner", "text": said, **({"files": files} if files else {}),
                                **({"turn": turns[i]} if i in turns else {})})
            elif m["role"] == "assistant":
                said = live.unpointed(live.said_in(blocks)).strip()
                if said and rest and out and out[-1]["kind"] == "tutor":
                    out[-1]["text"] += live.gap(out[-1]["text"], said, " ") + said
                elif said:
                    out.append({"kind": "tutor", "text": said})
                out += [{**e, "kind": "board"} for e in boards.get(i, ())]
        return out

    def _last_asked(self) -> int:
        """Where in the history the last turn's message is."""
        if self.turn_at is not None and self.turn_at < len(self.messages):
            return self.turn_at
        return next((i for i in range(len(self.messages) - 1, -1, -1)  # (the last turn was undone, or this wasn't kept yet)
                     if self.messages[i]["role"] == "user" and not _only_results(self.messages[i]["content"])), -1)

    def _last_reply(self, at: int | None = None) -> tuple[str, list[dict]]:
        """The tutor's last reply, whole: everything it said since the turn began (or since message `at`), and the boards it showed."""
        at = self._last_asked() if at is None else at
        said, joint = "", "\n\n"
        for m in self.messages[at + 1:]:
            blocks = _blocks(m)
            if m["role"] == "user":
                joint = " " if _carries_on(blocks) else "\n\n"
            elif m["role"] == "assistant":
                part = live.said_in(blocks)
                said += live.gap(said, part, joint) + part
        return said, [b for boards in _boards(self.messages, at + 1).values() for b in boards]

    def last_line(self) -> str:
        """The end of what the tutor last said, to recognise the session by."""
        for m in reversed(self.messages):
            if m["role"] == "assistant":
                said = " ".join(live.unpointed(live.said_in(_blocks(m))).split())
                if said:
                    return said if len(said) <= 200 else "…" + said[-200:].split(" ", 1)[-1]
        return ""

    def recap(self) -> dict:
        """What came of the session, for the page to show at its end."""
        progress = store.load_progress(self.subject_id)
        left = progress.get("left_off") or {}
        tally = tally_event(self.tools.tally)
        ideas = {i["id"]: i["title"] for i in store.load_ideas(self.subject_id)} if self.discussion else {}
        # The item it was begun with, if nothing has become of it: not done, not left out, nor put down to come round again.
        begun = next((t["title"] for t in (plan.load_plan(self.subject_id) or {}).get("tasks", ()) if t["id"] == self.task_id
                      and plan.is_open(t) and (t.get("covered_on") or "") < store.session_date(self.id)), "")
        return {
            "minutes": self.minutes(), "not_counted": round((self.not_work + self._long_silence()) / 60), "said": bool(self.said()),
            "tally": {k: tally[k] for k in ("correct", "total")} if tally["total"] else None,
            "topics": [{"module": m, "topic": t, "from": a, "to": b} for (m, t), (a, b) in self.tools.moved.items() if a != b],
            "plan_done": list(self.tools.ticked),
            "plan_left": begun,
            "ideas": [ideas[i] for i in self.tools.ideas_touched if i in ideas],
            "next": left.get("next_start", "") if left.get("session") == self.id else "",
            "files": attachments.not_kept(self.subject_id, attachments.sent(self.subject_id, self.id, self.messages),
                                          store.list_materials(self.subject_id)),
        }

    # ------------------------------------------------------------------
    # Keeping the history sendable after something went wrong.

    def _drop_unanswered_end(self) -> None:
        """Take back an End-session request that never got an answer.

        An End turn adds the learner's note and then an operator note. If the API call then failed, the
        operator note is left last, and the API rejects any learner message placed straight after it, on
        every later turn. Nothing was produced in reply to the pair, so removing it loses nothing.
        """
        if self.messages and self.messages[-1]["role"] == "system":
            self.messages.pop()
            last = self.messages[-1] if self.messages else None
            if last and last["role"] == "user":
                if isinstance(last["content"], str):
                    self.messages.pop()
                elif (isinstance(last["content"], list) and len(last["content"]) > 1
                      and isinstance(last["content"][-1], dict) and last["content"][-1].get("type") == "text"):
                    # The End note joined the answer to a keep_listening call (see _add_user): take back the note.
                    last["content"] = last["content"][:-1]

    def _answer_dangling_tools(self) -> bool:
        """If the last reply asked for tools that never got results (the server stopped mid-turn), answer them.

        Every tool call must be followed by its result or the API rejects the conversation from then on.
        """
        last = next((m for m in reversed(self.messages) if m["role"] != "system"), None)
        if last is None or last["role"] != "assistant" or not isinstance(last["content"], list):
            return False
        calls = [b for b in _plain(last["content"]) if isinstance(b, dict) and b.get("type") == "tool_use"]
        if not calls:
            return False
        self.messages.append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": b["id"], "is_error": True,
             "content": "The app restarted before this ran, so it did not happen. Call it again if it is still needed."}
            for b in calls]})
        return True

    # ------------------------------------------------------------------
    # The end of a session.

    def nothing_to_save(self) -> bool:
        """Whether a summary now would have nothing to add: the learner has said nothing at all, or no more than a word in
        passing since the last one."""
        return not self.unsaved or (self.tools.summary_saved and self.unsaved < SMALL_TALK_WORDS)

    async def _finish_ending(self) -> None:
        self.ended, self.ending, self.closing, self.broken_off = True, False, None, False
        self.stop_clock()
        minutes = self.minutes()
        await asyncio.to_thread(self._answers_to_plan)
        files = await asyncio.to_thread(attachments.sent, self.subject_id, self.id, self.messages)
        if self.tools.summary_saved:
            # The summary is often saved before the very end (or part-way, before a break): the log's entry
            # for this session should say how long the session lasted in the end, and all that was sent in it.
            await asyncio.to_thread(store.amend_log, self.subject_id, {self.id: {"minutes": minutes, "files": files}})
        elif self.unsaved:
            await asyncio.to_thread(self._own_summary, minutes, files)
        # (A session in which the learner said nothing leaves no trace in the log.)
        missed = [(e["cause"], e["question"]) for entries in self.tools.tally.values() for e in entries if e.get("cause")]
        await asyncio.to_thread(memory.closed, self.subject_id, self.id,
                                self.given if self.unsaved or self.tools.summary_saved else [], missed)
        await self._log({"event": "end", "minutes": minutes, "usage": self.usage})
        await self._save()
        await self.release_files()
        attachments.forget(self.id)

    def _answers_to_plan(self) -> None:
        """Answers counted for a set on the plan that was never ticked off: the session ended in the middle of it."""
        if not self.plan_tools or not self.tools.tally:
            return
        try:
            on = store.study_date(datetime.fromtimestamp(self.last_active))
            for t in today.take_answers(self.subject_id, self.tools.tally, self.id, on):
                if t["done"] and t["title"] not in self.tools.ticked:
                    self.tools.ticked.append(t["title"])
                self._keep({"plan_done": t["id"], "outcome": "done" if t["done"] else "part", "result": t["result"], "by": "app"})
        except Exception as e:  # noqa: BLE001 - the session ends all the same; its answers are in the transcript
            log.warning(f"Session {self.id}: its answers couldn't be put on the plan ({type(e).__name__}).")

    def _own_summary(self, minutes: int, files: list[dict]) -> None:
        """What the app itself knows of a session the tutor never summed up, for the log; and the next session is given the
        last thing that was said, to go on from."""
        known = [f"{sum(1 for e in entries if e['correct'])} of {len(entries)} right on {name}"
                 for name, entries in self.tools.tally.items() if entries]
        moved = [(m, t, b) for (m, t), (_, b) in self.tools.moved.items()]
        known += [f"{t}: {b}" for _, t, b in moved]
        known += [f"done: {title}" for title in self.tools.ticked]
        store.add_log(self.subject_id, self.id, list(dict.fromkeys(m for m, _, _ in moved)),
                      "The tutor's summary of this session is missing. " + ("; ".join(known) + "." if known else
                                                                            "Nothing was recorded in it."), minutes, files)
        last, theirs = self.last_line(), " ".join((self.said() or [""])[-1].split())
        if last:
            store.save_left_off(self.subject_id, "Pick up where the last session stopped (it was never summed up). The last "
                                f'thing you said was: "{last}"' + (f' They had just said: "{theirs[-200:]}"' if theirs else ""),
                                session_id=self.id, as_of=self.last_active)

    async def give_up(self) -> None:
        """End the session without asking Claude for a summary: there is nothing to save, or asking has failed too often."""
        self._drop_unanswered_end()
        await self._finish_ending()

    async def put_off_closing(self, why: str, counts: bool = True, left: bool = False) -> float:
        """Closing the session has failed: it stays as it is, to be closed later. Returns in how many seconds to try again.
        counts: not for a refusal that lifts once they have done something about it (paid for credits, say).
        left: they ended it themselves."""
        c = self.closing or {"since": time.time(), "tries": 0, "counted": 0, "left": left}
        wait = CLOSE_AGAIN[min(c["tries"], len(CLOSE_AGAIN) - 1)]
        self.ended = False
        self.closing = {**c, "tries": c["tries"] + 1, "counted": c["counted"] + counts, "why": why, "next": time.time() + wait}
        await self._log({"event": "closing failed", "why": why})
        await self._save()
        return wait

    # ------------------------------------------------------------------
    # Attachments kept in Claude's file storage.

    async def upload_attachment(self, meta: dict) -> None:
        """Put an attached image or PDF into Claude's file storage, so each request names it instead of carrying it.

        This happens once, when the file is attached and before it is first used: how a file appears in the
        conversation must never change afterwards. If the upload fails, the file travels inside each request,
        as it always could. Never raises.
        """
        if not config.FILES_API or self.ended or meta.get("kind") not in attachments.REMOTE_KINDS:
            return
        try:
            path = attachments.files_dir(self.subject_id, self.id) / meta["file"]
            data = await asyncio.to_thread(path.read_bytes)
            # Stored under its neutral local name: the learner's own file name has no need to go there, and
            # may hold characters the storage refuses.
            uploaded = await asyncio.wait_for(
                (await client()).files.upload(file=(meta["file"], data, meta["media_type"]),
                                              expires_in_seconds=attachments.REMOTE_SECONDS), timeout=120)
            if self.ended:  # the session was closed while this was on its way: nothing will ever use it
                await (await client()).files.delete(uploaded.id)
                return
            await asyncio.to_thread(attachments.set_remote, self.subject_id, self.id, meta["id"], uploaded.id)
        except Exception as e:  # noqa: BLE001 - whatever went wrong, sending the file inline still works
            code = getattr(e, "status_code", None)
            log.warning(f"An attachment wasn't put in Claude's file storage ({type(e).__name__}{f' {code}' if code else ''}); "
                        "it will be sent inside each request instead.")

    async def _forget_remote_files(self) -> int:
        """Stop naming the uploaded copies of this session's attachments, and delete them from the storage."""
        ids = await asyncio.to_thread(attachments.drop_remote, self.subject_id, self.id)
        if ids:
            files = (await client()).files
            done = await asyncio.gather(*(files.delete(i) for i in ids), return_exceptions=True)
            left = [i for i, r in zip(ids, done)
                    if isinstance(r, BaseException) and not isinstance(r, sdk().NotFoundError)]
            if left:
                log.warning(f"Couldn't delete {len(left)} attachment(s) from Claude's file storage ({', '.join(left)}). "
                            f"They expire by themselves within {attachments.REMOTE_DAYS} days.")
        return len(ids)

    async def release_files(self) -> None:
        """Once a session has ended nothing refers to its uploaded attachments any more: remove them. Never raises."""
        try:
            await asyncio.wait_for(self._forget_remote_files(), timeout=30)
        except Exception as e:  # noqa: BLE001 - the session has ended either way
            log.warning(f"Clearing session {self.id}'s uploaded attachments failed: {type(e).__name__}. "
                        f"They expire by themselves within {attachments.REMOTE_DAYS} days.")

    # ------------------------------------------------------------------

    def _request_params(self, cached: bool = True) -> dict:
        """cached: keep the conversation in the prompt cache for the next request. (Not when there won't be one, and it
        isn't there already: writing it costs more than sending it plain.)"""
        betas: list[str] = []
        params: dict = {
            "model": config.MODEL,
            "max_tokens": config.MAX_TOKENS,
            "system": self.system,
            "tools": self.tool_defs,
            "thinking": {"type": "adaptive"},
            "output_config": {"effort": config.EFFORT},
            # Cache everything up to the newest message; each turn reads the previous turn's prefix. Kept for
            # an hour by default, so the cache is still there after a stretch of work away from the tutor.
            "cache_control": {"type": "ephemeral", "ttl": "1h"} if config.CACHE_TTL == "1h" else {"type": "ephemeral"},
        }
        if not cached:
            del params["cache_control"]
        if config.FALLBACKS:
            # If a safety classifier declines a turn, the API re-runs it on a fallback model.
            betas.append("server-side-fallback-2026-07-01")
            params["fallbacks"] = "default"
        edits: list[dict] = []
        if config.EARLIER_THINKING == "drop":
            # Leave the thinking of earlier replies out of the request (the API does this on its side: the history
            # kept here stays whole). Only the reply in progress keeps its own, across its tool calls. With one
            # turn kept, the prefix read from the cache stays the same from one request to the next, so this
            # costs no extra cache writes. (Listed first: the API wants this edit before any other.)
            betas.append("context-management-2025-06-27")
            edits.append({"type": "clear_thinking_20251015", "keep": {"type": "thinking_turns", "value": 1}})
        if config.COMPACTION:
            betas.append("compact-2026-01-12")
            edits.append({"type": "compact_20260112"})
        if edits:
            params["context_management"] = {"edits": edits}
        if config.SPEED:
            params["speed"] = config.SPEED
        if self.drop_stale_thinking:
            # Only after the API has refused this session's earlier thinking (see _run_tool_loop).
            betas.append("thinking-binding-controls-2026-08-01")
            params["thinking"] = {"type": "adaptive", "block_binding": {"prefix_mismatch_behavior": "drop_block"}}
        if betas:
            params["betas"] = betas
        return params

    # ------------------------------------------------------------------
    # What the learner says, and taking it back.

    _COUNTS = ("stuck", "on_one", "board_title", "marks", "notes", "unsaved", "answered", "broken_off", "promised")

    def _counts(self) -> dict:
        """What the app goes by from one turn to the next, to be put back if a turn is undone."""
        return {k: getattr(self, k) for k in self._COUNTS}

    def _put_back(self, before: dict) -> None:
        came_since = [n for n in self.notes if n not in before["notes"]]
        for k, v in before.items():
            setattr(self, k, v)
        self.notes = [*self.notes, *came_since]

    def _put(self, content) -> tuple[int, list | None]:
        """Put a message from the learner's side in the history. Returns where it is, and what was there before, if it
        joined one: after a reply that ended with its tool calls (the tutor's words were inside them, or it chose to stay
        quiet), the history ends with their results, which no request has carried yet, and what comes next goes in that
        same message."""
        last = self.messages[-1] if self.messages else None
        if last and last["role"] == "user" and _only_results(last["content"]):
            held = last["content"]
            last["content"] = held + ([{"type": "text", "text": content}] if isinstance(content, str) else list(content))
            return len(self.messages) - 1, held
        self.messages.append({"role": "user", "content": content})
        return len(self.messages) - 1, None

    def _add_user(self, content, turn_id: str = "", kind: str = "message", before: dict | None = None) -> None:
        """Begin a turn with this message. before: the counts as they were, if something has changed them already."""
        if not self._kept_listening():
            self._listened = []
        begun = _Begun(turn_id, kind, 0, None, before or self._counts(), copy.deepcopy(self.tools.tally), len(self._entries),
                       acted=kind not in ("message", "quiet"), quoted=dict(self.tools.quoted))
        begun.at, begun.joined = self._put(content)
        self._begun, self.turn_id, self.turn_at = begun, turn_id, begun.at
        self.answered = self.broken_off = False

    def can_undo(self, turn_id: str) -> bool:
        """Whether the reply being written to a turn can be dropped, to be undone: the turn hasn't begun yet, or its reply is
        still being written and has changed nothing for good."""
        b = self._begun
        return b is None or b.id != turn_id or (self.writing and not b.acted)

    def _take_back(self, turn_id: str) -> bool:
        """Undo a turn, back to before the learner's message: they were still talking, and have heard nothing of the
        reply. Only ever the last one, so the history stays exactly what every reply left in it was written after."""
        b = self._begun
        if b is None or not turn_id or b.id != turn_id or b.acted:
            return False
        self._undo(b)
        return True

    def _undo(self, b: _Begun) -> None:
        if b.joined is None:
            del self.messages[b.at:]
        else:
            del self.messages[b.at + 1:]
            self.messages[b.at]["content"] = b.joined
        self._put_back(b.before)
        self.tools.tally, self.tools.quoted = b.tally, b.quoted
        self.tools.whiteboard = _on_show(self.messages)
        # What was said goes from the transcript too. That they paused meanwhile stays.
        self._entries[b.logged:] = [e for e in self._entries[b.logged:] if e.get("event") in ("pause", "resume")]
        self._begun, self.turn_id, self.turn_at = None, "", None
        self._listened = [(x, entries) for x, entries in self._listened if x.at < b.at]

    def _only_listened(self, b: _Begun, spoken: list[str]) -> None:
        """The tutor has chosen to go on listening. If nothing else came of this turn (nothing said, looked up or recorded, no
        file sent along, no earlier reply that stands with it), it can be thrown away as if it had never been."""
        if (b.kind == "message" and len(self.messages) == b.at + 3 and not "".join(spoken).strip() and not self._stands
                and not any(x.get("type") == "attachment" for x in _blocks(self.messages[b.at]))):
            self._listened.append((b, [e for e in self._entries[b.logged:] if e.get("event") not in ("pause", "resume")]))

    def listened(self) -> list[tuple[_Begun, list[dict]]]:
        """The turns that can be thrown away, the last one first: those that the history ends with, one straight after the other."""
        run, end = [], len(self.messages)
        for b, entries in reversed(self._listened if self._kept_listening() else []):
            if b.at + 3 != end:
                break
            run.append((b, entries))
            end = b.at + (b.joined is not None)
        return run

    def throw_away(self, most: int | None = None, answering: _Begun | None = None) -> list[str]:
        """What was said wasn't meant for the tutor: it goes out of the history, and out of the transcript, where only stays how
        many messages it was. These are the one being answered (`answering`), if there is one, and before it those that the tutor
        has only listened to: `most` in all, or as many as there are. None from before it last spoke: what is left has to be
        exactly what it wrote its replies after. Returns the ids of the turns that are gone, in the order they were said."""
        gone = []
        if answering:
            self._undo(answering)
            gone += [answering.id] if answering.kind != "quiet" else []
        for b, entries in self.listened()[:None if most is None else most - len(gone)]:
            for e in entries:  # (some of it may be in the transcript already, or half of it if the server was stopped just then)
                if waits := e in self._entries:
                    self._entries.remove(e)
                if not waits or "text" in e:
                    self._gone.append(e)
            b.logged = len(self._entries)
            self._undo(b)
            gone.insert(0, b.id)
        if gone:
            self._keep({"event": "overheard", "messages": len(gone)})
            self.overheard = self.overheard + gone
        return gone

    def _gone_for_the_page(self, turns: list[str]) -> dict:
        """These turns were thrown away. All of what was said in them, or all but `kept`: the page shows as one message what they
        said first, with a reply that stands, and what came after that."""
        return {"gone": turns, "kept": self._stands[1] if self._stands else None}

    def tell(self, note: str) -> None:
        """Something that happened outside the conversation and that the tutor should know by the learner's next words (a
        file was added to the materials, say): it goes before them, on a line of its own."""
        self.notes = [*self.notes, f"[App: {' '.join(note.replace('[', '(').replace(']', ')').split())}]"]

    async def _remarks(self, text: str, away: float) -> str:
        """What the app knows that the tutor can't see, as notes to go before the learner's words: what it was told to pass
        on, that they are back after a while, how the time is going, that something it promised isn't on its list, and that
        they are stuck on something."""
        notes, self.notes = list(self.notes), []
        if away >= AWAY_S:
            notes.append(AWAY_NOTE.format(away=_span(away)))
        if self.minutes() // MINUTES_NOTE > self.marks:
            self.marks = self.minutes() // MINUTES_NOTE
            notes.append(await asyncio.to_thread(self._time_note, self.marks * MINUTES_NOTE))
        if not self.discussion and self.promised < PROMISES and self._only_promised():
            self.promised += 1
            notes.append(PROMISE_NOTE)
        self.stuck = self.stuck + 1 if STUCK.search(text) and len(text.split()) <= 40 else 0
        if not self.discussion:
            self.on_one += 1
            if self.on_one == LONG_PROBLEM:
                notes.append(LONG_PROBLEM_NOTE.format(n=LONG_PROBLEM))
            elif self.stuck >= 2:
                notes.append(STUCK_NOTE)
        return "".join(n + "\n" for n in notes)

    def _only_promised(self) -> bool:
        """Whether the tutor's last reply says that it will come back to something, and did nothing that will see to that."""
        reply = [b for m in self.messages[self._last_asked() + 1:] if m["role"] == "assistant" for b in _blocks(m)]
        return promises(live.said_in(reply)) and not any(b.get("name") in BRINGS_BACK for b in reply)

    def _time_note(self, minutes: int) -> str:
        more = ""
        try:
            if self.plan_tools:
                left = plan.summary(plan.current(self.subject_id), days=0)["today"]["minutes_left"]
                more += DAY_LEFT.format(left=_span(left * 60)) if left else ""
            if not self.discussion:
                owed = [i for i in memory.due(store.load_progress(self.subject_id), session_id=self.id)
                        if memory.promised(i)]
                more += OWED.format(items="; ".join(f"{i['id']}, {i['ask'].rstrip('. ')}" for i in owed[:3]) + ".") if owed else ""
        except Exception as e:  # noqa: BLE001 - a reminder isn't worth a turn that fails
            log.warning(f"Session {self.id}: the time note went without the day's plan ({type(e).__name__}).")
        clock = datetime.now().strftime("%I:%M %p").lstrip("0")
        return TIME_NOTE.format(minutes=minutes, clock=clock, more=more.replace("[", "(").replace("]", ")"))

    # ------------------------------------------------------------------
    # A turn.

    async def turn(self, kind: str, text: str = "", interrupted_after: str = "",
                   files: list[str] | None = None, overlapped: bool = False, turn_id: str = "", replaces: str = "",
                   added: str = "", about: dict | None = None, whole: bool = False, silence: int = 0,
                   stopped: bool = False) -> AsyncIterator[dict]:
        """Run one learner turn and yield events for the browser.

        kind: start; message; wrap (they want to finish, and to sum up first); end; close (the app ends it: nobody is there);
        quiet (the tutor chose to keep listening, and for `silence` seconds nothing more has come); app (something the
        learner did in the app); opening (the app's own note as a session starts, or is picked up again); retry.
        about: how the message was sent and what became of the reply before it, for the transcript only.
        overlapped: the learner said this while the tutor's previous reply was still being written, before they
        had heard it (so it is often just the end of what they had been saying).
        replaces: the turns this one carries on from, by their ids, the last one first. The learner hadn't finished: they
        went on talking before they heard any of the reply. The last turn is undone if it is one of these (or this very
        one, asked for again), and this one's text is all of what they said. If it can't be undone (its reply has recorded
        something), its reply is sent again, as they never heard it, and only what they added is answered.
        whole: for a retry, the page no longer has what was already said of the reply."""
        self._stats = {"t0": time.monotonic(), "first": None, "requests": 0, "tools": [], "usage": dict(self.usage)}
        self._stoppable, self._stopped = True, stopped
        self._all_said = self._cut_short = self._summed_up = self._files_resent = False
        outcome = "failed"
        try:
            # Closed as soon as this is (a caller that stops listening), so its own clean-up runs then, not later.
            async with contextlib.aclosing(self._turn(kind, text, interrupted_after, files, overlapped, turn_id,
                                                      replaces, added, about, whole, silence)) as events:
                async for event in events:
                    yield event
            outcome = "stopped" if self._cut_short else "done"
        finally:
            self._stoppable = False
            self._log_timing(kind, outcome)
            await asyncio.to_thread(cost.record, "close" if kind == "close" else "session", self.subject_id, self.id,
                                    cost.since(self._stats["usage"], self.usage))

    def _log_timing(self, kind: str, outcome: str) -> None:
        """One line in the server log on how the turn went: how long until the tutor's first words and in all,
        what it asked Claude for, and what that cost. Never anything said."""
        st = self._stats
        if not st["requests"]:
            return  # nothing was asked of Claude (a note with nothing in it, a reply sent again)
        took = time.monotonic() - st["t0"]
        used = {k: self.usage.get(k, 0) - st["usage"].get(k, 0) for k in ("input", "output", "cache_read", "cache_write")}
        taken_in = used["input"] + used["cache_read"] + used["cache_write"]
        dollars = self.usage.get("cost", 0.0) - st["usage"].get("cost", 0.0)
        first = f"first words after {st['first']:.1f}s, " if st["first"] is not None else "nothing said, "
        log.info(f"Turn ({kind}) {outcome} in session {self.id}: {st['requests']} request(s), "
                 f"tools: {', '.join(st['tools']) or 'none'}; {first}{took:.1f}s in all; "
                 f"{taken_in:,} tokens in ({round(100 * used['cache_read'] / taken_in) if taken_in else 0}% from the "
                 f"cache), {used['output']:,} out; about ${dollars:.4f}")

    async def _turn(self, kind: str, text: str, interrupted_after: str, files: list[str] | None, overlapped: bool,
                    turn_id: str, replaces: str, added: str, about: dict | None, whole: bool,
                    silence: int) -> AsyncIterator[dict]:
        if turn_id and turn_id in self.overheard:
            # Asked for again: the page never heard that it was thrown away (the server was restarted), or that couldn't be saved.
            await self._log(but_last=True)
            await self._save()
            yield {"type": "paused", "why": "not meant for me", **self._gone_for_the_page(self.overheard)}
            return
        gone = [t for t in self.overheard if t not in replaces.split()]
        if gone:
            yield {"type": "gone", **self._gone_for_the_page(gone)}  # (a page that went on before it heard of that still shows them)
        self.overheard = gone  # (what this turn goes on from is back with it)
        if self.nothing_to_save() and (kind == "close" or (kind == "end" and not text.strip())):
            await self.give_up()  # (what the tutor would say now, it has said: no second goodbye)
            return
        away = time.time() - self.idle_from
        cold = away > (3600 if config.CACHE_TTL == "1h" else 300)
        if kind not in ("close", "quiet"):
            self.last_active = time.time()
        # Anything said in a paused session starts its clock again (the app does this itself before it sends
        # a message; this is for a turn that arrives without that). Ending a paused session doesn't, nor does
        # asking for a reply that was lost.
        if kind not in ("end", "close", "quiet", "retry"):
            await self.carry_on()
        if kind == "quiet" and not self._kept_listening():
            return
        self._end_silence()
        # A server restart in the middle of a turn can leave tool calls without results.
        repaired = self._answer_dangling_tools()
        if kind == "retry":
            async with contextlib.aclosing(self._again(whole)) as events:
                async for event in events:
                    yield event
            return
        as_sent, last = text, self._begun
        # What came before it. (The last turn may be out of the history: thrown away, or taken back by one that never got into it.)
        previous = last.id if last else self._stands[2] if self._stands else ""
        if kind != "message" or not previous or previous not in (turn_id, *replaces.split()):
            self._stands = None
        else:
            counts = self.tools.tally
            if last is not None and not self._take_back(last.id):
                # Its reply has changed something for good, and they haven't heard it: it is sent again, whole.
                self._stands = (self._stands[0] if self._stands else last.at, last.whole, last.id)
            elif counts != self.tools.tally:
                yield tally_event(self.tools.tally)
            if self._stands:
                said, boards = self._last_reply(self._stands[0])
                if said:
                    yield {"type": "text", "text": said + "\n\n"}
                    yield {"type": "said"}
                for b in boards:
                    yield b
                text = text[len(self._stands[1]):].strip() if text.startswith(self._stands[1]) else added or text
                had = {b.get("id") for m in self.messages for b in _blocks(m) if b.get("type") == "attachment"}
                files, interrupted_after, overlapped = [f for f in files or [] if f not in had], "", True
        self._drop_unanswered_end()
        self.ending = kind in ("end", "close")
        before, earlier = self._counts(), self._begun
        entry = {"role": "learner", "kind": kind, "text": text, **(about or {})}  # for the transcript
        if kind == "start":
            note = DISCUSSION_START_NOTE if self.discussion else FIRST_START_NOTE if self.first else SESSION_START_NOTE
            self._add_user(f"{note}\n{text.strip()}".strip(), turn_id, kind)
        elif kind == "wrap":
            self._add_user(DISCUSSION_WRAP_NOTE if self.discussion else WRAP_UP_NOTE, turn_id, kind)
        elif kind == "quiet":
            self._add_user(SILENCE_NOTE.format(seconds=max(1, silence)), turn_id, kind)
            entry = {"event": "silence", "seconds": silence}
        elif self.ending:
            self._add_user(text.strip() or "[The learner pressed End session.]", turn_id, kind)
            # Operator instruction for this turn only; keeps the cached prefix intact.
            self.messages.append({"role": "system", "content": CLOSE_NOTE if kind == "close" else
                                  DISCUSSION_END_NOTE if self.discussion else SESSION_END_NOTE})
        elif kind in ("app", "opening"):
            # A note from the app itself (the day starts, a step was finished in the course platform...).
            if text.strip():
                self._add_user(text.strip(), turn_id, kind)
                self.unsaved += SMALL_TALK_WORDS if kind == "app" else 0  # something was done: worth a line in the log
        else:
            content = text.strip()
            try:
                remarks = await self._remarks(content, away) if content else ""
                attached = [m for m in await asyncio.to_thread(
                    lambda: [attachments.load(self.subject_id, self.id, f) for f in (files or [])]) if m]
            except BaseException:  # (they go on talking, say: what the tutor was to be told goes with the turn that follows)
                self._put_back(before)
                raise
            if interrupted_after.strip():
                content = (
                    f'[The learner cut you off while you were saying: "{interrupted_after.strip()}". '
                    "They did not hear the rest of that reply.]\n" + content
                )
            elif overlapped and content:
                content = OVERLAP_NOTE + "\n" + content
            content = remarks + content
            if attached:
                # Files first, then what they said about them.
                self._add_user([*(attachments.reference(m) for m in attached),
                                *([{"type": "text", "text": content}] if content else [])], turn_id, kind, before)
                entry["files"] = [m["name"] for m in attached]
            elif content:
                self._add_user(content, turn_id, kind, before)
            if attached or content:
                self.unsaved += len(text.split()) or SMALL_TALK_WORDS
        if self._begun is not None and self._begun is not earlier:
            self._begun.whole = as_sent
        if self._begun is earlier:  # there was nothing in it
            if repaired:
                await self._save()
            return
        self._keep(entry)
        async with contextlib.aclosing(self._reply(alone=kind == "close", cached=not (cold and kind == "close"))) as events:
            async for event in events:
                yield event

    async def _again(self, whole: bool) -> AsyncIterator[dict]:
        """Answer what is already in the history: the turn failed, or the page lost the connection. If it was answered after
        all, send that answer again. Nothing new of the learner's goes into the conversation."""
        last = next((m for m in reversed(self.messages) if m["role"] != "system"), None)
        if last is None:
            return
        done = not self.broken_off and (last["role"] == "assistant" or self.answered)
        said, boards = self._last_reply(self._stands[0] if self._stands else None)
        joint = " " if self.broken_off else "\n\n" if said else None  # between what was said already and the rest
        if whole or (done and whole is not None):  # (None: the page has followed this very reply, and has it)
            if said:
                yield {"type": "text", "text": said}
            for b in boards:
                yield b  # (the app knows them by their ids: one it already shows isn't put up twice)
        if done:
            if not any(self._last_reply()):
                yield {"type": "listening"}
            if self.tools.tally:
                yield tally_event(self.tools.tally)
            if self.ending:
                await self._finish_ending()
            else:
                await self._save()  # (it may be this that failed)
            return
        if self.broken_off:
            self._put(BROKEN_OFF_NOTE)
        async with contextlib.aclosing(self._reply(joint=joint)) as events:
            async for event in events:
                yield event

    async def _reply(self, **how) -> AsyncIterator[dict]:
        """The tutor's reply to what the history now ends with, and everything that belongs to a reply: it is saved and put
        on record, and the session ends if this was its end. how: see _run_tool_loop."""
        spoken: list[str] = []
        self.answered = self.broken_off = False
        self._save_meanwhile()
        self.writing, told = True, self.overheard
        try:
            async with contextlib.aclosing(self._run_tool_loop(spoken, **how)) as events:
                async for event in events:
                    yield event
            if self.overheard is told:  # (nothing was thrown away in this turn, and with it the page was told of these)
                self.overheard = []
        finally:
            self.writing = self._stoppable = False
            if spoken:
                self._keep({"role": "tutor", "text": live.unpointed("".join(spoken))})
            if self._cut_short:
                self._keep({"event": "stopped"})
            self.idle_from = time.time()
            self._end_silence()
            await self._log(but_last=True)
            await self._save()
        if self.ending:
            await self._finish_ending()
        elif self._summed_up:
            yield {"type": "wrapped", "recap": await asyncio.to_thread(self.recap)}
        yield {"type": "usage", **self.usage}

    def unanswered(self) -> dict | None:
        """The turn whose reply never came (it failed, or the server stopped), as a page asks for it again."""
        last = next((m for m in reversed(self.messages) if m["role"] != "system"), None)
        if self.ended or self.ending or self.answered or not self.turn_id or self.turn_at is None or last is None:
            return None
        if last["role"] == "assistant" and not self.broken_off:
            return None
        first, b = self.begins(self.turn_id), self._begun
        if first is None:  # (saved before this was kept)
            first, b = self.turn_at, None
        theirs = [x for m in self.messages[first:] if m["role"] == "user" for x in _blocks(m)]
        return {"id": self.turn_id, "kind": b.kind if b else "message",
                "text": b.whole if b and b.kind == "message" and b.whole else _learner_text(theirs),
                "files": [attachments.public(x) for x in theirs if x.get("type") == "attachment"],
                "replaces": self._stands[2] if self._stands else ""}

    def begins(self, *turns: str) -> int | None:
        """Where the last turn begins in the history, if it is one of these. One that carries on from a turn whose reply stands
        begins where that one did: the page shows them as one, with all of the reply still to come."""
        b = self._begun
        if b is None:  # (thrown away, and the page is still to hear of it; or the turn that carries on has taken back the one
            # before it, and is about to come into the history)
            carried = turns[1:] or any(t in self.overheard for t in turns)
            return self._stands[0] if self._stands and carried else None
        return None if b.id not in turns else self._stands[0] if self._stands else b.at

    def _kept_listening(self) -> bool:
        """Whether the tutor's last reply was to keep listening, and nothing has come since."""
        last = self.messages[-1] if self.messages else None
        return bool(self.answered and last and _only_results(last["content"]) and last["content"][0].get("content") == LISTENING)

    def stop(self) -> bool:
        """The learner has stopped the tutor: what it has said so far stands, and the rest isn't written. When it has said all
        it had to say and only a board is still being written, that is let finish, and nothing comes after it. Says whether
        it was stopped at once."""
        if not self._stoppable or self._stopped:
            return False
        self._stopped = True
        if self._all_said:
            return False
        if self._cut is not None:
            self._cut.reschedule(asyncio.get_running_loop().time())
        return True

    # ------------------------------------------------------------------
    # Asking Claude.

    async def _ask(self, asked: _Asked, spoken: list[str], params: dict, speaking: set[str],
                   joint: str | None) -> AsyncIterator[dict]:
        """One request: pass on what the tutor says, and a board it writes, as they come. `asked` says how it ended."""
        # Reading the attached files back in is disk (or network) work: keep it off the event loop.
        messages = await asyncio.to_thread(attachments.expand, self.subject_id, self.id, self.messages)
        calls: dict[int, live.LiveCall] = {}
        source = stream = None  # the block the words are coming from; the reply itself
        length = 0

        def words(text: str, index: int) -> dict:
            nonlocal source
            if source != index:  # words from two different places would otherwise run together, on screen and in the voice
                last = spoken[-1] if spoken else ""
                if joint is not None and len(spoken) == asked.before:
                    last = last or "…"  # (the words it carries on from went out before this turn was tried again)
                    source, text = index, live.gap(last, text, joint) + text
                else:
                    source, text = index, live.gap(last, text) + text
            spoken.append(text)
            if self._stats["first"] is None:
                self._stats["first"] = time.monotonic() - self._stats["t0"]
            return {"type": "text", "text": text}

        self._all_said = False
        self._stats["requests"] += 1
        try:
            async with asyncio.timeout(0 if self._stopped else None) as self._cut:  # (no limit: it is what stop() cuts it short by)
                async with (await client()).beta.messages.stream(
                        messages=messages, timeout=httpx2.Timeout(600, connect=10, read=STALL_S), **params) as stream:
                    async for event in stream:
                        if event.type == "content_block_delta" and event.delta.type == "text_delta":
                            length += len(event.delta.text)
                            if event.delta.text:
                                yield words(event.delta.text, event.index)
                        elif event.type == "content_block_delta" and event.delta.type == "input_json_delta":
                            length += len(event.delta.partial_json)
                            got = calls[event.index].feed(event.delta.partial_json) if event.index in calls else live.Piece()
                            if got.words:
                                yield words(got.words, event.index)
                            if got.said:
                                self._all_said = True
                                yield {"type": "said"}
                            if got.draft:
                                asked.drafted = True
                                yield got.draft
                        elif event.type == "content_block_start" and event.content_block.type == "tool_use":
                            if source is not None and source not in calls:
                                yield {"type": "said"}  # a word before a lookup: heard now, not after it
                            block, last = event.content_block, next(reversed(calls.values()), None)
                            on_show = last.board_after() if last else self.tools.whiteboard
                            calls[event.index] = live.LiveCall(block.id, block.name, block.name in speaking, on_show)
                            yield {"type": "status", "text": TOOL_STATUS.get(block.name, "Working…")}
            got_all = _written(stream)
            if got_all is not None and got_all.stop_reason:
                asked.response = got_all
            # (Otherwise the stream ended without saying that the reply was over: the connection was closed on the way.)
        except (sdk().APIConnectionError, httpx2.TransportError) as e:
            if stream is None:
                raise  # it never began, and the SDK has already tried several times
            asked.error = e
        except sdk().APIStatusError as e:
            if stream is None or e.type not in PASSING:
                raise
            asked.error = e  # an error in the middle of a reply (overloaded, say)
        except TimeoutError:
            if not self._stopped:
                raise
        except ValueError as e:
            # Tool-input JSON the SDK could not parse at all (eager input streaming).
            asked.unread, asked.error = True, e
        finally:
            self._cut = None
            if asked.response is None:
                self._add_part_usage(_written(stream), length)

    async def _mend(self, e: anthropic.APIStatusError) -> str | None:
        """Put right what made the API refuse a request, if that is something the session can do, for asking again. Returns
        what to tell the learner about it ("" for nothing), or None if there is nothing to be done."""
        said = str(e.message or "")
        if e.status_code == 400 and STALE_THINKING in said and not self.drop_stale_thinking:
            # Something the tutor's earlier thinking was written after is no longer what it was (an
            # attachment that had to be sent a different way, say), and the API refuses that thinking.
            # Asking it again can't work. Have the API leave that thinking out, for the rest of this
            # session: the conversation itself is all still there.
            log.warning(f"Session {self.id}: earlier thinking no longer matches the conversation; continuing without it.")
            self.drop_stale_thinking = True
            return ""
        # An uploaded copy of an attachment is gone (deleted in the Console, say). Without this every
        # later turn would fail the same way, End included: send the files inside the request instead.
        if (e.status_code in (400, 404) and not self._files_resent and "file" in said.lower()
                and await self._forget_remote_files()):
            self._files_resent = True
            return ""
        # Or Claude can't use one of the files, or they are too much together: go on without, as every later request would
        # fail over them too. (Each time round takes out at least one, so this comes to an end.)
        gone = await asyncio.to_thread(attachments.take_out, self.subject_id, self.id, self.messages, e.status_code, said)
        if not gone:
            return None
        return (f"{gone[0]} couldn't be read" if len(gone) == 1 else f"{', '.join(gone[:-1])} and {gone[-1]} couldn't be read"
                ) + (" with everything else in this session" if e.status_code == 413 else "") + ". The tutor goes on without."

    async def _run_tool_loop(self, spoken: list[str], alone: bool = False, cached: bool = True,
                             joint: str | None = None) -> AsyncIterator[dict]:
        """Ask Claude, run the tools it calls and ask again with their results, until its reply is whole.

        alone: nobody is there to hear anything, so a reply is whole once its calls have done their work.
        joint: what goes between its first words and the ones they carry on from, when there are such.

        Words come as plain text, or inside a tool call (see live.py). A reply whose words were inside its calls is
        whole once those have run, so the turn ends there, without a request only to hear that the tutor has
        nothing to add. The results stay in the history and go to Claude with the learner's next words."""
        params = self._request_params(cached)
        speaking = live.speaks(self.tool_defs)
        has_spoken = False  # the tutor has said its piece: something, since the last result it had to read
        again = carried_on = 0  # how often a reply that broke off was asked for again, and the rest of one
        await load()  # (here, so that whatever happens below, its errors are there to be told apart by)

        for _ in range(MAX_STEPS_PER_TURN):
            if self._stopped:
                self.answered = self._cut_short = True  # they don't want the rest: it isn't asked for again
                yield {"type": "stopped"}
                return
            asked = _Asked(len(spoken))
            try:
                async with contextlib.aclosing(self._ask(asked, spoken, params, speaking, joint)) as events:
                    async for event in events:
                        yield event
            except sdk().APIStatusError as e:
                mended = await self._mend(e) if len(spoken) == asked.before else None
                if mended is None:
                    raise
                if mended:
                    yield {"type": "note", "text": mended}
                params = self._request_params(cached)
                continue
            heard = "".join(spoken[asked.before:]).strip()

            if asked.response is None:
                # It broke off, or was stopped. What was said stays said: it goes into the history as an ordinary reply.
                if heard:
                    self.messages.append({"role": "assistant", "content": heard})
                if asked.drafted:
                    yield {"type": "undraft"}  # the board that was being written won't be finished
                if self._stopped:
                    continue
                log.warning(f"Session {self.id}: a reply broke off "
                            f"({'a tool call in it could not be read' if asked.unread else type(asked.error).__name__ if asked.error else 'no end'}"
                            f"{', after its first words' if heard else ''}).")
                if heard:
                    carried_on += 1
                    if carried_on > CARRY_ON:
                        self.broken_off = True
                        raise asked.error if asked.error and not asked.unread else BrokenOff()
                    self._put(CALL_LOST_NOTE if asked.unread else BROKEN_OFF_NOTE)
                    has_spoken, joint = True, None if asked.unread else " "
                    continue
                again += 1
                if again > len(AGAIN_AFTER):
                    raise asked.error if asked.error and not asked.unread else BrokenOff()
                if not asked.unread:
                    await asyncio.sleep(AGAIN_AFTER[again - 1])
                continue

            response, joint = asked.response, None
            self._add_usage(response)

            if response.stop_reason == "refusal":
                # Every model in the fallback chain declined. The turn goes out of the history, the learner's message too: with
                # it in there every later one would be declined as well. It stays in the transcript, as it was said, unless
                # they go on talking: then all of it comes again, and it can be taken back like any other.
                note = "I can't help with that one. Let's get back to the material."
                if self._begun:
                    b, entries = self._begun, list(self._entries)
                    self._undo(b)
                    b.acted, self._begun, self._entries = False, b, entries
                else:
                    self.messages.append({"role": "assistant", "content": note})
                spoken.append(note)
                yield {"type": "text", "text": note}
                return

            content = _worth_keeping(_after_fallback(response.content))
            if content:
                self.messages.append({"role": "assistant", "content": content})
            else:
                self.answered = True  # it had nothing to say, or to add: what comes next follows what was there

            if response.stop_reason == "pause_turn":
                continue

            tool_uses = [b for b in content if b.type == "tool_use"]
            self._stats["tools"] += [b.name for b in tool_uses]
            if not tool_uses:
                if "".join(spoken).strip():
                    yield {"type": "said"}  # the last sentence needn't wait for the session to be saved
                else:
                    yield {"type": "listening"}  # it had nothing to say: the same as choosing to say nothing
                return
            # A reply that ends for any other reason than its calls was cut short (by the output limit, say). What there is of
            # a call can pass for a whole one, so none of them is run.
            whole = response.stop_reason == "tool_use"
            if whole and all(b.name in QUIET_TOOLS for b in tool_uses):
                pause = next((b.input for b in tool_uses if b.name == PAUSE), None)
                begun = self._begun
                if pause is not None:
                    pause, gone, files = pause if isinstance(pause, dict) else {}, [], []
                    why, most = pause.get("why"), pause.get("messages")
                    if why != "taking a break" and begun:
                        # Other people's talk: it stays neither in the history nor in the transcript. (Files that went along with
                        # it are the learner's: the page has them wait for what they say next.)
                        files = [attachments.public(x) for x in _blocks(self.messages[begun.at]) if x.get("type") == "attachment"]
                        gone = self.throw_away(most if type(most) is int and most > 0 else 1, begun)
                    else:
                        self.messages.append({"role": "user", "content": [
                            {"type": "tool_result", "tool_use_id": b.id, "content": "Paused."} for b in tool_uses]})
                        self.answered = True
                    await self.pause()
                    if gone:
                        await self._save()  # (what the page is told now is so, even if the server stops here)
                    yield {"type": "paused", "why": why or "not meant for me", **self._gone_for_the_page(gone),
                           **({"files": files} if files else {})}
                    return
                # The tutor chose to say nothing (the learner is reading a question out or thinking aloud). Answer
                # the call and end the turn here: asking Claude to go on would only get the words it chose not to
                # say. The result waits in the history, and the learner's next words join it (see _put).
                if begun and begun.kind == "quiet" and not "".join(spoken).strip():
                    self._undo(begun)  # still thinking: as if it had not been asked
                else:
                    self.messages.append({"role": "user", "content": [
                        {"type": "tool_result", "tool_use_id": b.id, "content": LISTENING} for b in tool_uses]})
                    self.answered = True
                    if begun:  # it wasn't a try at the problem, nor a call for help
                        self.on_one, self.stuck = begun.before["on_one"], begun.before["stuck"]
                    self._keep({"event": "listening"})
                    if begun:
                        self._only_listened(begun, spoken)
                yield {"type": "listening"}
                return

            has_spoken = has_spoken or bool(heard)
            results = []
            settled = True  # none of these calls leaves the tutor anything to do now
            for block in sorted(tool_uses, key=lambda b: LATER.get(b.name, 0)):
                if not whole:
                    results.append({"type": "tool_result", "tool_use_id": block.id, "is_error": True,
                                    "content": "Not run: your reply was cut off there. Make the call again, shorter."})
                    settled = False
                    continue
                if self._begun and block.name in LASTING_TOOLS:
                    self._begun.acted = True
                result = await self.tools.run(block.name, block.input)
                for ev in result.events:
                    # A board is known by its call: it takes the place of its own drafts, and isn't put up twice.
                    yield {**ev, "id": block.id} if ev["type"] == "board" else ev
                # The tool's own entries (the board it drew, the progress it recorded...) and the call itself.
                self._keep(*result.log, {"tool": block.name, "input": block.input, "error": result.is_error,
                                         "result": result.content[:500]})
                results.append({"type": "tool_result", "tool_use_id": block.id, "is_error": result.is_error,
                                "content": ([{"type": "text", "text": result.content}, *result.blocks]
                                            if result.blocks else result.content)})
                settled = settled and not result.is_error and not result.unfinished
                if not result.is_error:
                    self._note_done(block.name, block.input)
                if block.name not in speaking:
                    settled = has_spoken = False  # a lookup: whatever was said before it, the answer comes after it
            # All results for one assistant turn go back in a single user message.
            self.messages.append({"role": "user", "content": results})
            self._save_meanwhile()
            if settled and (has_spoken or alone):
                self.answered = True
                return
            # It is asked to go on, and should know that what it said inside these calls is out already.
            aloud = any(b.name in speaking and isinstance(b.input, dict) and str(b.input.get("say") or "").strip() for b in tool_uses)
            last = next((r for r in reversed(results) if isinstance(r["content"], str)), None)
            if last and (has_spoken or aloud):
                last["content"] += ALREADY_SAID if has_spoken else ALREADY_HEARD

        note = "Sorry, I lost my train of thought there. Could you say that again?"
        self.messages.append({"role": "assistant", "content": note})
        spoken.append(note)
        yield {"type": "text", "text": note}

    def _note_done(self, tool: str, args) -> None:
        """What a tool that has run means for the session's own counts."""
        if tool == "save_session_summary":
            self.unsaved, self._summed_up = 0, True
        elif tool in SETTLES:
            self.on_one = 0
            if tool == "log_answer":
                self.unsaved += SMALL_TALK_WORDS  # worth a summary, however few words it took ("B")
        elif tool == live.BOARD_TOOL and isinstance(args, dict) and args.get("mode", "replace") == "replace":
            title = str(args.get("title") or "").strip()
            if title and title != self.board_title:
                self.board_title, self.on_one = title, 0

    def _add_part_usage(self, written, length: int) -> None:
        """What a reply that broke off or was stopped has used: it is paid for as far as it got. (The API says how much was
        written only at the end of a reply, so that part is reckoned from its length.)"""
        if written is not None and written.usage:
            written.usage.output_tokens = max(written.usage.output_tokens or 0, length // 4)
            cost.add(self.usage, written, config.CACHE_TTL)

    def _add_usage(self, response) -> None:
        # Every model run behind the response counts: a compaction pass and a model that declined part-way
        # are billed too, and the counts at the top of `usage` leave them out.
        cost.add(self.usage, response, config.CACHE_TTL)


def record(session_id: str) -> dict | None:
    """A past session to look back at, whether or not it can still be picked up: what was said and shown. (Sessions from
    before their state was saved, or whose file is damaged, are read out of the transcript.)"""
    s = TutorSession.restore(session_id)
    if s is not None:
        return {"session_id": s.id, "subject_id": s.subject_id, "date": store.session_date(s.id), "minutes": s.minutes(),
                "ended": s.ended, "history": s.history()}
    subject_id, lines = store.find_transcript(session_id)
    if not lines:
        return None
    ended = next((e for e in reversed(lines) if e.get("event") == "end"), None)
    return {"session_id": session_id, "subject_id": subject_id, "date": store.session_date(session_id),
            "minutes": (ended or {}).get("minutes"), "ended": True, "history": _from_transcript(lines)}


def _from_transcript(lines: list[dict]) -> list[dict]:
    """The conversation as the app shows it (see TutorSession.history), out of a session's transcript."""
    out: list[dict] = []
    now = shown.Board()
    for e in lines:
        if e.get("role") == "learner":
            if e.get("replaces_last"):  # they went on talking: the entry before this one was taken back, with its reply
                last = next((i for i in range(len(out) - 1, -1, -1) if out[i]["kind"] == "learner"), len(out))
                del out[last:]
            said = _learner_text([{"type": "text", "text": str(e.get("text") or "")}])
            files = [{"name": str(name)} for name in e.get("files") or []]
            if said or files:
                out.append({"kind": "learner", "text": said, **({"files": files} if files else {})})
        elif e.get("role") == "tutor" and str(e.get("text") or "").strip():
            out.append({"kind": "tutor", "text": e["text"].strip()})
        elif e.get("tool") == live.BOARD_TOOL and not e.get("error") and isinstance(e.get("input"), dict):
            try:
                put = shown.put(now, e["input"])
            except Exception:  # noqa: BLE001 - one board that won't draw mustn't lose the rest
                continue
            now = put.now
            if put.event:
                out.append({**put.event, "kind": "board"})
    return out
