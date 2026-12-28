"""Offline checks for starting up (no API calls): mistyped settings and a data folder that can't be written
to stop the server before it starts, with the reason in plain words; and what the server writes to its log.

    .venv\\Scripts\\python tests\\startup_test.py
"""

import contextlib
import importlib
import io
import json
import logging
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
tmp = Path(tempfile.mkdtemp())
# Every setting the app reads is given here, so nothing is taken from the project's own .env file.
BASE = {
    "TUTOR_DATA_DIR": str(tmp / "data"), "ANTHROPIC_API_KEY": "test-key-not-used", "ELEVENLABS_API_KEY": " ", "ELEVENLABS_VOICE": " ",
    "ANTHROPIC_WORKSPACE_ID": " ", "TUTOR_MODEL": "", "TUTOR_EFFORT": "", "TUTOR_SPEED": "", "TUTOR_MAX_TOKENS": "",
    "TUTOR_FALLBACKS": "", "TUTOR_COMPACTION": "", "TUTOR_CACHE_TTL": "", "TUTOR_FILES_API": "", "TUTOR_HOST": "",
    "TUTOR_PORT": "", "PORT": "", "TUTOR_IDLE_CLOSE_HOURS": "0", "TUTOR_ALLOWED_HOSTS": "", "TUTOR_OPEN_NETWORK": "",
    "TUTOR_LINK_SUBJECT": "", "TUTOR_SITE": "", "TUTOR_NOTIFY_URL": "",
    "K_SERVICE": "",
}
os.environ.update(BASE)
sys.path.insert(0, str(ROOT))

import uvicorn  # noqa: E402

from tutor import config  # noqa: E402
from tutor import log as L  # noqa: E402
from tutor import server  # noqa: E402


@contextlib.contextmanager
def given(**changes):
    """The app with these settings: they are read again, as when it starts. (A program of its own for every case took
    minutes on a busy computer. The two that matter, further down, are real starts.)"""
    os.environ.update(BASE | changes)
    try:
        yield importlib.reload(config)
    finally:
        os.environ.update(BASE)
        importlib.reload(config)


def settings(**changes) -> dict:
    """What the app makes of these settings."""
    with given(**changes) as c:
        return {"problems": c.PROBLEMS, "effort": c.EFFORT, "speed": c.SPEED, "max_tokens": c.MAX_TOKENS, "port": c.PORT,
                "host": c.HOST, "model": c.MODEL, "cache": c.CACHE_TTL, "files": c.FILES_API, "fallbacks": c.FALLBACKS,
                "compaction": c.COMPACTION}


# --- Settings ------------------------------------------------------------------------------------------------
s = settings()
assert s == {"problems": [], "effort": "medium", "speed": None, "max_tokens": 64000, "port": 8765, "host": "127.0.0.1",
             "model": "claude-opus-5-5", "cache": "1h", "files": False, "fallbacks": True, "compaction": True}, s
s = settings(TUTOR_EFFORT="High", TUTOR_SPEED="fast", TUTOR_MAX_TOKENS="32000", PORT="8080", TUTOR_CACHE_TTL="5m",
             TUTOR_FILES_API="on", TUTOR_FALLBACKS="0", TUTOR_COMPACTION="no")
assert s == {"problems": [], "effort": "high", "speed": "fast", "max_tokens": 32000, "port": 8080, "host": "127.0.0.1",
             "model": "claude-opus-5-5", "cache": "5m", "files": True, "fallbacks": False, "compaction": False}, s
assert not settings(TUTOR_FILES_API="off")["files"], "attachments stay out of Anthropic's file storage unless asked"
assert settings(TUTOR_PORT="9000", PORT="8080")["port"] == 9000, "the app's own setting wins over the host's"
assert settings(TUTOR_SPEED="standard")["speed"] is None and settings(TUTOR_FALLBACKS="default")["fallbacks"]

# A key that was piped somewhere ends in a line break; both services get it without.
with given(ANTHROPIC_API_KEY="made-up-key\r\n", ELEVENLABS_API_KEY="another\r\n") as c:
    assert os.environ["ANTHROPIC_API_KEY"] == "made-up-key" and c.ELEVENLABS_API_KEY == "another"

