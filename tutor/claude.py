"""The Claude API: the one client everything uses, and what its errors mean, in words for the learner.

The `anthropic` package is most of what the app has to read in (3,500 of 4,200 modules), and only talking to Claude needs
it. Read in as the server starts, it kept the hosted site's first page waiting for half a minute. So nothing here or
elsewhere in the app imports it at the top of a file: the server loads it once it is up (see load), beside its other work.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING

import httpx2

from . import config, store
from .log import log

if TYPE_CHECKING:
    import anthropic

_client: anthropic.AsyncAnthropic | None = None
_loaded = False


def sdk():
    """The `anthropic` package. The first call reads it in, which takes seconds: in the server, load() comes first."""
    global _loaded
    import anthropic

    _loaded = True
    return anthropic


async def load() -> None:
    """Have the package read in, on a worker thread: the server goes on answering meanwhile."""
    if not _loaded:
        await asyncio.to_thread(sdk)


async def client() -> anthropic.AsyncAnthropic:
    global _client
    await load()
    if _client is None:
        # Resolves credentials itself: ANTHROPIC_API_KEY (personal or service account key),
        # an `ant auth login` sign-in, or Workload Identity Federation.
        if config.WORKSPACE_ID:
            _client = sdk().AsyncAnthropic(default_headers={"anthropic-workspace-id": config.WORKSPACE_ID}, max_retries=4)
        else:
            _client = sdk().AsyncAnthropic(max_retries=4)
    return _client


async def close_client() -> None:
    """Close the API client and forget it. For a program that used it inside one asyncio.run and is about to
    leave that loop: connections left open would be torn down after their loop had gone."""
    global _client
    if _client is not None:
        old, _client = _client, None
        await old.close()


# ---------------------------------------------------------------------------
# When it doesn't answer
# ---------------------------------------------------------------------------


class BrokenOff(Exception):
    """A reply stopped before it was whole, and asking for the rest of it hasn't helped."""


# Errors that pass, by the API's own names. They can come in place of an answer or in the middle of one.
PASSING = ("overloaded_error", "api_error", "timeout_error", "rate_limit_error")

NO_CREDENTIALS = ("No API credentials found. Put ANTHROPIC_API_KEY=... in the .env file in the project folder (or sign in with "
                  "`ant auth login`), then restart the server.")


@dataclass
class Problem:
    """Why Claude didn't answer."""

    message: str
    again: bool = True    # whether trying again can help, now or once they have done what the message says
    theirs: bool = False  # it won't pass by itself: they have something to do first (credits, a limit, a key)


def _refused(e: anthropic.APIStatusError) -> Problem:
    """The API's own refusals. Its codes and types say which; its wording is only read where there is neither."""
    kind, code, said = e.type or "", e.error_code or "", str(e.api_message or e.message or "").lower()
    if e.status_code == 402 or kind == "billing_error" or "credit balance is too low" in said:
        return Problem("Your Anthropic credits have run out. Add some in the Claude Console, under Billing, then try again.",
                       theirs=True)
    if code.endswith("spend_limit_reached") or ("you have reached your specified" in said and "usage limits" in said):
        return Problem("The spending limit for Claude is reached. Raise it in the Claude Console, under Spend limits, then try "
                       "again, or wait until it starts afresh next month.", theirs=True)
    if e.status_code == 401 or kind == "authentication_error":
        return Problem("Claude didn't accept the API credentials. Check ANTHROPIC_API_KEY (or sign in again), then restart "
                       "the server.", theirs=True)
    if e.status_code == 403 or kind == "permission_error":
        return Problem("These API credentials aren't allowed to do that. Check their workspace and permissions in the Claude "
                       "Console.", theirs=True)
    if e.status_code == 413 or "prompt is too long" in said:
        return Problem("This conversation has become too long to go on with. End it and start a new one: the tutor picks up "
                       "from its notes.", again=False)
    if (e.status_code == 404 or kind == "not_found_error") and "model" in said:
        return Problem(f"The model {config.MODEL} isn't available to your account. Check TUTOR_MODEL in the .env file, then "
                       "restart the server.", theirs=True)
    if e.status_code == 429 or kind == "rate_limit_error":
        return Problem("Claude is getting too many requests right now. Wait a few seconds, then try again.")
    if e.status_code >= 500 or kind in PASSING:
        return Problem("Claude had a hiccup and didn't answer.")
    return Problem(f"Claude couldn't take that request (error {e.status_code}). The details are in the server log.")


def problem(e: Exception, where: str = "") -> Problem:
    """What went wrong with a request to Claude. where: what it was for (" in session ..."), for the server's log."""
    # (Only for an error of the package's own is it asked for: anything else can happen before it is loaded.)
    api = sdk() if any(c.__module__.split(".")[0] == "anthropic" for c in type(e).__mro__) else None
    if api and isinstance(e, api.APIStatusError):
        # The request id is what Anthropic support asks for.
        log.error(f"Claude API error {e.status_code} {e.type or ''}{where} "
                  f"(request {getattr(e, 'request_id', None) or 'unknown'}): {e.message}")
        return _refused(e)
    if isinstance(e, httpx2.TransportError) or (api and isinstance(e, api.APIConnectionError)):
        log.warning(f"The connection to Claude failed{where} ({type(e).__name__}).")
        return Problem("Couldn't reach Claude. Check the connection.")
    if isinstance(e, BrokenOff):
        log.warning(f"Claude's reply kept breaking off{where}.")
        return Problem("Claude's answer keeps breaking off. Try again in a moment.")
    if isinstance(e, (store.DamagedFile, store.InUse)):
        log.error(f"A data file is damaged or held open{where}: {e}")
        return Problem(str(e))
    if "authentication method" in str(e):
        return Problem(NO_CREDENTIALS, theirs=True)
    log.error(f"Something failed{where} ({type(e).__name__})", exc_info=e)
    return Problem(f"Something went wrong ({type(e).__name__}). The details are in the server log.")
