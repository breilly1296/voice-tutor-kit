"""Local web server: the study app's API and the browser UI."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import ipaddress
import json
import os
import re
import shutil
import tempfile
import time
import uuid
from pathlib import Path

import anthropic
import dotenv
import httpx2
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import attachments, config, ingest, other, plan, reader, store, today, voice
from .ingest import ScannedPdf, ingest_file, read_tracker
from .log import log, setup as setup_logging
from .session import TutorSession, client, close_client, forget_index

sessions: dict[str, TutorSession] = {}
session_locks: dict[str, asyncio.Lock] = {}
jobs: dict[str, dict] = {}    # material files being read in, or that couldn't be (until dismissed)
_ingesting: set[str] = set()  # uploads being read in, so the same file isn't overwritten half-way through
_incoming: set[str] = set()   # their working copies
_ingest_slots = asyncio.Semaphore(2)
_background: set[asyncio.Task] = set()


def _spawn(coro) -> None:
    task = asyncio.create_task(coro)
    _background.add(task)
    task.add_done_callback(_background.discard)


@contextlib.asynccontextmanager
async def _lifespan(_: FastAPI):
    sweeper = asyncio.create_task(_sweep_idle_sessions()) if config.IDLE_CLOSE_HOURS > 0 else None
    try:
        yield
    finally:
        if sweeper:
            sweeper.cancel()


app = FastAPI(title="Voice Tutor", lifespan=_lifespan)
app.mount("/static", StaticFiles(directory=config.WEB_DIR), name="static")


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
                message = {**message, "headers": [*message.get("headers", []), *_SECURITY_HEADERS]}
            await send(message)

        await self.inner(scope, receive, send_with_headers)


app.add_middleware(_Guard)


@app.exception_handler(store.DamagedFile)
async def _damaged_file(_: Request, error: store.DamagedFile):
    # Say which file, so it can be fixed or restored, instead of a bare "Internal Server Error".
    log.error(f"Damaged data file: {error}")
    return JSONResponse({"detail": str(error)}, status_code=500)


def _subject_or_404(subject_id: str) -> dict:
    try:
        return store.get_subject(subject_id)
    except KeyError:
        raise HTTPException(404, "No such subject")


@app.get("/")
async def index():
    # Always the newest app after a deploy: the page isn't cached, and its script and styles carry a version.
    html = (config.WEB_DIR / "index.html").read_text(encoding="utf-8")
    for name in ("app.js", "style.css"):
        version = hashlib.sha1((config.WEB_DIR / name).read_bytes()).hexdigest()[:10]
        html = html.replace(f"/static/{name}\"", f"/static/{name}?v={version}\"")
    return HTMLResponse(html, headers={"Cache-Control": "no-cache"})


@app.get("/favicon.ico")
async def favicon():
    return FileResponse(config.WEB_DIR / "icon-192.png", media_type="image/png")


@app.get("/apple-touch-icon.png")
@app.get("/apple-touch-icon-precomposed.png")
async def touch_icon():
    return FileResponse(config.WEB_DIR / "icon-180.png", media_type="image/png")


@app.get("/api/check")
async def check():
    """Confirm the API credentials work (a free models lookup). "keys" tells the page why not, when it is the
    key: "missing" or "rejected"; "setup" says whether a key can be put in on the page."""
    info = {"model": config.MODEL, "effort": config.EFFORT, "speed": config.SPEED, "setup": _keys_editable(),
            "provider": config.PROVIDER, "provider_name": other.name()}
    if other.active():
        # Another provider in Claude's place: its list of models is the free lookup.
        info.update(model=other.model(), effort=None, speed=None)
        if not config.OTHER_API_KEY and not other.is_local(other.base_url()):
            return {"ok": False, "keys": "missing", "error": _key_help(rejected=False), **info}
        try:
            await other.list_models(other.base_url(), config.OTHER_API_KEY)
            return {"ok": True, **info}
        except other.OtherError as e:
            if e.kind == "key":
                return {"ok": False, "keys": "rejected", "error": _key_help(rejected=True), **info}
            return {"ok": False, "error": _other_problem(e), **info}
    try:
        await client().models.retrieve(config.MODEL)
        return {"ok": True, **info}
    except anthropic.AuthenticationError:
        return {"ok": False, "keys": "rejected", "error": _key_help(rejected=True), **info}
    except anthropic.APIConnectionError:
        return {"ok": False, "error": "Couldn't reach the Claude API. Check your internet connection.", **info}
    except anthropic.APIStatusError as e:
        return {"ok": False, "error": f"API error {e.status_code}: {e.message}", **info}
    except Exception:  # no credentials configured at all
        return {"ok": False, "keys": "missing", "error": _key_help(rejected=False), **info}


# ---------------------------------------------------------------------------
# API keys, put in on the page. Someone setting the app up for themselves pastes their Claude key (and, for the
# voice, their ElevenLabs key) into the Welcome screen instead of editing the .env file by hand. A key is tried
# first, saved to that file only if it works, and used from then on without a restart. Keys go in and never
# come back out: the page is only told whether there is one.
# ---------------------------------------------------------------------------

CONSOLE_KEYS_URL = "https://platform.claude.com/keys/api-keys"
CONSOLE_BILLING_URL = "https://platform.claude.com/spending/billing"


def _keys_editable() -> bool:
    """Only the app on your own computer. Hosted, the keys come from where it is hosted (Secret Manager on Cloud
    Run); opened to the network, anyone who can reach it could replace them."""
    return not config.HOSTED and not config.OPEN_NETWORK and _loopback(config.HOST)


def _key_help(rejected: bool) -> str:
    """What to do about a Claude key that is missing or wasn't accepted."""
    who = other.name()
    what = f"{who} didn't accept the API key." if rejected else f"There is no {who} API key yet."
    if _keys_editable():
        return f"{what} Put one in under Settings (API keys)."
    if other.active():
        return f"{what} Set TUTOR_OTHER_API_KEY where the app is hosted or in its .env file, then start it again."
    return (f"{what} Set ANTHROPIC_API_KEY where the app is hosted (on Cloud Run, the anthropic-api-key secret) "
            "or in its .env file, then start it again.")


def _no_credit(e: Exception) -> bool:
    """Claude refused because the account has no credit (a new Console account starts with none)."""
    return isinstance(e, anthropic.APIStatusError) and (e.status_code == 402 or "credit balance" in str(e.message).lower())


