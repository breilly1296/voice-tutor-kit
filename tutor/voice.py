"""ElevenLabs text-to-speech, proxied through the server so the API key never reaches the browser.

Each sentence is one streamed request, and ElevenLabs sends raw 16-bit samples (pcm_24000) as it makes them: the
server passes each piece on as it comes and the browser plays it straight away, so the tutor starts talking well
before ElevenLabs has finished the sentence. The browser also asks for the next sentences while one is playing,
so each is ready by the time it's needed.
"""

from __future__ import annotations

import math
import re
import time
from collections.abc import AsyncIterator
from email.utils import parsedate_to_datetime

import httpx2

from . import config
from .log import log

SAMPLE_RATE = 24000
OUTPUT_FORMAT = "pcm_24000"  # 16-bit little-endian mono samples, which the browser plays as they come
FALLBACK_MODEL = "eleven_flash_v2_5"  # if the plan can't use the chosen model
# ElevenLabs' speed setting has a narrow range: the rate slider stays inside it.
MIN_SPEED, MAX_SPEED = 0.7, 1.2
PREVIOUS_CHARS = 400  # how much of what came before is sent, so each sentence carries on in the same tone

IN_A_ROW = 3         # so many sentences refused one after another, and it isn't the sentences...
LEFT_OUT_FOR = 600   # ...so what was refused is left out for this many seconds, and then tried again


class _Refusals:
    """What ElevenLabs has said lately to something it may refuse. One odd sentence mustn't change the voice for the rest
    of the day: a refusal is about that sentence, until there have been several in a row."""

    def __init__(self) -> None:
        self.in_a_row, self.until = 0, 0.0

    def left_out(self) -> bool:
        return time.monotonic() < self.until

    def worked(self) -> None:
        self.in_a_row = 0

    def refused(self, for_sure: bool = False) -> None:
        self.in_a_row += 1  # (not back to none when it is left out: after that, one more is enough)
        if for_sure or self.in_a_row >= IN_A_ROW:
            self.in_a_row, self.until = IN_A_ROW, time.monotonic() + LEFT_OUT_FOR


_client: httpx2.AsyncClient | None = None
_voices: tuple[float, list[dict]] = (0.0, [])
_model = config.ELEVENLABS_MODEL
_chosen = _Refusals()    # of that model, which the plan may not include
_settings = _Refusals()  # of the optional settings, which not every model takes
_SETTINGS = ("voice_settings", "speed", "previous_text", "text_normalization")
_QUOTA_CODES = {"quota_exceeded", "insufficient_credits", "payment_required", "credits_exhausted"}


def enabled() -> bool:
    return bool(config.ELEVENLABS_API_KEY)


def model() -> str:
    """The model in use: the chosen one, unless ElevenLabs keeps refusing it."""
    return FALLBACK_MODEL if _chosen.left_out() else _model


def valid_voice_id(voice_id: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9_-]{1,64}", voice_id or ""))


def http() -> httpx2.AsyncClient:
    global _client
    if _client is None:
        _client = httpx2.AsyncClient(
            base_url=config.ELEVENLABS_BASE_URL,
            headers={"xi-api-key": config.ELEVENLABS_API_KEY or ""},
            # The longest silence between two pieces of a sentence. Nothing else is spoken in the meantime, so a sentence
            # that has got stuck is given up on early.
            timeout=httpx2.Timeout(12.0, connect=6.0),
            # A connection is kept from one reply to the next: a new one takes a while before the first word.
            limits=httpx2.Limits(max_connections=20, max_keepalive_connections=5, keepalive_expiry=120.0),
        )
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
        return VoiceError(401, code or "invalid_key", "ElevenLabs rejected the API key. Check ELEVENLABS_API_KEY in "
                          ".env, then restart the server.", message)
    if status == 403:
        return VoiceError(403, code, f"ElevenLabs refused the voice request: {message}", message)
    if status == 404:
        return VoiceError(404, code or "voice_not_found", "That ElevenLabs voice wasn't found. Pick another in Settings.",
                          message)
    if status == 429:
        return VoiceError(429, code, "ElevenLabs is busy or limiting requests (your plan's concurrency limit).", message,
                          _seconds(resp.headers.get("retry-after", "")))
    if status >= 500:
        return VoiceError(status, code, f"ElevenLabs' voice service had a problem ({status}).", message)
    return VoiceError(status, code, f"ElevenLabs couldn't voice that sentence: {message}", message)


def _seconds(wait: str) -> int:
    """How long a retry-after header says to wait: a number of seconds, or a time of day. 0 if it says neither."""
    try:
        return max(0, math.ceil(float(wait)))
    except (ValueError, OverflowError):
        pass
    try:
        return max(0, math.ceil(parsedate_to_datetime(wait).timestamp() - time.time()))
    except (ValueError, TypeError, OverflowError):
        return 0


def _describe(v: dict) -> str:
    """A few words about a voice, from ElevenLabs' labels: "American, female, young, conversational"."""
    labels = v["labels"] if isinstance(v.get("labels"), dict) else {}
    words = [labels.get(k) for k in ("accent", "gender", "age", "descriptive", "use_case")]
    text = ", ".join(str(w).replace("_", " ") for w in words if w)
    return text or str(v.get("description") or "")[:60]


