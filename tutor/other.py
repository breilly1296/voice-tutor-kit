"""Another AI provider in Claude's place.

The tutor was written for Claude and talks to it in Claude's own terms (session.py). This module lets it run on
someone else's model instead: OpenAI's (the ones behind ChatGPT), Google's Gemini, Moonshot's Kimi, or anything
else that answers the "chat completions" requests OpenAI's API defined, which nearly every provider and local
model server does.

Nothing else in the app changes shape for it. The conversation is kept exactly as it is for Claude (Claude's
message format, on disk and in memory); each request is translated on its way out, and the reply, as it streams
back, is handed to the session as the same events and the same kind of message Claude's library gives it.

What a provider sends that this app has no use for but the provider wants back (the reasoning Kimi asks to see
again while a reply's tool calls are still going, the "thought signature" Gemini attaches to a tool call) is kept
beside the message, under "other", and returned as it came.

What only Claude does stays Claude's: the prompt cache settings and long-session housekeeping in
session._request_params, reading a scanned PDF, looking at a PDF page as printed, and the cost estimate (the
tokens are still counted).
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json

import re
import uuid
from types import SimpleNamespace
from urllib.parse import urlsplit

import httpx2

from . import config
from .log import log



# The providers offered by name on the page. `model` is the one each provider's own quickstart starts people on
# (read December 2026); it is only what the box is filled in with, and it is checked against the account's own
# list of models when the key is put in.
PRESETS: dict[str, dict] = {
    "openai": {"name": "OpenAI", "label": "ChatGPT (OpenAI)", "base_url": "https://api.openai.com/v1",
               "model": "gpt-6.3-astra", "keys_url": "https://platform.openai.com/api-keys",
               "billing_url": "https://platform.openai.com/settings/organization/billing/overview"},
    "gemini": {"name": "Gemini", "label": "Gemini (Google)",
               "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
               "model": "gemini-helium", "keys_url": "https://aistudio.google.com/apikey", "billing_url": ""},
    "kimi": {"name": "Kimi", "label": "Kimi (Moonshot)", "base_url": "https://api.moonshot.ai/v1",
             "model": "kimi-k3.1-pro", "keys_url": "https://platform.kimi.ai/console/api-keys", "billing_url": ""},
}
PROVIDERS = ("claude", *PRESETS, "other")

RETRIES = 2  # a request that never got going (busy, a dropped connection) is tried again this many times


class OtherError(Exception):
    """A request to the provider that didn't work. `kind`: "key", "credit", "busy", "connection", "images" or
    "request"; `message` is the provider's own account of it (for the log, not the page)."""

    def __init__(self, kind: str, message: str, status: int | None = None):
        super().__init__(message)
        self.kind, self.message, self.status_code = kind, message, status


class Block(dict):
    """One block of a reply, as the session reads it (block.type, block.text...) and as it is saved (a dict)."""

    def __getattr__(self, name: str):
        try:
            return self[name]
        except KeyError:
            raise AttributeError(name) from None


# ---------------------------------------------------------------------------
# Which provider, and how to reach it
# ---------------------------------------------------------------------------


def active() -> bool:
    return config.PROVIDER != "claude"


def base_url(provider: str | None = None) -> str:
    provider = provider or config.PROVIDER
    return (config.OTHER_BASE_URL if provider == config.PROVIDER and config.OTHER_BASE_URL
            else PRESETS.get(provider, {}).get("base_url", ""))


def model() -> str:
    return config.OTHER_MODEL or PRESETS.get(config.PROVIDER, {}).get("model", "")


def name(provider: str | None = None, url: str | None = None) -> str:
    """What to call the provider in a message to the learner."""
    provider = provider or config.PROVIDER
    if provider == "claude":
        return "Claude"
    if provider in PRESETS:
        return PRESETS[provider]["name"]
    host = urlsplit(url or base_url(provider)).hostname or ""
    return host or "the AI provider"


def is_local(url: str) -> bool:
    """A model server on this computer (Ollama, LM Studio...): plain http is fine there, and it needs no key."""
    return (urlsplit(url).hostname or "") in ("localhost", "127.0.0.1", "::1")