NO_CREDIT = (f"Your Claude account has no credit left, so Claude didn't answer. Add some in the Claude Console "
             f"(Billing: {CONSOLE_BILLING_URL}), then try again.")


def _other_problem(e: "other.OtherError") -> str:
    """Why a request to the provider standing in for Claude didn't work, in words for the learner."""
    who = other.name()
    if e.kind == "key":
        return _key_help(rejected=True)
    if e.kind == "connection":
        return f"Couldn't reach {who}. Check the connection."
    log.error(f"{who} API error {e.status_code}: {e.message}")
    if e.kind == "credit":
        billing = other.PRESETS.get(config.PROVIDER, {}).get("billing_url")
        return (f"{who} says this account has no credit or quota left, so it didn't answer. Add some"
                + (f" ({billing})" if billing else " in your account there") + ", then try again.")
    if e.kind == "busy":
        return f"{who} is busy or had a hiccup. Try again in a moment."
    low = e.message.lower()
    if "context" in low and any(w in low for w in ("length", "window", "maximum", "too long", "exceed")):
        return (f"This session has grown longer than {other.model()} can take in. End it and start a new one: the "
                "tutor picks up from its notes.")
    return f"{who} couldn't take the request (error {e.status_code}). The details are in the server log."


class SetupKeys(BaseModel):
    anthropic_key: str = Field(default="", max_length=500)
    elevenlabs_key: str = Field(default="", max_length=500)
    # Who answers: "claude", or one of other.PRESETS, or "other" (then with its web address). Empty: as it is.
    provider: str = Field(default="", max_length=20)
    other_key: str = Field(default="", max_length=500)
    other_url: str = Field(default="", max_length=300)
    other_model: str = Field(default="", max_length=200)


def _setup_state() -> dict:
    """What the page may know: which provider, and whether there are keys. Never the keys."""
    return {"editable": _keys_editable(), "claude_key": bool(os.environ.get("ANTHROPIC_API_KEY", "").strip()),
            "voice_key": voice.enabled(),
            "provider": config.PROVIDER, "provider_name": other.name(),
            "other_key": bool(config.OTHER_API_KEY) if other.active() else False,
            "other_url": other.base_url() if config.PROVIDER == "other" else "",
            "other_model": other.model() if other.active() else "",
            "providers": [{"id": k, "label": p["label"], "name": p["name"], "model": p["model"],
                           "keys_url": p["keys_url"]} for k, p in other.PRESETS.items()]}


def _key_shaped(key: str) -> bool:
    """One unbroken run of ordinary characters, as a key is: nothing that would spoil a line of the .env file."""
    return bool(re.fullmatch(r"[A-Za-z0-9._~+/=-]{8,400}", key))


NOT_A_KEY = "That doesn't look like a key. Copy it again, all of it and nothing else."


async def _try_claude_key(key: str) -> str:
    """Why Claude won't take this key, in words; empty if it does."""
    if not _key_shaped(key):
        return NOT_A_KEY
    headers = {"anthropic-workspace-id": config.WORKSPACE_ID} if config.WORKSPACE_ID else None
    trial = anthropic.AsyncAnthropic(api_key=key, default_headers=headers, max_retries=1)
    try:
        await trial.models.retrieve(config.MODEL)
    except anthropic.AuthenticationError:
        return ("Claude didn't accept that key. Copy it again from the Claude Console (it starts with sk-ant-), or "
                "create a new one there.")
    except anthropic.APIConnectionError:
        return "Couldn't reach Claude to try the key. Check your internet connection, then try again."
    except anthropic.APIStatusError as e:
        if e.status_code == 403:
            return "Claude knows that key but it isn't allowed to be used here. Create a new one in the Claude Console."
        if e.status_code == 404:
            return f"The key works, but the account can't use the model {config.MODEL} (TUTOR_MODEL in the .env file)."
        return f"Claude couldn't try the key just now (error {e.status_code}). Try again in a moment."
    finally:
        await trial.close()
    return ""


async def _try_voice_key(key: str) -> str:
    if not _key_shaped(key):
        return NOT_A_KEY
    try:
        await voice.check_key(key)
    except voice.VoiceError as e:
        if e.status == 401:
            return "ElevenLabs didn't accept that key. Copy it again from elevenlabs.io (Developers, API keys)."
        return e.message
    except httpx2.HTTPError:
        return "Couldn't reach ElevenLabs to try the key. Check your internet connection, then try again."
    return ""


def _save_key(name: str, key: str) -> str:
    """Write one key to the settings file, leaving its other lines alone. Empty, or why it couldn't be (the key
    is in use all the same, until the app is next started)."""
    try:
        config.ENV_FILE.touch(exist_ok=True)
        dotenv.set_key(config.ENV_FILE, name, key, quote_mode="never")
        with contextlib.suppress(OSError):
            config.ENV_FILE.chmod(0o600)  # yours alone to read, where the system has such a thing
    except OSError as e:
        log.error(f"Couldn't save {name} to {config.ENV_FILE} ({type(e).__name__}: {e.strerror or e})")
        return (f"The key works, but it couldn't be saved to {config.ENV_FILE} ({e.strerror or type(e).__name__}), "
                "so it will be asked for again next time.")
    return ""


def _save_settings(values: dict[str, str]) -> str:
    """Write these lines to the settings file. Empty, or why the first that failed couldn't be."""
    return next((p for p in (_save_key(k, v) for k, v in values.items()) if p), "")


async def _use_other(body: SetupKeys) -> dict:
    """Try another provider with what was typed in, and change over to it if it answers."""
    provider = body.provider
    preset = other.PRESETS.get(provider)
    url = preset["base_url"] if preset else body.other_url.strip().rstrip("/")
    model_id = body.other_model.strip() or (preset["model"] if preset else "")
    same = provider == config.PROVIDER and url == other.base_url()
    key = body.other_key.strip() or (config.OTHER_API_KEY if same else "") or ""
    if not preset:
        problem = other.url_problem(url)
        if problem:
            return {"ok": False, "error": problem}
    if not re.fullmatch(r"[A-Za-z0-9._:/@+-]{1,200}", model_id):
        return {"ok": False, "error": "Type the name of the model to use, exactly as the provider writes it."}
    if key and not _key_shaped(key):
        return {"ok": False, "error": NOT_A_KEY}
    if not key and not other.is_local(url):
        return {"ok": False, "error": "Paste the key first."}
    problem, models = await other.try_key(provider, url, key, model_id)
    if problem:
        return {"ok": False, "error": problem, **({"models": models[:300]} if models else {})}
    await other.use(provider, "" if preset else url, key, model_id)
    unsaved = _save_settings({"TUTOR_PROVIDER": provider, "TUTOR_OTHER_BASE_URL": "" if preset else url,
                              "TUTOR_OTHER_API_KEY": key, "TUTOR_OTHER_MODEL": model_id})
    log.info(f"The tutor now runs on {other.name()} ({model_id}), as set on the page.")
    return {"ok": True, **({"warning": unsaved} if unsaved else {}), **({"models": models[:300]} if models else {})}


