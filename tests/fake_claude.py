"""A stand-in for the Claude Messages API, for stress-testing the tutor app without real API calls.

It behaves like a minimal tutor and can be told to misbehave by what the learner says:
  "slow"    stream a long reply slowly (for interrupting and talking over it); "draw slowly" and "board slowly"
            write those boards at about the pace Claude does
  "look up WORDS"   say a word first, then search the materials for them, then answer
  "board"   put a wide table on the board
  "long"    a very long reply
  "error"   answer HTTP 500 five times in a row (more than the app's own retries), then answer; the count
            starts again after half a minute without one, so each test run sees the same thing
  "overload" answer HTTP 529 (overloaded)
  "refuse"  stop with a refusal
  "done" / "finished" / "next"   tick off the current step via complete_plan_task (read from the app's /api/today); one that is
                               done with the tutor has a topic recorded along with it (record_progress)
  "I got N out of M" / "N of M"  record that score for the last scored step via complete_plan_task
  "more time"   set_day_time +60 for today
  "view page N of NAME"   look at that page of a material as printed, via view_page
  "reading"     say nothing and keep listening (keep_listening), as while a question is read out
  "right" / "wrong"   log a first attempt at a question (log_answer), then a word about it
  "answered"    show a question already answered, the learner's choice and the right one marked
  "quiz"        show a question with choices to tap
Notes from the app ("[App: ...]") get a short spoken reply, and the start of a session a greeting.

It also answers the two requests the app makes outside a session:
  a scanned PDF to write out   made-up text for each page, slowly enough to watch; the first request that
                               carries exactly five pages is refused once (HTTP 400), so a 13-page scan fails
                               part-way and then finishes when tried again
  a course map to draft        a small made-up course, with one module's numbers left out

    python fake_claude.py 8798 http://127.0.0.1:8766
"""

import asyncio
import base64
import io
import json
import re
import sys
import time
import urllib.request

import pypdf
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

APP = "http://127.0.0.1:8766"  # the app this stands in for Claude to (asked for today's plan, see today)
app = FastAPI()
count = {"n": 0, "errors": 0, "error_at": 0.0, "scan_refused": False}
DRAFT = {
    "provider": "Summit Review",
    "units": [
        {"code": "U1", "title": "Leases", "modules": [
            {"code": "U1-M1", "title": "Lessee accounting", "videos": 3, "video_min": 48, "mcqs": 30, "tbss": 2},
            {"code": "U1-M2", "title": "Lessor accounting", "videos": 0, "video_min": 0, "mcqs": 0, "tbss": 0}]},
        {"code": "U2", "title": "Bonds", "modules": [
            {"code": "U2-M1", "title": "Bonds payable", "videos": 2, "video_min": 30, "mcqs": 25, "tbss": 0}]},
    ],
    "exams": [{"code": "ME1", "title": "Mini exam 1", "minutes": 60, "simulated": False, "after": "U2", "covers": ["U1", "U2"]}],
}
log: list[dict] = []
# A test that runs this in its own process (see page_app.py) can add replies of its own: words the learner says -> a
# function of (what they said, a number to make ids from) giving (blocks, stop_reason, seconds between pieces). For example
#     fake_claude.script["show leases"] = lambda said, n: ([THINKING, tool("show_on_board", {...}, f"toolu_{n}")], "tool_use", 0)
script: dict = {}


def today() -> dict:
    with urllib.request.urlopen(f"{APP}/api/today", timeout=10) as r:
        return json.load(r)["view"]


def message(blocks, stop_reason, n):
    yield {"type": "message_start", "message": {
        "id": f"msg_fake_{n}", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
        "content": [], "stop_reason": None, "stop_sequence": None,
        "usage": {"input_tokens": 1000, "output_tokens": 1, "cache_read_input_tokens": 9000,
                  "cache_creation_input_tokens": 0}}}
    for i, (start, deltas) in enumerate(blocks):
        yield {"type": "content_block_start", "index": i, "content_block": start}
        for d in deltas:
            yield {"type": "content_block_delta", "index": i, "delta": d}
        yield {"type": "content_block_stop", "index": i}
    yield {"type": "message_delta", "delta": {"stop_reason": stop_reason, "stop_sequence": None},
           "usage": {"output_tokens": 50}}
    yield {"type": "message_stop"}