def url_problem(url: str) -> str:
    """Why this can't be a provider's address, in words; empty if it can."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or re.search(r"[\s\"'#]", url):
        return "That doesn't look like a web address. It usually starts with https:// and ends in /v1."
    if parts.scheme == "http" and not is_local(url):
        return "That address must start with https:// (plain http is only for a model running on this computer)."
    return ""


_client: httpx2.AsyncClient | None = None


def http() -> httpx2.AsyncClient:
    global _client
    if _client is None:
        # A reply can take minutes to finish; ten of them between two pieces of one is a provider that has gone.
        _client = httpx2.AsyncClient(timeout=httpx2.Timeout(600.0, connect=15.0))
    return _client


async def close() -> None:
    global _client
    if _client is not None:
        old, _client = _client, None
        await old.aclose()


def _headers(key: str | None) -> dict:
    return {"Authorization": f"Bearer {key}"} if key else {}


async def use(provider: str, url: str = "", key: str = "", model_id: str = "") -> None:
    """Change over to this provider now, without a restart."""
    config.PROVIDER = provider
    if provider != "claude":
        config.OTHER_BASE_URL = url.rstrip("/") or None
        config.OTHER_API_KEY = key or None
        config.OTHER_MODEL = model_id or None


# ---------------------------------------------------------------------------
# Trying a key
# ---------------------------------------------------------------------------


def _said(response: httpx2.Response) -> str:
    """The provider's own words for what went wrong."""
    try:
        body = response.json()
    except ValueError:
        return response.text[:300].strip()
    if isinstance(body, list) and body:
        body = body[0]
    err = body.get("error") if isinstance(body, dict) else None
    if isinstance(err, dict):
        return str(err.get("message") or err.get("code") or err)[:500]
    if isinstance(err, str):
        return err[:500]
    return str(body.get("message") or body)[:500] if isinstance(body, dict) else str(body)[:500]


def _kind(status: int, said: str) -> str:
    low = said.lower()
    if status == 401 or (status == 403 and "key" in low) or "api key not valid" in low:
        return "key"
    if status == 402 or any(w in low for w in ("insufficient_quota", "exceeded your current quota", "billing",
                                               "insufficient balance", "credit balance", "suspended")):
        return "credit"
    if status == 429 or status >= 500:
        return "busy"
    return "request"


async def list_models(url: str, key: str | None) -> list[str] | None:
    """The models this key can use, or None from a provider that keeps no list. Free: nothing is generated."""
    try:
        r = await http().get(f"{url.rstrip('/')}/models", headers=_headers(key), timeout=20.0)
    except httpx2.HTTPError as e:
        raise OtherError("connection", f"{type(e).__name__}: {e}") from None
    if r.status_code in (404, 405, 501):
        return None
    if r.status_code != 200:
        said = _said(r)
        raise OtherError(_kind(r.status_code, said), said, r.status_code)
    try:
        body = r.json()
        rows = body.get("data") if isinstance(body, dict) else body
        ids = [str(m["id"] if isinstance(m, dict) else m).removeprefix("models/") for m in rows or []]
    except (ValueError, KeyError, TypeError):
        return None  # something answered, but not with a list of models
    return sorted(set(ids))


async def try_key(provider: str, url: str, key: str, model_id: str) -> tuple[str, list[str]]:
    """(why this can't be used, in words; empty if it can, the account's models if the provider lists them)."""
    who = name(provider, url)
    try:
        models = await list_models(url, key)
    except OtherError as e:
        if e.kind == "key":
            return f"{who} didn't accept that key. Copy it again, all of it, or create a new one.", []
        if e.kind == "connection":
            return (f"Couldn't reach {who} to try the key. Check the web address and your internet connection, "
                    "then try again."), []
        if e.kind == "credit":
            return f"{who} knows that key, but its account has no credit or quota. Add some there, then try again.", []
        return f"{who} couldn't try the key just now (error {e.status_code}). Try again in a moment.", []
    if models and model_id not in models:
        return (f"The key works, but {who} has no model called {model_id} for this account. Pick one from the list."), models
    return "", models or []


# ---------------------------------------------------------------------------
# The conversation, translated on its way out
# ---------------------------------------------------------------------------


def _plain(b) -> dict:
    """A block as a dict, whether it was read back from disk or is still the object Claude's library made."""
    if isinstance(b, dict):
        return b
    return b.model_dump(mode="json", exclude_unset=True, by_alias=True)


_pdf_text_cache: dict[str, str] = {}


def _pdf_text(data_b64: str) -> str:
    """The text of a PDF the learner attached: these requests can't carry the file itself."""
    digest = hashlib.sha256(data_b64.encode("ascii", "ignore")).hexdigest()
    if digest not in _pdf_text_cache:
        try:
            from pypdf import PdfReader
            pages = PdfReader(io.BytesIO(base64.standard_b64decode(data_b64))).pages
            text = "\n\n".join(f"[page {i}]\n{(p.extract_text() or '').strip()}" for i, p in enumerate(pages, 1))
        except Exception as e:  # noqa: BLE001 - a PDF that can't be read is said so, not a failed turn
            log.warning(f"An attached PDF couldn't be read as text ({type(e).__name__}).")
            text = ""
        if len(_pdf_text_cache) > 16:
            _pdf_text_cache.clear()
        _pdf_text_cache[digest] = text if text.replace("[page", "").strip(" \n0123456789]") else ""
    return _pdf_text_cache[digest]