@app.get("/api/setup")
def setup_state():
    return _setup_state()


@app.post("/api/setup")
async def save_keys(body: SetupKeys):
    """Try the keys pasted in, and keep the ones that work. Each is answered for separately, so a good Claude key
    is kept even if the voice key beside it was mistyped."""
    if not _keys_editable():
        raise HTTPException(403, "This app's keys are set where it is hosted, not from the page.")
    claude_key, voice_key = body.anthropic_key.strip(), body.elevenlabs_key.strip()
    provider = body.provider.strip().lower()
    if provider and provider not in other.PROVIDERS:
        raise HTTPException(400, "That isn't one of the providers this app knows.")
    body.provider = provider
    changing = bool(provider) and (provider != "claude" or config.PROVIDER != "claude")
    if not claude_key and not voice_key and not changing:
        raise HTTPException(400, "Paste a key first.")
    result: dict = {}
    if provider and provider != "claude":
        result["ai"] = await _use_other(body)
        claude_key = ""  # a Claude key left in its box isn't what was asked for
    if claude_key:
        problem = await _try_claude_key(claude_key)
        if problem:
            result["claude"] = {"ok": False, "error": problem}
        else:
            os.environ["ANTHROPIC_API_KEY"] = claude_key
            await close_client()  # the next request to Claude is made with the new key
            unsaved = _save_key("ANTHROPIC_API_KEY", claude_key)
            log.info("A Claude API key was put in on the page.")
            result["claude"] = {"ok": True, **({"warning": unsaved} if unsaved else {})}
    if provider == "claude" and config.PROVIDER != "claude" and not (result.get("claude") or {}).get("error"):
        # Back to Claude from another provider.
        if not os.environ.get("ANTHROPIC_API_KEY", "").strip():
            result["claude"] = {"ok": False, "error": "Paste your Claude key first."}
        else:
            await other.use("claude")
            unsaved = _save_settings({"TUTOR_PROVIDER": "claude"})
            log.info("The tutor now runs on Claude, as set on the page.")
            result["claude"] = {"ok": True, **({"warning": unsaved} if unsaved else {})}
    if voice_key:
        problem = await _try_voice_key(voice_key)
        if problem:
            result["voice"] = {"ok": False, "error": problem}
        else:
            os.environ["ELEVENLABS_API_KEY"] = voice_key
            await voice.use_key(voice_key)
            unsaved = _save_key("ELEVENLABS_API_KEY", voice_key)
            log.info("An ElevenLabs API key was put in on the page.")
            result["voice"] = {"ok": True, **({"warning": unsaved} if unsaved else {})}
    return {**result, **_setup_state()}


# ---------------------------------------------------------------------------
# Study plan
#
# A handler that only reads and writes the data files is a plain function: FastAPI runs it on a worker thread,
# so a slow disk (on the hosted app, every file is a trip to the storage bucket) never holds up the replies and
# the voice streaming through the event loop. Handlers that use the server's own state in memory (sessions,
# the files being read in) stay async and send their file work to a thread themselves.
# ---------------------------------------------------------------------------


class PlanBuild(BaseModel):
    exam_date: str
    weekday_min: int = 120
    weekend_min: int = 240
    today_min: int | None = None
    replace: bool = False


class PlanPatch(BaseModel):
    exam_date: str | None = None
    weekday_min: int | None = None
    weekend_min: int | None = None
    day: str | None = None
    day_min: int | None = None


class PlanDone(BaseModel):
    minutes: int | None = None
    correct: int | None = None
    total: int | None = None
    note: str = ""


def _plan_payload(subject_id: str, pl: dict | None, full: bool = False) -> dict:
    if not pl:
        course = plan.load_course(subject_id)
        # "book": the plan to build would be a book's, which the Plan tab words differently.
        return {"exists": False, "has_course": course is not None, **({"book": True} if plan.is_book(course) else {})}
    out = {"exists": True, **plan.summary(pl, days=7)}
    if full:
        out["weeks"] = plan.weeks(pl)
    return out


@app.get("/api/subjects/{subject_id}/plan")
def get_plan(subject_id: str, full: bool = False):
    _subject_or_404(subject_id)
    return _plan_payload(subject_id, plan.current(subject_id), full)


@app.get("/api/subjects/{subject_id}/plan/calendar")
def get_plan_calendar(subject_id: str):
    """The plan day by day, from its first day to the exam, for the Calendar tab."""
    _subject_or_404(subject_id)
    pl = plan.current(subject_id)
    if not pl:
        return _plan_payload(subject_id, None)
    return {"exists": True, "provider": plan.provider(pl), **plan.calendar(pl)}


@app.post("/api/subjects/{subject_id}/plan")
def build_plan(subject_id: str, body: PlanBuild):
    _subject_or_404(subject_id)
    if plan.load_plan(subject_id) and not body.replace:
        raise HTTPException(409, "A plan already exists; rebuilding would erase what you've checked off.")
    try:
        pl = plan.build(subject_id, body.exam_date, body.weekday_min, body.weekend_min, today_min=body.today_min)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return _plan_payload(subject_id, pl, full=True)


@app.patch("/api/subjects/{subject_id}/plan")
def patch_plan(subject_id: str, body: PlanPatch):
    _subject_or_404(subject_id)
    if not plan.load_plan(subject_id):
        raise HTTPException(404, "No plan yet")
    try:
        pl = plan.update_settings(subject_id, body.exam_date, body.weekday_min, body.weekend_min, body.day,
                                  body.day_min)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return _plan_payload(subject_id, pl, full=True)


@app.post("/api/subjects/{subject_id}/plan/tasks/{task_id}/done")
def plan_task_done(subject_id: str, task_id: str, body: PlanDone):
    _subject_or_404(subject_id)
    if body.total is not None and (body.total <= 0 or body.correct is None or not 0 <= body.correct <= body.total):
        raise HTTPException(400, "The score needs a number correct between 0 and the total.")
    try:
        out = today.finish(subject_id, task_id, part=True if body.minutes else None, minutes=body.minutes,
                           correct=body.correct, total=body.total, note=body.note)
    except KeyError:
        raise HTTPException(404, "No such plan item")
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {**_plan_payload(subject_id, plan.current(subject_id)), "added": [t["title"] for t in out["added"]]}


