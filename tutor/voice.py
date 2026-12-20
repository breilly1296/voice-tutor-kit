"""ElevenLabs text-to-speech, proxied through the server so the API key never reaches the browser.

Each sentence is one streamed request, and ElevenLabs sends raw 16-bit samples (pcm_24000) as it makes them: the
server passes each piece on as it comes and the browser plays it straight away, so the tutor starts talking well
before ElevenLabs has finished the sentence. The browser also asks for the next sentences while one is playing,
so each is ready by the time it's needed.
"""

from __future__ import annotations

import re
import time
from collections.abc import AsyncIterator

import httpx2

from . import config
from .log import log

SAMPLE_RATE = 24000
OUTPUT_FORMAT = "pcm_24000"  # 16-bit little-endian mono samples, which the browser plays as they come
FALLBACK_MODEL = "eleven_flash_v2_5"  # if the plan can't use the chosen model
# ElevenLabs' speed setting has a narrow range: the rate slider stays inside it.
MIN_SPEED, MAX_SPEED = 0.7, 1.2
PREVIOUS_CHARS = 400  # how much of what came before is sent, so each sentence carries on in the same tone

_client: httpx2.AsyncClient | None = None
_voices: tuple[float, list[dict]] = (0.0, [])
_model = config.ELEVENLABS_MODEL
# Set when the API rejects the optional fields, so the next requests leave them out. Only for a while: one odd
# sentence being refused shouldn't cost the rest of the day its pacing and speed setting.
_minimal_until = 0.0
MINIMAL_FOR = 300
_QUOTA_CODES = {"quota_exceeded", "insufficient_credits", "payment_required", "credits_exhausted"}


def enabled() -> bool:
    return bool(config.ELEVENLABS_API_KEY)


def model() -> str:
    return _model


def valid_voice_id(voice_id: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9_-]{1,64}", voice_id or ""))


def _new_client(key: str) -> httpx2.AsyncClient:
    return httpx2.AsyncClient(base_url=config.ELEVENLABS_BASE_URL, headers={"xi-api-key": key},
                              timeout=httpx2.Timeout(30.0, connect=10.0))


def http() -> httpx2.AsyncClient:
    global _client
    if _client is None:
        _client = _new_client(config.ELEVENLABS_API_KEY or "")
    return _client


class VoiceError(Exception):
    def __init__(self, status: int, code: str, message: str, detail: str = "", retry_after: int = 0):
        super().__init__(message)
        self.status, self.code, self.message, self.detail = status, code, message, detail
        self.retry_after = retry_after  # seconds ElevenLabs asked to wait, if it said


def _error(resp: httpx2.Response, body: bytes) -> VoiceError:
    status, code, message = resp.status_code, "", body.decode("utf-8", "replace")[:300]
    try:
        detail = resp.json().get("detail") if body else None
        if isinstance(detail, dict):
            code = str(detail.get("status") or detail.get("code") or "")
            message = str(detail.get("message") or message)
        elif isinstance(detail, list) and detail:
            message = "; ".join(str(d.get("msg", d)) if isinstance(d, dict) else str(d) for d in detail) or message
        elif isinstance(detail, str):
            message = detail
    except (ValueError, AttributeError):
        pass
    # ElevenLabs answers credits run out with 401 as well as 402: told apart from a bad key by its code.
    if status == 402 or code in _QUOTA_CODES:
        return VoiceError(402, code or "quota_exceeded", "Your ElevenLabs credits have run out. Add credits or change "
                          "plan at elevenlabs.io (Subscription), and the voice carries on.", message)
    if status == 401 and "permission" in (code + message).lower():
        return VoiceError(403, code, "The ElevenLabs API key isn't allowed to do this: give it access to Text to "
                          "Speech and Voices (read) in ElevenLabs, under API keys.", message)
    if status == 401:
        return VoiceError(401, code or "invalid_key", "ElevenLabs rejected the API key. Put a working one in "
                          "under Settings (API keys).", message)
    if status == 403:
        return VoiceError(403, code, f"ElevenLabs refused the voice request: {message}", message)
    if status == 404:
        return VoiceError(404, code or "voice_not_found", "That ElevenLabs voice wasn't found. Pick another in Settings.",
                          message)
    if status == 429:
        wait = resp.headers.get("retry-after", "")
        return VoiceError(429, code, "ElevenLabs is busy or limiting requests (your plan's concurrency limit).", message,
                          int(wait) if wait.isdigit() else 0)
    if status >= 500:
        return VoiceError(status, code, f"ElevenLabs' voice service had a problem ({status}).", message)
    return VoiceError(status, code, f"ElevenLabs couldn't voice that sentence: {message}", message)


def _describe(v: dict) -> str:
    """A few words about a voice, from ElevenLabs' labels: "American, female, young, conversational"."""
    labels = v.get("labels") or {}
    words = [labels.get(k, "") for k in ("accent", "gender", "age", "descriptive", "use_case")]
    text = ", ".join(w.replace("_", " ") for w in words if w)
    return text or str(v.get("description") or "")[:60]