# A typo is named, with what would have been accepted; the app falls back to the default only to say so.
s = settings(TUTOR_EFFORT="hihg")
assert s["problems"] == ["TUTOR_EFFORT='hihg' isn't one of: low, medium, high, xhigh, max."] and s["effort"] == "medium", s
s = settings(TUTOR_SPEED="turbo", TUTOR_MAX_TOKENS="lots", PORT="http", TUTOR_CACHE_TTL="2h", TUTOR_FILES_API="maybe")
assert len(s["problems"]) == 5, s["problems"]
for name in ("TUTOR_SPEED='turbo'", "TUTOR_MAX_TOKENS='lots' must be a whole number", "PORT='http'", "TUTOR_CACHE_TTL='2h'",
             "TUTOR_FILES_API='maybe'"):
    assert any(p.startswith(name) for p in s["problems"]), (name, s["problems"])
assert settings(TUTOR_MAX_TOKENS="12")["problems"], "too small to hold a reply"
assert settings(TUTOR_PORT="70000")["problems"]

# The day planner's settings: an address that is one, and a subject to tell it of.
told = {"TUTOR_LINK_SUBJECT": "letters", "TUTOR_NOTIFY_URL": "https://planner.example/changed", "TUTOR_SITE": "https://tutor.example"}
assert not settings(**told)["problems"]
assert "begins with https://" in settings(**told | {"TUTOR_NOTIFY_URL": "planner.example"})["problems"][0]
assert "TUTOR_LINK_SUBJECT" in settings(**told | {"TUTOR_LINK_SUBJECT": ""})["problems"][0]


# --- The server refuses to start on a problem, and says why -------------------------------------------------
def start(**changes):
    """Start the server the way run.ps1 and the container do. It must stop by itself: nothing here listens."""
    return subprocess.run([sys.executable, "-B", "-m", "tutor.server"], cwd=ROOT, env={**os.environ, **BASE, **changes},
                          capture_output=True, text=True, timeout=240)


out = start(TUTOR_EFFORT="hihg")
assert out.returncode == 1, (out.returncode, out.stderr)
assert "TUTOR_EFFORT='hihg' isn't one of" in out.stderr and "can't start until this is fixed" in out.stderr, out.stderr
assert "Traceback" not in out.stderr and "open http://" not in out.stdout, (out.stdout, out.stderr)

# On Cloud Run the same lines are JSON, one event a line, with the severity Cloud Logging shows. Here, too, the data
# folder can't be written to: a path that runs through a file.
blocker = tmp / "a-file"
blocker.write_text("not a folder", encoding="utf-8")
unwritable = str(blocker / "data")
out = start(TUTOR_EFFORT="hihg", TUTOR_DATA_DIR=unwritable, K_SERVICE="voice-tutor")
lines = [json.loads(line) for line in out.stderr.splitlines() if line.startswith("{")]
assert out.returncode == 1 and [x["severity"] for x in lines] == ["ERROR"] * 2, out.stderr
assert "TUTOR_EFFORT" in lines[0]["message"] and "can't be written to" in lines[1]["message"], lines
assert "Traceback" not in out.stderr, out.stderr


# --- What starting up waits for -----------------------------------------------------------------------------
# The package for talking to Claude is most of what there is to load, and on the hosted site it kept the first page waiting
# for half a minute. The server starts and answers without it, loads it by itself, and goes on answering meanwhile.
LATE = """
import asyncio, sys, threading
from tutor import claude, server
assert "anthropic" not in sys.modules, "loaded with the server: something imports it at the top of a file"
assert claude.problem(OSError("x")).message and "anthropic" not in sys.modules, "an error of another kind doesn't need it"

real, threads, begun, go_on = claude.sdk, [], threading.Event(), threading.Event()
def slow():
    threads.append(threading.current_thread())
    begun.set()
    assert go_on.wait(60), 'the server did nothing else while this was loading'
    return real()
claude.sdk = slow

async def main():
    server.LOAD_CLAUDE_AFTER_S = 0
    async with server._lifespan(server.app):
        assert "anthropic" not in sys.modules
        while not begun.is_set():  # (it begins by itself, with nobody asking for it)
            await asyncio.sleep(0.01)
        assert threads[0] is not threading.main_thread(), "loaded where it holds up every request"
        go_on.set()  # the server is still at work, or this wouldn't be reached
        await claude.client()
        assert "anthropic" in sys.modules
    await claude.close_client()
asyncio.run(main())
print("late")
"""
out = subprocess.run([sys.executable, "-B", "-c", LATE], cwd=ROOT, env={**os.environ, **BASE}, capture_output=True, text=True,
                     timeout=240)
