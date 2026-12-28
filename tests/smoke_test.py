"""Offline checks (no API calls): storage, progress rules, materials search, board rendering.

    .venv\\Scripts\\python tests\\smoke_test.py
"""

import asyncio
import os
import sys
import tempfile
from datetime import timedelta
from pathlib import Path

tmp = tempfile.mkdtemp()
os.environ["TUTOR_DATA_DIR"] = tmp
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tutor import store  # noqa: E402
from tutor.ingest import ingest_file  # noqa: E402
from tutor.prompts import build_system  # noqa: E402
from tutor.session import subject_index  # noqa: E402
from tutor.board import render_html  # noqa: E402
from tutor.tools import ToolContext  # noqa: E402


async def main():
    s = store.create_subject("Test Subject", "A test.")
    sid = s["id"]
    store.import_topics(sid, [
        {"section": "Part 1", "module": "M1 Basics", "topic": "Accrued expenses"},
        {"section": "Part 1", "module": "M1 Basics", "topic": "Deferred revenue"},
        {"section": "Part 1", "module": "M2 Later", "topic": "Treasury stock: cost method"},
    ])
    notes = Path(tmp) / "notes.md"
    notes.write_text("# Chapter 1\n\nAccrued expenses are recorded before cash is paid.\n\n"
                     "Problem 7: Greentree Legal provided services worth $14,500 on account.\n", encoding="utf-8")
    info = ingest_file(sid, notes)
    assert info["page_count"] == 1, info

    ctx = ToolContext(sid, "sess-1", lambda: subject_index(sid), lambda: 5)

    r = await ctx.run("search_materials", {"query": "Greentree 14,500"})
    assert not r.is_error and "Greentree" in r.content, r.content
    r = await ctx.run("read_pages", {"file": "notes", "start_page": 1})
    assert "Problem 7" in r.content, r.content
    r = await ctx.run("read_pages", {"file": "nope", "start_page": 1})
    assert r.is_error

    # Malformed input is rejected, not run.
    r = await ctx.run("record_progress", {"module": "M1", "topic": "Accrued expenses"})
    assert r.is_error and "INVALID_JSON" in r.content

    # Demonstrated requires independent work.
    r = await ctx.run("record_progress", {"module": "M1", "topic": "Accrued expenses", "status": "Demonstrated",
                                          "evidence": "Solved with hints", "independent": False})
    assert r.is_error, r.content
    r = await ctx.run("record_progress", {"module": "M1", "topic": "Accrued expenses", "status": "Demonstrated",
                                          "evidence": "Greentree problem 7 solved", "independent": True})
    assert not r.is_error, r.content
    t = store.find_topic(store.load_progress(sid), "M1 Basics", "Accrued expenses")
    assert t["status"] == "Demonstrated" and t["module"] == "M1 Basics", t

    # Retention can't be confirmed in the same session...
    r = await ctx.run("record_progress", {"module": "M1 Basics", "topic": "Accrued expenses",
                                          "status": "Retention confirmed", "evidence": "again", "independent": True})
    assert r.is_error and "Demonstrated earlier today" in r.content, r.content
    # ...but can in one a week later. (Sooner than that it shows little.)
    prog = store.load_progress(sid)
    shown = store.find_topic(prog, "M1 Basics", "Accrued expenses")
    shown["demonstrated"] = shown["updated"] = (store.study_date() - timedelta(days=7)).isoformat()
    store.save_progress(sid, prog)
    later = ToolContext(sid, "sess-2", lambda: subject_index(sid), lambda: 5)
    r = await later.run("record_progress", {"module": "M1", "topic": "accrued expenses",
                                            "status": "Retention confirmed", "evidence": "again", "independent": True})
    assert not r.is_error, r.content
    # Not straight from Not started.
    r = await later.run("record_progress", {"module": "M1", "topic": "Deferred revenue",
                                            "status": "Retention confirmed", "evidence": "x", "independent": True})
    assert r.is_error

    # Unknown topics are added to their module.
    r = await ctx.run("record_progress", {"module": "M2", "topic": "Treasury stock: par value method",
                                          "status": "Practised with support", "evidence": "with hints",
                                          "independent": False})
    assert not r.is_error and "new topic" in r.content, r.content
    topics = [t["topic"] for t in store.load_progress(sid)["topics"]]
    assert topics.index("Treasury stock: par value method") == topics.index("Treasury stock: cost method") + 1

    r = await ctx.run("save_session_summary", {"summary": "Covered accruals.", "next_start": "Deferred revenue",
                                               "weak_spots": ["direction of cash"], "open_items": [], "modules": ["M1"]})
    assert not r.is_error and ctx.summary_saved
    prog = store.load_progress(sid)
    assert prog["left_off"]["next_start"] == "Deferred revenue" and prog["log"][0]["minutes"] == 5

    html = render_html("**Dr** Cash\n\n| Account | Dr | Cr |\n|---|---|---|\n| Cash | 100 | |\n\n<script>alert(1)</script>")
    assert "<table>" in html and "<script>" not in html, html

    system = build_system(store.get_subject(sid), prog, [{"name": "notes.md", "page_count": 1, "sections": [], "contents": ""}], "accruals")
    text = system[0]["text"]
    assert "Accrued expenses: Retention confirmed" in text and "): Deferred revenue" in text.split("Where you left off (")[1]
    print("All smoke tests passed.")


asyncio.run(main())
