"""Local web server: the study app's API and the browser UI."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import ipaddress
import json
import os
import re
import time
import uuid
from pathlib import Path

import httpx2
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import Field
from starlette.middleware.gzip import DEFAULT_EXCLUDED_CONTENT_TYPES, GZipMiddleware

from . import attachments, config, library, memory, notice, pdf, plan, planning, records, store, today, upkeep, voice
from .claude import client, load as load_claude, problem
from .log import log, setup as setup_logging
from .session import TutorSession, forget_index
from .shared import (Sent, forget as _forget, held as _held, in_session, lock_for as _lock_for, replies, session_locks, sessions,
                     spawn, subject_or_404, tell_tutor)
from .tools import tally_event


LOAD_CLAUDE_AFTER_S = 2  # the page that woke the server, and its scripts and styles, go out first


async def _load_claude() -> None:
    """Get what talking to Claude needs ready before it is needed: see claude.py."""
    await asyncio.sleep(LOAD_CLAUDE_AFTER_S)
    await load_claude()


@contextlib.asynccontextmanager
async def _lifespan(_: FastAPI):
    beside = [asyncio.create_task(_load_claude())]
    if config.IDLE_CLOSE_HOURS > 0:
        beside.append(asyncio.create_task(_sweep_idle_sessions()))
    notices = notice.start()
    try:
        yield
    finally:
        if notices:
            notices.stop()
        for task in beside:
            task.cancel()


app = FastAPI(title="Voice Tutor", lifespan=_lifespan)
app.mount("/static", StaticFiles(directory=config.WEB_DIR), name="static")
for part in (library, planning, records, upkeep):
    app.include_router(part.router)


# ---------------------------------------------------------------------------
# Who may call the app. It has no login of its own: run locally it trusts this computer, hosted it sits
# behind Google's sign-in. Two things a browser on some other website could still try are refused here.
# ---------------------------------------------------------------------------

_LOCAL_NAMES = {"localhost", "127.0.0.1", "::1"}
# The page may load only its own script, styles and data: a board that somehow carried a script or an
# outside image could neither run it nor fetch it.
_SECURITY_HEADERS = [
    (b"content-security-policy", b"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
     b"img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self'; object-src 'none'; "
     b"base-uri 'none'; form-action 'self'; frame-ancestors 'none'"),
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
]


def _loopback(host: str) -> bool:
    """Whether listening on this address keeps the app to this computer."""
    try:
        return host.lower() in _LOCAL_NAMES or ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def _host_allowed(host: str) -> bool:
    """Listening only on this computer, the app answers only to this computer's names. (A web page elsewhere
    can point its own domain at 127.0.0.1 and then talk to the app as if it were the same site.)"""
    if not _loopback(config.HOST) and not config.ALLOWED_HOSTS:
        return True  # hosted, or opened up to the network on purpose: the names it's reached by aren't known here
    name = host.strip().lower()
    if name.startswith("["):  # an IPv6 address with a port: [::1]:8765
        name = name[1:].split("]", 1)[0]
    elif name.count(":") == 1:
        name = name.split(":", 1)[0]
    return name in _LOCAL_NAMES or name == config.HOST.lower() or name in config.ALLOWED_HOSTS


class _Guard:
    """Plain ASGI middleware (it must not buffer the streamed replies)."""

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.inner(scope, receive, send)
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        refusal = None
        if not _host_allowed(headers.get("host", "")):
            refusal = (400, "Open the app at the address the server printed when it started.")
        elif (scope["method"] not in ("GET", "HEAD", "OPTIONS") and scope["path"].startswith("/api/")
              and "x-requested-with" not in headers):
            # The app's own page sends this header with every request. Another website can't add it to a
            # request it fires at the app from the learner's browser, so such a request stops here.
            refusal = (403, "This request didn't come from the app.")
        if refusal:
            return await JSONResponse({"detail": refusal[1]}, status_code=refusal[0])(scope, receive, send)

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                # An answer that sets one of these itself means it: a page of a PDF may be framed by the app's own page.
                # (Of two content policies a browser enforces both, so the stricter one would win.)
                own = message.get("headers", [])
                set_already = {name.lower() for name, _ in own}
                message = {**message, "headers": [*own, *(h for h in _SECURITY_HEADERS if h[0] not in set_already)]}
            await send(message)

        await self.inner(scope, receive, send_with_headers)


# The page's files and the long lists it asks for (a plan's calendar, say) go out compressed: a third of the bytes or less, for a
# phone. By itself this leaves alone what comes in pieces as it is made, a reply and its voice. The learner's own files go out as
# they are too: a browser may ask for those in parts.
app.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=6,
                   exclude_content_types=(*DEFAULT_EXCLUDED_CONTENT_TYPES, "application/pdf", "application/octet-stream"))
app.add_middleware(_Guard)


@app.exception_handler(store.DamagedFile)
async def _damaged_file(_: Request, error: store.DamagedFile):
    # Say which file, so it can be fixed or restored, instead of a bare "Internal Server Error".
    log.error(f"Damaged data file: {error}")
    return JSONResponse({"detail": str(error)}, status_code=500)


@app.exception_handler(store.InUse)
async def _file_in_use(_: Request, error: store.InUse):
    log.error(f"A file is in use: {error}")
    return JSONResponse({"detail": str(error)}, status_code=409)


_STATIC_REF = re.compile(r'"/static/([\w./-]+\.(?:js|css))"')


def _with_version(found: re.Match) -> str:
    version = hashlib.sha1((config.WEB_DIR / found[1]).read_bytes()).hexdigest()[:10]
    return f'"/static/{found[1]}?v={version}"'


@app.get("/")
async def index():
    # Always the newest app after a deploy: the page isn't cached, and its script and styles carry a version.
    html = (config.WEB_DIR / "index.html").read_text(encoding="utf-8")
    return HTMLResponse(_STATIC_REF.sub(_with_version, html), headers={"Cache-Control": "no-cache"})


@app.get("/favicon.ico")
async def favicon():
    return FileResponse(config.WEB_DIR / "icon-192.png", media_type="image/png")


@app.get("/apple-touch-icon.png")
@app.get("/apple-touch-icon-precomposed.png")
async def touch_icon():
    return FileResponse(config.WEB_DIR / "icon-180.png", media_type="image/png")


@app.get("/api/check")
async def check():
    """Confirm the API credentials work (a free models lookup)."""
    info = {"model": config.MODEL, "effort": config.EFFORT, "speed": config.SPEED}
    try:
        await (await client()).models.retrieve(config.MODEL)
        return {"ok": True, **info}
    except Exception as e:  # noqa: BLE001 - whatever it is, the page says it in words
        return {"ok": False, "error": problem(e, " in the check of the credentials").message, **info}


# ---------------------------------------------------------------------------
# Today: the app's main screen. One tutoring session per day, picked back up whenever the app reopens.
# ---------------------------------------------------------------------------


class TodayIn(Sent):
    subject_id: str | None = None


class StepDone(Sent):
    subject_id: str | None = None
    part: bool | None = None  # None: the plan decides (today's part of a longer item, or all of it)
    outcome: str = "done"  # or "covered" (talked through, not done alone), or "skipped" (left out of the plan)
    seen: int | None = None  # how much of it was done when the page last showed it: a second tap isn't counted again


def _default_subject() -> str | None:
    subjects = store.list_subjects()
    with_plan = [s["id"] for s in subjects if plan.plan_path(s["id"]).exists()]
    return (with_plan or [s["id"] for s in subjects] or [None])[0]


def _today_subject(subject_id: str | None) -> str:
    sid = subject_id or _default_subject()
    if not sid:
        raise HTTPException(404, "No subject yet")
    subject_or_404(sid)
    return sid


def _adopt(s: TutorSession) -> TutorSession:
    """Keep one object per session. Two requests can restore the same session at once after a restart; if
    each kept its own copy, their turns would be written to two different histories."""
    s = sessions.setdefault(s.id, s)
    _lock_for(s.id)
    return s


def _live_session(session_id: str) -> TutorSession | None:
    s = sessions.get(session_id) or TutorSession.restore(session_id)
    return _adopt(s) if s is not None else None


async def _wait_for_reply(lock: asyncio.Lock, seconds: float) -> None:
    """If a reply is still being written (the app was closed or reloaded mid-answer), let it finish, so the
    conversation sent back includes it rather than the learner never seeing it."""
    if lock.locked():
        try:
            await asyncio.wait_for(lock.acquire(), timeout=seconds)
            lock.release()
        except asyncio.TimeoutError:
            pass


# ---------------------------------------------------------------------------
# Closing a session nobody ended. Its summary is asked of the tutor then; if that fails (no connection, no credits), the
# session is kept and closed later, so that what was done in it is never lost.
# ---------------------------------------------------------------------------

NEW_DAY_NOTE = ("[App: a new study day has started, so this earlier session is being closed. The learner isn't "
                "here to hear a goodbye.]")
IDLE_NOTE = ("[App: the learner left this session open and hasn't been back for hours, so it is being closed. "
             "They aren't here to hear a goodbye.]")
NEXT_NOTE = ("[App: the learner is starting a new session, so this one, which was left open, is being closed. They aren't here "
             "to hear a goodbye.]")
LEFT_NOTE = "[App: the learner has ended this session and gone. They aren't here to hear a goodbye.]"
HANDOVER_S = 45  # how long a new session waits for the last one's notes to be saved
CLOSE_TRIES = 5  # after so many failures the app writes the session's entry in the log itself
OLD_S = 14 * 86400  # a session left for longer than this gets that entry straight away, without a paid request
_again_later: dict[str, asyncio.TimerHandle] = {}  # session id -> when closing it is tried again


async def _close_earlier(subject_id: str, last: str = "") -> None:
    """Close the subject's sessions that are still open, and wait for their notes: the next session's instructions are
    written from them, once, as it starts. (If that takes too long the new session starts anyway, and its tutor is told
    when they are there.) last: one to close whether or not it is known to be open."""
    ids = await asyncio.to_thread(memory.open_sessions, subject_id)
    ids += [last] if last and last not in ids else []
    ids += [s.id for s in list(sessions.values()) if s.subject_id == subject_id and not s.ended and s.id not in ids]
    if ids:
        closing = [spawn(_close_session(i, NEXT_NOTE)) for i in ids]
        _, late = await asyncio.wait(closing, timeout=HANDOVER_S)
        if late:
            log.warning(f"Starting a session in {subject_id} before the notes of {len(late)} earlier one(s) are saved.")


def _stale(s: TutorSession) -> bool:
    """Left untouched for so long that it should be closed rather than carried on (its plan for "today" and
    its date are from when it started)."""
    return config.IDLE_CLOSE_HOURS > 0 and time.time() - s.last_active > config.IDLE_CLOSE_HOURS * 3600


async def _close_session(session_id: str, note: str = NEW_DAY_NOTE, only_if_stale: bool = False) -> None:
    """Close a session the learner walked away from, in the background, saving its summary if the tutor hadn't yet."""
    s = await asyncio.to_thread(_live_session, session_id)
    if s is None:
        return
    try:
        if not s.ended:
            await _close_now(s, note, only_if_stale)
        else:  # it ended, but the subject's list of open sessions doesn't know it yet
            await asyncio.to_thread(memory.closed, s.subject_id, s.id)
    finally:
        _forget(s)  # closed now or before: it needn't stay in memory (one read back from disk to look included)