@app.post("/api/subjects/{subject_id}/plan/tasks/{task_id}/undo")
def plan_task_undo(subject_id: str, task_id: str):
    _subject_or_404(subject_id)
    try:
        today.undo(subject_id, task_id)
    except KeyError:
        raise HTTPException(404, "No such plan item")
    return _plan_payload(subject_id, plan.current(subject_id))


# ---------------------------------------------------------------------------
# Today: the app's main screen. One tutoring session per day, picked back up whenever the app reopens.
# ---------------------------------------------------------------------------


class TodayIn(BaseModel):
    subject_id: str | None = None


class StepDone(BaseModel):
    subject_id: str | None = None
    part: bool | None = None  # None: the plan decides (today's part of a longer item, or all of it)


def _default_subject() -> str | None:
    subjects = store.list_subjects()
    with_plan = [s["id"] for s in subjects if plan.load_plan(s["id"])]
    return (with_plan or [s["id"] for s in subjects] or [None])[0]


def _today_subject(subject_id: str | None) -> str:
    sid = subject_id or _default_subject()
    if not sid:
        raise HTTPException(404, "No subject yet")
    _subject_or_404(sid)
    return sid


def _adopt(s: TutorSession) -> TutorSession:
    """Keep one object per session. Two requests can restore the same session at once after a restart; if
    each kept its own copy, their turns would be written to two different histories."""
    s = sessions.setdefault(s.id, s)
    _lock_for(s.id)
    return s


def _lock_for(session_id: str) -> asyncio.Lock:
    """The lock a session's replies take turns on. (A request that holds a session can outlast its place in
    memory, see _forget: it asks for the lock by this, never by indexing session_locks.)"""
    return session_locks.setdefault(session_id, asyncio.Lock())


def _forget(s: TutorSession) -> None:
    """Let go of a session that has ended, once no reply is being written in it. Everything about it is on disk,
    and a request for it later reads it back from there. (Otherwise every session ended stayed in memory until
    the idle sweep, which never runs with TUTOR_IDLE_CLOSE_HOURS=0.)"""
    lock = session_locks.get(s.id)
    if s.ended and not (lock and lock.locked()) and sessions.get(s.id) is s:
        sessions.pop(s.id, None)
        session_locks.pop(s.id, None)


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


NEW_DAY_NOTE = ("[App: a new study day has started, so this earlier session is being closed. The learner isn't "
                "here to hear a goodbye.]")
IDLE_NOTE = ("[App: the learner left this session open and hasn't been back for hours, so it is being closed. "
             "They aren't here to hear a goodbye.]")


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
    finally:
        _forget(s)  # closed now or before: it needn't stay in memory (one read back from disk to look included)


async def _close_now(s: TutorSession, note: str, only_if_stale: bool) -> None:
    async with _lock_for(s.id):
        if s.ended or (only_if_stale and not _stale(s)):  # they came back while this was waiting its turn
            return
        # The session's clock stops at the last thing the learner did in it, not hours later when it is closed.
        s.stop_clock(at=s.last_active)
        if s.tools.summary_saved or not s.messages:
            s.ended = True
            await asyncio.to_thread(s.save)
            await s.release_files()
            return
        try:
            async for _ in s.turn("end", note):
                pass
        except Exception as e:  # noqa: BLE001 - best effort; the day goes on regardless
            log.exception(f"Closing session {s.id} failed ({type(e).__name__})")
            s.ended = True
            await asyncio.to_thread(s.save)
            await s.release_files()


_swept: set[str] = set()


async def _sweep_idle_sessions() -> None:
    """Close sessions left open. Without this, a tab that was closed or lost (a phone dropping the page, a
    reload that never came back) leaves a session that never saves "where we left off"."""
    idle = config.IDLE_CLOSE_HOURS * 3600
    # Not straight away: a hosted server usually starts because the learner just opened the app, and
    # whatever they are coming back to should be picked up by them first.
    await asyncio.sleep(120)
    while True:
        try:
            # Only the last two weeks: older ones were dealt with by an earlier sweep or predate it.
            for sid in await asyncio.to_thread(store.idle_session_ids, idle, 14 * 86400):
                if sid in _swept:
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
    s = None
    if ds.get("session_id"):
        if ds.get("date") == plan.study_date().isoformat():
            s = await asyncio.to_thread(_live_session, ds["session_id"])
            if s is not None and not s.ended and _stale(s):
                _spawn(_close_session(s.id, IDLE_NOTE, only_if_stale=True))
                s = None
            elif s is not None and s.ended:
                _forget(s)
                s = None
        else:
            _spawn(_close_session(ds["session_id"]))
    if s is None:
        s = _adopt(await asyncio.to_thread(TutorSession, sid))
        await asyncio.to_thread(today.set_day_session, sid, s.id)
    s.last_active = time.time()
    await _wait_for_reply(_lock_for(s.id), 120)
    resumed = bool(s.messages)
    # Drawing every board of the conversation again takes a moment in a long one: not on the event loop.
    history = await asyncio.to_thread(s.history) if resumed else []
    return {"subject_id": sid, "session_id": s.id, "resumed": resumed,
            "history": history, "view": v, "clock": s.clock()}


@app.post("/api/today/steps/{task_id}/open")
def open_step(task_id: str, body: TodayIn):
    """The learner is opening the course platform for this step: time it from now."""
    sid = _today_subject(body.subject_id)
    try:
        return {"view": today.go_away(sid, task_id)}
    except KeyError:
        raise HTTPException(404, "No such step")


@app.post("/api/today/steps/{task_id}/done")
def finish_step(task_id: str, body: StepDone):
    """Tick off a step; returns the new view and the note that tells the tutor."""
    sid = _today_subject(body.subject_id)
    try:
        out = today.finish(sid, task_id, body.part)
    except KeyError:
        raise HTTPException(404, "No such step")
    except ValueError as e:
        raise HTTPException(400, str(e))
    # A repeated tap on a step that's already ticked off changes nothing, and the tutor doesn't hear about it again.
    return {"view": out["view"], "note": None if out["was_done"] else today.finish_note(out)}


