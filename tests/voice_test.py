"""Offline checks of the ElevenLabs voice: what is sent, the streamed audio handed on, the voice list, errors and
fallbacks, and the server's voice routes (no real API calls).

    .venv\\Scripts\\python tests\\voice_test.py
"""

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

os.environ.update(
    TUTOR_DATA_DIR=tempfile.mkdtemp(),
    ANTHROPIC_API_KEY="test-key",
    ELEVENLABS_API_KEY="xi-test-key",
    ELEVENLABS_MODEL="eleven_v4_turbo",
    ELEVENLABS_VOICE="voice_b",
)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx2  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from tutor import voice  # noqa: E402
from tutor import server as web  # noqa: E402

calls: list[dict] = []
script: list[tuple[int, object]] = []
closed: list[bool] = []

PIECES = [b"\x01\x00\x02\x00" * 50, b"\x03\x00" * 70, b"\x04\x00\x05\x00"]
VOICES = {"voices": [
    {"voice_id": "voice_b", "name": "Brian", "labels": {"accent": "american", "gender": "male", "age": "middle_aged",
                                                         "use_case": "social_media"}},
    {"voice_id": "voice_a", "name": "alice", "description": "Clear and engaging", "labels": {}},
    {"voice_id": "bad id/../x", "name": "Broken"},
], "has_more": False}


class Body(httpx2.AsyncByteStream):
    def __init__(self, data: bytes, breaks: Exception | None = None):
        self.data, self.breaks = data, breaks

    async def __aiter__(self):
        for i in range(0, len(self.data), 97):  # in uneven pieces, as a network delivers them
            yield self.data[i:i + 97]
        if self.breaks:
            raise self.breaks

    async def aclose(self):
        closed.append(True)


def handler(request: httpx2.Request) -> httpx2.Response:
    calls.append({"method": request.method, "path": request.url.path, "params": dict(request.url.params),
                  "key": request.headers.get("xi-api-key"),
                  "body": json.loads(request.content) if request.content else {}})
    status, payload = script.pop(0)
    if isinstance(payload, Exception):
        raise payload
    if isinstance(payload, str):
        return httpx2.Response(status, text=payload)
    if isinstance(payload, (bytes, Body)):
        body = Body(payload) if isinstance(payload, bytes) else payload
        return httpx2.Response(status, headers={"content-type": "audio/pcm"}, stream=body)
    headers = {"retry-after": "7"} if status == 429 else {}
    return httpx2.Response(status, json=payload, headers=headers)


def reset(*responses):
    global_reset()
    script[:] = list(responses)


def global_reset():
    calls.clear()
    closed.clear()
    voice._client = httpx2.AsyncClient(base_url="https://api.test", headers={"xi-api-key": "xi-test-key"},
                                        transport=httpx2.MockTransport(handler))
    voice._voices = (0.0, [])
    voice._chosen, voice._settings = voice._Refusals(), voice._Refusals()
    voice._minimal_until = 0.0


async def speak(text="Hello.", voice_id="voice_a", speed=1.0, previous=""):
    rate, audio = await voice.stream(text, voice_id, speed, previous)
    return rate, [piece async for piece in audio]


async def expect_error(status: int, phrase: str, *responses, voice_id: str = "voice_a") -> voice.VoiceError:
    reset(*responses)
    try:
        await voice.stream("Hello.", voice_id)
    except voice.VoiceError as e:
        assert e.status == status and phrase in e.message, (e.status, e.message)
        return e
    raise AssertionError(f"expected VoiceError {status}")


def detail(status: str, message: str) -> dict:
    return {"detail": {"status": status, "message": message}}


