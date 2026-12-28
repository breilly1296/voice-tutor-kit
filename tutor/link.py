"""What a day planner may read of one subject: what it is for, how long each day's study is, what comes next, what was done,
and the exams. One MCP tool, read_study, in a server of its own beside the app (python -m tutor.link).

It only reads: nothing here writes a data file, and on Google Cloud its account couldn't (see deploy.ps1). There Google lets
in only whoever was given access; on this computer it answers only this computer. The planner is told by notice.py when
the answer has changed.

study() needs nothing of the MCP library, so that the app can work the answer out too without loading it.
"""

from __future__ import annotations

import os
from datetime import date, datetime, timedelta
from statistics import median_low
from typing import Any

from . import config, store
from . import plan as P
from .log import log, setup as setup_logging

DAYS = 14             # how far ahead the days are given, and how far back what was done
NEXT = 20             # so many of the steps to come
LEFT_OPEN_MIN = 480   # a session logged as longer than this was left open: nobody knows how long they studied in it
TOO_SHORT_MIN = 5     # what was ticked off beyond the time in sessions counts from here


def study(subject_id: str | None = None, today: date | None = None) -> dict[str, Any]:
    """All of it: {goal, plan, next, days, items}, each left out when there is nothing to say. today: by the calendar, not by
    the study day, which begins hours later: a planner that asks at three in the morning wants the day ahead."""
    sid = subject_id or config.LINK_SUBJECT
    if not sid or not store.get_subject(sid):
        raise LookupError("There is no such subject to read.")
    today = today or datetime.now().date()
    pl = P.load_plan(sid)
    out: dict[str, Any] = {"days": _done(sid, pl, today)}
    if pl and P._d(pl["exam_date"]) >= today:
        P.bring_up_to(pl, sid, today)
        out |= {"goal": _goal(sid, pl, today), "plan": _by_day(pl, today), "next": _next(pl, today), "items": _dates(sid, pl, today)}
    return {k: v for k, v in out.items() if v}


def _name(subject_id: str) -> str:
    return store.get_subject(subject_id).get("name") or subject_id


def _usual_week(pl: dict, today: date) -> int:
    """The minutes of a usual week from today to the exam: what most Mondays have, and most Tuesdays, and so on. The settings
    alone don't say it, since somebody who never studies on a Sunday has given each Sunday a time of its own."""
    left = [today + timedelta(days=n) for n in range((P._d(pl["exam_date"]) - today).days)]
    usual = [pl["weekday_min"]] * 5 + [pl["weekend_min"]] * 2  # (for a day of the week that doesn't come any more)
    return sum(median_low([P.budget(pl, d) for d in left if d.weekday() == n] or [usual[n]]) for n in range(7))


def _goal(sid: str, pl: dict, today: date) -> dict:
    hours = round(_usual_week(pl, today) / 60, 1)
    status = P.summary(pl, today, days=0)["status"]
    return {"name": _name(sid), "date": pl["exam_date"], "hours": int(hours) if hours == int(hours) else hours,
            **({} if status == "exam_today" else {"onPace": status != "behind"})}


def _open(pl: dict) -> dict[str, dict]:
    return {t["id"]: t for t in pl["tasks"] if P.is_open(t)}


def _scheduled(pl: dict, today: date) -> list[tuple[str, dict]]:
    """What is planned from today on, in order: (day, entry)."""
    return [(day, e) for day in sorted(pl["schedule"]) if day >= today.isoformat() for e in pl["schedule"][day]]


def _by_day(pl: dict, today: date) -> list[dict]:
    """How long each day's study is, all of it, also once a part is done. A simulated exam isn't in it: that is among the
    dates (_dates). A day without study has no line."""
    last, sat = today + timedelta(days=DAYS - 1), {t["id"] for t in pl["tasks"] if P.is_sitting(t)}
    minutes: dict[str, int] = {}
    done = [(e["date"], e) for e in pl.get("log", []) if e["date"] == today.isoformat()]
    for day, e in done + _scheduled(pl, today):
        if day <= last.isoformat() and e["task"] not in sat:
            minutes[day] = minutes.get(day, 0) + e["minutes"]
    return [{"date": day, "minutes": n} for day, n in sorted(minutes.items()) if n]


def _next(pl: dict, today: date) -> list[dict]:
    """The steps to come, in the order of the plan. One that is spread over several days is there once, with all that is left
    of it."""
    by_id, link = _open(pl), {"link": config.SITE} if config.SITE else {}
    ids = dict.fromkeys(e["task"] for _, e in _scheduled(pl, today))
    steps = [by_id[i] for i in ids if i in by_id and not P.is_sitting(by_id[i])]
    return [{"title": t["title"], "minutes": max(1, P.remaining(t)), **link} for t in steps[:NEXT]]


