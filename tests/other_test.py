"""The tutor on another provider in Claude's place (tutor/other.py): OpenAI, Gemini, Kimi, or anything else that
takes OpenAI-style "chat completions" requests.

Runs against a local stand-in for such a provider (no real API calls), with the settings file and the data in a
temporary folder. What is checked: the conversation as it is translated for the provider and the reply as it is
read back (words, tool calls, what the provider wants handed back), the provider put in on the page (tried,
saved, used at once, the key never sent back), a whole session over it, and what happens when it refuses.

    .venv\\Scripts\\python tests\\other_test.py
"""

import asyncio
import base64
import json
import os
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

PORT = 8795
FOLDER = Path(tempfile.mkdtemp())
ENV_FILE = FOLDER / "settings.env"
ENV_FILE.write_text("# my settings\n", encoding="utf-8")
os.environ.update(TUTOR_DATA_DIR=str(FOLDER / "data"), TUTOR_ENV_FILE=str(ENV_FILE),
                  ANTHROPIC_BASE_URL=f"http://127.0.0.1:{PORT}")
for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ELEVENLABS_API_KEY", "TUTOR_PROVIDER", "TUTOR_OTHER_API_KEY",
             "TUTOR_OTHER_BASE_URL", "TUTOR_OTHER_MODEL"):
    os.environ.pop(name, None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

BASE = f"http://localhost:{PORT}/v1"          # this computer: plain http is allowed
GOOD, NO_QUOTA, CLAUDE_GOOD = "sk-test-good-key", "sk-test-no-quota", "sk-ant-good-key"
seen: list[dict] = []     # every chat request: its body and the key it came with
looked: list[str] = []    # the keys the list of models was asked for with
script: list = []         # what the stand-in answers next: a list of chunks, or (status, error body)
mock = FastAPI()


def key_of(req: Request) -> str:
    return req.headers.get("authorization", "").removeprefix("Bearer ")


@mock.get("/v1/models")
async def models(req: Request):
    looked.append(key_of(req))
    if key_of(req) == NO_QUOTA:
        return JSONResponse({"error": {"message": "You exceeded your current quota.", "code": "insufficient_quota"}}, 429)
    if key_of(req) != GOOD:
        return JSONResponse({"error": {"message": "Incorrect API key provided.", "code": "invalid_api_key"}}, 401)
    return {"object": "list", "data": [{"id": "models/test-large"}, {"id": "test-small"}]}


@mock.get("/v1/models/{model}")  # Claude's own key check, for going back to Claude
async def claude_model(model: str, req: Request):
    key = req.headers.get("x-api-key") or key_of(req)
    if key != CLAUDE_GOOD:
        return JSONResponse({"type": "error", "error": {"type": "authentication_error", "message": "invalid x-api-key"}}, 401)
    return {"type": "model", "id": model, "display_name": "Claude", "created_at": "2026-01-01T00:00:00Z"}


@mock.get("/nolist/v1/models")  # a provider that keeps no list of models
async def no_models():
    return JSONResponse({"detail": "Not Found"}, 404)


@mock.post("/v1/chat/completions")
async def chat(req: Request):
    seen.append({"body": await req.json(), "key": key_of(req)})
    if not script:
        return JSONResponse({"error": {"message": "unscripted"}}, 400)
    step = script.pop(0)
    if isinstance(step, tuple):
        return JSONResponse(step[1], step[0])

    def lines():
        for chunk in step:
            yield f"data: {json.dumps(chunk)}\n\n"
        yield "data: [DONE]\n\n"
    return StreamingResponse(lines(), media_type="text/event-stream")


def piece(delta: dict, finish=None) -> dict:
    return {"id": "c1", "object": "chat.completion.chunk", "model": "test-large-2026",
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish}], "usage": None}


def used(sent: int, written: int, cached: int = 0) -> dict:
    return {"id": "c1", "object": "chat.completion.chunk", "model": "test-large-2026", "choices": [],
            "usage": {"prompt_tokens": sent, "completion_tokens": written, "total_tokens": sent + written,
                      "prompt_tokens_details": {"cached_tokens": cached}}}


def says(*words: str) -> list[dict]:
    return [piece({"role": "assistant", "content": ""}), *[piece({"content": w}) for w in words],
            piece({}, "stop"), used(1000, 20, 400)]