THINKING = ({"type": "thinking", "thinking": "", "signature": ""}, [{"type": "signature_delta", "signature": "sig"}])


def tool(name, args, tid, chunk=24):
    """A tool call, its input arriving in pieces as it does from Claude. A call that speaks has its words (`say`) first."""
    raw = json.dumps(args)
    return ({"type": "tool_use", "id": tid, "name": name, "input": {}},
            [{"type": "input_json_delta", "partial_json": raw[i:i + chunk]} for i in range(0, len(raw), chunk)])


def text(s, chunk=12):
    return ({"type": "text", "text": ""}, [{"type": "text_delta", "text": s[i:i + chunk]} for i in range(0, len(s), chunk)])


def last_text(messages) -> str:
    m = messages[-1]
    c = m["content"]
    if isinstance(c, str):
        return c
    return " ".join(b.get("text", "") for b in c if b.get("type") == "text")


def last_tool_results(messages) -> str:
    c = messages[-1]["content"]
    if isinstance(c, list):
        return " ".join(str(b.get("content", "")) for b in c if b.get("type") == "tool_result")
    return ""


def scored_task(messages) -> str | None:
    for m in reversed(messages):
        c = m["content"]
        s = c if isinstance(c, str) else " ".join(b.get("text", "") for b in c if b.get("type") == "text")
        found = re.search(r"task_id ([\w-]+)", s)
        if found:
            return found.group(1)
    return None


def scanned(body) -> int | None:
    """How many pages of a scan a request asks to have written out; None if it isn't such a request."""
    content = body["messages"][-1]["content"]
    if not isinstance(content, list) or "=== PAGE n ===" not in last_text(body["messages"]):
        return None
    doc = next((b for b in content if b.get("type") == "document"), None)
    if doc is None:
        return None
    return len(pypdf.PdfReader(io.BytesIO(base64.b64decode(doc["source"]["data"]))).pages)


def shapes(message) -> list:
    """The kinds of block in a message, with those inside each tool result."""
    c = message["content"]
    if not isinstance(c, list):
        return ["text"]
    return [[b["type"], [x.get("type") for x in b["content"]]] if b.get("type") == "tool_result" and isinstance(b.get("content"), list)
            else b.get("type") for b in c]