@app.post("/api/today/steps/{task_id}/undo")
def undo_step(task_id: str, body: TodayIn):
    sid = _today_subject(body.subject_id)
    try:
        return {"view": today.undo(sid, task_id)}
    except KeyError:
        raise HTTPException(404, "No such step")


# ---------------------------------------------------------------------------
# Voice (ElevenLabs). The key stays here; the browser only sees audio.
# ---------------------------------------------------------------------------


class SpeakRequest(BaseModel):
    text: str
    voice: str
    speed: float = 1.0
    previous_text: str = ""  # what was said just before, so the voice carries on in the same tone


@app.get("/api/voice/status")
async def voice_status():
    # ("setup": whether a key can be put in on the page, for what the page says when there is none.)
    speeds = {"min_speed": voice.MIN_SPEED, "max_speed": voice.MAX_SPEED, "setup": _keys_editable()}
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
        raise HTTPException(400, "There is no ElevenLabs API key yet.")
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


class NewSubject(BaseModel):
    name: str
    description: str = ""
    style: str = ""  # "discussion" for a book club, or one of store.PRACTICE (see kinds.py)
    language: str = Field(default="", max_length=20)  # the language spoken in its sessions, if not the one in Settings


class SubjectPatch(BaseModel):
    name: str | None = None
    description: str | None = None
    language: str | None = Field(default=None, max_length=20)


class TopicEdit(BaseModel):
    module: str
    topic: str
    status: str
    note: str = ""
    section: str = ""


@app.get("/api/subjects")
def subjects():
    return store.list_subjects()


@app.post("/api/subjects")
def new_subject(body: NewSubject):
    try:
        return store.create_subject(body.name, body.description, body.style, body.language)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/subjects/{subject_id}")
async def subject_detail(subject_id: str):
    def read() -> dict:
        subject = _subject_or_404(subject_id)
        return {
            "subject": subject,
            "progress": store.load_progress(subject_id),
            "ideas": store.load_ideas(subject_id) if store.is_discussion(subject) else [],
            "materials": store.list_materials(subject_id),
        }
    # The files on a thread; the jobs (kept in the server's memory) here.
    return {**await asyncio.to_thread(read), "jobs": _open_jobs(subject_id)}


@app.patch("/api/subjects/{subject_id}")
def patch_subject(subject_id: str, body: SubjectPatch):
    _subject_or_404(subject_id)
    try:
        return store.update_subject(subject_id, body.name, body.description, body.language)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/subjects/{subject_id}")
async def delete_subject(subject_id: str):
    """Delete a subject (the learner confirmed it on the page). Not while something of it is in use: a session
    still open in it would go on writing to a folder that has gone."""
    subject = _subject_or_404(subject_id)
    if any(s.subject_id == subject_id and not s.ended for s in sessions.values()):
        raise HTTPException(409, f"A session is open in {subject['name']}. End it first, then delete the subject.")
    if any(j["subject_id"] == subject_id and j["status"] in ("processing", "reading") for j in jobs.values()):
        raise HTTPException(409, f"A file is still being read into {subject['name']}. Wait for it, or stop it, first.")
    try:
        kept = await asyncio.to_thread(store.delete_subject, subject_id)
    except OSError as e:
        log.error(f"Deleting subject {subject_id} failed ({type(e).__name__}: {e.strerror or e})")
        raise HTTPException(500, f"{subject['name']} couldn't be deleted ({e.strerror or type(e).__name__}). Is one "
                                 "of its files open in another program?")
    for job_id in [k for k, j in jobs.items() if j["subject_id"] == subject_id]:
        jobs.pop(job_id, None)
    forget_index(subject_id)
    log.info(f"Subject {subject_id} was deleted (kept in {kept}).")
    return {"deleted": subject["name"], "kept_in": str(kept)}


@app.put("/api/subjects/{subject_id}/topic")
def edit_topic(subject_id: str, body: TopicEdit):
    _subject_or_404(subject_id)
    try:
        topic, _, _ = store.set_topic(subject_id, body.module, body.topic, body.status, body.note,
                                      section=body.section)
        return topic
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/subjects/{subject_id}/import-topics")
async def import_topics(subject_id: str, file: UploadFile = File(...)):
    await asyncio.to_thread(_subject_or_404, subject_id)
    suffix = Path(file.filename or "").suffix.lower()
    data = await file.read()

    def read_in() -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / f"tracker{suffix}"
            path.write_bytes(data)
            try:
                rows = read_tracker(path)
            except ValueError as e:
                raise HTTPException(400, str(e))
        return {"added": store.import_topics(subject_id, rows), "rows": len(rows)}
    return await asyncio.to_thread(read_in)


FAILED_JOB_SHOWN_S = 15 * 60  # a file that couldn't be read stays listed this long, unless dismissed sooner
SCAN_KEPT_S = 12 * 3600       # a scanned file waits this long to be read by Claude before its copy is dropped
_INCOMING = ".incoming-"      # a file being read in is kept under this prefix until it has become a material
_JOB_SHOWN = ("id", "subject_id", "name", "status", "error", "pages", "read", "estimate", "can_read", "stop")


def _shown(job: dict) -> dict:
    return {k: job[k] for k in _JOB_SHOWN if k in job}


def _drop_job(job_id: str) -> None:
    """Forget a job, and the working copy of its file if one was being kept for it."""
    job = jobs.pop(job_id, None)
    kept = job and job.get("incoming")
    if kept:
        _incoming.discard(kept)
        with contextlib.suppress(OSError):
            Path(kept).unlink()


def _open_jobs(subject_id: str) -> list[dict]:
    """Files still being read in, scanned ones waiting for (or being given) a reading by Claude, and recent
    ones that couldn't be read. (Finished ones are simply materials.)"""
    now = time.time()
    for job_id, j in list(jobs.items()):
        if j["status"] in ("error", "scanned") and now - j["since"] > (SCAN_KEPT_S if j.get("incoming") else FAILED_JOB_SHOWN_S):
            _drop_job(job_id)
    return [_shown(j) for j in jobs.values() if j["subject_id"] == subject_id]


def _clear_abandoned_uploads(subject_id: str) -> None:
    """Files a restart caught half-way through being read in: nothing will ever pick them up again. And
    scanned files' part-read pages that nobody came back to for a month."""
    for path in store.uploads_dir(subject_id).glob(f"{_INCOMING}*"):
        if str(path) not in _incoming:
            with contextlib.suppress(OSError):
                path.unlink()
    ingest.clear_old_partials(subject_id)


