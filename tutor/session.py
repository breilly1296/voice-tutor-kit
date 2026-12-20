"""A tutoring session: the conversation with Claude, streamed to the browser.

Each learner turn runs a manual tool loop on the Messages API so the reply text can
stream to the browser (and into text-to-speech) as it is generated. History is
append-only: assistant turns go back exactly as the API returned them, thinking
blocks included.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import threading
import time
import uuid
from datetime import datetime
from typing import AsyncIterator

import anthropic

from . import attachments, config, cost, other, plan, store
from .log import log
from .materials import FileIndex, MaterialIndex
from .prompts import (OVERLAP_NOTE, clock_note, end_note, start_note, timed,
                      build_system)
from .tools import DISCUSSION_TOOLS, KIND_TOOLS, LISTEN_TOOL, PLAN_TOOLS, TOOL_STATUS, TOOLS, ToolContext, render_board

_client: anthropic.AsyncAnthropic | None = None
MAX_STEPS_PER_TURN = 14
# How the API's 400 says that thinking it is being sent back was written after different content. The docs
# give this sentence as the one thing to match on (the rest of the message can change):
# https://platform.claude.com/docs/en/build-with-claude/preserved-thinking/fix-bound-to-a-different-conversation
STALE_THINKING = "The block is bound to a different conversation"


def client() -> anthropic.AsyncAnthropic:
    global _client
    if _client is None:
        # Resolves credentials itself: ANTHROPIC_API_KEY (personal or service account key),
        # an `ant auth login` sign-in, or Workload Identity Federation.
        if config.WORKSPACE_ID:
            _client = anthropic.AsyncAnthropic(default_headers={"anthropic-workspace-id": config.WORKSPACE_ID},
                                               max_retries=4)
        else:
            _client = anthropic.AsyncAnthropic(max_retries=4)
    return _client


async def close_client() -> None:
    """Close the API client and forget it. For a program that used it inside one asyncio.run and is about to
    leave that loop: connections left open would be torn down after their loop had gone."""
    global _client
    if _client is not None:
        old, _client = _client, None
        await old.close()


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
    """The subject's search index. Indexing a material reads every page of it (a second or more for a big
    book), so each one is indexed once per change to it, by one thread at a time: a search that arrives while
    the index is being made waits for it instead of starting another. Adding a material to a subject indexes
    that one alone; the others are kept as they were."""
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
        kept = {}
        for name, stamp in stamps.items():
            part = parts.get(name)
            if part is None or part[0] != stamp:
                record = store.load_material_record(d / name)
                part = (stamp, FileIndex(record) if record else None)
            kept[name] = part
        index = MaterialIndex([part[1] for part in kept.values() if part[1]])
        _indexes[subject_id] = (kept, index)
        return index


def _warm_index(subject_id: str) -> None:
    """Build the subject's search index in the background, so that it is ready by the tutor's first search
    without holding up the start of the session."""
    def build() -> None:
        try:
            subject_index(subject_id)
        except Exception as e:  # noqa: BLE001 - the first search builds it then, and says what is wrong
            log.warning(f"Building the search index for {subject_id} in advance failed ({type(e).__name__}).")
    threading.Thread(target=build, name=f"index-{subject_id}", daemon=True).start()


# The system prompt's words about view_page (two wordings: a course's and a book club's).
_VIEW_PAGE_WORDS = re.compile(r" view_page shows [^\n]*?(?:what its text does|only when the text isn't enough)\.")


def _plain(content):
    """Message content as JSON-ready data: API response blocks become the dicts the API sent."""
    if isinstance(content, list):
        # by_alias: under the API's own field names. (A fallback marker's "from" is `from_` in Python; saved
        # under that name, a session picked back up would send a field the API doesn't know.)
        return [b.model_dump(mode="json", exclude_unset=True, by_alias=True) if hasattr(b, "model_dump") else b
                for b in content]
    return content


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
        self.focus = focus
        self.messages: list[dict] = []
        self.ended = False
        self.ending = False  # an End-session turn has been asked for and hasn't finished yet
        self.drop_stale_thinking = False  # the API refused earlier thinking once; ask it to leave that out
        self.usage = cost.blank()

        subject = store.get_subject(subject_id)
        progress = store.load_progress(subject_id)
        # What the tutor is told about each material. The search index (every page) isn't needed for that: it
        # is built in the background, and is ready by the first search.
        materials = [
            {k: r.get(k) for k in ("name", "page_count", "sections", "contents")}
            for r in store.material_summaries(subject_id)
        ]
        # A book club is talked about, not tutored: no plan, tracker or answer counts, and its writing ideas.
        self.discussion = store.is_discussion(subject)
        # ...and the other kinds (kinds.py) are each run by instructions of their own, with the tracker and no plan.
        self.style = subject.get("style") or ""
        practice = self.style in store.PRACTICE
        study_plan = None if self.discussion or practice else plan.current(subject_id)
        course = None if self.discussion or practice else plan.load_course(subject_id)
        self.task_id = task_id
        self.plan_tools = bool(study_plan)
        # The system prompt and the tool definitions are fixed for the whole session, and saved with it:
        # the prompt cache and the tutor's earlier thinking are both tied to them staying exactly the same.
        if self.discussion:
            self.tool_defs = DISCUSSION_TOOLS
        elif practice:
            self.tool_defs = KIND_TOOLS
        else:
            self.tool_defs = TOOLS + PLAN_TOOLS if study_plan else TOOLS
        self.system = build_system(
            subject, progress, materials, focus,
            plan_text=plan.prompt_block(study_plan, task_id=task_id) if study_plan else "",
            course_text=plan.course_block(course) if course else "",
            book=plan.is_book(study_plan),
            discussion=self.discussion,
            ideas=store.load_ideas(subject_id) if self.discussion else None,
            style=self.style,
        )
        self.tools = ToolContext(
            subject_id=subject_id,
            session_id=self.id,
            get_index=lambda: subject_index(subject_id),
            minutes_elapsed=self.minutes,
        )
        store.append_transcript(subject_id, self.id, {"event": "start", "focus": focus, "task": task_id,
                                                      "model": other.model() if other.active() else config.MODEL})
        self.save()
        if materials:
            _warm_index(subject_id)

    # ------------------------------------------------------------------
    # Saved state, so a session survives a server restart (e.g. a cloud host stopping an idle server
    # while the learner works in another tab for a while).

    def _state(self) -> dict:
        return {
            "subject_id": self.subject_id, "id": self.id, "started": self.started, "focus": self.focus,
            "task_id": self.task_id, "plan_tools": self.plan_tools, "discussion": self.discussion, "style": self.style,
            "system": self.system,
            "tools": self.tool_defs,
            "messages": [{**m, "content": _plain(m["content"])} for m in self.messages],
            "ended": self.ended, "ending": self.ending, "usage": dict(self.usage),
            "summary_saved": self.tools.summary_saved, "last_active": self.last_active,
            "drop_stale_thinking": self.drop_stale_thinking, "tally": self.tools.tally,
            "clock": {"active_s": self.active_s, "running_since": self.running_since, "stopped_at": self.stopped_at},
        }

    def save(self) -> None:
        store.save_session_state(self.subject_id, self.id, self._state())

    async def _save(self) -> None:
        """Save without holding up the server: on a cloud disk, writing the file is a network upload."""
        await asyncio.to_thread(store.save_session_state, self.subject_id, self.id, self._state())

    async def _log(self, *entries: dict) -> None:
        """Add entries to the session's transcript, in one write, off the event loop."""
        await asyncio.to_thread(store.append_transcript, self.subject_id, self.id, *entries)

    @classmethod
    def restore(cls, session_id: str) -> "TutorSession | None":
        state = store.find_session_state(session_id)
        if state is None:
            return None
        self = cls.__new__(cls)
        self.subject_id, self.id, self.started = state["subject_id"], state["id"], state["started"]
        self.focus, self.task_id, self.system = state["focus"], state.get("task_id"), state["system"]
        self.messages, self.ended = state["messages"], state["ended"]
        self.usage = {**cost.blank(), **state["usage"]}  # sessions saved before costs were counted lack some keys
        self.ending = state.get("ending", False)
        self.drop_stale_thinking = bool(state.get("drop_stale_thinking"))
        self.last_active = state.get("last_active") or self.started
        clock = state.get("clock")
        if clock:
            self.active_s, self.running_since = float(clock.get("active_s") or 0.0), clock.get("running_since")
            self.stopped_at = clock.get("stopped_at")
        elif self.ended:  # saved before sessions had a clock: it ran until the last thing done in the session
            self.active_s, self.running_since, self.stopped_at = self.last_active - self.started, None, self.last_active
        else:             # ...or has been running since the session began
            self.active_s, self.running_since, self.stopped_at = 0.0, self.started, None
        self.plan_tools = bool(state.get("plan_tools"))
        self.discussion = bool(state.get("discussion"))
        # (Sessions saved before there were other kinds are a course's or a book club's.)
        self.style = state.get("style") or ("discussion" if self.discussion else "")
        # Sessions saved before tool definitions were kept with them fall back to today's definitions.
        self.tool_defs = state.get("tools") or (TOOLS + PLAN_TOOLS if self.plan_tools else TOOLS)
        subject_id = self.subject_id
        self.tools = ToolContext(
            subject_id=subject_id,
            session_id=self.id,
            get_index=lambda: subject_index(subject_id),
            minutes_elapsed=self.minutes,
            summary_saved=state.get("summary_saved", False),
            tally=state.get("tally") or {},
        )
        return self

    # ------------------------------------------------------------------
    # The session clock. It runs from the start of the session, stops while the session is paused, and
    # stops for good when the session ends. It is kept here, and saved with the session, so the time the
    # app shows is the same after the page is reloaded or the server restarted.

    def elapsed(self) -> float:
        """Seconds spent in the session so far, not counting the time it was paused."""
        running = time.time() - self.running_since if self.running_since is not None else 0.0
        return max(0.0, self.active_s + running)

    def minutes(self) -> int:
        return round(self.elapsed() / 60)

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
        await self._log({"event": "pause"})
        return True

    async def carry_on(self) -> bool:
        """The learner is back: start the clock again. The time away isn't counted against the plan item
        being timed either (it would otherwise come out of the day's study time)."""
        if self.ended or self.running_since is not None:
            return False
        now = time.time()
        away_from, self.stopped_at, self.running_since = self.stopped_at or now, None, now
        await self._log({"event": "resume", "paused_s": round(now - away_from)})
        if self.plan_tools and now > away_from:
            try:
                await asyncio.to_thread(plan.skip_time, self.subject_id, datetime.fromtimestamp(away_from),
                                        datetime.fromtimestamp(now))
            except Exception as e:  # noqa: BLE001 - the session carries on whatever became of the plan's timing
                log.warning(f"Session {self.id}: the pause wasn't taken off the plan item's time ({type(e).__name__}).")
        return True

    def history(self) -> list[dict]:
        """The conversation so far as the app shows it: learner and tutor turns and the boards."""
        out: list[dict] = []
        for m in self.messages:
            content = _plain(m["content"])
            blocks = content if isinstance(content, list) else [{"type": "text", "text": content}]
            if m["role"] == "user":
                files = [{k: v for k, v in b.items() if k != "type"} for b in blocks if b.get("type") == "attachment"]
                said = []
                for b in blocks:
                    if b.get("type") != "text":
                        continue
                    text = b["text"].strip()
                    if text.startswith("["):
                        # App notes aren't the learner's words; a cut-off note precedes what they said.
                        text = text.split("]\n", 1)[1].strip() if "]\n" in text else ""
                    if text:
                        said.append(text)
                if said or files:
                    out.append({"kind": "learner", "text": "\n".join(said), **({"files": files} if files else {})})
            elif m["role"] == "assistant":
                for b in blocks:
                    if b.get("type") == "text" and b.get("text", "").strip():
                        out.append({"kind": "tutor", "text": b["text"].strip()})
                    elif b.get("type") == "tool_use" and b.get("name") == "show_on_board":
                        inp = b.get("input") if isinstance(b.get("input"), dict) else {}
                        try:
                            html = render_board(str(inp.get("content") or ""))
                        except Exception:  # noqa: BLE001 - one board that won't draw mustn't lose the rest
                            continue
                        out.append({"kind": "board", "title": str(inp.get("title") or "").strip(),
                                    "html": html, "mode": "append" if inp.get("mode") == "append" else "replace"})
        return out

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

    async def _finish_ending(self) -> None:
        self.ended, self.ending = True, False
        self.stop_clock()
        minutes = self.minutes()
        if not self.tools.summary_saved:
            await asyncio.to_thread(store.add_log, self.subject_id, self.id, [],
                                    "Session ended without a saved summary.", minutes)
        else:
            # The summary is often saved before the very end (or part-way, before a break): the log's entry
            # for this session should say how long the session lasted in the end.
            await asyncio.to_thread(store.set_log_minutes, self.subject_id, self.id, minutes)
        await self._log({"event": "end", "minutes": minutes, "usage": self.usage})
        await self._save()
        await self.release_files()

    # ------------------------------------------------------------------
    # Attachments kept in Claude's file storage.

    async def upload_attachment(self, meta: dict) -> None:
        """Put an attached image or PDF into Claude's file storage, so each request names it instead of carrying it.

        This happens once, when the file is attached and before it is first used: how a file appears in the
        conversation must never change afterwards. If the upload fails, the file travels inside each request,
        as it always could. Never raises.
        """
        if (not config.FILES_API or other.active() or self.ended
                or meta.get("kind") not in attachments.REMOTE_KINDS):
            return
        try:
            path = attachments.files_dir(self.subject_id, self.id) / meta["file"]
            data = await asyncio.to_thread(path.read_bytes)
            # Stored under its neutral local name: the learner's own file name has no need to go there, and
            # may hold characters the storage refuses.
            uploaded = await asyncio.wait_for(
                client().files.upload(file=(meta["file"], data, meta["media_type"]),
                                      expires_in_seconds=attachments.REMOTE_SECONDS), timeout=120)
            if self.ended:  # the session was closed while this was on its way: nothing will ever use it
                await client().files.delete(uploaded.id)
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
            done = await asyncio.gather(*(client().files.delete(i) for i in ids), return_exceptions=True)
            left = [i for i, r in zip(ids, done)
                    if isinstance(r, BaseException) and not isinstance(r, anthropic.NotFoundError)]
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

    def _request_params(self) -> dict:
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

    def _add_user(self, content) -> None:
        """Put a learner (or app) message in the history.

        After a turn in which the tutor chose to stay quiet, the history ends with the result of its
        keep_listening call, which no request has carried yet: what comes next joins that same message."""
        last = self.messages[-1] if self.messages else None
        if (last and last["role"] == "user" and isinstance(last["content"], list) and last["content"]
                and all(isinstance(b, dict) and b.get("type") == "tool_result" for b in last["content"])):
            last["content"] = last["content"] + (
                [{"type": "text", "text": content}] if isinstance(content, str) else list(content))
        else:
            self.messages.append({"role": "user", "content": content})

    async def turn(self, kind: str, text: str = "", interrupted_after: str = "",
                   files: list[str] | None = None, overlapped: bool = False) -> AsyncIterator[dict]:
        """Run one learner turn and yield events for the browser.

        overlapped: the learner said this while the tutor's previous reply was still being written, before they
        had heard it (so it is often just the end of what they had been saying)."""
        self._stats = {"t0": time.monotonic(), "first": None, "requests": 0, "tools": [], "usage": dict(self.usage)}
        outcome = "failed"
        try:
            # Closed as soon as this is (a caller that stops listening), so its own clean-up runs then, not later.
            async with contextlib.aclosing(self._turn(kind, text, interrupted_after, files, overlapped)) as events:
                async for event in events:
                    yield event
            outcome = "done"
        finally:
            self._log_timing(kind, outcome)

    def _log_timing(self, kind: str, outcome: str) -> None:
        """One line in the server log on how the turn went: how long until the tutor's first words and in all,
        what it asked Claude for, and what that cost. Never anything said."""
        st = getattr(self, "_stats", None)
        if not st or not st["requests"]:
            return  # nothing was asked of Claude (a note with nothing in it, a reply sent again)
        took = time.monotonic() - st["t0"]
        used = {k: self.usage.get(k, 0) - st["usage"].get(k, 0) for k in ("input", "output", "cache_read", "cache_write")}
        taken_in = used["input"] + used["cache_read"] + used["cache_write"]
        cost = self.usage.get("cost", 0.0) - st["usage"].get("cost", 0.0)
        first = f"first words after {st['first']:.1f}s, " if st["first"] is not None else "nothing said, "
        log.info(f"Turn ({kind}) {outcome} in session {self.id}: {st['requests']} request(s), "
                 f"tools: {', '.join(st['tools']) or 'none'}; {first}{took:.1f}s in all; "
                 f"{taken_in:,} tokens in ({round(100 * used['cache_read'] / taken_in) if taken_in else 0}% from the "
                 f"cache), {used['output']:,} out; about ${cost:.4f}")

    async def _turn(self, kind: str, text: str, interrupted_after: str, files: list[str] | None,
                    overlapped: bool) -> AsyncIterator[dict]:
        self.last_active = time.time()
        # Anything said in a paused session starts its clock again (the app does this itself before it sends
        # a message; this is for a turn that arrives without that). Ending a paused session doesn't.
        if kind != "end" and not (kind == "retry" and self.ending):
            await self.carry_on()
        # A server restart in the middle of a turn can leave tool calls without results.
        repaired = self._answer_dangling_tools()
        if kind == "retry":
            # The last turn failed or the connection dropped: answer what's already in the history, or, if
            # the answer was produced after all, send it again. Nothing new goes into the conversation.
            last = next((m for m in reversed(self.messages) if m["role"] != "system"), None)
            if last is None:
                return
            if last["role"] == "assistant":
                said = "".join(b.get("text", "") for b in _plain(last["content"]) if isinstance(b, dict)
                               and b.get("type") == "text") if isinstance(last["content"], list) else last["content"]
                if said:
                    yield {"type": "text", "text": said}
                if self.ending:
                    await self._finish_ending()
                return
            spoken: list[str] = []
            try:
                async for event in self._run_tool_loop(spoken):
                    yield event
            finally:
                if spoken:
                    await self._log({"role": "tutor", "text": "".join(spoken)})
                await self._save()
            if self.ending:
                # The turn being retried was End session: it has now gone through.
                await self._finish_ending()
            yield {"type": "usage", **self.usage}
            return
        self._drop_unanswered_end()
        self.ending = kind == "end"
        if kind == "start":
            content = start_note(self.style)
            if text.strip():
                content += "\n" + text.strip()
            self._add_user(content)
        elif kind == "app":
            # A note from the app itself (the day starts, a step was finished in the course platform...).
            if not text.strip():
                if repaired:
                    await self._save()
                return
            self._add_user(text.strip())
        elif kind == "end":
            self._add_user(text.strip() or "[The learner pressed End session.]")
            # Operator instruction for this turn only; keeps the cached prefix intact.
            self.messages.append({"role": "system",
                                  "content": end_note(self.style)})
        else:
            content = text.strip()
            if interrupted_after.strip():
                content = (
                    f'[The learner cut you off while you were saying: "{interrupted_after.strip()}". '
                    "They did not hear the rest of that reply.]\n" + content
                )
            elif overlapped and content:
                content = OVERLAP_NOTE + "\n" + content
            if content and timed(self.style):
                # A rehearsal: the audience times the talk by the clock on each piece of it.
                content = clock_note(self.elapsed()) + "\n" + content
            attached = [m for m in await asyncio.to_thread(
                lambda: [attachments.load(self.subject_id, self.id, f) for f in (files or [])]) if m]
            if attached:
                # Files first, then what they said about them.
                blocks = [attachments.reference(m) for m in attached]
                if content:
                    blocks.append({"type": "text", "text": content})
                self._add_user(blocks)
            elif content:
                self._add_user(content)
            else:
                if repaired:
                    await self._save()
                return
        entry = {"role": "learner", "kind": kind, "text": text}
        if kind == "message" and files:
            entry["files"] = [m["name"] for m in attached]
        await self._log(entry)

        spoken: list[str] = []
        try:
            async for event in self._run_tool_loop(spoken):
                yield event
        finally:
            if spoken:
                await self._log({"role": "tutor", "text": "".join(spoken)})
            await self._save()

        if kind == "end":
            await self._finish_ending()
        yield {"type": "usage", **self.usage}

    async def _run_tool_loop(self, spoken: list[str]) -> AsyncIterator[dict]:
        params = self._request_params()
        json_retries = 0
        files_resent = False
        stats = getattr(self, "_stats", None) or {"t0": time.monotonic(), "first": None, "requests": 0, "tools": []}
        for _ in range(MAX_STEPS_PER_TURN):
            streamed_text = False
            try:
                # Reading the attached files back in is disk (or network) work: keep it off the event loop.
                messages = await asyncio.to_thread(attachments.expand, self.subject_id, self.id, self.messages)
                stats["requests"] += 1
                request = self._open(messages, params)
                async with request as stream:
                    async for event in stream:
                        if event.type == "content_block_delta" and event.delta.type == "text_delta":
                            text = event.delta.text
                            if not text:
                                continue
                            if not streamed_text and spoken and not (spoken[-1][-1:].isspace() or text[0].isspace()):
                                # Words from before a tool call and after it would otherwise run together
                                # ("...the board.Now look"), on screen and in the voice.
                                text = "\n\n" + text
                            streamed_text = True
                            spoken.append(text)
                            if stats["first"] is None:
                                stats["first"] = time.monotonic() - stats["t0"]
                            yield {"type": "text", "text": text}
                        elif event.type == "content_block_start" and event.content_block.type == "tool_use":
                            yield {"type": "status", "text": TOOL_STATUS.get(event.content_block.name, "Working…")}
                    response = await stream.get_final_message()
                json_retries = 0
            except ValueError:
                # Tool-input JSON the SDK could not parse at all (eager input streaming). It raised before
                # the tool_use block completed, so there is no id to answer: re-issue the turn, bounded.
                json_retries += 1
                if json_retries > 2 or streamed_text:
                    raise
                continue
            except other.OtherError as e:
                # A picture the learner attached stays in the conversation, so a model that can't take pictures
                # would refuse every turn from then on. Leave them out for the rest of this session instead.
                if (streamed_text or e.kind != "request" or self.no_images
                        or not other.has_images(request.body["messages"])):
                    raise
                log.warning(f"Session {self.id}: {other.name()} refused a request with pictures in it "
                            f"({e.message[:200]}); continuing without them.")
                self.no_images = True
                continue
            except anthropic.APIStatusError as e:
                said = str(getattr(e, "message", "") or "")
                if streamed_text or e.status_code not in (400, 404):
                    raise
                if e.status_code == 400 and STALE_THINKING in said and not self.drop_stale_thinking:
                    # Something the tutor's earlier thinking was written after is no longer what it was (an
                    # attachment that had to be sent a different way, say), and the API refuses that thinking.
                    # Asking it again can't work. Have the API leave that thinking out, for the rest of this
                    # session: the conversation itself is all still there.
                    log.warning(f"Session {self.id}: earlier thinking no longer matches the conversation; "
                                "continuing without it.")
                    self.drop_stale_thinking = True
                    params = self._request_params()
                    continue
                # An uploaded copy of an attachment is gone (deleted in the Console, say). Without this every
                # later turn would fail the same way, End included: send the files inside the request instead.
                if files_resent or "file" not in said.lower() or not await self._forget_remote_files():
                    raise
                files_resent = True
                continue

            self._add_usage(response)

            if response.stop_reason == "refusal":
                # Every model in the fallback chain declined. Don't keep a turn that may end mid-tool-call.
                note = "I can't help with that one. Let's get back to the material."
                self.messages.append({"role": "assistant", "content": note})
                spoken.append(note)
                yield {"type": "text", "text": note}
                return

            content = _after_fallback(response.content)
            reply = {"role": "assistant", "content": content}
            if getattr(response, "raw", None):
                # Another provider's reply as it came, for what it wants handed back (see other.py).
                reply["other"] = response.raw
            self.messages.append(reply)

            if response.stop_reason == "pause_turn":
                continue

            tool_uses = [b for b in content if b.type == "tool_use"]
            stats["tools"] += [b.name for b in tool_uses]
            if not tool_uses:
                return
            if response.stop_reason != "max_tokens" and all(b.name == LISTEN_TOOL for b in tool_uses):
                # The tutor chose to say nothing (the learner is reading a question out or thinking aloud). Answer
                # the call and end the turn here: asking Claude to go on would only get the words it chose not to
                # say. The result waits in the history, and the learner's next words join it (see _add_user).
                self.messages.append({"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": b.id, "content": "Listening."} for b in tool_uses]})
                await self._log({"event": "listening"})
                yield {"type": "listening"}
                return

            results = []
            for block in tool_uses:
                if response.stop_reason == "max_tokens":
                    # A truncated input can parse as a valid partial object: never run it.
                    results.append({"type": "tool_result", "tool_use_id": block.id, "is_error": True,
                                    "content": "Tool input was cut off at the output limit; send it again, shorter."})
                    continue
                result = await self.tools.run(block.name, block.input)
                for ev in result.events:
                    yield ev
                # The tool's own entries (the board it drew, the progress it recorded...) and the call itself.
                await self._log(*result.log, {"tool": block.name, "input": block.input, "error": result.is_error,
                                              "result": result.content[:500]})
                results.append({"type": "tool_result", "tool_use_id": block.id, "is_error": result.is_error,
                                "content": ([{"type": "text", "text": result.content}, *result.blocks]
                                            if result.blocks else result.content)})
            # All results for one assistant turn go back in a single user message.
            self.messages.append({"role": "user", "content": results})

        note = "Sorry, I lost my train of thought there. Could you say that again?"
        self.messages.append({"role": "assistant", "content": note})
        spoken.append(note)
        yield {"type": "text", "text": note}

    no_images = False  # set once another provider's model has turned down a picture (see _run_tool_loop)

    def _open(self, messages: list[dict], params: dict):
        """The request for the next reply: to Claude, or to the provider standing in for it."""
        if other.active():
            # Without the one tool that needs a PDF page sent as the page itself, or the words about it.
            system = [{**b, "text": _VIEW_PAGE_WORDS.sub("", b.get("text", ""))} for b in self.system]
            tools = [t for t in self.tool_defs if t["name"] != "view_page"]
            return other.stream(system, tools, messages, images=not self.no_images)
        # (What another provider wanted kept beside its replies is nothing to Claude.)
        messages = [{k: v for k, v in m.items() if k != "other"} if "other" in m else m for m in messages]
        return client().beta.messages.stream(messages=messages, **params)

    def _add_usage(self, response) -> None:
        # Every model run behind the response counts: a compaction pass and a model that declined part-way
        # are billed too, and the counts at the top of `usage` leave them out.
        cost.add(self.usage, response, config.CACHE_TTL)
