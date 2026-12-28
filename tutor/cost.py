"""What a reply used, and roughly what it cost; and what was spent, by day and month.

One reply can take more than one model run: the answer itself, a summary of older context when a long
session is compacted, and a second model when the first one declines. The API lists every run in
`usage.iterations`; the counts at the top of `usage` leave some of them out (a compaction run, a model
that declined), so the totals here are summed over the runs.

The dollar figure is an estimate from Anthropic's published prices per million tokens
(https://platform.claude.com/docs/en/about-claude/pricing, as read in December 2026). It leaves out
discounts, US-only routing (1.1x) and the credit the API gives back after a fallback, so the Claude Console
is the place for what was actually billed.

What was spent is kept in costs.jsonl in the data folder, one line for each reply, scan or draft (see record). Each new
day, the lines of the days before are added up to one line a day for each session and file, so that it stays small. How
much a month may cost before the learner is told so is a line there as well (see set_limit).
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

from . import store
from .log import log

# Model id, input price, output price, and what reading from the prompt cache costs as a share of the input price.
_PRICES = [
    ("claude-fable-5-2", 8.0, 40.0, 0.025), ("claude-mythos-5-2", 8.0, 40.0, 0.025),
    ("claude-fable-5-1", 10.0, 50.0, 0.025), ("claude-mythos-5-1", 10.0, 50.0, 0.025),
    ("claude-fable-5", 10.0, 50.0, 0.1), ("claude-mythos-5", 10.0, 50.0, 0.1),
    ("claude-opus-5-6", 4.0, 20.0, 0.05), ("claude-opus-5-5", 4.0, 20.0, 0.05),
    ("claude-opus-5", 5.0, 25.0, 0.1), ("claude-opus-4-8", 5.0, 25.0, 0.1), ("claude-opus-4-7", 5.0, 25.0, 0.1),
    ("claude-opus-4-6", 5.0, 25.0, 0.1), ("claude-opus-4-5", 5.0, 25.0, 0.1),
    ("claude-sonnet-5-6", 2.0, 10.0, 0.05), ("claude-sonnet-5-5", 2.0, 10.0, 0.05),
    ("claude-sonnet-5", 2.0, 10.0, 0.1), ("claude-sonnet-4-6", 3.0, 15.0, 0.1),
    ("claude-haiku-5-5", 0.10, 0.50, 0.1), ("claude-haiku-4-5", 1.0, 5.0, 0.1),
]

WRITE_5M, WRITE_1H = 1.25, 2.0  # writing to the prompt cache, as a multiple of the input price
FAST_MODELS = ("claude-fable-5-2", "claude-mythos-5-2", "claude-opus-5-5", "claude-opus-5")
FAST = 2.0                      # fast mode: twice the input and output price
HAIKU_LONG = ("claude-haiku-5-5", 100_000, 5.0)  # prompts over 100,000 tokens cost five times as much
# A request declined before it produced anything is free, except in these categories.
BILLED_REFUSALS = {"bio", "frontier_llm", "reasoning_extraction"}

TOKEN_KEYS = ("input", "output", "cache_read", "cache_write", "cache_write_1h")


def blank() -> dict:
    """A session's running totals. `cache_write_1h` is the part of `cache_write` kept for an hour; `unpriced`
    counts tokens that ran on models with no price listed here (`unpriced_models`), which the dollar figure leaves out."""
    return {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "cache_write_1h": 0, "cost": 0.0,
            "unpriced": 0, "unpriced_models": []}


def _is(model: str, name: str) -> bool:
    """Whether this is that model, by its id or its id with a date. (Not by any longer one: "claude-opus-5-7" would be
    another model, at another price.)"""
    return re.fullmatch(rf"{re.escape(name)}(-\d{{8}})?", model) is not None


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
            # (A new list: copies of the totals share the old one.)
            totals["unpriced_models"] = sorted({*totals.get("unpriced_models", ()), r["model"] or "a model with no name"})
        else:
            totals["cost"] = round(totals.get("cost", 0.0) + r["cost"], 6)
    return found


# ---------------------------------------------------------------------------
# What was spent
# ---------------------------------------------------------------------------

KINDS = ("session", "scan", "draft")
_COUNTS = ("input", "output", "cache_read", "cache_write", "cost", "unpriced")


def _file() -> Path:
    return store.DATA_DIR / "costs.jsonl"


def since(before: dict, after: dict) -> dict:
    """What was used between two states of the same running totals, for record()."""
    used = {k: after.get(k, 0) - before.get(k, 0) for k in (*TOKEN_KEYS, "cost", "unpriced")}
    return {**used, "unpriced_models": after.get("unpriced_models", []) if used["unpriced"] else []}


def record(what: str, subject_id: str, ref: str, used: dict) -> None:
    """Enter what a piece of work has cost: a reply in a session ("session"; "close" for the summary written when one is
    closed), pages of a scan ("scan") or a drafted course map ("draft"). ref says which one: the session's id, the
    material's or the file's name. used: what this piece alone used, in the shape of blank() (see since).

    Never raises: a figure that can't be kept mustn't cost anybody a reply. It reads and writes files, so call it in a
    thread (asyncio.to_thread) from anything that runs on the event loop."""
    try:
        line = _line(store.study_date().isoformat(), subject_id, what, ref, used)
        if line:
            with store._lock:
                _merge_days_before(line["day"])
                store.append_lines(_file(), [line])
    except Exception as e:  # noqa: BLE001 - see above
        log.warning(f"What a {what} cost couldn't be written down ({type(e).__name__}: {e}).")


def _line(day: str, subject_id: str, what: str, ref: str, used: dict) -> dict | None:
    """One entry of the file; None if nothing was used."""
    counts = {k: round(used[k], 6) for k in _COUNTS if (used.get(k) or 0) > 0}
    models = {"unpriced_models": list(used["unpriced_models"])} if used.get("unpriced_models") else {}
    now = datetime.now().isoformat(timespec="seconds")
    return {"t": now, "day": day, "subject": subject_id, "what": what, "ref": ref, **counts, **models} if counts else None


def set_limit(dollars: float | None) -> None:
    """How much a month may cost before the learner is told so (by the page); None: however much. Nothing stops at it. It is
    a line among what was spent, so that it holds on every device: the last one counts."""
    store.append_lines(_file(), [{"t": datetime.now().isoformat(timespec="seconds"), "limit": dollars}])


def _entries() -> list[dict]:
    """What is in the file, but for lines that somebody has changed into something else."""
    return [e for e in store.read_lines(_file()) if isinstance(e.get("day", ""), str)
            and all(isinstance(e.get(k, 0), (int, float)) for k in _COUNTS)
            and isinstance(e.get("limit"), (int, float, type(None)))]


_merged = ""  # the day whose first entry has been made: what came before it has been added up


def _merge_days_before(day: str) -> None:
    """Add up the entries of earlier days: one for each day, session and file is enough to keep."""
    global _merged
    if _merged == day:
        return
    entries, out = _entries(), {}
    for e in entries:
        key = (e.get("day"), e.get("subject"), e.get("what"), e.get("ref"))
        if key[0] and key[0] < day and key in out:
            into = out[key]
            into.update({k: round(into.get(k, 0) + e.get(k, 0), 6) for k in _COUNTS if into.get(k) or e.get(k)})
            if e.get("unpriced_models"):
                into["unpriced_models"] = sorted({*into.get("unpriced_models", ()), *e["unpriced_models"]})
        else:
            out[key if key[0] and key[0] < day else id(e)] = dict(e)
    if len(out) < len(entries):
        store.write_text(_file(), "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in out.values()))
    _merged = day


def fill() -> int:
    """The first time, enter what earlier sessions and scans have cost, as far as it was saved with them. Returns how
    many entries that made. Safe to call at every start: a line in the file says that it has been done."""
    entries = _entries()
    if any(e.get("filled") for e in entries) or not store.DATA_DIR.exists():  # (the very first start)
        return 0
    had: dict[str, dict] = {}  # what has been entered for a session already, by its replies since the app was started
    for e in entries:
        so_far = had.setdefault(str(e.get("ref")), {})
        so_far.update({k: so_far.get(k, 0) + e.get(k, 0) for k in _COUNTS})
    lines, folders = [], [store.subjects_root() / s["id"] for s in store.list_subjects()]
    # The latest first: one of them may be carried on in a moment, and its next reply enters itself.
    for path in sorted((p for d in folders for p in d.glob("sessions/*.state.json")), key=lambda p: p.name, reverse=True):
        session = path.name.removesuffix(".state.json")
        try:
            used, day = (store._read_object(path, None) or {}).get("usage"), store.session_date(session) or _changed(path)
        except (store.DamagedFile, OSError):
            continue
        if isinstance(used, dict):
            lines.append(_line(day, path.parent.parent.name, "session", session, since(had.get(session, {}), used)))
    for path in (p for d in folders for p in d.glob("materials/*.json")):
        try:
            about = store._summary(path) or {}
            day = str(about.get("added") or "")[:10] or _changed(path)
        except (store.DamagedFile, OSError):
            continue
        if isinstance(about.get("read_by"), dict):  # a scan that Claude read
            lines.append(_line(day, path.parent.parent.name, "scan", path.stem, {"cost": about["read_by"].get("cost")}))
    lines = [x for x in lines if x]
    store.append_lines(_file(), [*lines, {"filled": True}])
    return len(lines)


def _changed(path: Path) -> str:
    return store.study_date(datetime.fromtimestamp(path.stat().st_mtime)).isoformat()


def spent(months: int = 3) -> dict:
    """What was spent today and in each of the last months, newest first, back to the first one with anything in it:
    {today, months: [{month, cost, by: {session, scan, draft}}], unpriced: [models with no price, not in the figures],
    limit: see set_limit}."""
    today = store.study_date()
    count = today.year * 12 + today.month - 1  # months since the year 0
    wanted = [f"{(count - i) // 12}-{(count - i) % 12 + 1:02d}" for i in range(months)]
    every = _entries()
    entries = [e for e in every if e.get("day", "")[:7] >= wanted[-1]]
    first = min((e["day"][:7] for e in entries), default=wanted[0])
    by = {m: dict.fromkeys(KINDS, 0.0) for m in wanted if m >= min(first, wanted[0])}
    for e in entries:
        if e["day"][:7] in by:
            by[e["day"][:7]][e["what"] if e.get("what") in KINDS else "session"] += e.get("cost", 0)
    return {"today": round(sum(e.get("cost", 0) for e in entries if e["day"] == today.isoformat()), 2),
            "months": [{"month": m, "cost": round(sum(kinds.values()), 2), "by": {k: round(v, 2) for k, v in kinds.items()}}
                       for m, kinds in by.items()],
            "unpriced": sorted({m for e in entries for m in e.get("unpriced_models", ())}),
            "limit": next((e["limit"] for e in reversed(every) if "limit" in e), None)}