def _dates(sid: str, pl: dict, today: date) -> list[dict]:
    """The exam, and the simulated ones before it. (The date of a book is when to have finished it: nowhere to be.) The app
    doesn't know at what time any of them is. event: the real one is something to be at, whatever the time; a simulated one
    is something to do that day, wherever the planner finds room for it."""
    if P.is_book(pl):
        return []
    sittings = [t for t in pl["tasks"] if P.is_sitting(t)]
    out = [{"id": f"{sid}/exam", "title": f"{_name(sid)} exam", "date": pl["exam_date"], "event": True,
            **({"minutes": max(t["minutes"] for t in sittings)} if sittings else {})}]  # (they are as long as the real one)
    on: dict[str, str] = {}
    for day, e in _scheduled(pl, today):
        on.setdefault(e["task"], day)
    out += [{"id": f"{sid}/{t['id']}", "title": f"{_name(sid)}: {t['title']}", "date": on[t["id"]], "minutes": t["minutes"]}
            for t in sittings if P.is_open(t) and t["id"] in on]
    return sorted(out, key=lambda x: (x["date"], x["id"]))


def _done(sid: str, pl: dict | None, today: date) -> list[dict]:
    """What was really done: a line for each session, with when it began. What was ticked off on a day beyond the time in its
    sessions, on the course platform say, is one more line, without a time. (Much of what is ticked off was done in a session,
    so the two are never added up.)"""
    first, out, in_sessions = today - timedelta(days=DAYS - 1), [], {}
    for e in store.load_progress(sid)["log"]:
        start, minutes = store.session_start(e.get("session")), e.get("minutes") or 0
        if start is None or not 0 < minutes <= LEFT_OPEN_MIN:
            continue
        day = store.study_date(start).isoformat()
        in_sessions[day] = in_sessions.get(day, 0) + minutes
        if start.date() >= first:
            out.append({"date": start.date().isoformat(), "start": f"{start:%H:%M}", "minutes": minutes})
    ticked: dict[str, int] = {}
    for e in (pl or {}).get("log", []):
        ticked[e["date"]] = ticked.get(e["date"], 0) + e["minutes"]
    out += [{"date": day, "minutes": more} for day, n in ticked.items()
            if day >= first.isoformat() and (more := n - in_sessions.get(day, 0)) >= TOO_SHORT_MIN]
    return sorted(out, key=lambda x: (x["date"], x.get("start", "")))


# ---------------------------------------------------------------------------
# The server
# ---------------------------------------------------------------------------

ABOUT = ("What the learner studies and when, as JSON. goal: the exam, its date, the hours a week they plan to study, and whether "
         "all the work still fits before it. plan: the minutes of study on each of the next 14 days. next: the steps to come, in "
         "order. days: what was done in the last 14 days. items: the exams. Only reads.")


def app(hosted: bool = False):
    """The server, as an ASGI app: the tool is at /mcp."""
    from mcp.server import MCPServer
    from mcp.server.mcpserver.exceptions import ToolError
    from mcp.server.transport_security import TransportSecuritySettings
    from mcp.types import ToolAnnotations

    server = MCPServer("Voice Tutor", version="1", log_level="WARNING")

    @server.tool(title="Study plan", description=ABOUT,
                 annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
    def read_study() -> dict[str, Any]:
        try:
            return study()
        except Exception as e:
            log.exception(f"The study plan could not be read ({type(e).__name__})")
            raise ToolError("The study plan can't be read just now.")  # (all that the planner is told) from None

    # Every request stands by itself: the server sleeps between them. The check of the name it is reached by is for a server on
    # one's own computer (see server._host_allowed); hosted, Google has let the caller in before a request gets here.
    return server.streamable_http_app(
        stateless_http=True, json_response=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False) if hosted else None)


def main() -> None:
    import uvicorn

    setup_logging()
    hosted = bool(os.environ.get("K_SERVICE"))  # set by Cloud Run
    problems = config.PROBLEMS + ([] if config.LINK_SUBJECT else ["TUTOR_LINK_SUBJECT isn't set: which subject may be read?"])
    if problems:
        for p in problems:
            log.error(p)
        raise SystemExit("The link can't start until this is fixed (settings are in the .env file).")
    host, port = ("0.0.0.0", config.PORT) if hosted else ("127.0.0.1", config.PORT + 1)  # (beside the app itself)
    print(f"Voice Tutor's link: http://{host}:{port}/mcp", flush=True)
    uvicorn.run(app(hosted), host=host, port=port, log_level="warning", log_config=None)


if __name__ == "__main__":
    main()
