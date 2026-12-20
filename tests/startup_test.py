"""Offline checks for starting up (no API calls): mistyped settings and a data folder that can't be written
to stop the server before it starts, with the reason in plain words; and what the server writes to its log.

    .venv\\Scripts\\python tests\\startup_test.py
"""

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
    "K_SERVICE": "",
}


def settings(**changes) -> dict:
    """What the app makes of these settings, read in a fresh Python so each case starts clean."""
    code = ("import json; from tutor import config as c; print(json.dumps({'problems': c.PROBLEMS, 'effort': c.EFFORT, "
            "'speed': c.SPEED, 'max_tokens': c.MAX_TOKENS, 'port': c.PORT, 'host': c.HOST, 'model': c.MODEL, "
            "'cache': c.CACHE_TTL, 'files': c.FILES_API, 'fallbacks': c.FALLBACKS, 'compaction': c.COMPACTION}))")
    env = {**os.environ, **BASE, **changes}
    out = subprocess.run([sys.executable, "-B", "-c", code], cwd=ROOT, env=env, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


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


# --- The server refuses to start on a problem, and says why -------------------------------------------------
def start(**changes):
    """Start the server the way run.ps1 and the container do. It must stop by itself: nothing here listens."""
    env = {**os.environ, **BASE, **changes}
    return subprocess.run([sys.executable, "-B", "-m", "tutor.server"], cwd=ROOT, env=env, capture_output=True,
                          text=True, timeout=60)


out = start(TUTOR_EFFORT="hihg")
assert out.returncode == 1, (out.returncode, out.stderr)
assert "TUTOR_EFFORT='hihg' isn't one of" in out.stderr and "can't start until this is fixed" in out.stderr, out.stderr
assert "Traceback" not in out.stderr and "open http://" not in out.stdout, (out.stdout, out.stderr)

# A data folder that can't be written to: here, a path that runs through a file.
blocker = tmp / "a-file"
blocker.write_text("not a folder", encoding="utf-8")
out = start(TUTOR_DATA_DIR=str(blocker / "data"))
assert out.returncode == 1 and "can't be written to" in out.stderr and "Traceback" not in out.stderr, out.stderr

# On Cloud Run the same lines are JSON, one event a line, with the severity Cloud Logging shows.
out = start(TUTOR_EFFORT="hihg", K_SERVICE="voice-tutor")
lines = [json.loads(line) for line in out.stderr.splitlines() if line.startswith("{")]
assert out.returncode == 1 and lines and lines[0]["severity"] == "ERROR", out.stderr
assert "TUTOR_EFFORT" in lines[0]["message"], lines

# --- Listening beyond this computer -------------------------------------------------------------------------
def preflight(**changes) -> list[str]:
    """What the server's own check before listening says, in a fresh Python (nothing is started)."""
    code = "import json; from tutor import server; print(json.dumps(server.preflight()))"
    env = {**os.environ, **BASE, **changes}
    out = subprocess.run([sys.executable, "-B", "-c", code], cwd=ROOT, env=env, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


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
# Refused before it listens, like any other problem.
out = start(TUTOR_HOST="0.0.0.0")
assert out.returncode == 1 and "would let anyone" in out.stderr and "open http://" not in out.stdout, out.stderr

# --- What the log holds -------------------------------------------------------------------------------------
for key, value in BASE.items():
    os.environ[key] = value
sys.path.insert(0, str(ROOT))

from tutor import log as L  # noqa: E402
from tutor import server  # noqa: E402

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

L.setup()
L.setup()
assert len(L.log.handlers) == 1 and not L.log.propagate, "setting up twice doesn't log everything twice"

print("Startup tests passed.")