async def main():
    # 1. A sentence: raw samples asked for, the key in its header, and the audio handed on as it came.
    reset((200, b"".join(PIECES)))
    rate, pieces = await speak("Let's start with 12 depreciation.", previous="Welcome back.")
    assert rate == 24000 and b"".join(pieces) == b"".join(PIECES), (rate, len(pieces))
    assert closed, "the connection to ElevenLabs was let go"
    c = calls[0]
    assert c["method"] == "POST" and c["path"] == "/v1/text-to-speech/voice_a/stream", c
    assert c["params"] == {"output_format": "pcm_24000"} and c["key"] == "xi-test-key"
    b = c["body"]
    assert b["text"] == "Let's start with 12 depreciation." and b["model_id"] == "eleven_v4_turbo"
    assert b["voice_settings"] == {"speed": 1.0} and b["previous_text"] == "Welcome back."
    assert b["apply_text_normalization"] == "on"

    # 2. The speed stays in ElevenLabs' range; only the end of a long lead-in is sent.
    reset((200, PIECES[0]), (200, PIECES[0]))
    await speak(speed=0.2, previous="x" * 1000)
    await speak(speed=3.0)
    assert calls[0]["body"]["voice_settings"]["speed"] == voice.MIN_SPEED
    assert len(calls[0]["body"]["previous_text"]) == voice.PREVIOUS_CHARS
    assert calls[1]["body"]["voice_settings"]["speed"] == voice.MAX_SPEED and "previous_text" not in calls[1]["body"]

    # 3. Errors, each said plainly, before any audio.
    await expect_error(401, "rejected the API key", (401, detail("invalid_api_key", "Invalid API key")))
    e = await expect_error(402, "credits have run out", (401, detail("quota_exceeded", "This request exceeds your quota")))
    assert e.code == "quota_exceeded"
    await expect_error(402, "credits have run out", (402, detail("payment_required", "Pay up")))
    await expect_error(403, "Text to Speech", (401, detail("missing_permissions", "The API key is missing the permission")))
    await expect_error(404, "wasn't found", (404, detail("voice_not_found", "A voice with that ID does not exist")))
    e = await expect_error(429, "busy", (429, detail("too_many_concurrent_requests", "Too many")))
    assert e.retry_after == 7
    await expect_error(503, "had a problem", (503, {"detail": "down"}))
    await expect_error(502, "no audio", (200, b""))
    assert closed
    # A voice ID that couldn't be one is refused without a request.
    await expect_error(404, "wasn't found", voice_id="../v1/user")
    assert not calls

    # 4. A model the plan can't use: the next attempt, and the rest, use the fallback. Later the chosen one is tried again.
    chosen, fallback, fine = "eleven_v4_turbo", "eleven_flash_v2_5", (200, PIECES[0])
    denied = (403, detail("model_access_denied", "Your plan doesn't include model eleven_v4_turbo"))

    def models():
        used = [x["body"]["model_id"] for x in calls]
        calls.clear()
        return used

    reset(denied, fine, fine, denied, fine, fine)
    await speak()
    await speak()
    assert models() == [chosen, fallback, fallback] and voice.model() == fallback
    voice._chosen.until = 0  # some minutes later
    assert voice.model() == chosen
    await speak()
    await speak()
    assert models() == [chosen, fallback, fallback] and voice.model() == fallback
    # One odd sentence is another matter: the fallback speaks that one, and the voice stays as it was for the rest.
    odd = (400, detail("invalid_text", "This text can't be voiced by the selected model."))
    reset(odd, fine, fine, odd, fine, odd, fine, fine)
    for _ in range(5):
        await speak()
    assert models() == [chosen, fallback, chosen, chosen, fallback, chosen, fallback, chosen] and voice.model() == chosen
    # Several in a row, and it isn't the sentences. (After that, one more is enough.)
    reset(odd, fine, odd, fine, odd, fine, fine, odd, fine, fine, fine, odd, fine, fine)
    for _ in range(4):
        await speak()
    assert models() == [chosen, fallback] * 3 + [fallback] and voice.model() == fallback
    voice._chosen.until = 0
    await speak()
    await speak()
    assert models() == [chosen, fallback, fallback]
    voice._chosen.until = 0
    await speak()  # this time the chosen model takes it: all is as at the beginning
    await speak()
    await speak()
    assert models() == [chosen, chosen, fallback, chosen] and voice.model() == chosen
    # A sentence neither model can speak says nothing about the model.
    for _ in range(4):
        await expect_error(400, "couldn't voice that sentence", odd, odd)
        assert models() == [chosen, fallback] and voice.model() == chosen and not script

    # 5. Optional settings refused: the sentence is spoken without them; for the others they count until it goes on.
    plain = {"text": "Hello.", "model_id": chosen}
    no_settings = (422, {"detail": [{"msg": "previous_text not allowed for this model"}]})
    reset(no_settings, fine, fine, no_settings, fine, no_settings, fine, no_settings, fine, fine)
    for _ in range(6):
        await speak(previous="Before.")
    assert [x["body"] == plain for x in calls] == [False, True, False, False, True, False, True, False, True, True]
    assert {x["body"]["model_id"] for x in calls} == {chosen}, "the model isn't what was refused"
    reset(no_settings, odd, fine)  # both, one after the other
    await speak(previous="Before.")
    assert calls[2]["body"] == {**plain, "model_id": fallback}

    # 5a. The connection kept from the sentence before has been closed since: asked again at once, but only once, and
    # not after waiting in vain.
    dropped = (0, httpx2.RemoteProtocolError("Server disconnected without sending a response."))
    reset(dropped, fine)
    assert b"".join((await speak())[1]) == PIECES[0] and len(calls) == 2
    for failures, asked in (([dropped, dropped], 2), ([(0, httpx2.ReadTimeout("silence"))], 1)):
        reset(*failures)
        try:
            await speak()
            raise AssertionError("this should have failed")
        except httpx2.HTTPError:
            assert len(calls) == asked
    assert voice.http().timeout.read <= 15, "a sentence that got stuck holds up all that follow"

    # 5b. A sentence that breaks off: what has come is handed on, and the log says so.
    said = []
    voice.log.warning, real = said.append, voice.log.warning
    reset((200, Body(b"".join(PIECES), breaks=httpx2.ReadError("connection reset"))))
    rate, pieces = await speak()
    voice.log.warning = real
    assert b"".join(pieces) == b"".join(PIECES) and closed and "broke off after 0.0 seconds (ReadError)" in said[0], said
    assert [voice._seconds(x) for x in ("7", "1.2", "", "soon", "-3", "Wed, 21 Oct 2015 07:28:00 GMT")] == [7, 2, 0, 0, 0, 0]

    # 6. The voice list: valid IDs only, sorted by name, described from the labels, kept for a while.
    reset((200, VOICES))
    voices = await voice.list_voices()
    assert [v["id"] for v in voices] == ["voice_a", "voice_b"], voices
    assert voices[1] == {"id": "voice_b", "name": "Brian", "description": "american, male, middle aged, social media"}
    assert voices[0]["description"] == "Clear and engaging"
    assert calls[0]["path"] == "/v2/voices" and calls[0]["method"] == "GET"
    assert await voice.list_voices() == voices and len(calls) == 1, "the list is kept, not fetched each time"
    voice._voices = (0.0, voices)  # long after, with ElevenLabs down: the list from before still does
    script[:] = [(503, {"detail": "down"}), (200, "<html>maintenance</html>"), (0, httpx2.ConnectError("offline"))]
    for _ in range(3):
        assert await voice.list_voices() == voices
    for answer in ("<html>maintenance</html>", ["not", "voices"]):
        reset((200, answer))
        try:
            await voice.list_voices()
            raise AssertionError("this should have failed")
        except voice.VoiceError as e:
            assert "couldn't be read" in e.message
    reset((200, {"voices": [{"voice_id": "voice_c", "name": 7, "labels": {"accent": None, "age": 30}}, {"voice_id": None}]}))
    assert await voice.list_voices() == [{"id": "voice_c", "name": "7", "description": "30"}]
    assert voice.default_voice(voices) == "voice_b"  # ELEVENLABS_VOICE
    assert voice.default_voice([{"id": "z"}]) == "z" and voice.default_voice([]) == ""