def plan(messages, n):
    """(blocks, stop_reason, delay_per_chunk). For the delay also a function: nothing follows the first piece of a tool call
    until it says so."""
    results = last_tool_results(messages)
    if results and not last_text(messages).strip():
        nxt = re.search(r"Next step \(the app now shows it\): \[([\w-]+)\] ([^(]+)", results)
        if "last item planned for today" in results:
            return [THINKING, text("Great work today. That's everything; tomorrow we pick up the next module.")], "end_turn", 0
        if nxt:
            return [THINKING, text(f"Recorded. Next up: {nxt.group(2).strip()}. Let's go.")], "end_turn", 0
        return [THINKING, text("Done. Take a look at the board.")], "end_turn", 0
    role = messages[-1]["role"]
    said = last_text(messages)
    while said.startswith(("[App:", "[The learner", "[The reader")) and "]\n" in said:
        said = said.split("]\n", 1)[1]  # the app's notes come first (one quotes the tutor): match only what the learner said
    low = said.lower()
    for words, reply in script.items():
        if words.lower() in low and role == "user":
            return reply(said, n)
    if role == "system":
        return [THINKING, tool("save_session_summary", {"say": "Good work today. Look over the last question before next time.",
                                                         "summary": "Stress test session.", "next_start": "Next module",
                                                         "modules": ["F2-M5"], "weak_spots": [], "open_items": []},
                                f"toolu_{n}")], "tool_use", 0
    if said.startswith(("[The learner has just started", "[The reader has just started")):
        return [THINKING, text("Hello. What do you remember from last time?")], "end_turn", 0
    if said.startswith("[App:"):
        if "tapped Begin" in said:
            return [THINKING, tool("show_on_board", {"say": "Here is today. Ready for the warm-up?", "title": "Today", "content": "1. Warm-up\n2. The plan"}, f"toolu_{n}")], "tool_use", 0
        if "first attempt" in said and "ask for" in said:
            return [THINKING, text("Nice. How many did you get right on the first try?")], "end_turn", 0
        if "last step planned for today" in said:
            return [THINKING, text("That was the last step. Let's wrap up.")], "end_turn", 0
        return [THINKING, text("Got it. Carry on with the next step on your card.")], "end_turn", 0
    pace = 0.03 if "slow" in low else 0  # "draw slowly", "board slowly": to watch a board being written
    if "overload" in low:
        return "overload", None, 0
    if "reading" in low:
        return [THINKING, tool("keep_listening", {}, f"toolu_{n}")], "tool_use", 0
    if re.search(r"\b(right|wrong)\b", low):
        count["question"] = count.get("question", 0) + 1
        right = "wrong" not in low
        return [THINKING, tool("log_answer", {"say": "Yes. Why does that follow?" if right else "Not quite. What made you pick it?",
                                              "set": "F2-M5-mcq", "question": f"MCQ-{count['question']}",
                                              "correct": right}, f"toolu_{n}")], "tool_use", 0
    if "answered" in low:
        content = ("**MCQ-08564** Which is a difference between the income tax basis and GAAP?\n\n"
                   "```answered\nA. The tax basis excludes nontaxable revenue [picked]\nB. GAAP needs detailed tax "
                   "disclosures\nC. The tax basis needs no lease disclosures\nD. Some items are recognised in different "
                   "periods [correct]\n```")
        return [THINKING, tool("show_on_board", {"say": "Here is that one again. What does D have that A doesn't?", "title": "MCQ-08564", "content": content}, f"toolu_{n}")], "tool_use", 0
    if "quiz" in low:
        content = ("Which basis recognises revenue when cash is received?\n\n"
                   "```choices\nA. Accrual basis\nB. Cash basis\nC. Modified accrual\nD. Income tax basis\n```")
        return [THINKING, tool("show_on_board", {"say": "Which basis is it?", "title": "Question", "content": content}, f"toolu_{n}")], "tool_use", 0
    page = re.search(r"view page (\d+) of (.+)", said, re.IGNORECASE)
    if page:
        return [THINKING, tool("view_page", {"file": page.group(2).strip(" ."), "page": int(page.group(1))}, f"toolu_{n}")], "tool_use", 0
    if "error" in low:
        if time.time() - count["error_at"] > 30:
            count["errors"] = 0
        count["error_at"] = time.time()
        count["errors"] += 1
        if count["errors"] % 6:  # fail five times in a row (outlasting the SDK's retries), then answer
            return "error", None, 0
    if "refuse" in low:
        return [THINKING], "refusal", 0
    if "look up" in low:
        return [THINKING, text("Let me find that."), tool("search_materials", {"query": low.split("look up", 1)[1].strip(" .") or "revenue"},
                                                          f"toolu_{n}")], "tool_use", 0
    if "slow" in low and not re.search(r"\b(draw|board)\b", low):
        return [THINKING, text("This is a slow reply. " * 25, chunk=6)], "end_turn", 0.08
    if "long" in low:
        return [THINKING, text("Here is a very long explanation. " * 120)], "end_turn", 0
    if "draw" in low:  # one board with every kind of drawing
        content = (
            "**Thayer Co.** sold $12,000 of goods on account, 2/10, n/30.\n\n"
            '```taccount\n{"accounts":[{"name":"Accounts receivable","debits":[["Beg. bal.",5000],["Sale",12000]],'
            '"credits":[["Collected",11760],["Discount",240]]},{"name":"Cash","debits":[["Beg. bal.",3000],'
            '["Collected",11760]]}]}\n```\n\n'
            '```entry\n{"date":"Jan 5","lines":[["Cash","?",null],["Sales discounts",240,null],'
            '["Accounts receivable",null,12000]],"memo":"Paid within the discount period"}\n```\n\n'
            '```calc\n{"lines":[["Invoice",12000],["Less 2% discount",-240],["Cash received",11760,"final"]],"prefix":"$"}\n```\n\n'
            '```timeline\n{"points":[["Dec 31, Y1","Balance sheet date"],{"at":"Jan 15, Y2","label":"Customer goes bankrupt",'
            '"mark":true},["Feb 20, Y2","Statements issued"]],"spans":[{"from":0,"to":2,"label":"Subsequent events period"}]}\n```\n\n'
            '```flow\n{"steps":["Identify the contract","Identify the performance obligations","Determine the price",'
            '"Allocate the price","Recognize revenue"],"direction":"across"}\n```\n\n'
            '```tree\n{"q":"Did the condition exist at the balance sheet date?","yes":"Type I: adjust the statements",'
            '"no":{"q":"Is it material?","yes":"Type II: disclose only","no":"Nothing to do"}}\n```\n\n'
            '```chart\n{"type":"line","title":"Bond carrying value","labels":["Y1","Y2","Y3","Y4","Y5"],'
            '"series":[{"name":"Carrying value","values":[92278,93890,95599,97411,100000]},'
            '{"name":"Face value","values":[100000,100000,100000,100000,100000]}],"prefix":"$"}\n```\n\n'
            '```chart\n{"type":"bar","labels":["Q1","Q2","Q3","Q4"],"values":[12000,18500,9400,15200],"prefix":"$"}\n```\n\n'
            "```trap\nThe discount is **2% of the invoice**, not of the balance.\n```\n\n"
            "```choices\nA. $11,760\nB. $12,000\nC. $240\nD. $11,520\n```\n\n"
            '```svg\n<svg viewBox="0 0 600 120"><title>Number line</title><line x1="30" y1="60" x2="570" y2="60" '
            'stroke="#1f2328" stroke-width="2"/><circle cx="150" cy="60" r="6" fill="#2f5d50"/><text x="150" y="95" '
            'font-size="16" text-anchor="middle">Day 10</text><circle cx="450" cy="60" r="6" fill="#a33a2b"/>'
            '<text x="450" y="95" font-size="16" text-anchor="middle">Day 30</text></svg>\n```'
        )
        return [THINKING, tool("show_on_board", {"say": "This is every drawing there is. What is missing from the entry?",
                                                 "title": "Every drawing", "content": content}, f"toolu_{n}")], "tool_use", pace
    if "journal" in low:  # a realistic board: a problem, then the entry, numbers in their own columns
        content = ("**Thayer Co.** sells $12,000 of goods on account, 2/10, n/30, and the customer pays within 10 days.\n\n"
                   "| Account | Debit | Credit |\n|---|---|---|\n| Accounts receivable | $12,000 | |\n| Sales revenue | | $12,000 |\n\n"
                   "What entry records the payment?")
        return [THINKING, tool("show_on_board", {"say": "They paid within ten days. What entry records it?", "title": "Question 12", "content": content}, f"toolu_{n}")], "tool_use", 0
    if "add to it" in low:
        content = ("**Payment within the discount period**\n\n| Account | Debit | Credit |\n|---|---|---|\n"
                   "| Cash | $11,760 | |\n| Sales discounts | 240 | |\n| Accounts receivable | | $12,000 |")
        return [THINKING, tool("show_on_board", {"say": "So here is the payment.", "content": content, "mode": "append"}, f"toolu_{n}")], "tool_use", 0
    if "board" in low:
        rows = "\n".join(f"| {i} | Account {i} with a fairly long name | ${i * 1234:,} | ${i * 777:,} | note {'x' * 30} |" for i in range(1, 40))
        table = "| # | Account | Debit | Credit | Note |\n|---|---|---|---|---|\n" + rows
        return [THINKING, tool("show_on_board", {"say": "Take a look at the board.", "title": "Big table", "content": table}, f"toolu_{n}")], "tool_use", pace
    if "more time" in low:
        v = today()
        return [THINKING, tool("set_day_time", {"date": v["date"], "minutes": v["budget"] + 60}, f"toolu_{n}")], "tool_use", 0
    score = re.search(r"(\d+)\s*(?:out of|of|/)\s*(\d+)", low)
    if score and scored_task(messages):
        return [THINKING, tool("complete_plan_task", {"task_id": scored_task(messages), "correct": int(score.group(1)),
                                                       "total": int(score.group(2))}, f"toolu_{n}")], "tool_use", 0
    if any(w in low for w in ("done", "finished", "next")):
        v = today()
        step = next((s for s in v.get("steps", []) if s["task"] == v.get("current")), None)
        if step:
            shown = [] if step["where"] == "course" else [tool("record_progress", {
                "say": "", "module": step["module"] or "Everything so far", "topic": f"Main ideas of {step['module'] or 'it all'}",
                "status": "Practised with support", "evidence": "Explained them with a hint.", "learner_words": said[:40],
                "independent": False}, f"toolu_{n}r")]
            return [THINKING, *shown, tool("complete_plan_task", {"task_id": step["task"]}, f"toolu_{n}")], "tool_use", 0
    return [THINKING, text(f"You said: {said[:80]}. Tell me more.")], "end_turn", 0