NO_PDF = "[This PDF has no text that can be read (it may be a scan), and it can't be shown as pictures here.]"
NO_IMAGE = "[An image was attached here. It can't be shown to this model.]"


def _parts(b: dict, images: bool) -> list[dict]:
    """One block of a learner's message, as the parts of a chat message."""
    kind = b.get("type")
    if kind == "text":
        return [{"type": "text", "text": b.get("text", "")}] if b.get("text") else []
    source = b.get("source") or {}
    if kind == "image":
        if images and source.get("type") == "base64":
            return [{"type": "image_url",
                     "image_url": {"url": f"data:{source.get('media_type', 'image/png')};base64,{source.get('data', '')}"}}]
        return [{"type": "text", "text": NO_IMAGE}]
    if kind == "document":
        text = _pdf_text(source.get("data", "")) if source.get("type") == "base64" else ""
        return [{"type": "text", "text": text or NO_PDF}]
    return []


def _flat(content) -> str:
    """A tool's result as text (a tool message carries nothing else)."""
    if isinstance(content, str):
        return content
    out = []
    for b in content or []:
        for p in _parts(_plain(b), images=False):
            out.append(p["text"])
    return "\n".join(out)


def _add_user(out: list[dict], parts: list[dict]) -> None:
    """Put a learner's words in, joined to the message before if that was theirs too (some providers refuse two
    in a row). All text: sent as plain text, which every provider takes."""
    if not parts:
        return
    if out and out[-1]["role"] == "user":
        last = out[-1]["content"]
        parts = ([{"type": "text", "text": last}] if isinstance(last, str) else last) + parts
        out.pop()
    if all(p["type"] == "text" for p in parts):
        out.append({"role": "user", "content": "\n\n".join(p["text"] for p in parts)})
    else:
        out.append({"role": "user", "content": parts})


def _own_words(m: dict) -> bool:
    """A message the learner (or the app) wrote, rather than one that only carries tool results back."""
    c = m.get("content")
    if m.get("role") != "user":
        return False
    return isinstance(c, str) or any(_plain(b).get("type") != "tool_result" for b in c or [])


def to_chat(system: list[dict] | str, messages: list[dict], images: bool = True) -> list[dict]:
    """The conversation as a chat-completions request carries it."""
    prompt = system if isinstance(system, str) else "\n\n".join(b.get("text", "") for b in system)
    out: list[dict] = [{"role": "system", "content": prompt}]
    ids: dict[str, str] = {}  # the id a tool call has in the history -> the one the provider gave it
    # Reasoning a provider sent with a reply goes back only while that reply is still being worked on (its tool
    # calls answered, more to come): what a tool call itself carries, such as Gemini's signature, always does.
    current = max((i for i, m in enumerate(messages) if _own_words(m)), default=-1)
    if current > 0 and not isinstance(messages[current].get("content"), str) and any(
            _plain(b).get("type") == "tool_result" for b in messages[current].get("content") or []):
        current -= 1  # their words arrived with a tool's result (see session._add_user): that call's reply counts too
    for i, m in enumerate(messages):
        role, content = m.get("role"), m.get("content")
        if role == "system":
            # A note from the app in the middle of the conversation. As the learner's side, marked: not every
            # provider takes instructions anywhere but the top.
            text = content if isinstance(content, str) else "\n".join(_plain(b).get("text", "") for b in content or [])
            _add_user(out, [{"type": "text", "text": f"[Instruction from the app, not said by the learner: {text}]"}])
        elif role == "user":
            if isinstance(content, str):
                _add_user(out, [{"type": "text", "text": content}] if content else [])
                continue
            parts: list[dict] = []
            for b in map(_plain, content or []):
                if b.get("type") == "tool_result":
                    out.append({"role": "tool", "tool_call_id": ids.get(b.get("tool_use_id"), b.get("tool_use_id")),
                                "content": _flat(b.get("content")) or "(nothing)"})
                else:
                    parts += _parts(b, images)
            _add_user(out, parts)
        elif role == "assistant":
            blocks = [Block(type="text", text=content)] if isinstance(content, str) else list(map(_plain, content or []))
            text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
            uses = [b for b in blocks if b.get("type") == "tool_use"]
            kept = m.get("other") if isinstance(m.get("other"), dict) else None
            if kept and len(kept.get("tool_calls") or []) == len(uses):
                calls = [dict(c) for c in kept.get("tool_calls") or []]
                extras = {k: v for k, v in kept.items() if k not in ("role", "content", "tool_calls")} if i >= current else {}
            else:
                calls = [{"id": b.get("id"), "type": "function",
                          "function": {"name": b.get("name"), "arguments": json.dumps(b.get("input") or {})}} for b in uses]
                extras = {}
            for b, c in zip(uses, calls):
                ids[b.get("id")] = c.get("id")
            if not text and not calls:
                continue  # nothing a chat message can hold (thinking only, say)
            out.append({"role": "assistant", "content": text or None, **({"tool_calls": calls} if calls else {}), **extras})
    return out


