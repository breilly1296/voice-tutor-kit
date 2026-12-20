"""API keys put in on the page (the Welcome screen, and Settings): tried first, saved to the settings file only if
they work, used from then on without a restart, and never sent back to the page.

Runs the server against a local stand-in for Claude and ElevenLabs (no real API calls), with a settings file in
a temporary folder: the real .env is neither read nor written.

    .venv\\Scripts\\python tests\\setup_test.py
"""

import asyncio
import os
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

PORT = 8793
FOLDER = Path(tempfile.mkdtemp())
ENV_FILE = FOLDER / "settings.env"
ENV_FILE.write_text("# my settings\nTUTOR_DAY_START_HOUR=5\n", encoding="utf-8")
os.environ.update(
    TUTOR_DATA_DIR=str(FOLDER / "data"),
    TUTOR_ENV_FILE=str(ENV_FILE),
    ANTHROPIC_BASE_URL=f"http://127.0.0.1:{PORT}",
    ELEVENLABS_BASE_URL=f"http://127.0.0.1:{PORT}",
)
for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ELEVENLABS_API_KEY"):  # a computer with no keys yet
    os.environ.pop(name, None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

GOOD, GOOD_2, NO_CREDIT_KEY, VOICE_GOOD = "sk-ant-good-key", "sk-ant-another-good-key", "sk-ant-no-credit", "xi-good-key"
seen: list[tuple[str, str]] = []  # (which service, the key it was called with)
mock = FastAPI()


def claude_error(status: int, kind: str, message: str) -> JSONResponse:
    return JSONResponse({"type": "error", "error": {"type": kind, "message": message}}, status_code=status)


@mock.get("/v1/models/{model}")
async def model(model: str, req: Request):
    # (The library sends a key in one header or the other, going by what kind of key it looks like.)
    key = req.headers.get("x-api-key") or req.headers.get("authorization", "").removeprefix("Bearer ")
    seen.append(("claude", key))
    if key == NO_CREDIT_KEY:
        return claude_error(400, "invalid_request_error", "Your credit balance is too low to access the Anthropic "
                            "API. Please go to Plans & Billing to upgrade or purchase credits.")
    if key not in (GOOD, GOOD_2):
        return claude_error(401, "authentication_error", "invalid x-api-key")
    return {"type": "model", "id": model, "display_name": "Claude", "created_at": "2026-01-01T00:00:00Z"}


@mock.get("/v2/voices")
async def voices(req: Request):
    key = req.headers.get("xi-api-key", "")
    seen.append(("voice", key))
    if key != VOICE_GOOD:
        return JSONResponse({"detail": {"status": "invalid_api_key", "message": "Invalid API key"}}, status_code=401)
    return {"voices": [{"voice_id": "voice_a", "name": "Alice", "labels": {}}], "has_more": False}


server = uvicorn.Server(uvicorn.Config(mock, host="127.0.0.1", port=PORT, log_level="warning"))
threading.Thread(target=server.run, daemon=True).start()
for _ in range(50):
    try:
        socket.create_connection(("127.0.0.1", PORT), timeout=0.2).close()
        break
    except OSError:
        time.sleep(0.1)

import anthropic  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from tutor import config  # noqa: E402
from tutor import server as web  # noqa: E402

assert config.ENV_FILE == ENV_FILE, "the settings file named by TUTOR_ENV_FILE is the one used"


def saved() -> dict[str, str]:
    """The settings file's lines that set something, as name -> value."""
    lines = [ln for ln in ENV_FILE.read_text(encoding="utf-8").splitlines() if ln and not ln.startswith("#")]
    assert len({ln.split("=", 1)[0] for ln in lines}) == len(lines), f"a setting is in the file twice: {lines}"
    return dict(ln.split("=", 1) for ln in lines)


headers = {"X-Requested-With": "XMLHttpRequest"}
with TestClient(web.app, base_url="http://127.0.0.1:8765", headers=headers) as c:
    # 1. A computer with no keys: the page is told so, and that they can be put in here.
    st = c.get("/api/setup").json()
    assert (st["editable"], st["claude_key"], st["voice_key"], st["provider"]) == (True, False, False, "claude"), st
    check = c.get("/api/check").json()
    assert not check["ok"] and check["setup"] and check["keys"] in ("missing", "rejected"), check
    assert "Settings (API keys)" in check["error"], check
    assert not c.get("/api/voice/status").json()["available"]

    # 2. Nothing pasted, and a request that didn't come from the app's own page.
    assert c.post("/api/setup", json={}).status_code == 400
    assert c.post("/api/setup", json={"anthropic_key": "   "}).status_code == 400
    elsewhere = TestClient(web.app, base_url="http://127.0.0.1:8765")
    assert elsewhere.post("/api/setup", json={"anthropic_key": GOOD}).status_code == 403
    assert saved() == {"TUTOR_DAY_START_HOUR": "5"} and not seen, (saved(), seen)
    seen.clear()

    # 3. A key Claude refuses, and things that aren't keys: said so, nothing saved, nothing in use.
    r = c.post("/api/setup", json={"anthropic_key": "sk-ant-mistyped"}).json()
    assert r["claude"]["ok"] is False and "didn't accept that key" in r["claude"]["error"], r
    assert r["claude_key"] is False and seen == [("claude", "sk-ant-mistyped")], (r, seen)
    for junk in ("two words", "short", "sk-ant-x\nTUTOR_HOST=0.0.0.0", 'sk-ant-"quoted"', "sk-ant-x#y"):
        r = c.post("/api/setup", json={"anthropic_key": junk, "elevenlabs_key": junk}).json()
        assert r["claude"] == {"ok": False, "error": web.NOT_A_KEY} and r["voice"] == {"ok": False, "error": web.NOT_A_KEY}, r
    assert len(seen) == 1, "something that isn't a key is not sent anywhere"
    assert saved() == {"TUTOR_DAY_START_HOUR": "5"} and "ANTHROPIC_API_KEY" not in os.environ

    # 4. A good Claude key beside a mistyped voice key: the good one is kept, the other is answered for.
    r = c.post("/api/setup", json={"anthropic_key": f"  {GOOD}\n", "elevenlabs_key": "xi-mistyped"})
    assert GOOD not in r.text and "xi-mistyped" not in r.text, "keys never come back to the page"
    r = r.json()
    assert r["claude"] == {"ok": True} and r["claude_key"] is True, r
    assert r["voice"]["ok"] is False and "didn't accept that key" in r["voice"]["error"] and r["voice_key"] is False, r
    assert saved() == {"TUTOR_DAY_START_HOUR": "5", "ANTHROPIC_API_KEY": GOOD}, saved()
    assert ENV_FILE.read_text(encoding="utf-8").startswith("# my settings\n"), "the file's other lines are left alone"
    # ...and it is in use at once, with no restart.
    seen.clear()
    assert c.get("/api/check").json()["ok"] is True and seen == [("claude", GOOD)], seen

    # 5. The voice key: tried, saved, and the voices are there without a restart.
    r = c.post("/api/setup", json={"elevenlabs_key": VOICE_GOOD}).json()
    assert r["voice"] == {"ok": True} and "claude" not in r and "ai" not in r, r
    assert (r["editable"], r["claude_key"], r["voice_key"], r["provider"]) == (True, True, True, "claude"), r
    assert saved() == {"TUTOR_DAY_START_HOUR": "5", "ANTHROPIC_API_KEY": GOOD, "ELEVENLABS_API_KEY": VOICE_GOOD}
    st = c.get("/api/voice/status").json()
    assert st["available"] and [v["name"] for v in st["voices"]] == ["Alice"], st

    # 6. Another key later (Settings): it takes the first one's place in the file, and a refused one changes nothing.
    assert c.post("/api/setup", json={"anthropic_key": GOOD_2}).json()["claude"] == {"ok": True}
    assert saved()["ANTHROPIC_API_KEY"] == GOOD_2
    seen.clear()
    assert c.get("/api/check").json()["ok"] is True and seen == [("claude", GOOD_2)], seen
    assert c.post("/api/setup", json={"anthropic_key": "sk-ant-mistyped"}).json()["claude"]["ok"] is False
    assert saved()["ANTHROPIC_API_KEY"] == GOOD_2 and c.get("/api/check").json()["ok"] is True

    # 7. A key that works but can't be saved (the file's place is taken by a folder): in use, with a warning.
    config.ENV_FILE = FOLDER / "data"
    (FOLDER / "data").mkdir(exist_ok=True)
    r = c.post("/api/setup", json={"anthropic_key": GOOD}).json()
    assert r["claude"]["ok"] is True and "couldn't be saved" in r["claude"]["warning"], r
    config.ENV_FILE = ENV_FILE
    seen.clear()
    assert c.get("/api/check").json()["ok"] is True and seen == [("claude", GOOD)], seen

    # 8. Hosted, or opened to the network: the keys aren't the page's to change.
    before = ENV_FILE.read_text(encoding="utf-8")
    for setting in ("HOSTED", "OPEN_NETWORK"):
        setattr(config, setting, True)
        assert c.get("/api/setup").json()["editable"] is False
        assert c.post("/api/setup", json={"anthropic_key": GOOD_2}).status_code == 403
        assert c.get("/api/check").json()["setup"] is False
        assert "Settings (API keys)" not in web._key_help(rejected=False) and ".env" in web._key_help(rejected=False)
        setattr(config, setting, False)
    assert ENV_FILE.read_text(encoding="utf-8") == before and os.environ["ANTHROPIC_API_KEY"] == GOOD


# 9. An account with no credit: said in words, with where to add some.
async def no_credit() -> str:
    trial = anthropic.AsyncAnthropic(api_key=NO_CREDIT_KEY, max_retries=0)
    try:
        await trial.models.retrieve("claude-opus-5-5")
    except anthropic.APIStatusError as e:
        return web._claude_problem(e)
    finally:
        await trial.close()
    return ""

said = asyncio.run(no_credit())
assert said == web.NO_CREDIT and "platform.claude.com/spending/billing" in said, said

print("setup_test: OK")