@app.post("/v1/messages")
async def messages(req: Request):
    body = await req.json()
    count["n"] += 1
    n = count["n"]
    pages = scanned(body)
    if pages is not None:
        log.append({"n": n, "last": f"a scan of {pages} pages to write out", "plan": "pages"})
        await asyncio.sleep(1.5)
        if pages == 5 and not count["scan_refused"]:
            count["scan_refused"] = True
            return JSONResponse({"type": "error", "error": {"type": "invalid_request_error", "message": "fake refusal of five pages"}},
                                status_code=400)
        said = "\n\n".join(f"=== PAGE {i} ===\nScanned page {i} of this part. Deferred revenue is a liability until earned.\n\n"
                             "| Account | Debit | Credit |\n|---|---|---|\n| Cash | 100 | |" for i in range(1, pages + 1))
        blocks, stop, delay = [text(said, chunk=400)], "end_turn", 0
    elif (body.get("output_config") or {}).get("format"):
        log.append({"n": n, "last": str(body["messages"][-1]["content"])[:200], "plan": "a course map draft"})
        await asyncio.sleep(1)
        blocks, stop, delay = [text(json.dumps(DRAFT), chunk=400)], "end_turn", 0
    else:
        blocks, stop, delay = plan(body["messages"], n)
        log.append({"n": n, "last": str(body["messages"][-1]["content"])[:200], "plan": stop or blocks,
                    "shapes": shapes(body["messages"][-1])})
    if blocks == "error":
        return JSONResponse({"type": "error", "error": {"type": "api_error", "message": "fake server error"}}, status_code=500)
    if blocks == "overload":
        return JSONResponse({"type": "error", "error": {"type": "overloaded_error", "message": "fake overload"}}, status_code=529)

    async def stream():
        for e in message(blocks, stop, n):
            yield f"event: {e['type']}\ndata: {json.dumps(e)}\n\n"
            if callable(delay):
                while e.get("delta", {}).get("type") == "input_json_delta" and not delay():
                    await asyncio.sleep(0.02)
            elif delay and e["type"] == "content_block_delta":
                await asyncio.sleep(delay)

    return StreamingResponse(stream(), media_type="text/event-stream")


@app.get("/fake/log")
async def get_log():
    return {"count": count["n"], "log": log[-30:]}


@app.get("/v1/models/{model}")
async def model(model: str):
    return {"type": "model", "id": model, "display_name": model, "created_at": "2026-01-01T00:00:00Z"}


if __name__ == "__main__":
    APP = sys.argv[2] if len(sys.argv) > 2 else APP
    uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]) if len(sys.argv) > 1 else 8798, log_level="warning")
