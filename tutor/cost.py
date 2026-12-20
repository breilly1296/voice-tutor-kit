"""What a reply used, and roughly what it cost.

One reply can take more than one model run: the answer itself, a summary of older context when a long
session is compacted, and a second model when the first one declines. The API lists every run in
`usage.iterations`; the counts at the top of `usage` leave some of them out (a compaction run, a model
that declined), so the totals here are summed over the runs.

The dollar figure is an estimate from Anthropic's published prices per million tokens
(https://platform.claude.com/docs/en/about-claude/pricing, as read in December 2026). It leaves out
discounts, US-only routing (1.1x) and the credit the API gives back after a fallback, so the Claude Console
is the place for what was actually billed.
"""

from __future__ import annotations

# Model id (or the start of a dated one), input price, output price, and what reading from the prompt cache
# costs as a share of the input price.
_PRICES = [
    ("claude-fable-5-2", 8.0, 40.0, 0.025), ("claude-mythos-5-2", 8.0, 40.0, 0.025),
    ("claude-fable-5-1", 10.0, 50.0, 0.025), ("claude-mythos-5-1", 10.0, 50.0, 0.025),
    ("claude-fable-5", 10.0, 50.0, 0.1), ("claude-mythos-5", 10.0, 50.0, 0.1),
    ("claude-opus-5-5", 4.0, 20.0, 0.05),
    ("claude-opus-5", 5.0, 25.0, 0.1), ("claude-opus-4-8", 5.0, 25.0, 0.1), ("claude-opus-4-7", 5.0, 25.0, 0.1),
    ("claude-opus-4-6", 5.0, 25.0, 0.1), ("claude-opus-4-5", 5.0, 25.0, 0.1),
    ("claude-sonnet-5-5", 2.0, 10.0, 0.05), ("claude-sonnet-5", 2.0, 10.0, 0.1), ("claude-sonnet-4-6", 3.0, 15.0, 0.1),
    ("claude-haiku-5-5", 0.10, 0.50, 0.1), ("claude-haiku-4-5", 1.0, 5.0, 0.1),
]
_PRICES.sort(key=lambda p: -len(p[0]))  # "claude-opus-5-5" must be tried before "claude-opus-5"

WRITE_5M, WRITE_1H = 1.25, 2.0  # writing to the prompt cache, as a multiple of the input price
FAST_MODELS = ("claude-fable-5-2", "claude-mythos-5-2", "claude-opus-5-5", "claude-opus-5")
FAST = 2.0                      # fast mode: twice the input and output price
HAIKU_LONG = ("claude-haiku-5-5", 100_000, 5.0)  # prompts over 100,000 tokens cost five times as much
# A request declined before it produced anything is free, except in these categories.
BILLED_REFUSALS = {"bio", "frontier_llm", "reasoning_extraction"}

TOKEN_KEYS = ("input", "output", "cache_read", "cache_write", "cache_write_1h")


def blank() -> dict:
    """A session's running totals. `cache_write_1h` is the part of `cache_write` kept for an hour; `unpriced`
    counts tokens that ran on a model with no price listed here, which the dollar figure leaves out."""
    return {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "cache_write_1h": 0, "cost": 0.0,
            "unpriced": 0}


def _is(model: str, name: str) -> bool:
    return model == name or model.startswith(name + "-")


def price(model: str, input: int, output: int, cache_read: int = 0, cache_write: int = 0,  # noqa: A002
          cache_write_1h: int = 0, fast: bool = False) -> float | None:
    """US dollars for one model run, or None for a model with no price listed here."""
    found = next((p for p in _PRICES if _is(model or "", p[0])), None)
    if found is None:
        return None
    _, per_in, per_out, read_share = found
    if fast and any(_is(model, m) for m in FAST_MODELS):
        per_in, per_out = per_in * FAST, per_out * FAST
    if _is(model, HAIKU_LONG[0]) and input + cache_read + cache_write > HAIKU_LONG[1]:
        per_in, per_out = per_in * HAIKU_LONG[2], per_out * HAIKU_LONG[2]
    short_lived = max(cache_write - cache_write_1h, 0)
    return (input * per_in + output * per_out + cache_read * per_in * read_share
            + short_lived * per_in * WRITE_5M + cache_write_1h * per_in * WRITE_1H) / 1_000_000


def _n(obj, name: str) -> int:
    return int(getattr(obj, name, 0) or 0)


def runs(response, ttl: str = "5m") -> list[dict]:
    """Every model run behind one API response: its model, its tokens, whether it is billed, and its price.

    `ttl` is the cache lifetime the request asked for ("5m" or "1h"), used only where the response doesn't
    say how long each cache write is kept.
    """
    usage = getattr(response, "usage", None)
    if usage is None:
        return []
    entries = list(getattr(usage, "iterations", None) or []) or [usage]
    kinds = [getattr(e, "type", None) or "message" for e in entries]
    served = getattr(response, "model", None) or ""
    fast = getattr(usage, "speed", None) == "fast"
    # Why each declining model declined, in order: the reply has one `fallback` marker per handoff.
    reasons = [getattr(getattr(b, "trigger", None), "category", None)
               for b in (getattr(response, "content", None) or []) if getattr(b, "type", None) == "fallback"]
    refused = getattr(response, "stop_reason", None) == "refusal"
    last_fallback = max((i for i, k in enumerate(kinds) if k == "fallback_message"), default=-1)

    out = []
    for i, (e, kind) in enumerate(zip(entries, kinds)):
        model = getattr(e, "model", None) or served
        tokens = {"input": _n(e, "input_tokens"), "output": _n(e, "output_tokens"),
                  "cache_read": _n(e, "cache_read_input_tokens"), "cache_write": _n(e, "cache_creation_input_tokens")}
        kept = getattr(e, "cache_creation", None)
        if kept is not None:
            hour = _n(kept, "ephemeral_1h_input_tokens")
            tokens["cache_write"] = max(tokens["cache_write"], hour + _n(kept, "ephemeral_5m_input_tokens"))
        else:
            hour = tokens["cache_write"] if ttl == "1h" else 0
        tokens["cache_write_1h"] = min(hour, tokens["cache_write"])

        declined, category = False, None
        if kind == "message" and i < last_fallback:  # a model that handed over to a fallback
            declined, category = True, (reasons.pop(0) if reasons else None)
        elif refused and i == len(entries) - 1 and kind != "compaction":  # the last model declined too
            declined, category = True, getattr(getattr(response, "stop_details", None), "category", None)
        billed = not (declined and tokens["output"] == 0 and category not in BILLED_REFUSALS)
        out.append({"kind": kind, "model": model, **tokens, "billed": billed,
                    "cost": price(model, fast=fast, **tokens) if billed else 0.0})
    return out


def add(totals: dict, response, ttl: str = "5m") -> list[dict]:
    """Add one API response to a session's running totals. Returns its runs."""
    found = runs(response, ttl)
    for r in found:
        if not r["billed"]:
            continue
        for k in TOKEN_KEYS:
            totals[k] = totals.get(k, 0) + r[k]
        if r["cost"] is None:
            totals["unpriced"] = totals.get("unpriced", 0) + r["input"] + r["output"] + r["cache_read"] + r["cache_write"]
        else:
            totals["cost"] = round(totals.get("cost", 0.0) + r["cost"], 6)
    return found