def to_tools(tools: list[dict]) -> list[dict]:
    return [{"type": "function", "function": {"name": t["name"], "description": t.get("description", ""),
                                              "parameters": t.get("input_schema") or {"type": "object", "properties": {}}}}
            for t in tools]


def has_images(messages: list[dict]) -> bool:
    return any(isinstance(p, dict) and p.get("type") == "image_url"
               for m in messages if isinstance(m.get("content"), list) for p in m["content"])


# ---------------------------------------------------------------------------
# The reply, as it streams back
# ---------------------------------------------------------------------------

_STOP = {"stop": "end_turn", "length": "max_tokens", "tool_calls": "tool_use", "function_call": "tool_use",
         "content_filter": "refusal"}


class _Stream:
    """One request and its reply, read the way the session reads Claude's: `async with` it, iterate it for the
    events (words as they come, a tool call starting), then ask for the finished message."""

    def __init__(self, body: dict):
        self.body = body
        self.response: httpx2.Response | None = None
        self.text: list[str] = []
        self.calls: dict[object, dict] = {}   # a tool call's place in the reply -> the call so far
        self.extras: dict = {}                # anything else the provider put in the reply, to hand back
        self.finish: str | None = None
        self.usage: dict = {}
        self.model = body.get("model", "")
        self.started = False                  # something of the reply has been passed on

    async def __aenter__(self) -> "_Stream":
        url = f"{base_url().rstrip('/')}/chat/completions"
        for attempt in range(RETRIES + 1):
            last = attempt == RETRIES
            try:
                request = http().build_request("POST", url, json=self.body, headers=_headers(config.OTHER_API_KEY))
                response = await http().send(request, stream=True)
            except httpx2.HTTPError as e:
                if last:
                    raise OtherError("connection", f"{type(e).__name__}: {e}") from None
                await asyncio.sleep(1.5 * (attempt + 1))
                continue
            if response.status_code == 200:
                self.response = response
                return self
            await response.aread()
            await response.aclose()
            said = _said(response)
            kind = _kind(response.status_code, said)
            if kind == "busy" and not last:
                await asyncio.sleep(1.5 * (attempt + 1))
                continue
            raise OtherError(kind, said, response.status_code)
        raise OtherError("busy", "no answer")  # (not reached)

    async def __aexit__(self, *exc) -> None:
        if self.response is not None:
            await self.response.aclose()

    def __aiter__(self):
        return self._events()

    async def _events(self):
        try:
            async for line in self.response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except ValueError:
                    continue
                if not isinstance(chunk, dict):
                    continue
                if chunk.get("error"):  # a failure part-way through arrives as a piece of the reply
                    err = chunk["error"]
                    said = str(err.get("message") or err) if isinstance(err, dict) else str(err)
                    code = str(err.get("code") or "") if isinstance(err, dict) else ""
                    raise OtherError(_kind(int(code) if code.isdigit() else 500, said), said[:500])
                if isinstance(chunk.get("usage"), dict):
                    self.usage = chunk["usage"]
                self.model = chunk.get("model") or self.model
                for choice in (chunk.get("choices") or [])[:1]:
                    self.finish = choice.get("finish_reason") or self.finish
                    for event in self._take(choice.get("delta") or choice.get("message") or {}):
                        self.started = True
                        yield event
        except httpx2.HTTPError as e:
            raise OtherError("connection", f"{type(e).__name__}: {e}") from None

    def _take(self, delta: dict):
        for key, value in delta.items():
            if value is None or key == "role":
                continue
            if key == "content":
                # (Usually text; a few providers send a list of parts.)
                text = value if isinstance(value, str) else "".join(
                    p.get("text", "") for p in value if isinstance(p, dict) and p.get("type") in ("text", None))
                if text:
                    self.text.append(text)
                    yield SimpleNamespace(type="content_block_delta", delta=SimpleNamespace(type="text_delta", text=text))
            elif key == "tool_calls":
                for piece in value or []:
                    if isinstance(piece, dict):
                        yield from self._take_call(piece)
            elif key in ("function_call", "refusal"):
                continue  # the old single-call form (not asked for), and words of refusal (see finish)
            elif isinstance(value, str) and isinstance(self.extras.get(key, ""), str):
                self.extras[key] = self.extras.get(key, "") + value  # reasoning, sent in pieces like the words
            else:
                self.extras[key] = value

    def _take_call(self, piece: dict):
        fn = piece.get("function") or {}
        where = piece.get("index")
        if where is None:
            # No place given (a provider that sends each call whole): one with a name is a new call.
            where = f"n{len(self.calls)}" if fn.get("name") or piece.get("id") or not self.calls else next(reversed(self.calls))
        call = self.calls.get(where)
        if call is None:
            call = self.calls[where] = {"id": "", "type": "function", "function": {"name": "", "arguments": ""}}
        if piece.get("id"):
            call["id"] = str(piece["id"])
        if fn.get("name") and not call["function"]["name"]:
            call["function"]["name"] = str(fn["name"])
            yield SimpleNamespace(type="content_block_start",
                                  content_block=SimpleNamespace(type="tool_use", name=call["function"]["name"]))
        args = fn.get("arguments")
        if isinstance(args, str):
            call["function"]["arguments"] += args
        elif args is not None:  # already an object (some local servers)
            call["function"]["arguments"] = json.dumps(args)
        for key, value in piece.items():
            if key not in ("index", "id", "type", "function") and value is not None:
                call[key] = {**call[key], **value} if isinstance(value, dict) and isinstance(call.get(key), dict) else value
        for key, value in fn.items():
            if key not in ("name", "arguments") and value is not None:
                call["function"][key] = value

    async def get_final_message(self):
        text = "".join(self.text)
        calls = [c for c in self.calls.values() if c["function"]["name"]]
        if self.finish is None and not text and not calls:
            raise OtherError("busy", "the reply ended before it began")
        content: list[Block] = [Block(type="text", text=text)] if text else []
        for c in calls:
            if not c["id"]:
                c["id"] = f"call_{uuid.uuid4().hex[:24]}"
            # The id the history keeps must suit Claude's rules too, should the session ever go on with Claude.
            ours = c["id"] if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", c["id"]) else f"call_{uuid.uuid4().hex[:24]}"
            try:
                given = json.loads(c["function"]["arguments"] or "{}")
            except ValueError:
                given = None
            if not isinstance(given, dict):
                given = {}  # the tool answers that it was given nothing it can use, and the model tries again
            content.append(Block(type="tool_use", id=ours, name=c["function"]["name"], input=given))
        stop = "tool_use" if calls and self.finish != "length" else _STOP.get(self.finish or "stop", "end_turn")
        raw = None
        if calls or self.extras:
            raw = {"content": text or None, **({"tool_calls": calls} if calls else {}), **self.extras}
        details = self.usage.get("prompt_tokens_details") or {}
        cached = int((details.get("cached_tokens") if isinstance(details, dict) else 0) or self.usage.get("cached_tokens") or 0)
        sent = int(self.usage.get("prompt_tokens") or 0)
        usage = SimpleNamespace(input_tokens=max(sent - cached, 0), output_tokens=int(self.usage.get("completion_tokens") or 0),
                                cache_read_input_tokens=min(cached, sent), cache_creation_input_tokens=0)
        return SimpleNamespace(content=content, stop_reason=stop, usage=usage, model=self.model, raw=raw,
                               stop_details=None)


def stream(system, tools: list[dict], messages: list[dict], images: bool = True) -> _Stream:
    """Ask the provider for the next reply in this conversation."""
    body: dict = {"model": model(), "messages": to_chat(system, messages, images), "stream": True,
                  "stream_options": {"include_usage": True}}
    if tools:
        body["tools"] = to_tools(tools)
    if config.OTHER_MAX_TOKENS:
        body["max_completion_tokens"] = config.OTHER_MAX_TOKENS
    return _Stream(body)


async def ask(system: str, question: str):
    """One question, one answer, no tools: (the answer's text, the finished message)."""
    async with stream(system, [], [{"role": "user", "content": question}]) as s:
        async for _ in s:
            pass
        response = await s.get_final_message()
    return "".join(b.text for b in response.content if b.type == "text"), response