async def _close_now(s: TutorSession, note: str, only_if_stale: bool) -> None:
    async with _lock_for(s.id):
        if s.ended or (only_if_stale and not s.closing and not _stale(s)):  # they came back while this was waiting its turn
            return
        # The session's clock stops at the last thing the learner did in it, not hours later when it is closed.
        s.stop_clock(at=s.last_active)
        if s.closing and s.closing.get("left"):
            note = LEFT_NOTE
        if time.time() - s.last_active > OLD_S:
            await s.give_up()
            return
        closing = s.closing
        try:
            async for _ in s.turn("close", note):  # (nothing is asked of Claude if there is nothing new to save)
                pass
        except Exception as e:  # noqa: BLE001 - whatever went wrong, the session is kept
            why = problem(e, f" while closing session {s.id}")
            s.closing = closing  # (how often it has been tried counts on, also if it went wrong as its end was written down)
            wait = await s.put_off_closing(why.message, counts=not why.theirs)
            if s.closing["counted"] >= CLOSE_TRIES:
                log.warning(f"Session {s.id} couldn't be summed up; its entry in the log is the app's own.")
                await s.give_up()
            else:
                _close_again_in(s.id, wait)
            return
    if s.tools.summary_saved:
        await asyncio.to_thread(_pass_on_notes, s)