async def list_voices() -> list[dict]:
    """The account's voices (ElevenLabs' own and any added to it), kept for 10 minutes, or for as long as ElevenLabs
    can't be asked again: a hiccup there is no reason to leave the tutor without a voice."""
    global _voices
    if _voices[1] and time.time() - _voices[0] < 600:
        return _voices[1]
    try:
        _voices = (time.time(), await _fetch_voices())
    except (httpx2.HTTPError, VoiceError) as e:
        if not _voices[1] or getattr(e, "status", 0) in (401, 402, 403):
            raise
        log.warning(f"ElevenLabs voice: the voices couldn't be listed again ({type(e).__name__}); using the earlier list")
    return _voices[1]


async def _fetch_voices() -> list[dict]:
    out: list[dict] = []
    params: dict = {"page_size": 100}
    for _ in range(10):
        resp = await http().get("/v2/voices", params=params)
        if resp.status_code != 200:
            raise _error(resp, resp.content)
        try:
            data = resp.json()
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise VoiceError(502, "bad_answer", "ElevenLabs' answer couldn't be read. Try again in a moment.")
        for v in data.get("voices") or []:
            if valid_voice_id(v.get("voice_id", "")):
                out.append({"id": v["voice_id"], "name": str(v.get("name") or v["voice_id"]), "description": _describe(v)})
        if not data.get("has_more") or not data.get("next_page_token"):
            break
        params["next_page_token"] = data["next_page_token"]
    return sorted(out, key=lambda v: v["name"].lower())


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


async def _send(request: httpx2.Request) -> httpx2.Response:
    """Send a request, and once more if the connection broke before there was any answer: the one kept from the sentence
    before may have been closed at the other end since. (Not after waiting in vain: that would double the silence.)"""
    try:
        return await http().send(request, stream=True)
    except (httpx2.NetworkError, httpx2.RemoteProtocolError):
        return await http().send(request, stream=True)


async def stream(text: str, voice_id: str, speed: float = 1.0, previous_text: str = "") -> tuple[int, AsyncIterator[bytes]]:
    """Start one sentence's audio: its sample rate, and its samples (16-bit, little-endian, mono) as they come.
    Raises VoiceError, before any audio, if there will be none.

    A sentence ElevenLabs refuses is tried without the optional settings, or with the fallback model, whichever the
    refusal is about. That is for this sentence alone, unless it goes on (see _Refusals)."""
    if not valid_voice_id(voice_id):
        raise VoiceError(404, "voice_not_found", "That ElevenLabs voice wasn't found. Pick another in Settings.")
    model_id, settings, sure = model(), not _settings.left_out(), False
    first_model, first_settings = model_id, settings
    while True:
        resp = await _send(http().build_request(
            "POST", f"/v1/text-to-speech/{voice_id}/stream", params={"output_format": OUTPUT_FORMAT},
            json=_body(text, model_id, previous_text, speed, minimal=not settings)))
        if resp.status_code == 200:
            audio = await _started(resp)
            # It was what has been left out, then, and not the sentence.
            if model_id != first_model:
                _chosen.refused(sure)
            elif model_id == _model:
                _chosen.worked()
            if settings:
                _settings.worked()
            elif first_settings:
                _settings.refused()
            return SAMPLE_RATE, audio
        try:
            body = await resp.aread()
        finally:
            await resp.aclose()
        err = _error(resp, body)
        said = (err.code + " " + err.detail).lower()
        refused = resp.status_code in (400, 422)
        if settings and refused and ("model" not in said or any(name in said for name in _SETTINGS)):
            log.warning(f"ElevenLabs voice: the optional settings were refused ({err.detail[:200]}); trying without them")
            settings = False
        elif model_id != FALLBACK_MODEL and (refused or resp.status_code == 403) and "model" in said:
            log.warning(f"ElevenLabs voice: {model_id} was refused ({err.detail[:200]}); trying {FALLBACK_MODEL}")
            model_id, sure = FALLBACK_MODEL, resp.status_code == 403 or "model" in err.code.lower()
        else:
            raise err


async def _started(resp: httpx2.Response) -> AsyncIterator[bytes]:
    """The audio of an answer, once its first piece is here."""
    pieces = resp.aiter_bytes()
    try:
        first = await anext(pieces)
        while not first:
            first = await anext(pieces)
    except StopAsyncIteration:
        await resp.aclose()
        raise VoiceError(502, "no_audio", "ElevenLabs sent no audio for that sentence.") from None
    except BaseException:
        await resp.aclose()
        raise

    async def audio() -> AsyncIterator[bytes]:
        sent = 0
        try:
            yield first
            sent = len(first)
            async for piece in pieces:
                if piece:
                    yield piece
                    sent += len(piece)
        except httpx2.HTTPError as e:
            # What has come is being spoken already. The sentence ends here, and the next one is asked for.
            log.warning(f"ElevenLabs voice: a sentence broke off after {sent / 2 / SAMPLE_RATE:.1f} seconds "
                        f"({type(e).__name__})")
        finally:
            await resp.aclose()
    return audio()
