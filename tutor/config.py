"""Settings, read from the environment (and an optional .env file in the project root)."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")
# A key that was piped into a file or a secret store ends in a line break, and no request goes out with one. (The Claude
# library reads it from here by itself.)
if key := os.environ.get("ANTHROPIC_API_KEY"):
    os.environ["ANTHROPIC_API_KEY"] = key.strip()

DATA_DIR = Path(os.environ.get("TUTOR_DATA_DIR", "").strip() or ROOT / "data").resolve()
WEB_DIR = ROOT / "web"

# Settings that can't be used, in plain words. The server refuses to start while there are any (see
# server.main), so a typo shows up when the app starts instead of as a failed first turn.
PROBLEMS: list[str] = []


def _choice(name: str, default: str, allowed: tuple[str, ...]) -> str:
    value = os.environ.get(name, "").strip().lower() or default
    if value not in allowed:
        PROBLEMS.append(f"{name}={os.environ.get(name, '').strip()!r} isn't one of: {', '.join(a for a in allowed if a)}.")
        return default
    return value


def _whole(name: str, default: int, low: int, high: int) -> int:
    raw = os.environ.get(name, "").strip()
    try:
        value = int(raw) if raw else default
    except ValueError:
        value = None
    if value is None or not low <= value <= high:
        PROBLEMS.append(f"{name}={raw!r} must be a whole number from {low} to {high}.")
        return default
    return value


_ON, _OFF = ("on", "1", "true", "yes", "default"), ("off", "0", "false", "no")


def _switch(name: str, default: str = "on") -> bool:
    """A feature that is on unless the setting turns it off (or, with default="off", off unless turned on)."""
    return _choice(name, default, _ON + _OFF) in _ON


MODEL = os.environ.get("TUTOR_MODEL", "").strip() or "claude-opus-5-5"
# The model that reads the pages of a scanned PDF into text, when you ask for that on the Materials tab.
# A scanned book is hundreds of pages, so this is where a cheaper model saves the most. Empty: the tutor's.
READER_MODEL = os.environ.get("TUTOR_READER_MODEL", "").strip() or MODEL
# Thinking depth. "low" answers faster in conversation; "medium" is the model's default
# and checks the learner's work more carefully.
EFFORT = _choice("TUTOR_EFFORT", "medium", ("low", "medium", "high", "xhigh", "max"))
# "fast" runs Claude Opus 5.5 up to 2.5x faster at twice the token price.
SPEED = "fast" if _choice("TUTOR_SPEED", "standard", ("standard", "fast")) == "fast" else None
# The most one reply may run to. The top of the range is deliberately loose: each model has its own limit,
# and the API names it if this goes over.
MAX_TOKENS = _whole("TUTOR_MAX_TOKENS", 64000, 1024, 1_000_000)
# "default": if a safety classifier declines a turn, the API retries it on a fallback model.
FALLBACKS = _switch("TUTOR_FALLBACKS")
# Summarize older context server-side when a long session gets very large.
COMPACTION = _switch("TUTOR_COMPACTION")
# The tutor's reasoning from its earlier replies. "drop" (the default) leaves it out of each new request: the
# conversation itself, boards and tool calls included, is all still sent, and the reply being worked on keeps its
# own. That reasoning is over a third of what a long session sends Claude on every reply, so dropping it cuts
# the session's cost by about a quarter. "keep" sends all of it back, as the model does by default.
EARLIER_THINKING = _choice("TUTOR_EARLIER_THINKING", "drop", ("drop", "keep"))
# How long Claude keeps the conversation cached between replies: "1h" or "5m". Coming back after the cache
# has lapsed means paying to cache the whole conversation again (and a slower first reply). "1h" costs more
# per new token cached (2x the input price instead of 1.25x) and survives a stretch of work away from the
# tutor; "5m" is cheaper when you never pause for more than five minutes.
CACHE_TTL = _choice("TUTOR_CACHE_TTL", "1h", ("1h", "5m"))
# "on": attached images and PDFs are uploaded to Claude's file storage once and referred to in each request,
# instead of travelling inside every request, and deleted from that storage when the session ends (or after 30
# days, if it never does). Off by default, so that nothing you attach is kept on Anthropic's side between
# requests: the Files API is outside zero data retention. Each request then carries them inline (cached).
FILES_API = _switch("TUTOR_FILES_API", "off")

# Only for an API key scoped to the whole organization (rather than one workspace):
# every request must then name the workspace to bill, e.g. wrkspc_01AbC...
WORKSPACE_ID = os.environ.get("ANTHROPIC_WORKSPACE_ID", "").strip() or None

# The tutor's voice: ElevenLabs text-to-speech. Without a key the tutor's replies are shown but not spoken.
ELEVENLABS_API_KEY = os.environ.get("ELEVENLABS_API_KEY", "").strip() or None
# eleven_v4_turbo: v4's voice tuned for conversation, at half v4's price; eleven_v4 for the most expressive delivery.
ELEVENLABS_MODEL = os.environ.get("ELEVENLABS_MODEL", "").strip() or "eleven_v4_turbo"
# The voice used until one is picked in Settings: a voice ID from your ElevenLabs voices (empty: the first one).
ELEVENLABS_VOICE = os.environ.get("ELEVENLABS_VOICE", "").strip() or None
ELEVENLABS_BASE_URL = os.environ.get("ELEVENLABS_BASE_URL", "").strip().rstrip("/") or "https://api.elevenlabs.io"

HOST = os.environ.get("TUTOR_HOST", "").strip() or "127.0.0.1"
# The app has no login of its own, so it refuses to listen beyond this computer except on Cloud Run (where
# Google's sign-in stands in front of it) or when this says it is meant (see server.preflight).
OPEN_NETWORK = _switch("TUTOR_OPEN_NETWORK", "off")
# Hosts such as Cloud Run say which port to listen on in PORT.
PORT = _whole("TUTOR_PORT" if os.environ.get("TUTOR_PORT", "").strip() else "PORT", 8765, 1, 65535)


def _number(name: str, default: float, low: float, high: float, whole: bool = False) -> float:
    raw = os.environ.get(name, "").strip()
    try:
        value = float(raw) if raw else default
    except ValueError:
        value = None
    if value is None or not low <= value <= high or (whole and not float(value).is_integer()):
        PROBLEMS.append(f"{name}={raw!r} must be a {'whole ' if whole else ''}number from {low:g} to {high:g}.")
        return default
    return value


# The hour a new study day starts. Studying past midnight still counts for the day you started (default 4 a.m.).
DAY_START_HOUR = int(_number("TUTOR_DAY_START_HOUR", 4, 0, 12, whole=True))
# A session nobody has touched for this many hours is closed and its summary saved (0 = never).
IDLE_CLOSE_HOURS = _number("TUTOR_IDLE_CLOSE_HOURS", 6, 0, 168)
# Extra host names the app may be reached under, comma-separated (e.g. a name on your home network).
# Reached under any other name while it listens only on this computer, the app refuses the request.
ALLOWED_HOSTS = [h.strip().lower() for h in os.environ.get("TUTOR_ALLOWED_HOSTS", "").split(",") if h.strip()]


def _address(name: str) -> str | None:
    value = os.environ.get(name, "").strip()
    if value and not value.startswith(("https://", "http://127.0.0.1:")):
        PROBLEMS.append(f"{name}={value!r} must be an address that begins with https://.")
        return None
    return value or None


# What a day planner may read (see link.py), and is told of when it changes (see notice.py). All unset: nothing and nobody.
# The subject it follows, by its id (the name of its folder), e.g. organic-chemistry.
LINK_SUBJECT = os.environ.get("TUTOR_LINK_SUBJECT", "").strip() or None
# This app's own address, for the links in what the planner reads.
SITE = _address("TUTOR_SITE")
# Where the planner takes a notice that something changed.
NOTIFY_URL = _address("TUTOR_NOTIFY_URL")
if NOTIFY_URL and not LINK_SUBJECT:
    PROBLEMS.append("TUTOR_NOTIFY_URL is set, but not TUTOR_LINK_SUBJECT: which subject is it to be told of?")