server = uvicorn.Server(uvicorn.Config(mock, host="127.0.0.1", port=PORT, log_level="warning"))
threading.Thread(target=server.run, daemon=True).start()
for _ in range(50):
    try:
        socket.create_connection(("127.0.0.1", PORT), timeout=0.2).close()
        break
    except OSError:
        time.sleep(0.1)

from fastapi.testclient import TestClient  # noqa: E402

from tutor import attachments, config, other, reader, session, store  # noqa: E402
from tutor import server as web  # noqa: E402

other.RETRIES = 0  # (a busy provider is tried again after a wait; not here)
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")


def saved() -> dict[str, str]:
    lines = [ln for ln in ENV_FILE.read_text(encoding="utf-8").splitlines() if ln and not ln.startswith("#")]
    return dict(ln.split("=", 1) for ln in lines)


def events(r) -> list[dict]:
    assert r.status_code == 200, r.text
    return [json.loads(ln[6:]) for ln in r.text.splitlines() if ln.startswith("data: ")]


def spoken(evs: list[dict]) -> str:
    return "".join(e["text"] for e in evs if e["type"] == "text")


# ---------------------------------------------------------------------------
# 1. The conversation, translated on its way out.
# ---------------------------------------------------------------------------

SIGNED = {"id": "weird id!", "type": "function", "function": {"name": "read_pages", "arguments": '{"page": 2}'},
          "extra_content": {"google": {"thought_signature": "SIG-A"}}}
history = [
    {"role": "user", "content": "[Session start.]"},
    # A reply written by Claude, as its library hands it over: thinking is Claude's own and stays behind.
    {"role": "assistant", "content": [
        {"type": "thinking", "thinking": "hm", "signature": "s"}, {"type": "text", "text": "Let me look."},
        {"type": "tool_use", "id": "toolu_1", "name": "search_materials", "input": {"query": "leases"}}]},
    {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_1", "content": "page 4: leases"}]},
    {"role": "assistant", "content": [{"type": "text", "text": "A lease is…"}], "other": {"content": "A lease is…", "reasoning_content": "old thoughts"}},
    {"role": "user", "content": "And a sublease?"},
    {"role": "system", "content": "Wrap up now."},
    # A reply from the provider itself, with what it wants handed back kept beside it.
    {"role": "assistant", "content": [{"type": "tool_use", "id": "call_ours", "name": "read_pages", "input": {"page": 2}}],
     "other": {"content": None, "tool_calls": [SIGNED], "reasoning_content": "new thoughts"}},
    {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "call_ours", "is_error": False,
         "content": [{"type": "text", "text": "page 2, as text"}, {"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": "AAAA"}}]},
        {"type": "text", "text": "Here is my working."},
        {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "QUJD"}}]},
]
chat_form = other.to_chat([{"type": "text", "text": "You are a tutor."}, {"type": "text", "text": "Today: leases."}], history)
assert [m["role"] for m in chat_form] == ["system", "user", "assistant", "tool", "assistant", "user", "assistant", "tool", "user"], \
    [m["role"] for m in chat_form]
assert chat_form[0]["content"] == "You are a tutor.\n\nToday: leases."
assert chat_form[2] == {"role": "assistant", "content": "Let me look.", "tool_calls": [
    {"id": "toolu_1", "type": "function", "function": {"name": "search_materials", "arguments": '{"query": "leases"}'}}]}
assert chat_form[3] == {"role": "tool", "tool_call_id": "toolu_1", "content": "page 4: leases"}
assert chat_form[4] == {"role": "assistant", "content": "A lease is…"}, "reasoning from an earlier turn isn't sent again"
# The learner's words and the app's note after them are one message (some providers refuse two in a row).
assert chat_form[5] == {"role": "user", "content": "And a sublease?\n\n[Instruction from the app, not said by the learner: Wrap up now.]"}
# The reply still being worked on goes back whole: the provider's own id, its signature, its reasoning.
assert chat_form[6] == {"role": "assistant", "content": None, "tool_calls": [SIGNED], "reasoning_content": "new thoughts"}
assert chat_form[7]["tool_call_id"] == "weird id!" and chat_form[7]["content"] == "page 2, as text\n" + other.NO_PDF
assert chat_form[8]["content"] == [{"type": "text", "text": "Here is my working."},
                                   {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}}]