def _close_again_in(session_id: str, seconds: float) -> None:
    waiting = _again_later.pop(session_id, None)
    if waiting:
        waiting.cancel()

    def now() -> None:
        _again_later.pop(session_id, None)
        spawn(_close_session(session_id, IDLE_NOTE))
    _again_later[session_id] = asyncio.get_running_loop().call_later(seconds, now)


def _pass_on_notes(s: TutorSession) -> None:
    """The notes of a session that was closed late: the tutor of the one that has begun since had to start without them."""
    progress = store.load_progress(s.subject_id)
    entry = next((e for e in progress["log"] if e.get("session") == s.id), None)
    if entry is None or not any(o.subject_id == s.subject_id and o.started > s.last_active for o in list(sessions.values())):
        return
    left = progress["left_off"]
    tell_tutor(s.subject_id, f"The notes of the session before this one have only now been saved. {entry['summary']}"
               + (f" It was to go on with: {left['next_start']}" if left.get("session") == s.id else ""), but=s.id)


_swept: set[str] = set()


async def _sweep_idle_sessions() -> None:
    """Close sessions left open. Without this, a tab that was closed or lost (a phone dropping the page, a
    reload that never came back) leaves a session that never saves "where we left off"."""
    # Not straight away: a hosted server usually starts because the learner just opened the app, and
    # whatever they are coming back to should be picked up by them first.
    await asyncio.sleep(120)
    while True:
        try:
            for sid in await asyncio.to_thread(_left_open):
                if sid in _swept or sid in _again_later:
                    continue
                await _close_session(sid, IDLE_NOTE, only_if_stale=True)
                s, lock = sessions.get(sid), session_locks.get(sid)
                if s is None or s.ended:
                    _swept.add(sid)  # closed for good: no need to look again or keep its history in memory
                    if not (lock and lock.locked()):
                        sessions.pop(sid, None)
                        session_locks.pop(sid, None)
        except Exception as e:  # noqa: BLE001 - housekeeping must never take the server down
            log.exception(f"Idle-session sweep failed ({type(e).__name__})")
        await asyncio.sleep(1800)


def _left_open() -> list[str]:
    """Sessions that may have been left open: the ones a subject says haven't ended, however old, and (for those from
    before subjects kept that list) the ones whose file has been idle for some hours but not for weeks."""
    found = []
    for subject in store.list_subjects():
        with contextlib.suppress(store.DamagedFile):
            found += memory.open_sessions(subject["id"])
    idle = store.idle_session_ids(config.IDLE_CLOSE_HOURS * 3600, OLD_S)
    return found + [i for i in idle if i not in found]


@app.get("/api/today")
def get_today(subject_id: str | None = None):
    sid = _today_subject(subject_id)
    v = today.view(sid)
    ds = today.day_session(sid)
    live = ds.get("session_id") if ds.get("date") == plan.study_date().isoformat() else None
    return {"subject_id": sid, "view": v, "session_id": live}


_begin_lock = asyncio.Lock()


@app.post("/api/today/begin")
async def begin_today(body: TodayIn):
    """Start today's session, or pick it back up (with the conversation so far) if it already exists."""
    sid = await asyncio.to_thread(_today_subject, body.subject_id)
    async with _begin_lock:  # a double tap must not start two sessions
        return await _begin(sid)


async def _begin(sid: str) -> dict:
    v = await asyncio.to_thread(today.begin, sid)
    ds = await asyncio.to_thread(today.day_session, sid)
    s, last = None, ds.get("session_id") or ""
    if last and ds.get("date") == plan.study_date().isoformat():
        s = await asyncio.to_thread(_live_session, last)
        if s is not None and (s.ended or _stale(s)):
            _forget(s)
            s = None
    if s is None:
        await _close_earlier(sid, last)
        s = _adopt(await asyncio.to_thread(TutorSession, sid))
        await asyncio.to_thread(today.set_day_session, sid, s.id)
    s.last_active = time.time()
    await _wait_for_reply(_lock_for(s.id), 120)
    resumed = bool(s.messages)
    # Drawing every board of the conversation again takes a moment in a long one: not on the event loop.
    history = await asyncio.to_thread(s.history) if resumed else []
    return {"subject_id": sid, "session_id": s.id, "resumed": resumed,
            "history": history, "view": v, "clock": s.clock()}