@app.post("/api/subjects/{subject_id}/materials")
async def upload_materials(subject_id: str, files: list[UploadFile] = File(...)):
    await asyncio.to_thread(_subject_or_404, subject_id)
    folder = await asyncio.to_thread(store.uploads_dir, subject_id)
    await asyncio.to_thread(_clear_abandoned_uploads, subject_id)
    started = []
    for f in files:
        name = Path(f.filename or "upload").name
        # A name made only of dots ("..") would point at a folder, not a file.
        safe = re.sub(r"[^\w.\- ]+", "_", name).strip(" .") or "upload"
        dest = folder / safe
        if str(dest) in _ingesting:
            raise HTTPException(409, f"{name} is still being processed. Wait for it to finish before adding it again.")
        for old_id, old in list(jobs.items()):
            if old["subject_id"] == subject_id and old.get("dest") == str(dest):
                if old["status"] == "reading":
                    raise HTTPException(409, f"Claude is still reading {name}. Stop that first, or wait for it to finish.")
                _drop_job(old_id)  # the new copy takes the place of the one that was waiting to be read
        job_id = uuid.uuid4().hex[:8]
        # Under a working name first: the original of a material the subject already has (a file of the
        # same name) is replaced only once the new copy has been read in successfully.
        incoming = folder / f"{_INCOMING}{job_id}-{safe}"
        _ingesting.add(str(dest))
        _incoming.add(str(incoming))

        def copy(src=f.file, incoming=incoming) -> None:
            with incoming.open("wb") as out:  # in pieces: a big textbook never sits in memory whole
                shutil.copyfileobj(src, out, 1024 * 1024)
        try:
            await asyncio.to_thread(copy)
        except Exception:
            _ingesting.discard(str(dest))
            _incoming.discard(str(incoming))
            with contextlib.suppress(OSError):
                incoming.unlink()
            raise
        jobs[job_id] = {"id": job_id, "subject_id": subject_id, "name": name, "status": "processing"}
        started.append(_shown(jobs[job_id]))
        _spawn(_run_ingest(job_id, subject_id, incoming, dest, name))
    return started


async def _run_ingest(job_id: str, subject_id: str, incoming: Path, dest: Path, name: str) -> None:
    def read_in() -> None:
        ingest_file(subject_id, incoming, name, stored_as=dest)
        os.replace(incoming, dest)

    kept = False
    try:
        async with _ingest_slots:
            try:
                await asyncio.to_thread(read_in)
                jobs.pop(job_id, None)  # it is a material now; nothing more to say about it
            except ScannedPdf as e:
                # Pictures of pages: the app has nothing to read. Claude can read them, but that costs money,
                # so the file waits here with an estimate until the learner says to go ahead.
                digest = await asyncio.to_thread(ingest.file_digest, incoming)
                done, _ = await asyncio.to_thread(ingest.load_partial, subject_id, digest)
                read = len([n for n in done if 1 <= n <= e.pages])  # from a reading that was cut short
                # (Only Claude: these requests carry the PDF's pages themselves.)
                jobs[job_id].update(status="scanned", since=time.time(), pages=e.pages, read=read,
                                    can_read=not other.active(),
                                    estimate=None if other.active() else reader.estimate(e.pages - read),
                                    incoming=str(incoming), dest=str(dest))
                kept = True
            except Exception as e:  # noqa: BLE001 - whatever it was, the learner is told and the server carries on
                if not isinstance(e, ValueError):  # a ValueError is the file's fault and says so itself
                    log.exception(f"Reading a material in failed ({type(e).__name__}) for subject {subject_id}")
                jobs[job_id].update(status="error", since=time.time(), error=(
                    str(e) if isinstance(e, ValueError) else
                    f"{name}: couldn't be read in ({type(e).__name__}). The details are in the server log."))
                with contextlib.suppress(OSError):
                    incoming.unlink()
    finally:
        _ingesting.discard(str(dest))
        if not kept:
            _incoming.discard(str(incoming))


def _claude_problem(e: Exception) -> str:
    """Why a request to Claude outside a session didn't work, in words for the learner."""
    if isinstance(e, reader.ReaderError):
        return str(e)
    if isinstance(e, other.OtherError):
        return _other_problem(e)
    if isinstance(e, anthropic.APIConnectionError):
        return "Couldn't reach Claude. Check the connection."
    if isinstance(e, anthropic.APIStatusError):
        log.error(f"Claude API error {e.status_code} (request {getattr(e, 'request_id', None) or 'unknown'}): {e.message}")
        if _no_credit(e):
            return NO_CREDIT
        if e.status_code in (401, 403):
            return _key_help(rejected=True)
        return ("Claude is busy or had a hiccup." if e.status_code >= 500 or e.status_code == 429 else
                f"Claude couldn't take the request (error {e.status_code}). The details are in the server log.")
    if "authentication method" in str(e):
        return _key_help(rejected=False)
    log.error(f"A request to Claude failed ({type(e).__name__})", exc_info=e)
    return f"Something went wrong ({type(e).__name__}). The details are in the server log."


@app.post("/api/subjects/{subject_id}/jobs/{job_id}/read")
async def read_scanned_file(subject_id: str, job_id: str):
    """Have Claude read a scanned file's pages. The learner asked for this after seeing the estimate."""
    job = jobs.get(job_id)
    if (not job or job["subject_id"] != subject_id or not job.get("can_read")
            or job["status"] not in ("scanned", "error")):
        raise HTTPException(404, "That file is no longer waiting to be read. Add it again.")
    if other.active():
        raise HTTPException(409, reader.ONLY_CLAUDE)
    job.update(status="reading", stop=False)
    job.pop("error", None)
    _spawn(_run_reading(job_id))
    return _shown(job)


async def _run_reading(job_id: str) -> None:
    job = jobs[job_id]
    subject_id, name, count = job["subject_id"], job["name"], job["pages"]
    incoming, dest = Path(job["incoming"]), Path(job["dest"])

    def waiting(status: str, **more) -> None:
        left = count - job.get("read", 0)
        job.update(status=status, since=time.time(), stop=False, estimate=reader.estimate(left), **more)

    try:
        info = await reader.read_scan(
            subject_id, incoming, name, count, stored_as=dest,
            progress=lambda read: job.update(read=read), should_stop=lambda: bool(job.get("stop")),
            after_save=lambda: os.replace(incoming, dest))
        if info is None:  # stopped by the learner: it waits, as before, to be carried on or dismissed
            waiting("scanned")
            return
        jobs.pop(job_id, None)  # it is a material now
        _incoming.discard(str(incoming))
    except Exception as e:  # noqa: BLE001 - the learner is told, and what was read is kept
        read = job.get("read", 0)
        kept = (f" The {read} page{'s' if read != 1 else ''} already read {'are' if read != 1 else 'is'} kept: "
                "trying again carries on from there.") if read else ""
        waiting("error", error=f"{name}: {_claude_problem(e).removeprefix(name + ': ')}{kept}")