assert other.has_images(chat_form)
without = other.to_chat("x", history, images=False)
assert without[8]["content"] == "Here is my working.\n\n" + other.NO_IMAGE and not other.has_images(without)
# A later turn: the signature on the tool call still goes back, the reasoning no longer does.
later = other.to_chat("x", history + [{"role": "assistant", "content": "Done."}, {"role": "user", "content": "Thanks"}])
assert later[6] == {"role": "assistant", "content": None, "tool_calls": [SIGNED]}, later[6]

tools_form = other.to_tools([{"name": "get_plan", "description": "The plan.", "input_schema": {"type": "object", "properties": {}},
                              "eager_input_streaming": True}])
assert tools_form == [{"type": "function", "function": {"name": "get_plan", "description": "The plan.",
                                                        "parameters": {"type": "object", "properties": {}}}}]

assert other.url_problem("https://api.example.com/v1") == "" and other.url_problem(BASE) == ""
assert "https://" in other.url_problem("http://api.example.com/v1")
assert other.url_problem("api.example.com") and other.url_problem("https://x.example/v1\nTUTOR_HOST=0.0.0.0")

headers = {"X-Requested-With": "XMLHttpRequest"}
with TestClient(web.app, base_url="http://127.0.0.1:8765", headers=headers) as c:
    # -----------------------------------------------------------------------
    # 2. The provider, put in on the page.
    # -----------------------------------------------------------------------
    st = c.get("/api/setup").json()
    assert st["provider"] == "claude" and st["provider_name"] == "Claude" and st["other_key"] is False, st
    assert [p["id"] for p in st["providers"]] == ["openai", "gemini", "kimi"] and all(p["model"] and p["keys_url"] for p in st["providers"])

    def put(**body) -> dict:
        r = c.post("/api/setup", json=body)
        assert r.status_code == 200, r.text
        assert GOOD not in r.text and NO_QUOTA not in r.text, "keys never come back to the page"
        return r.json()

    assert c.post("/api/setup", json={"provider": "someone"}).status_code == 400
    assert "web address" in put(provider="other", other_url="not an address", other_key=GOOD, other_model="m")["ai"]["error"]
    assert "https://" in put(provider="other", other_url="http://example.com/v1", other_key=GOOD, other_model="m")["ai"]["error"]
    assert "name of the model" in put(provider="other", other_url=BASE, other_key=GOOD, other_model="two words")["ai"]["error"]
    assert put(provider="other", other_url=BASE, other_key="a b", other_model="test-large")["ai"]["error"] == web.NOT_A_KEY
    assert not looked, "nothing is sent anywhere until what was typed makes sense"
    assert "Paste the key" in put(provider="other", other_url="https://example.invalid/v1", other_model="m")["ai"]["error"]
    r = put(provider="other", other_url=BASE, other_key="sk-test-mistyped", other_model="test-large")
    assert r["ai"]["ok"] is False and "didn't accept that key" in r["ai"]["error"] and r["provider"] == "claude", r
    assert "no credit or quota" in put(provider="other", other_url=BASE, other_key=NO_QUOTA, other_model="test-large")["ai"]["error"]
    # A model the account doesn't have: said so, with the ones it does.
    r = put(provider="other", other_url=BASE, other_key=GOOD, other_model="test-huge")
    assert r["ai"]["ok"] is False and "no model called test-huge" in r["ai"]["error"] and r["ai"]["models"] == ["test-large", "test-small"], r
    assert saved() == {} and config.PROVIDER == "claude" and not seen, "nothing refused is saved or used"

    r = put(provider="other", other_url=BASE + "/", other_key=f" {GOOD}\n", other_model="test-large")
    assert r["ai"]["ok"] is True and r["provider"] == "other" and r["provider_name"] == "localhost", r
    assert r["other_key"] is True and r["other_url"] == BASE and r["other_model"] == "test-large", r
    assert saved() == {"TUTOR_PROVIDER": "other", "TUTOR_OTHER_BASE_URL": BASE, "TUTOR_OTHER_API_KEY": GOOD,
                       "TUTOR_OTHER_MODEL": "test-large"}, saved()
    check = c.get("/api/check").json()
    assert check["ok"] is True and check["model"] == "test-large" and check["provider_name"] == "localhost", check
    # Changing only the model later: the key that is saved is the one used.
    looked.clear()
    r = put(provider="other", other_url=BASE, other_model="test-small")
    assert r["ai"]["ok"] is True and looked == [GOOD] and saved()["TUTOR_OTHER_MODEL"] == "test-small", (r, looked)
    put(provider="other", other_url=BASE, other_model="test-large")
    # A provider with no list of models is taken at its word (the first reply will tell), and a model server on
    # this computer needs no key.
    r = put(provider="other", other_url=f"http://localhost:{PORT}/nolist/v1", other_model="anything")
    assert r["ai"] == {"ok": True} and r["other_key"] is False and saved()["TUTOR_OTHER_API_KEY"] == "", r
    assert c.get("/api/check").json()["ok"] is True
    r = put(provider="other", other_url=BASE, other_model="test-large")
    assert "didn't accept that key" in r["ai"]["error"], "a key saved for one address isn't sent to another"
    assert put(provider="other", other_url=BASE, other_key=GOOD, other_model="test-large")["ai"]["ok"] is True

    # -----------------------------------------------------------------------
    # 3. A session over it.
    # -----------------------------------------------------------------------
    sub = c.post("/api/subjects", json={"name": "Leases", "description": "Chapter 4"}).json()["id"]
    c.post(f"/api/subjects/{sub}/materials", files={"files": ("notes.txt", b"A lease conveys the right to use an asset.", "text/plain")})
    for _ in range(100):
        if c.get(f"/api/subjects/{sub}").json()["materials"]:
            break
        time.sleep(0.05)
    sid = c.post("/api/sessions", json={"subject_id": sub}).json()["session_id"]

    # The model thinks, searches the materials (the call arriving in pieces, with a signature), then speaks.
    script[:] = [
        [piece({"role": "assistant", "content": None, "reasoning_content": "They are "}),
         piece({"reasoning_content": "starting."}),
         piece({"tool_calls": [{"index": 0, "id": "call:1/x", "type": "function", "function": {"name": "search_materials", "arguments": ""},
                                "extra_content": {"google": {"thought_signature": "SIG-1"}}}]}),
         piece({"tool_calls": [{"index": 0, "function": {"arguments": '{"query": '}}]}),
         piece({"tool_calls": [{"index": 0, "function": {"arguments": '"lease"}'}}]}),
         piece({}, "tool_calls"), used(900, 30)],
        says("Hello. ", "Let's start with leases."),
    ]
    evs = events(c.post(f"/api/sessions/{sid}/turn", json={"kind": "start"}))
    assert spoken(evs) == "Hello. Let's start with leases." and not [e for e in evs if e["type"] == "error"], evs
    assert any(e["type"] == "status" for e in evs), "the page is told a tool is being used"
    first, second = seen[0], seen[1]
    assert first["key"] == GOOD and first["body"]["model"] == "test-large" and first["body"]["stream"] is True
    assert first["body"]["stream_options"] == {"include_usage": True} and "max_tokens" not in first["body"]
    for claude_only in ("thinking", "cache_control", "output_config", "context_management", "betas", "fallbacks", "system"):
        assert claude_only not in first["body"], claude_only
    names = [t["function"]["name"] for t in first["body"]["tools"]]
    assert "search_materials" in names and "keep_listening" in names and "view_page" not in names, names
    system = first["body"]["messages"][0]
    assert system["role"] == "system" and "search_materials" in system["content"] and "view_page" not in system["content"]
    assert "A page that holds a table arrives with its columns spaced as printed.\n" in system["content"], "only those words went"
    # The second request: the reply so far goes back as it came, and the tool's result answers the provider's id.
    back = second["body"]["messages"]
    assert back[-2] == {"role": "assistant", "content": None, "reasoning_content": "They are starting.", "tool_calls": [
        {"id": "call:1/x", "type": "function", "function": {"name": "search_materials", "arguments": '{"query": "lease"}'},
         "extra_content": {"google": {"thought_signature": "SIG-1"}}}]}, back[-2]
    assert back[-1]["role"] == "tool" and back[-1]["tool_call_id"] == "call:1/x" and "right to use" in back[-1]["content"], back[-1]
    s = web.sessions[sid]
    kept = s.messages[1]
    assert kept["content"][0]["type"] == "tool_use" and kept["content"][0]["id"] != "call:1/x", "the history's own id suits Claude too"
    assert kept["content"][0]["input"] == {"query": "lease"} and kept["other"]["tool_calls"][0]["id"] == "call:1/x"
    # Tokens are counted (the cached ones apart); there is no price for this model, so no dollar figure.
    u = [e for e in evs if e["type"] == "usage"][-1]
    assert (u["input"], u["output"], u["cache_read"], u["cost"]) == (900 + 600, 50, 400, 0.0) and u["unpriced"] == 1950, u
    log = (store.subject_dir(sub) / "sessions" / f"{sid}.jsonl").read_text(encoding="utf-8")
    assert '"model": "test-large"' in log.splitlines()[0], log.splitlines()[0]

    # Thinking aloud: the model stays quiet (a call sent whole, with no id and no place, as some providers do),
    # and the learner's next words go back after the call's result.
    script[:] = [[piece({"role": "assistant", "tool_calls": [{"function": {"name": "keep_listening", "arguments": "{}"}}]}),
                  piece({}, "stop"), used(1100, 5)],
                 says("Right: the lessee records both.")]
    evs = events(c.post(f"/api/sessions/{sid}/turn", json={"kind": "message", "text": "So the lessee records"}))
    assert [e["type"] for e in evs if e["type"] in ("text", "listening")] == ["listening"], evs
    evs = events(c.post(f"/api/sessions/{sid}/turn", json={"kind": "message", "text": "an asset and a liability?"}))
    assert spoken(evs) == "Right: the lessee records both."
    back = seen[-1]["body"]["messages"]
    assert [m["role"] for m in back[-4:]] == ["user", "assistant", "tool", "user"], [m["role"] for m in back]
    assert back[-3]["tool_calls"][0]["id"] == back[-2]["tool_call_id"] and back[-2]["content"] == "Listening."
    assert back[-1]["content"] == "an asset and a liability?"
    # By now the first turn's reasoning is history: it isn't sent again, but its tool call's signature is.
    early = next(m for m in back if m.get("tool_calls") and m["tool_calls"][0]["function"]["name"] == "search_materials")
    assert "reasoning_content" not in early and early["tool_calls"][0]["extra_content"] == {"google": {"thought_signature": "SIG-1"}}

    # Arguments that aren't JSON: the tool says what it needs, and the model gets to try again.
    script[:] = [[piece({"tool_calls": [{"index": 0, "id": "call_2", "function": {"name": "search_materials", "arguments": "{oops"}}]}),
                  piece({}, "tool_calls"), used(1200, 5)],
                 says("Let me try that again.")]
    evs = events(c.post(f"/api/sessions/{sid}/turn", json={"kind": "message", "text": "Find the definition."}))
    assert spoken(evs) == "Let me try that again." and seen[-1]["body"]["messages"][-1]["role"] == "tool"

    # -----------------------------------------------------------------------
    # 4. When the provider refuses.
    # -----------------------------------------------------------------------
    def refused(status: int, message: str) -> dict:
        script[:] = [(status, {"error": {"message": message}})]
        evs = events(c.post(f"/api/sessions/{sid}/turn", json={"kind": "retry" if refused.again else "message", "text": "Go on."}))
        refused.again = True
        assert spoken(evs) == "", evs
        return next(e for e in evs if e["type"] == "error")
    refused.again = False

    e = refused(401, "Incorrect API key provided.")
    assert "localhost didn't accept the API key" in e["message"] and "Settings (API keys)" in e["message"] and e["retry"] is False, e
    e = refused(429, "You exceeded your current quota, please check your plan and billing details.")
    assert "no credit or quota left" in e["message"], e
    assert "busy or had a hiccup" in refused(503, "overloaded")["message"]
    assert "busy or had a hiccup" in refused(429, "Rate limit reached.")["message"]
    e = refused(400, "This model's maximum context length is 128000 tokens.")
    assert "End it and start a new one" in e["message"], e
    assert "error 400" in refused(400, "Unknown parameter.")["message"]
    script[:] = [says("Here we go.")]  # ...and the turn that kept failing goes through when asked again
    assert spoken(events(c.post(f"/api/sessions/{sid}/turn", json={"kind": "retry"}))) == "Here we go."

    # A picture, to a model that can't take pictures: left out from then on, instead of every turn failing.
    meta = attachments.save(sub, sid, "working.png", PNG, "image/png")
    script[:] = [(400, {"error": {"message": "This model does not support image input."}}), says("I can't see pictures, but tell me.")]
    start = len(seen)
    evs = events(c.post(f"/api/sessions/{sid}/turn", json={"kind": "message", "text": "Look at this.", "files": [meta["id"]]}))
    assert spoken(evs) == "I can't see pictures, but tell me." and not [e for e in evs if e["type"] == "error"], evs
    with_picture, text_only = seen[start]["body"]["messages"][-1], seen[start + 1]["body"]["messages"][-1]
    assert any(p["type"] == "image_url" for p in with_picture["content"]), with_picture
    assert isinstance(text_only["content"], str) and other.NO_IMAGE in text_only["content"] and "Look at this." in text_only["content"]
    assert s.no_images is True

    # -----------------------------------------------------------------------
    # 5. What is asked outside a session.
    # -----------------------------------------------------------------------
    course = {"provider": "", "units": [{"code": "U1", "title": "Leases", "modules": [
        {"code": "U1-M1", "title": "Lessee accounting", "videos": 3, "video_min": 48, "mcqs": 0, "tbss": 0}]}]}
    script[:] = [says("Here is the map:\n```json\n", json.dumps(course), "\n```")]
    r = c.post(f"/api/subjects/{sub}/course/draft", json={"source": "Unit 1 Leases: Lessee accounting (3 videos, 48 min)"})
    assert r.status_code == 200 and json.loads(r.json()["text"])["units"][0]["modules"][0]["video_min"] == 48, r.text
    asked = seen[-1]["body"]
    assert "tools" not in asked and "JSON Schema" in asked["messages"][0]["content"] and "<source>" in asked["messages"][1]["content"]
    script[:] = [(401, {"error": {"message": "Incorrect API key provided."}})]
    r = c.post(f"/api/subjects/{sub}/course/draft", json={"source": "Unit 1"})
    assert r.status_code == 502 and "didn't accept the API key" in r.json()["detail"], r.text
    # A scanned PDF is Claude's to read.
    try:
        asyncio.run(reader.read_scan(sub, FOLDER / "scan.pdf", "scan.pdf", 3))
        raise AssertionError("reading a scan on another provider should be refused")
    except reader.ReaderError as e:
        assert str(e) == reader.ONLY_CLAUDE

    # -----------------------------------------------------------------------
    # 6. Back to Claude.
    # -----------------------------------------------------------------------
    r = put(provider="claude")
    assert r["claude"] == {"ok": False, "error": "Paste your Claude key first."} and r["provider"] == "other", r
    r = put(provider="claude", anthropic_key="sk-ant-mistyped")
    assert r["claude"]["ok"] is False and r["provider"] == "other" and config.PROVIDER == "other", r
    r = put(provider="claude", anthropic_key=CLAUDE_GOOD)
    assert r["claude"] == {"ok": True} and r["provider"] == "claude" and r["provider_name"] == "Claude" and r["other_key"] is False, r
    assert saved()["TUTOR_PROVIDER"] == "claude" and saved()["ANTHROPIC_API_KEY"] == CLAUDE_GOOD, saved()
    assert saved()["TUTOR_OTHER_API_KEY"] == GOOD, "the other provider's key stays in the file, for changing back"
    assert c.get("/api/check").json()["provider"] == "claude"
    # The open session goes on with Claude: what the other provider wanted kept is left out of what Claude is sent.
    sent = {}

    class FakeMessages:
        def stream(self, **kw):
            sent.update(kw)
            return "a stream"
    session.client = lambda: type("C", (), {"beta": type("B", (), {"messages": FakeMessages()})()})()
    assert s._open(s.messages, {"model": "claude-opus-5-5"}) == "a stream"
    assert any("other" in m for m in s.messages) and not any("other" in m for m in sent["messages"])
    assert sent["model"] == "claude-opus-5-5" and len(sent["messages"]) == len(s.messages)
    # ...and a provider the app knows by name needs no address, and starts on that provider's own model.
    other.PRESETS["kimi"]["base_url"] = BASE  # (the stand-in, not Kimi itself: no real calls here)
    r = put(provider="kimi", other_key=GOOD)
    assert r["ai"]["ok"] is False and "Kimi has no model called kimi-k3.1-pro" in r["ai"]["error"] and r["provider"] == "claude", r
    r = put(provider="kimi", other_key=GOOD, other_model="test-small")
    assert r["ai"]["ok"] is True and r["provider"] == "kimi" and r["provider_name"] == "Kimi" and r["other_url"] == "", r
    assert saved()["TUTOR_PROVIDER"] == "kimi" and saved()["TUTOR_OTHER_BASE_URL"] == "" and saved()["TUTOR_OTHER_MODEL"] == "test-small"
    assert other.base_url() == BASE and other.model() == "test-small"

print("other_test: all checks passed")