@contextlib.contextmanager
def _step():
    """What can't be done to a step, as an answer that says so. (Its id can have a slash in it: a course's own codes do.)"""
    try:
        yield
    except KeyError:
        raise HTTPException(404, "No such step")
    except (today.Changed, plan.OtherDay) as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/today/steps/{task_id:path}/open")
def open_step(task_id: str, body: TodayIn):
    """The learner is opening the course platform for this step: time it from now."""
    sid = _today_subject(body.subject_id)
    with _step():
        return {"view": today.go_away(sid, task_id)}


@app.post("/api/today/steps/{task_id:path}/done")
def finish_step(task_id: str, body: StepDone):
    """Record what became of a step; returns the new view and the note that tells the tutor."""
    sid = _today_subject(body.subject_id)
    with _step():
        out = today.finish(sid, task_id, body.part, outcome=body.outcome, seen=body.seen)
    # A repeated tap on a step that's already ticked off changes nothing, and the tutor doesn't hear about it again.
    return {"view": out["view"], "note": None if out["was_done"] and body.outcome == "done" else today.finish_note(out)}


@app.post("/api/today/steps/{task_id:path}/undo")
def undo_step(task_id: str, body: TodayIn):
    sid = _today_subject(body.subject_id)
    with _step():
        return {"view": today.undo(sid, task_id)}


# ---------------------------------------------------------------------------
# Voice (ElevenLabs). The key stays here; the browser only sees audio.
# ---------------------------------------------------------------------------


class SpeakRequest(Sent):
    text: str
    voice: str
    speed: float = 1.0
    previous_text: str = ""  # what was said just before, so the voice carries on in the same tone


@app.get("/api/voice/status")
async def voice_status():
    speeds = {"min_speed": voice.MIN_SPEED, "max_speed": voice.MAX_SPEED}
    if not voice.enabled():
        return {"available": False, "voices": [], **speeds}
    try:
        voices = await voice.list_voices()
    except voice.VoiceError as e:
        log.warning(f"ElevenLabs voice: listing the voices failed: {e.status} {e.code}: {(e.detail or e.message)[:300]}")
        return {"available": False, "error": e.message, "voices": [], **speeds}
    except httpx2.HTTPError:
        return {"available": False, "error": "Couldn't reach ElevenLabs.", "voices": [], **speeds}
    return {"available": bool(voices), "model": voice.model(), "voices": voices,
            "default_voice": voice.default_voice(voices), **speeds,
            **({} if voices else {"error": "Your ElevenLabs account has no voices to use."})}