async def check_key(key: str) -> None:
    """Try a key that isn't in use yet: raises VoiceError unless ElevenLabs lets it list voices (the first thing
    the app does with one)."""
    async with _new_client(key) as c:
        resp = await c.get("/v2/voices", params={"page_size": 1})
    if resp.status_code != 200:
        raise _error(resp, resp.content)


async def use_key(key: str | None) -> None:
    """Carry on with this key (one just put in on the page): the next request is made with it."""
    global _client, _voices, _model, _minimal_until
    config.ELEVENLABS_API_KEY = key or None
    old, _client = _client, None
    _voices, _model, _minimal_until = (0.0, []), config.ELEVENLABS_MODEL, 0.0  # another account: other voices and plan
    if old is not None:
        await old.aclose()


async def list_voices() -> list[dict]:
    """The account's voices (ElevenLabs' own and any added to it), kept for 10 minutes."""
    global _voices
    if _voices[1] and time.time() - _voices[0] < 600:
        return _voices[1]
    out: list[dict] = []
    params: dict = {"page_size": 100}
    for _ in range(10):
        resp = await http().get("/v2/voices", params=params)
        if resp.status_code != 200:
            raise _error(resp, resp.content)
        data = resp.json()
        for v in data.get("voices", []):
            if valid_voice_id(v.get("voice_id", "")):
                out.append({"id": v["voice_id"], "name": v.get("name") or v["voice_id"], "description": _describe(v)})
        if not data.get("has_more") or not data.get("next_page_token"):
            break
        params["next_page_token"] = data["next_page_token"]
    out.sort(key=lambda v: v["name"].lower())
    _voices = (time.time(), out)
    return out


def default_voice(voices: list[dict]) -> str:
    ids = [v["id"] for v in voices]
    if config.ELEVENLABS_VOICE in ids:
        return config.ELEVENLABS_VOICE
    return ids[0] if ids else ""


def _body(text: str, model_id: str, previous_text: str, speed: float, minimal: bool = False) -> dict:
    body: dict = {"text": text, "model_id": model_id}
    if minimal:
        return body
    body["voice_settings"] = {"speed": max(MIN_SPEED, min(MAX_SPEED, speed))}
    if previous_text:
        body["previous_text"] = previous_text[-PREVIOUS_CHARS:]  # keeps the intonation continuous across sentences
    if "flash" in model_id or "turbo" in model_id:
        body["apply_text_normalization"] = "on"  # numbers read as words (off by default on the fast models)
    return body


async def stream(text: str, voice_id: str, speed: float = 1.0, previous_text: str = "") -> tuple[int, AsyncIterator[bytes]]:
    """Start one sentence's audio: its sample rate, and its samples (16-bit, little-endian, mono) as they come.
    Raises VoiceError, before any audio, if there will be none."""
    global _model, _minimal_until
    if not valid_voice_id(voice_id):
        raise VoiceError(404, "voice_not_found", "That ElevenLabs voice wasn't found. Pick another in Settings.")
    minimal = time.time() < _minimal_until
    for attempt in range(3):
        req = http().build_request("POST", f"/v1/text-to-speech/{voice_id}/stream",
                                   params={"output_format": OUTPUT_FORMAT},
                                   json=_body(text, _model, previous_text, speed, minimal))
        resp = await http().send(req, stream=True)
        if resp.status_code == 200:
            chunks = resp.aiter_bytes()
            try:
                first = await anext(chunks)
                while not first:
                    first = await anext(chunks)
            except StopAsyncIteration:
                await resp.aclose()
                raise VoiceError(502, "no_audio", "ElevenLabs sent no audio for that sentence.") from None
            except BaseException:
                await resp.aclose()
                raise

            async def audio(r: httpx2.Response = resp, first: bytes = first) -> AsyncIterator[bytes]:
                try:
                    yield first
                    async for chunk in chunks:
                        if chunk:
                            yield chunk
                finally:
                    await r.aclose()
            return SAMPLE_RATE, audio()
        body = await resp.aread()
        await resp.aclose()
        err = _error(resp, body)
        said = (err.code + " " + err.detail).lower()
        if attempt < 2 and resp.status_code in (400, 403, 422) and _model != FALLBACK_MODEL and "model" in said:
            log.warning(f"ElevenLabs voice: {_model} can't be used ({err.detail[:200]}); switching to {FALLBACK_MODEL}")
            _model = FALLBACK_MODEL
            continue
        if attempt < 2 and resp.status_code in (400, 422) and not minimal:
            log.warning(f"ElevenLabs voice: the optional settings were refused ({err.detail[:200]}); retrying without them")
            minimal = True
            _minimal_until = time.time() + MINIMAL_FOR
            continue
        raise err
    raise VoiceError(500, "", "ElevenLabs voice request failed")