assert out.returncode == 0 and out.stdout.strip() == "late", (out.stdout, out.stderr)


# --- Listening beyond this computer -------------------------------------------------------------------------
def preflight(**changes) -> list[str]:
    """What the server's own check before listening says (nothing is started)."""
    with given(**changes):
        return server.preflight()


# The app has no login: open to the network, anyone who reaches it could read everything. Refused, with why.
for host in ("0.0.0.0", "::", "192.168.1.20", "my-laptop.local"):
    problems = preflight(TUTOR_HOST=host)
    assert len(problems) == 1 and problems[0].startswith(f"TUTOR_HOST={host!r} would let anyone"), (host, problems)
    assert "TUTOR_OPEN_NETWORK=yes" in problems[0], problems
for host in ("", "127.0.0.1", "localhost", "::1", "127.0.0.2"):
    assert preflight(TUTOR_HOST=host) == [], host
assert preflight(TUTOR_HOST="0.0.0.0", K_SERVICE="ai-tutor") == [], "on Cloud Run Google's sign-in stands in front"
assert preflight(TUTOR_HOST="0.0.0.0", TUTOR_OPEN_NETWORK="yes") == [], "opened to the network on purpose"
assert preflight(TUTOR_OPEN_NETWORK="maybe")[0].startswith("TUTOR_OPEN_NETWORK='maybe' isn't one of")
(problem,) = preflight(TUTOR_DATA_DIR=unwritable)
assert "can't be written to" in problem, problem

# --- What the log holds -------------------------------------------------------------------------------------
assert server.preflight() == [], server.preflight()
assert not list((tmp / "data").glob(".write-check-*")), "the check cleans up after itself"


def captured(formatter, emit) -> str:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(formatter)
    L.log.addHandler(handler)
    try:
        emit()
    finally:
        L.log.removeHandler(handler)
    return stream.getvalue()


def fail():
    try:
        {}["missing"]
    except KeyError:
        L.log.exception("Turn failed in session abc (KeyError)")


# An unexpected error is logged with where it happened: on Cloud Run as one entry, not one a line.
text = captured(L._CloudFormatter(), fail)
assert text.count("\n") == 1, text
entry = json.loads(text)
assert entry["severity"] == "ERROR" and entry["message"].startswith("Turn failed in session abc (KeyError)"), entry
assert "Traceback" in entry["message"] and "startup_test.py" in entry["message"], entry
plain = captured(logging.Formatter("%(asctime)s %(levelname)s %(message)s"), fail)
assert "ERROR Turn failed in session abc (KeyError)" in plain and "Traceback" in plain and 'in fail' in plain, plain

# So is one in a request that nothing in the app was ready for. The web server reports those, in a log of its own.
run, uvicorn.run = uvicorn.run, lambda app, **how: uvicorn.Config(app, **how)  # (which sets that log up)
os.environ["K_SERVICE"] = "voice-tutor"
for logger in (L.log, logging.getLogger("uvicorn")):  # as in a program that has only just begun
    logger.handlers.clear()
    logger.propagate = True
with contextlib.redirect_stderr(io.StringIO()) as said:
    server.main()
    try:
        {}["missing"]
    except KeyError:
        logging.getLogger("uvicorn.error").exception("Exception in ASGI application\n")
uvicorn.run = run
os.environ.update(BASE)
(line,) = said.getvalue().splitlines()
assert json.loads(line)["severity"] == "ERROR" and "KeyError: 'missing'" in json.loads(line)["message"], line

L.setup()
L.setup()
assert len(L.log.handlers) == 1 and not L.log.propagate, "setting up twice doesn't log everything twice"

print("Startup tests passed.")