@app.post("/api/voice/speak")
async def voice_speak(body: SpeakRequest):
    if not voice.enabled():
        raise HTTPException(400, "No ELEVENLABS_API_KEY in .env")
    text = body.text.strip()[:2000]
    if not text:
        raise HTTPException(400, "Nothing to say")
    try:
        rate, audio = await voice.stream(text, body.voice, body.speed, body.previous_text.strip()[-2000:])
    except voice.VoiceError as e:
        log.warning(f"ElevenLabs voice: {e.status} {e.code}: {(e.detail or e.message)[:300]}")
        # 502: this sentence has no audio. The status lets the browser decide whether to keep asking, and for how long.
        return JSONResponse({"detail": e.message, "status": e.status, "code": e.code, "retry_after": e.retry_after},
                            status_code=502)
    except httpx2.HTTPError:
        return JSONResponse({"detail": "Couldn't reach ElevenLabs.", "status": 0, "code": "network"}, status_code=502)
    # Raw samples, passed on as they come: the browser plays each piece as it arrives.
    return StreamingResponse(audio, media_type=f"audio/l16; rate={rate}; channels=1",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


# ---------------------------------------------------------------------------
# Subjects, materials, progress
# ---------------------------------------------------------------------------


class NewSubject(Sent):
    name: str
    description: str = ""
    style: str = ""  # "discussion" for a book club
    purpose: str = ""  # what a course is studied for: "exam" or "life" ("": not said)


class SubjectPatch(Sent):
    name: str | None = None
    description: str | None = None
    purpose: str | None = None


@app.get("/api/subjects")
def subjects():
    return store.list_subjects()


@app.post("/api/subjects")
def new_subject(body: NewSubject):
    try:
        return store.create_subject(body.name, body.description, body.style, body.purpose)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/subjects/{subject_id}")
def subject_detail(subject_id: str):
    subject, progress = subject_or_404(subject_id), store.load_progress(subject_id)
    materials = store.list_materials(subject_id)
    for e in progress["log"]:
        if e.get("files"):  # those that can still be kept in the materials
            e["files"] = attachments.not_kept(subject_id, e["files"], materials)
    return {
        "subject": subject,
        "progress": progress,
        "memory": records.remembered(subject_id, progress),
        "ideas": store.load_ideas(subject_id) if store.is_discussion(subject) else [],
        "materials": materials,
        "jobs": library.open_jobs(subject_id),
    }


@app.patch("/api/subjects/{subject_id}")
def patch_subject(subject_id: str, body: SubjectPatch):
    subject_or_404(subject_id)
    try:
        return store.update_subject(subject_id, body.name, body.description, body.purpose)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/subjects/{subject_id}")
async def delete_subject(subject_id: str):
    """Delete a subject (the learner confirmed it on the page). Not while something of it is in use: a session
    still open in it would go on writing to a folder that has gone."""
    try:
        name = subject_or_404(subject_id)["name"]
    except store.DamagedFile:
        name = subject_id  # (its description can't be read, which is one reason to delete it)
    if await in_session(subject_id) or await asyncio.to_thread(_open_sessions, subject_id):
        raise HTTPException(409, f"A session is open in {name}. End it first, then delete the subject.")
    if library.busy(subject_id):
        raise HTTPException(409, f"A file is still being read into {name}. Wait for it, or stop it, first.")
    try:
        await asyncio.to_thread(pdf.let_go)  # Windows doesn't move a folder with an open file in it
        kept = await asyncio.to_thread(store.delete_subject, subject_id)
    except store.InUse:
        raise  # says itself which file, and that nothing was changed
    except OSError as e:
        log.error(f"Deleting subject {subject_id} failed ({type(e).__name__}: {e.strerror or e})")
        raise HTTPException(500, f"{name} couldn't be deleted ({e.strerror or type(e).__name__}). Is one "
                                 "of its files open in another program?")
    library.forget(subject_id)
    forget_index(subject_id)
    log.info(f"Subject {subject_id} was deleted (kept in {kept}).")
    return {"deleted": name, "kept_in": str(kept)}


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------


class Reply:
    """What a turn has sent the page so far. It is kept until the next turn begins, so a page that lost the connection, or was
    reloaded in the middle, can follow on from where it was; and the same message arriving twice is answered once."""

    def __init__(self, turn_id: str = "", kind: str = "message", text: str = "", replaces: str = "", files: list[str] = ()):
        self.id, self.kind, self.text, self.replaces, self.files = turn_id, kind, text, replaces, files
        self.events: list[dict | None] = []  # (None: one that a later one has made needless)
        self.over = self.failed = self.begun = self.stopped = False
        self.task: asyncio.Task | None = None
        self._news = asyncio.Event()

    def add(self, event: dict) -> None:
        if event["type"] in ("board_draft", "board"):  # each draft of a board holds all of it so far
            for i in range(len(self.events) - 1, -1, -1):
                old = self.events[i]
                if old and old["type"] == "board_draft" and old["id"] == event.get("id"):
                    self.events[i] = None
                    break
        self.events.append(event)
        self._tell()

    def close(self) -> None:
        self.over = True
        self._tell()

    def reopen(self) -> None:
        """The turn failed and is tried again: a page that has followed it so far goes on from there."""
        self.events = [e if e and e["type"] not in ("error", "done") else None for e in self.events]
        self.over = self.failed = False

    def _tell(self) -> None:
        news, self._news = self._news, asyncio.Event()
        news.set()

    async def follow(self, after: int = 0):
        """The events from number `after` on, as (number, event), until the reply is over. (None, None) now and then while
        there is nothing: to keep the line open."""
        n = max(0, after)
        while True:
            while n < len(self.events):
                if self.events[n] is not None:
                    yield n, self.events[n]
                n += 1
            if self.over:
                return
            news = self._news
            try:
                await asyncio.wait_for(news.wait(), KEEP_ALIVE_S)
            except asyncio.TimeoutError:
                yield None, None


KEEP_ALIVE_S = 15   # the longest a reply's stream stays silent: after this it sends a comment line


class NewSession(Sent):
    subject_id: str
    focus: str = ""
    task_id: str | None = None
    page: str = Field("", max_length=40)  # the page that starts it: see _held_by
    fresh: bool = False  # start a new one although one is open in this subject (that one is then closed)


KINDS = ("start", "message", "wrap", "end", "quiet", "app", "resume", "retry")


class Turn(Sent):
    # start | message | wrap (sum up, then end) | end | quiet (nothing more has come since the tutor chose to listen) | app (a
    # note from the app) | resume (the app reopened) | retry
    kind: str = "message"
    text: str = ""
    interrupted_after: str = ""
    files: list[str] = []  # ids of files attached to this message (uploaded first with POST .../files)
    overlapped: bool = False  # said while the tutor's reply was on its way, before they could hear it
    # The page's name for this turn. Sending the same turn again (the connection dropped, or the reply failed) carries on with
    # it: what was already sent isn't sent twice, and what was said isn't heard twice.
    id: str = Field("", max_length=60)
    after: int = 0      # how many of its reply's events the page has had
    silence: int = 0    # for `quiet`: how many seconds it has been
    # The turns this one carries on from, by their names, the last one first: they went on talking before they heard any of the
    # reply. (All of them: some may never have begun, if the server was restarted meanwhile.) Then `text` is all of what they
    # said, and `added` the part that is new.
    replaces: str = ""
    added: str = ""
    # For the transcript only, to see afterwards how the talking went: what sent the message (a pause, Enter, a tap...); and of
    # the reply before it, how much had been heard, and how many seconds after their last word its first sound came.
    via: str = Field("", max_length=20)
    heard: float | None = None
    waited: float | None = None
    page: str = Field("", max_length=40)


async def _session(session_id: str) -> TutorSession:
    s = sessions.get(session_id)
    if s is None:
        # The server restarted since this session began (a cloud host stops idle servers): pick it back up.
        s = await asyncio.to_thread(TutorSession.restore, session_id)
        if s is None:
            if (await asyncio.to_thread(store.find_transcript, session_id))[0]:
                await asyncio.to_thread(upkeep.close_damaged)  # its entry among the past sessions needn't wait for the next start
                raise HTTPException(404, "This session can't be carried on: its file is damaged. What was said is still there, "
                                         "under past sessions. Start a new session.")
            raise HTTPException(404, "Session not found. Start a new session.")
        s = _adopt(s)
        await asyncio.to_thread(s.warm)
    return s


STALE_MESSAGE = "This session was left open for hours, so it is being closed and its notes saved. Start a new one."
CLOSING_MESSAGE = "This session has been closed; its summary is still to be written. Start a new one."
IN_USE_S = 120  # how long after its last sign of life a session counts as in use on the device that has it


def _held_by(s: TutorSession, page: str) -> None:
    """Refuse a page that no longer has the session: it has been carried on in another tab or on another device since,
    and two pages in one session would both listen and both speak."""
    if page and _held.setdefault(s.id, page) != page:
        raise HTTPException(409, {"moved": True, "message": "This session is being carried on in another window or on another "
                                                            "device."})


def _open_sessions(subject_id: str | None = None) -> list[dict]:
    """The sessions a page can offer to carry on, the latest first: open, not left for hours, with something said in them.
    (Looking doesn't bring one into the server's memory.)"""
    found = []
    for subject in store.list_subjects():
        if subject_id and subject["id"] != subject_id:
            continue
        try:
            ids = {*memory.open_sessions(subject["id"])[-3:],
                   *(s.id for s in list(sessions.values()) if s.subject_id == subject["id"])}
        except store.DamagedFile:
            continue  # the page says so itself, when it opens that subject
        for i in ids:
            s = sessions.get(i) or TutorSession.restore(i)
            if s is None or s.ended or s.closing or _stale(s) or not s.said():
                continue
            found.append({"session_id": s.id, "subject_id": s.subject_id, "subject": subject.get("name", ""),
                          "started": s.started, "last_active": s.last_active, "clock": s.clock(),
                          "about": s.about, "last_line": s.last_line()})
    return sorted(found, key=lambda x: -x["last_active"])


@app.get("/api/sessions/open")
def open_sessions(subject_id: str | None = None):
    return _open_sessions(subject_id)


@app.get("/api/sessions/{session_id}")
async def session_state(session_id: str, page: str = "", was: str | None = None):
    """The conversation so far, for a page that was reloaded (or a phone that dropped it) mid-session, or that carries on a
    session from another device: from now on the session is with that page. A reply that is being written isn't waited for:
    the page is told which turn it answers, and asks for that one again.
    was: the page that had it before in the same browser, and is gone, when a page is only opened again. A session that another
    device has been in just now stays there, until it is asked for."""
    s = await _session(session_id)
    if (was is not None and not s.ended and _held.get(s.id, was) not in (was, page)
            and time.time() - s.last_active < IN_USE_S):
        return {"session_id": s.id, "subject_id": s.subject_id, "ended": False, "elsewhere": True}
    if not s.ended and (s.closing or _stale(s)):
        if not s.closing:
            spawn(_close_session(s.id, IDLE_NOTE, only_if_stale=True))
        return {"session_id": s.id, "subject_id": s.subject_id, "ended": True, "stale": True, "history": [],
                "message": CLOSING_MESSAGE if s.closing else STALE_MESSAGE}
    if not s.ended:
        s.last_active = time.time()
        if page:
            _held[s.id] = page
    reply, turn, history = replies.get(s.id), None, []
    if reply and reply.id and not reply.over:
        files = await asyncio.to_thread(lambda: [attachments.load(s.subject_id, s.id, f) for f in reply.files])
        turn = {"id": reply.id, "kind": reply.kind, "text": reply.text, "files": [attachments.public(m) for m in files if m],
                "replaces": reply.replaces}
    if turn is None and not _lock_for(s.id).locked():
        turn = s.unanswered()
    if not s.ended:
        # Without the message being answered: that goes with the turn, whose reply is still to come.
        before = s.begins(turn["id"], *turn.get("replaces", "").split()) if turn else None
        history = await asyncio.to_thread(s.history, before)
    out = {"session_id": s.id, "subject_id": s.subject_id, "about": s.about, "ended": s.ended, "busy": _lock_for(s.id).locked(), "turn": turn,
           "history": history, "usage": s.usage, "clock": s.clock(), "tally": tally_event(s.tools.tally),
           "listened": len(s.listened())}
    if s.ended:
        out["recap"] = await asyncio.to_thread(s.recap)
    _forget(s)  # an ended one was read back from disk only to say so
    return out


@app.post("/api/sessions/{session_id}/files")
async def attach_files(session_id: str, files: list[UploadFile] = File(...)):
    """Store files the learner attaches to their next message. Problems come back per file, in plain words."""
    s = await _session(session_id)
    _still_open(s)
    saved, errors = [], []
    for f in files[:attachments.MAX_PER_MESSAGE]:
        data = await f.read(attachments.MAX_FILE_BYTES + 1)
        try:
            saved.append(await asyncio.to_thread(attachments.save, s.subject_id, s.id, f.filename or "", data,
                                                 f.content_type or ""))
        except attachments.AttachmentError as e:
            errors.append(str(e))
    if len(files) > attachments.MAX_PER_MESSAGE:
        errors.append(f"Only {attachments.MAX_PER_MESSAGE} files can go with one message.")
    # Images and PDFs go to Claude's file storage once, now, so that no later reply has to carry them again.
    await asyncio.gather(*(s.upload_attachment(meta) for meta in saved))
    return {"files": [attachments.public(meta) for meta in saved], "errors": errors}


@app.get("/api/sessions/{session_id}/files/{file_id}")
async def attached_file(session_id: str, file_id: str):
    s = await _session(session_id)
    meta = await asyncio.to_thread(attachments.load, s.subject_id, s.id, file_id)
    _forget(s)  # (looking back at a session that ended long ago read it back from disk)
    if meta is None:
        raise HTTPException(404, "No such attachment.")
    return FileResponse(meta["path"], media_type=meta["media_type"], filename=meta["name"],
                        content_disposition_type="inline")


@app.post("/api/sessions/{session_id}/files/{file_id}/keep")
async def keep_attached_file(session_id: str, file_id: str):
    """Add a file from the conversation to the subject's materials. Answers with the job of reading it in."""
    s = await _session(session_id)

    def keep() -> dict:
        meta = attachments.load(s.subject_id, s.id, file_id)
        if meta is None:
            raise HTTPException(404, "No such attachment.")
        try:
            return library.take_in(s.subject_id, Path(meta["path"]), meta["name"])
        except library.Unreadable as e:
            raise HTTPException(400, str(e)) from None
    try:
        return await asyncio.to_thread(keep)
    finally:
        _forget(s)


@app.post("/api/sessions")
async def new_session(body: NewSession):
    """Start a session. A subject has one at a time: with one open already, the page is told, to offer carrying it on."""
    await asyncio.to_thread(subject_or_404, body.subject_id)
    async with _begin_lock:
        if not body.fresh:
            already = await asyncio.to_thread(_open_sessions, body.subject_id)
            if already:
                raise HTTPException(409, {"open": already[0], "message": "A session is already open in this subject."})
        await _close_earlier(body.subject_id)
        s = _adopt(await asyncio.to_thread(TutorSession, body.subject_id, body.focus, body.task_id))
        if body.page:
            _held[s.id] = body.page
    return {"session_id": s.id, "clock": s.clock(), "about": s.about}


def _still_open(s: TutorSession) -> None:
    """Refuse to go on with a session that has ended, or is being closed."""
    if s.ended:
        _forget(s)
        raise HTTPException(409, "This session has ended.")
    if s.closing:
        raise HTTPException(409, CLOSING_MESSAGE)
    if _stale(s):
        spawn(_close_session(s.id, IDLE_NOTE, only_if_stale=True))
        raise HTTPException(409, STALE_MESSAGE)


class Pause(Sent):
    paused: bool
    page: str = Field("", max_length=40)


async def _save_when_free(s: TutorSession) -> None:
    """Save a session once no reply is being written in it. (A reply saves the session when it finishes; a
    save started before that one, and finishing after it, would put an older conversation back on disk.)"""
    async with _lock_for(s.id):
        await s._save()


@app.post("/api/sessions/{session_id}/pause")
async def pause_session(session_id: str, body: Pause):
    """Pause the session (its clock stops) or carry on with it. Answers at once, even while the tutor is
    part-way through a reply: that reply still finishes, and is there when the learner comes back."""
    s = await _session(session_id)
    _still_open(s)
    _held_by(s, body.page)
    s.last_active = time.time()
    if await (s.pause() if body.paused else s.carry_on()):
        # A hosted server may be stopped during a long pause, so the clock goes to disk before this answers.
        # While a reply is being written that waits for it (the reply's own save usually carries it already).
        if _lock_for(s.id).locked():
            spawn(_save_when_free(s))
        else:
            await _save_when_free(s)
    return {"session_id": s.id, "clock": s.clock()}


@app.post("/api/sessions/{session_id}/turn")
async def session_turn(session_id: str, body: Turn):
    if body.kind not in KINDS:
        raise HTTPException(400, f"kind must be one of: {', '.join(KINDS)}")
    s = await _session(session_id)
    reply = replies.get(s.id)
    same = reply is not None and bool(body.id) and reply.id == body.id
    # The turn that takes its place was here first, with all of its words: both had waited for the server to start.
    overtaken = reply is not None and body.id in reply.replaces.split() and s.turn_id != body.id
    if overtaken or (same and not (reply.over and reply.failed)):
        # The page lost the connection, or was reloaded: it follows the reply from where it was.
        if s.ended:
            _forget(s)
        else:
            _held_by(s, body.page)
        return _stream(reply, 0 if overtaken else body.after)
    # Known although there is no reply to follow: it failed, or the server was restarted since. What was said is in the
    # history already, so it is answered from there. (Not in the history: it never got that far, and is taken as new.)
    known = bool(body.id) and s.turn_id == body.id
    if not (known and s.ended):
        _still_open(s)
    _held_by(s, body.page)
    if body.kind != "quiet":
        s.last_active = time.time()  # before the turn waits its turn, so the idle sweep leaves it alone

    if reply and reply.id in body.replaces.split() and not reply.over and s.can_undo(reply.id):
        reply.task.cancel()  # nobody will hear that reply: no need to wait for the rest of it
    if same:
        reply.reopen()
    else:
        reply = replies[s.id] = Reply(body.id, body.kind, body.text, body.replaces, body.files[:attachments.MAX_PER_MESSAGE])
        if body.after:
            # What the page has of this reply is from before the server was restarted: it is sent from the beginning. (Its events are
            # numbered on from there: a page whose line drops again before the first of them asks for them by the old number.)
            reply.events = [None] * body.after
            reply.add({"type": "restart"})
    reply.task = spawn(_answer(s, reply, body, "retry" if known else body.kind, whole=None if same else known))
    reply.task.add_done_callback(lambda _: reply.over or reply.close())  # (cancelled before it began)
    return _stream(reply, body.after if same else 0)


async def _answer(s: TutorSession, reply: Reply, body: Turn, kind: str, whole: bool) -> None:
    """Answer a turn. It runs to completion even if the page goes away, so the history stays consistent."""
    try:
        async with _lock_for(s.id):
            if s.ended and not whole:  # closed while this turn was waiting (End pressed twice, or the idle sweep)
                if body.kind != "end":
                    reply.add({"type": "error", "retry": False, "message": "This session has ended."})
                return
            kind, text = await _opening(s, kind, body.text)
            reply.begun = True
            about = {k: v for k, v in (("via", body.via), ("heard", body.heard), ("waited", body.waited),
                                       ("overlapped", body.overlapped), ("cut_off", bool(body.interrupted_after)))
                     if v not in ("", None, False)}
            async with contextlib.aclosing(s.turn(
                    kind, text, body.interrupted_after, body.files[:attachments.MAX_PER_MESSAGE],
                    overlapped=body.overlapped, turn_id=body.id, replaces=body.replaces, added=body.added,
                    about=about if kind == "message" else None, whole=whole, silence=body.silence, stopped=reply.stopped)) as events:
                async for event in events:
                    reply.add(event)
    except Exception as e:  # noqa: BLE001 - whatever it is, the page says it in words
        p = problem(e, f" in session {s.id}")
        reply.failed = True
        reply.add({"type": "error", "retry": p.again, "message": p.message})
    finally:
        over = {"type": "done", "ended": s.ended, "clock": s.clock()}
        if s.ended:
            with contextlib.suppress(Exception):
                over["recap"] = await asyncio.to_thread(s.recap)
        reply.add(over)
        reply.close()
    _forget(s)  # once the End turn is over, the session needs no place in memory


async def _opening(s: TutorSession, kind: str, text: str) -> tuple[str, str]:
    """How the tutor is told that a session starts, or is picked up again: by the day's plan, where there is one."""
    if kind == "resume" or (kind == "start" and not text.strip()):
        if await asyncio.to_thread(plan.plan_path(s.subject_id).exists):
            if kind == "resume":
                return "opening", await asyncio.to_thread(today.resume_note, s.subject_id)
            # The day's own session (the one /api/today/begin hands out) opens with today's steps and the one to
            # do now. A session started for a focus or a single plan item keeps the ordinary opening.
            if (await asyncio.to_thread(today.day_session, s.subject_id)).get("session_id") == s.id:
                return "opening", await asyncio.to_thread(today.start_note, s.subject_id)
        elif kind == "resume":
            return "opening", "[App: the learner reopened the app and is back. Re-orient them in one sentence and carry on.]"
    return kind, text


def _stream(reply: Reply, after: int) -> StreamingResponse:
    async def sse():
        async for n, event in reply.follow(after):
            # Nothing to send yet (the tutor is thinking, or a tool is slow): a comment line, which the page skips, keeps a
            # quiet connection from being dropped along the way (a phone's network). A turn without a name comes from a page
            # of before they had any, left open while the app was updated: it passes over an event that begins with a number.
            number = f"id: {n}\n" if reply.id else ""
            yield ": keep-alive\n\n" if event is None else f"{number}data: {json.dumps(event)}\n\n"

    return StreamingResponse(sse(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


class Stop(Sent):
    turn: str = Field("", max_length=60)
    page: str = Field("", max_length=40)


@app.post("/api/sessions/{session_id}/stop")
async def stop_reply(session_id: str, body: Stop):
    """Stop the tutor's reply: what it has said stands, the rest isn't written. (A board it is still drawing, once it has
    said all it had to say, is let finish.)"""
    s, reply = sessions.get(session_id), replies.get(session_id)
    if s is None or reply is None or reply.over or (body.turn and body.turn != reply.id):
        return {"stopped": False}
    _held_by(s, body.page)
    if not reply.begun:
        reply.stopped = True  # it waits for the one before it: it stops as soon as its turn comes
    return {"stopped": s.stop() or reply.stopped}


@app.post("/api/sessions/{session_id}/overheard")
async def throw_away(session_id: str, body: Stop):
    """What the tutor has only listened to since it last spoke wasn't meant for it: all of that goes, from the conversation and
    from the transcript. Returns the ids of the turns that are gone (also when it is asked again, the answer having been lost)."""
    s = await _session(session_id)
    _still_open(s)
    _held_by(s, body.page)
    s.last_active = time.time()
    async with _lock_for(s.id):
        s.throw_away()
        await s._log(but_last=True)
        await s._save()
    return {"gone": s.overheard}


@app.post("/api/sessions/{session_id}/finish")
async def finish_later(session_id: str, body: Stop):
    """End the session here and now, although Claude can't be reached: its summary is written later, in the background."""
    s = await _session(session_id)
    if not s.ended and not s.closing:
        _held_by(s, body.page)
        async with _lock_for(s.id):
            if not s.ended:
                s.stop_clock()
                wait = await s.put_off_closing("ended while Claude couldn't be reached", counts=False, left=True)
                _close_again_in(s.id, wait)
    return {"session_id": s.id, "ended": True, "clock": s.clock(), "recap": await asyncio.to_thread(s.recap)}


def preflight() -> list[str]:
    """What would stop the app from working, in plain words; empty when all is well.

    Checked before the server starts listening, so a mistyped setting or a data folder the app can't write to
    shows up at once. On a host such as Cloud Run a server that won't start is never switched to: the
    version that was running carries on, instead of a new one that loses every session it tries to save.
    """
    problems = list(config.PROBLEMS)
    if not _loopback(config.HOST) and not os.environ.get("K_SERVICE") and not config.OPEN_NETWORK:
        problems.append(f"TUTOR_HOST={config.HOST!r} would let anyone who can reach this computer over the network "
                        "use the tutor and read your materials, progress and transcripts: the app has no login of its "
                        "own. Leave TUTOR_HOST unset to keep it to this computer. (On Cloud Run, Google's sign-in "
                        "stands in front of it and this check is skipped. To open it to the network anyway, set "
                        "TUTOR_OPEN_NETWORK=yes.)")
    try:
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        probe = config.DATA_DIR / f".write-check-{uuid.uuid4().hex[:8]}"
        probe.write_text("", encoding="utf-8")
        probe.unlink()
    except OSError as e:
        problems.append(f"The data folder {config.DATA_DIR} can't be written to ({type(e).__name__}: "
                        f"{e.strerror or e}). Progress and sessions couldn't be saved. If this is the hosted app, "
                        "its data volume must be mounted as belonging to the user the app runs as; deploying "
                        "with deploy.ps1 sets that (uid=10001;gid=10001).")
    return problems


def main() -> None:
    import uvicorn

    setup_logging()
    problems = preflight()
    if problems:
        for p in problems:
            log.error(p)
        raise SystemExit("Voice Tutor can't start until this is fixed (settings are in the .env file).")
    print(f"Voice Tutor: open http://{config.HOST}:{config.PORT} in Chrome", flush=True)
    uvicorn.run(app, host=config.HOST, port=config.PORT, log_level="warning", log_config=None)  # (its log: see log.setup)


if __name__ == "__main__":
    main()