asyncio.run(main())

# 7. The server: the voices for Settings, and each sentence spoken with what came before it.
headers = {"X-Requested-With": "XMLHttpRequest"}
with TestClient(web.app, base_url="http://127.0.0.1:8765", headers=headers) as c:
    reset((200, VOICES))
    st = c.get("/api/voice/status").json()
    assert st["available"] and st["default_voice"] == "voice_b", st
    assert st["model"] == "eleven_v4_turbo" and (st["min_speed"], st["max_speed"]) == (0.7, 1.2)

    reset((200, b"".join(PIECES)))
    r = c.post("/api/voice/speak", json={"text": " Next. ", "voice": "voice_b", "speed": 1.1, "previous_text": "First."})
    assert r.status_code == 200 and r.content == b"".join(PIECES), r.status_code
    assert r.headers["content-type"].startswith("audio/l16") and "rate=24000" in r.headers["content-type"]
    assert calls[0]["path"] == "/v1/text-to-speech/voice_b/stream" and calls[0]["body"]["previous_text"] == "First."

    reset((401, detail("quota_exceeded", "over")))
    r = c.post("/api/voice/speak", json={"text": "Hi.", "voice": "voice_b"})
    assert r.status_code == 502 and r.json()["status"] == 402 and "credits" in r.json()["detail"], r.json()

    # A key ElevenLabs refuses: the voice is off, and the reason is shown.
    reset((401, detail("invalid_api_key", "bad")))
    st = c.get("/api/voice/status").json()
    assert not st["available"] and "rejected the API key" in st["error"], st

print("voice_test: all checks passed")