@app.delete("/api/subjects/{subject_id}/jobs/{job_id}")
async def dismiss_job(subject_id: str, job_id: str):
    """Take a file that couldn't be read in, or a scanned one that is waiting, off the list. For one Claude is
    reading, stop after the pages now on their way; it then waits to be carried on or dismissed."""
    job = jobs.get(job_id)
    if job and job["subject_id"] == subject_id:
        if job["status"] == "reading":
            job["stop"] = True
        elif job["status"] in ("error", "scanned"):
            # Pages Claude has already read stay on disk for a month: adding the file again carries on.
            _drop_job(job_id)
    return {"ok": True}


@app.delete("/api/subjects/{subject_id}/materials/{material_id}")
def remove_material(subject_id: str, material_id: str):
    _subject_or_404(subject_id)
    try:
        store.delete_material(subject_id, material_id)
    except KeyError:
        raise HTTPException(404, "No such material")
    return {"ok": True}


@app.delete("/api/subjects/{subject_id}/ideas/{idea_id}")
def remove_idea(subject_id: str, idea_id: str):
    _subject_or_404(subject_id)
    try:
        store.delete_idea(subject_id, idea_id)
    except KeyError:
        raise HTTPException(404, "No such idea")
    return {"ok": True}


@app.get("/api/subjects/{subject_id}/ideas.md")
def ideas_file(subject_id: str):
    """A book club's writing ideas as one Markdown file, to take into a writing app."""
    _subject_or_404(subject_id)
    text = store.ideas_markdown(subject_id)
    return Response(text, media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{subject_id}-writing-ideas.md"',
                             "Cache-Control": "no-store"})


# ---------------------------------------------------------------------------
# The course map (course.json), which a plan is built from
# ---------------------------------------------------------------------------


class CourseText(BaseModel):
    text: str = Field(max_length=2_000_000)


class CourseDraft(BaseModel):
    source: str = Field(default="", max_length=400_000)
    material_id: str | None = None


def _course_report(text: str) -> tuple[dict | None, dict]:
    """(the course map if the text is one the planner can use, what to tell the learner about it)."""
    try:
        course = json.loads(text)
    except ValueError as e:
        return None, {"errors": [f"This isn't valid JSON yet: {e}."], "warnings": [], "summary": ""}
    errors, warnings = plan.check_course(course)
    return (None if errors else course), {"errors": errors, "warnings": warnings,
                                          "summary": "" if errors else plan.course_summary(course)}


@app.get("/api/subjects/{subject_id}/course")
def get_course(subject_id: str):
    _subject_or_404(subject_id)
    text = plan.course_text(subject_id)
    exists = bool(text.strip())
    report = _course_report(text)[1] if exists else {"errors": [], "warnings": [], "summary": ""}
    return {"exists": exists, "text": text, **report, "has_plan": plan.load_plan(subject_id) is not None}


@app.put("/api/subjects/{subject_id}/course")
def put_course(subject_id: str, body: CourseText, check: bool = False):
    """Save the course map, or with ?check=1 only say what is wrong with it. One the planner can't use is
    never saved: the answer lists what to fix."""
    _subject_or_404(subject_id)
    course, report = _course_report(body.text)
    if course is None or check:
        return {"saved": False, **report}
    plan.save_course_text(subject_id, body.text)
    return {"saved": True, **report, "has_plan": plan.load_plan(subject_id) is not None}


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


@app.post("/api/subjects/{subject_id}/course/draft")
async def draft_course(subject_id: str, body: CourseDraft):
    """Have Claude draft a course map from the course's own description. Nothing is saved: the draft goes
    back to the page for the learner to check, correct and save."""
    await asyncio.to_thread(_subject_or_404, subject_id)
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
    try:
        course, left_out, usage = await reader.draft_course("\n\n".join(parts))
    except Exception as e:  # noqa: BLE001 - the learner is told why
        raise HTTPException(422 if isinstance(e, reader.ReaderError) else 502, _claude_problem(e))
    text = json.dumps(course, indent=2, ensure_ascii=False)
    return {"text": text, "note": left_out, "cost": round(usage["cost"], 4), **_course_report(text)[1]}


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------


class NewSession(BaseModel):
    subject_id: str
    focus: str = ""
    task_id: str | None = None


class Turn(BaseModel):
    kind: str = "message"  # start | message | end | app (a note from the app) | resume (the app reopened)
    text: str = ""
    interrupted_after: str = ""
    files: list[str] = []  # ids of files attached to this message (uploaded first with POST .../files)
    overlapped: bool = False  # said while the tutor's reply was on its way, before they could hear it


async def _session(session_id: str) -> TutorSession:
    s = sessions.get(session_id)
    if s is None:
        # The server restarted since this session began (a cloud host stops idle servers): pick it back up.
        s = await asyncio.to_thread(TutorSession.restore, session_id)
        if s is None:
            raise HTTPException(404, "Session not found. Start a new session.")
        s = _adopt(s)
    return s


STALE_MESSAGE = "This session was left open for hours, so it has been closed and its summary saved. Start a new one."
KEEP_ALIVE_S = 15  # the longest a reply's stream stays silent: after this it sends a comment line


@app.get("/api/sessions/{session_id}")
async def session_state(session_id: str):
    """The conversation so far, for a page that was reloaded (or a phone that dropped it) mid-session."""
    s = await _session(session_id)
    if not s.ended and _stale(s):
        _spawn(_close_session(s.id, IDLE_NOTE, only_if_stale=True))
        return {"session_id": s.id, "subject_id": s.subject_id, "ended": True, "stale": True, "history": []}
    if not s.ended:
        s.last_active = time.time()
    lock = _lock_for(s.id)
    await _wait_for_reply(lock, 90)
    busy = lock.locked()
    history = [] if s.ended else await asyncio.to_thread(s.history)
    out = {"session_id": s.id, "subject_id": s.subject_id, "ended": s.ended, "busy": busy,
           "history": history, "usage": s.usage, "clock": s.clock()}
    _forget(s)  # an ended one was read back from disk only to say so
    return out


@app.post("/api/sessions/{session_id}/files")
async def attach_files(session_id: str, files: list[UploadFile] = File(...)):
    """Store files the learner attaches to their next message. Problems come back per file, in plain words."""
    s = await _session(session_id)
    if s.ended:
        raise HTTPException(409, "This session has ended.")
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
    if meta is None:
        raise HTTPException(404, "No such attachment.")
    return FileResponse(meta["path"], media_type=meta["media_type"], filename=meta["name"],
                        content_disposition_type="inline")


@app.post("/api/sessions")
async def new_session(body: NewSession):
    await asyncio.to_thread(_subject_or_404, body.subject_id)
    s = _adopt(await asyncio.to_thread(TutorSession, body.subject_id, body.focus, body.task_id))
    return {"session_id": s.id, "clock": s.clock()}


class Pause(BaseModel):
    paused: bool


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
    if s.ended:
        raise HTTPException(409, "This session has ended.")
    if _stale(s):
        _spawn(_close_session(s.id, IDLE_NOTE, only_if_stale=True))
        raise HTTPException(409, STALE_MESSAGE)
    s.last_active = time.time()
    if await (s.pause() if body.paused else s.carry_on()):
        # A hosted server may be stopped during a long pause, so the clock goes to disk before this answers.
        # While a reply is being written that waits for it (the reply's own save usually carries it already).
        if _lock_for(s.id).locked():
            _spawn(_save_when_free(s))
        else:
            await _save_when_free(s)
    return {"session_id": s.id, "clock": s.clock()}


@app.post("/api/sessions/{session_id}/turn")
async def session_turn(session_id: str, body: Turn):
    s = await _session(session_id)
    if s.ended:
        raise HTTPException(409, "This session has ended.")
    if body.kind not in ("start", "message", "end", "app", "resume", "retry"):
        raise HTTPException(400, "kind must be start, message, end, app, resume or retry")
    if _stale(s):
        _spawn(_close_session(s.id, IDLE_NOTE, only_if_stale=True))
        raise HTTPException(409, STALE_MESSAGE)
    s.last_active = time.time()  # before the turn waits its turn, so the idle sweep leaves it alone
    kind, text = body.kind, body.text
    has_plan = await asyncio.to_thread(plan.load_plan, s.subject_id) is not None
    if kind == "resume":
        kind = "app"
        text = (await asyncio.to_thread(today.resume_note, s.subject_id) if has_plan else
                "[App: the learner reopened the app and is back. Re-orient them in one sentence and carry on.]")
    elif kind == "start" and has_plan and not text.strip():
        # The day's own session (the one /api/today/begin hands out) opens with today's steps and the one to
        # do now. A session started for a focus or a single plan item keeps the ordinary opening.
        day = await asyncio.to_thread(today.day_session, s.subject_id)
        if day.get("session_id") == s.id:
            kind, text = "app", await asyncio.to_thread(today.start_note, s.subject_id)

    queue: asyncio.Queue = asyncio.Queue()
    lock = _lock_for(s.id)  # taken now: the session may leave memory (see _forget) before this turn starts

    async def produce():
        # Runs to completion even if the browser disconnects, so the history stays consistent.
        async with lock:
            try:
                if s.ended:  # closed while this turn was waiting (End pressed twice, or the idle sweep)
                    await queue.put({"type": "error", "retry": False, "message": "This session has ended."})
                    return
                async for event in s.turn(kind, text, body.interrupted_after, body.files[:attachments.MAX_PER_MESSAGE],
                                          overlapped=body.overlapped):
                    await queue.put(event)
            except other.OtherError as e:
                await queue.put({"type": "error", "message": _other_problem(e), **({"retry": False} if e.kind == "key" else {})})
            except anthropic.AuthenticationError:
                await queue.put({"type": "error", "retry": False, "message": _key_help(rejected=True)})
            except anthropic.RateLimitError:
                await queue.put({"type": "error", "message": "Claude is getting too many requests right now. Wait a few seconds."})
            except anthropic.APIConnectionError:
                await queue.put({"type": "error", "message": "Couldn't reach Claude. Check the connection."})
            except anthropic.APIStatusError as e:
                # The request id is what Anthropic support asks for.
                log.error(f"Claude API error {e.status_code} in session {session_id} "
                          f"(request {getattr(e, 'request_id', None) or 'unknown'}): {e.message}")
                await queue.put({"type": "error", "message": (
                    NO_CREDIT if _no_credit(e) else
                    "Claude had a hiccup and didn't answer." if e.status_code >= 500 else
                    f"Claude couldn't answer that (error {e.status_code}). The details are in the server log.")})
            except Exception as e:
                log.exception(f"Turn failed in session {session_id} ({type(e).__name__})")
                msg = f"Something went wrong ({type(e).__name__}). The details are in the server log."
                if "authentication method" in str(e):
                    msg = _key_help(rejected=False)
                await queue.put({"type": "error", "retry": "authentication method" not in str(e), "message": msg})
            finally:
                await queue.put({"type": "done", "ended": s.ended, "clock": s.clock()})
                await queue.put(None)
        _forget(s)  # once the End turn is over, the session needs no place in memory

    _spawn(produce())

    async def sse():
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), KEEP_ALIVE_S)
            except asyncio.TimeoutError:
                # Nothing to send yet (the tutor is thinking, or a tool is slow). A comment line, which the
                # page skips, keeps a quiet connection from being dropped along the way (a phone's network).
                yield ": keep-alive\n\n"
                continue
            if event is None:
                break
            yield f"data: {json.dumps(event)}\n\n"

    return StreamingResponse(sse(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


def preflight() -> list[str]:
    """What would stop the app from working, in plain words; empty when all is well.

    Checked before the server starts listening, so a mistyped setting or a data folder the app can't write to
    shows up at once. On a host such as Cloud Run a server that won't start is never switched to: the
    version that was running carries on, instead of a new one that loses every session it tries to save.
    """
    problems = list(config.PROBLEMS)
    if not _loopback(config.HOST) and not config.HOSTED and not config.OPEN_NETWORK:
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
    print(f"Voice Tutor: open http://{config.HOST}:{config.PORT} in Chrome or Edge", flush=True)
    uvicorn.run(app, host=config.HOST, port=config.PORT, log_level="warning")


if __name__ == "__main__":
    main()
