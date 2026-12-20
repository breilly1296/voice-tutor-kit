"""What the app reads from a PDF beyond its plain text, and what it asks Claude to read for it. No real API
calls: a local stand-in answers as the Messages API would.

- a table of figures keeps its columns; ordinary and two-column text are left alone
- the tutor's view_page tool brings one page of a PDF into the conversation, as printed
- a scanned PDF waits, with an estimate, until the learner asks for Claude to read it; a reading that fails
  or is stopped keeps the pages it has, and carries on from them without paying twice
- the course map can be checked, saved and drafted from the Materials tab

    .venv\\Scripts\\python tests\\reader_test.py
"""

import asyncio
import base64
import io
import json
import os
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

import pypdf
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

PORT = 8799
ROOT = Path(__file__).resolve().parent.parent
tmp = Path(tempfile.mkdtemp())
os.environ.update(
    TUTOR_DATA_DIR=str(tmp / "data"),
    ANTHROPIC_API_KEY="test-key",
    ANTHROPIC_BASE_URL=f"http://127.0.0.1:{PORT}",
    ELEVENLABS_API_KEY=" ",
    TUTOR_IDLE_CLOSE_HOURS="0",
    TUTOR_READER_MODEL="claude-haiku-5-5",  # not the tutor's model, to see that the setting is the one used
)
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from pdf_maker import lines, make_pdf, table  # noqa: E402

# ---------------------------------------------------------------------------
# The stand-in for Claude
# ---------------------------------------------------------------------------

seen: list[dict] = []
behave: dict = {}  # how the stand-in should misbehave; each test sets what it needs
mock = FastAPI()

DRAFT = {
    "provider": "Summit Review",
    "units": [
        {"code": "U1", "title": "Leases", "modules": [
            {"code": "U1-M1", "title": "Lessee accounting", "videos": 3, "video_min": 48, "mcqs": 30, "tbss": 2},
            {"code": "U1-M2", "title": "Lessor accounting", "videos": 0, "video_min": 0, "mcqs": 0, "tbss": 0}]},
        {"code": "U2", "title": "Bonds", "modules": [
            {"code": "U2-M1", "title": "Bonds payable", "videos": 2, "video_min": 30, "mcqs": 25, "tbss": 0}]},
    ],
    "exams": [
        {"code": "ME1", "title": "Mini exam 1", "minutes": 60, "simulated": False, "after": "U2", "covers": ["U1", "U2"]},
        {"code": "SE1", "title": "Simulated exam 1", "minutes": 240, "simulated": True, "after": "", "covers": []},
    ],
}


def page_text(n: int) -> str:
    if n == 3:
        return "BLANK"
    if n == 5:
        return "Schedule of balances\n\n| Account | Debit |\n|---|---|\n| Cash | 100 |"
    return f"Scanned page {n}. The lessee records lease number {n}."


def sse(events):
    for e in events:
        yield f"event: {e['type']}\ndata: {json.dumps(e)}\n\n"


def message(model, blocks, stop_reason):
    events = [{"type": "message_start", "message": {
        "id": f"msg_{len(seen)}", "type": "message", "role": "assistant", "model": model, "content": [],
        "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 8000, "output_tokens": 1}}}]
    for i, (start, deltas) in enumerate(blocks):
        events.append({"type": "content_block_start", "index": i, "content_block": start})
        events += [{"type": "content_block_delta", "index": i, "delta": d} for d in deltas]
        events.append({"type": "content_block_stop", "index": i})
    events += [{"type": "message_delta", "delta": {"stop_reason": stop_reason, "stop_sequence": None},
                "usage": {"output_tokens": 5000}}, {"type": "message_stop"}]
    return events


def text(s):
    return ({"type": "text", "text": ""}, [{"type": "text_delta", "text": s[i:i + 400]} for i in range(0, len(s), 400)])


def tool(name, args, tid):
    return ({"type": "tool_use", "id": tid, "name": name, "input": {}},
            [{"type": "input_json_delta", "partial_json": json.dumps(args)}])


THINKING = ({"type": "thinking", "thinking": "", "signature": ""}, [{"type": "signature_delta", "signature": "sig"}])


def scanned_pages(body) -> list[int] | None:
    """Which pages of the test scan a request carries (each page of it is as many points over 600 wide as
    its number), or None for a request with no PDF at the top of its last message."""
    content = body["messages"][-1]["content"]
    doc = next((b for b in content if isinstance(b, dict) and b.get("type") == "document"), None) \
        if isinstance(content, list) else None
    if doc is None:
        return None
    pdf = pypdf.PdfReader(io.BytesIO(base64.b64decode(doc["source"]["data"])))
    return [round(float(p.mediabox.width)) - 600 for p in pdf.pages]


@mock.post("/v1/messages")
async def messages(req: Request):
    body = await req.json()
    entry = {"body": body, "beta": req.headers.get("anthropic-beta", ""), "pages": scanned_pages(body)}
    seen.append(entry)
    model, pages = body["model"], entry["pages"]
    reply = lambda blocks, stop="end_turn": StreamingResponse(sse(message(model, blocks, stop)),  # noqa: E731
                                                              media_type="text/event-stream")
    if behave.get("refuse"):
        return reply([], "refusal")
    if (body.get("output_config") or {}).get("format"):  # a course map to draft
        return reply([text(behave.get("draft") or json.dumps(DRAFT))])
    if pages is not None:  # scanned pages to write out
        if behave.get("delay"):
            await asyncio.sleep(behave["delay"])
        if set(pages) & behave.get("fail", set()):
            return JSONResponse({"type": "error", "error": {"type": "invalid_request_error", "message": "made-up failure"}},
                                status_code=400)
        if len(pages) >= behave.get("cut", 10**6):
            return reply([text("=== PAGE 1 ===\nCut off")], "max_tokens")
        said = [f"=== PAGE {i} ===\n{page_text(n)}" for i, n in enumerate(pages, start=1)]
        if len(pages) == behave.get("short"):
            behave.pop("short")
            said = said[:-1]  # one page fewer than asked for
        if behave.get("bare") and len(pages) == 1:
            said = [page_text(pages[0])]  # no page line at all
        return reply([text("\n\n".join(said))])
    # Otherwise: a tutoring turn.
    last = body["messages"][-1]
    words = last["content"] if isinstance(last["content"], str) else " ".join(
        b.get("text", "") for b in last["content"] if isinstance(b, dict) and b.get("type") == "text")
    if isinstance(last["content"], list) and last["content"] and last["content"][0].get("type") == "tool_result":
        return reply([THINKING, text("The 4,100 sits in the second year's column.")])
    if "page 2" in words:
        return reply([THINKING, tool("view_page", {"file": "Book", "page": 2}, f"toolu_{len(seen)}")], "tool_use")
    return reply([THINKING, text("Hello.")])


def scan(pages: int, tall: int = 792) -> bytes:
    """A PDF of pages with nothing on them, which is what a scan is to a text extractor. `tall` makes two
    scans of the same length different files."""
    w = pypdf.PdfWriter()
    for n in range(1, pages + 1):
        w.add_blank_page(width=600 + n, height=tall)
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


def new_requests(since: int) -> list[dict]:
    return seen[since:]


def main():  # noqa: C901, PLR0915 - one long script, read top to bottom
    api = uvicorn.Server(uvicorn.Config(mock, host="127.0.0.1", port=PORT, log_level="warning"))
    threading.Thread(target=api.run, daemon=True).start()
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", PORT), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.1)

    import anthropic
    from fastapi.testclient import TestClient

    from tutor import attachments, config, ingest, plan, reader, server, store
    from tutor import session as S
    from tutor.ingest import ScannedPdf, ingest_file
    from tutor.materials import pdf_pages, read_file
    from tutor.session import TutorSession, subject_index
    from tutor.tools import TOOLS, ToolContext

    assert config.READER_MODEL == "claude-haiku-5-5" and config.MODEL == "claude-opus-5-5"
    sid = store.create_subject("Reader Subject")["id"]
    folder = tmp / "files"
    folder.mkdir()

    def run(coro):
        """Run to the end, then close the API client: it belongs to the event loop that used it."""
        async def go():
            try:
                return await coro
            finally:
                await S.close_client()
        return asyncio.run(go())

    def fresh_client():
        assert S._client is None, "an API client was left open by an earlier step"

    # --- 1. A table keeps its columns; other pages are left as they were -----------------------------------
    figures = [["Account", "Year 1", "Year 2"], ["Cash", "12,000", "9,500"], ["Receivables", "8,250", ""],
               ["Inventory", "", "4,100"], ["Payables", "3,000", "2,750"], ["Total", "23,250", "16,350"]]
    prose = ["Lease accounting", "", "A lessee records a right-of-use asset and a lease liability.",
             "In 2021 the company leased 3 trucks for 5 years at 6 percent.", "Payments of 1,200 fall due on day 1 of",
             "each of the 60 months, and 2 renewals of 12 months are available."]
    left = ["In 2019 the board met 4 times.", "It approved 12 leases in all,", "worth 3,400 in total, and",
            "deferred 2 others to 2020."]
    right = ["The 2020 rate was 5 percent.", "By 2021 it had risen to 7,", "and 9 of the 12 leases", "were renewed for 36 months."]
    (folder / "Book.pdf").write_bytes(make_pdf([
        lines(prose), table(figures, [72, 300, 420]), lines(left, x=72) + lines(right, x=330), []]))
    pages, tables = read_file(folder / "Book.pdf")
    assert len(pages) == 4 and list(tables) == ["2"], (len(pages), list(tables))
    # A page set in two columns with a few figures at its foot stays as plain text: laid out, its columns
    # would be interleaved line by line.
    foot = table([["Cash", "12,000"], ["Stock", "4,100"], ["Total", "16,100"]], [72, 200], top=720 - 16 * 9)
    (folder / "Columns.pdf").write_bytes(make_pdf([
        lines(left + left, x=72) + lines(right + right, x=330) + foot, table(figures, [72, 300, 420])]))
    assert list(read_file(folder / "Columns.pdf")[1]) == ["2"]
    # Plain text can't say which column a lone figure belongs to; laid out, it can.
    assert "Receivables 8,250" in pages[1] and "Inventory 4,100" in pages[1], pages[1]
    row = {line.split()[0]: line for line in tables["2"].splitlines() if line.strip()}
    year1, year2 = row["Account"].index("Year 1"), row["Account"].index("Year 2")
    assert abs(row["Receivables"].index("8,250") - year1) <= 2 and abs(row["Inventory"].index("4,100") - year2) <= 2, tables["2"]
    assert row["Inventory"].index("4,100") > row["Receivables"].index("8,250") + 5
    assert pages[3] == "", "the blank page has no text"

    info = ingest_file(sid, folder / "Book.pdf")
    assert info["page_count"] == 4
    listed = store.list_materials(sid)[0]
    assert listed["table_pages"] == 1 and "read_by" not in listed, listed
    index = subject_index(sid)
    assert index.search("Receivables")[0]["page"] == 2, "search still works on the page's plain text"
    shown = index.read("Book", 1, 4)
    assert shown.count("[This page has a table; its columns are spaced as printed.]") == 1
    assert row["Inventory"] in shown and "A lessee records" in shown and "it may be a picture or a scan" in shown
    # A record made before tables were kept reads exactly as it did.
    old = dict(store.load_material_records(sid)[0])
    old.pop("tables")
    from tutor.materials import MaterialIndex
    assert "Receivables 8,250" in MaterialIndex([old]).read("Book", 2, 2)

    # --- 2. One page of a PDF, and the tutor's tool for seeing it as printed -------------------------------
    one = pypdf.PdfReader(io.BytesIO(pdf_pages(folder / "Book.pdf", [2])))
    assert len(one.pages) == 1 and "Receivables" in one.pages[0].extract_text()
    assert [t["name"] for t in TOOLS][:3] == ["search_materials", "read_pages", "view_page"]

    ctx = ToolContext(subject_id=sid, session_id="sess-view", get_index=lambda: subject_index(sid), minutes_elapsed=lambda: 0)
    r = asyncio.run(ctx.run("view_page", {"file": "Book", "page": 2}))
    assert not r.is_error and r.content.startswith("Book.pdf, page 2 of 4") and len(r.blocks) == 1, (r.content, r.blocks)
    ref = r.blocks[0]
    assert ref["type"] == "attachment" and ref["kind"] == "pdf" and ref["name"] == "Book page 2.pdf", ref
    again = asyncio.run(ctx.run("view_page", {"file": "Book", "page": 2}))
    assert again.blocks == r.blocks, "the same page a second time is the same file, not another copy"
    kept = [p for p in attachments.files_dir(sid, "sess-view").iterdir() if p.suffix == ".pdf"]
    assert len(kept) == 1, kept
    stored = [{"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "is_error": False,
                                            "content": [{"type": "text", "text": r.content}, *r.blocks]}]}]
    sent = attachments.expand(sid, "sess-view", stored)
    inner = sent[0]["content"][0]["content"]
    assert [b["type"] for b in inner] == ["text", "document"], inner
    assert inner[1]["source"]["type"] == "base64" and inner[1]["source"]["media_type"] == "application/pdf"
    assert base64.b64decode(inner[1]["source"]["data"]) == kept[0].read_bytes()
    assert attachments.expand(sid, "sess-view", stored) == sent, "the same bytes on every request"
    assert stored[0]["content"][0]["content"][1] == ref, "what is saved with the session stays a small reference"

    bad = asyncio.run(ctx.run("view_page", {"file": "Book", "page": 9}))
    assert bad.is_error and "pages 1 to 4" in bad.content, bad.content
    assert asyncio.run(ctx.run("view_page", {"file": "No such file", "page": 1})).is_error
    (folder / "Notes.md").write_text("# Notes\n\nPlain text.", encoding="utf-8")
    ingest_file(sid, folder / "Notes.md")
    note = asyncio.run(ctx.run("view_page", {"file": "Notes", "page": 1}))
    assert note.is_error and "isn't a PDF" in note.content, note.content

    # Through a whole session: the page goes back inside the tool's result, and is the same on later requests.
    async def collect(session, kind, said=""):
        return [e async for e in session.turn(kind, said)]

    fresh_client()
    session = TutorSession(sid)
    assert "view_page" in [t["name"] for t in session.tool_defs] and "view_page shows you one page" in session.system[0]["text"]
    run(collect(session, "start"))
    start = len(seen)
    events = run(collect(session, "message", "Which year is the 4,100 in? Look at page 2."))
    assert [e for e in events if e["type"] == "error"] == [], events
    assert any(e["type"] == "status" and "Looking at the page" in e.get("text", "") for e in events), \
        [e for e in events if e["type"] != "text"]
    asked, answered = new_requests(start)
    result = answered["body"]["messages"][-1]["content"][0]
    assert result["type"] == "tool_result" and [b["type"] for b in result["content"]] == ["text", "document"], result
    page_sent = result["content"][1]["source"]["data"]
    assert "Receivables" in pypdf.PdfReader(io.BytesIO(base64.b64decode(page_sent))).pages[0].extract_text()
    run(collect(session, "message", "Thanks."))
    later = seen[-1]["body"]["messages"]
    assert later[:len(answered["body"]["messages"])] == answered["body"]["messages"], "history must be append-only"
    restored = TutorSession.restore(session.id)
    assert restored.messages[-4]["content"][0]["content"][1]["type"] == "attachment", restored.messages[-4]

    # --- 3. Splitting Claude's reply into pages ------------------------------------------------------------
    assert reader.split_pages("=== PAGE 1 ===\nOne\n\n=== PAGE 2 ===\nBLANK\n=== PAGE 3 ===\nThree\n", 3) == ["One", "", "Three"]
    assert reader.split_pages("=== PAGE 1 ===\nOne", 2) is None, "a page short"
    assert reader.split_pages("=== PAGE 1 ===\nOne\n=== PAGE 3 ===\nThree", 2) is None, "numbered wrongly"
    assert reader.split_pages("Just the text", 1) == ["Just the text"] and reader.split_pages("  ", 1) is None
    assert reader.split_pages("a line saying === PAGE 2 === inside text\n=== PAGE 1 ===\nOne", 1) == ["One"]

    # --- 4. A scanned PDF is recognised, priced, and read only when asked ----------------------------------
    (folder / "Scan.pdf").write_bytes(scan(13))
    try:
        ingest_file(sid, folder / "Scan.pdf")
        raise AssertionError("a scan was read in as if it had text")
    except ScannedPdf as e:
        assert e.pages == 13 and "It is a scan (13 pages of pictures)" in str(e), str(e)
    est = reader.estimate(13)
    per_page = (reader.PAGE_IN * 0.10 + reader.PAGE_OUT * 0.50) / 1e6  # Claude Haiku 5.5's prices
    assert est == {"model": "claude-haiku-5-5", "pages": 13, "dollars": round(13 * per_page, 2)}, est
    config.READER_MODEL = "claude-opus-5-5"
    assert reader.estimate(200)["dollars"] == round(200 * (reader.PAGE_IN * 4 + reader.PAGE_OUT * 20) / 1e6, 2)
    config.READER_MODEL = "some-model-with-no-price"
    assert reader.estimate(10)["dollars"] is None
    config.READER_MODEL = "claude-haiku-5-5"

    fresh_client()
    start = len(seen)
    progress: list[int] = []
    info = run(reader.read_scan(sid, folder / "Scan.pdf", "Scan.pdf", 13, progress=progress.append))
    reqs = new_requests(start)
    assert sorted(r["pages"] for r in reqs) == [list(range(1, 9)), list(range(9, 14))], [r["pages"] for r in reqs]
    b = reqs[0]["body"]
    assert b["model"] == "claude-haiku-5-5" and b["output_config"] == {"effort": "low"} and "thinking" not in b, b.keys()
    assert b["fallbacks"] == "default" and "server-side-fallback-2026-07-01" in reqs[0]["beta"]
    assert b["stream"] is True and "tools" not in b and "system" not in b
    content = b["messages"][0]["content"]
    assert [c["type"] for c in content] == ["document", "text"], "the PDF comes before the instructions"
    assert content[0]["source"]["media_type"] == "application/pdf" and "=== PAGE n ===" in content[1]["text"]
    assert info["page_count"] == 13 and not info["replaced"] and progress[0] == 0 and progress[-1] == 13, (info, progress)
    rec = next(r for r in store.load_material_records(sid) if r["name"] == "Scan.pdf")
    assert rec["pages"][0] == page_text(1) and rec["pages"][2] == "" and rec["pages"][12] == page_text(13), rec["pages"]
    assert "| Cash | 100 |" in rec["pages"][4]
    # Two requests, each 8,000 tokens in and 5,000 out at Haiku's prices: $0.0066, shown as a cent.
    assert rec["read_by"] == {"model": "claude-haiku-5-5", "pages": 13, "cost": 0.01}, rec["read_by"]
    assert subject_index(sid).search("lease number 11")[0]["page"] == 11
    assert not list(store.uploads_dir(sid).glob(".read-*")), "nothing is kept once the material is saved"
    assert store.list_materials(sid)[-1]["read_by"]["model"] == "claude-haiku-5-5"

    # A request that fails: the pages that did come back are kept, and the next try reads only the others.
    (folder / "Second.pdf").write_bytes(scan(13, tall=793))
    behave["fail"] = {12}
    start = len(seen)
    try:
        run(reader.read_scan(sid, folder / "Second.pdf", "Second.pdf", 13))
        raise AssertionError("a failed request went unnoticed")
    except anthropic.BadRequestError:
        pass
    digest = ingest.file_digest(folder / "Second.pdf")
    kept_pages, spent = ingest.load_partial(sid, digest)
    assert sorted(kept_pages) == list(range(1, 9)) and abs(spent - 0.0033) < 1e-9, (sorted(kept_pages), spent)
    assert not any(r["name"] == "Second.pdf" for r in store.load_material_records(sid))
    behave.clear()
    fresh_client()
    start = len(seen)
    info = run(reader.read_scan(sid, folder / "Second.pdf", "Second.pdf", 13))
    assert [r["pages"] for r in new_requests(start)] == [list(range(9, 14))], "only the pages not yet read"
    rec = next(r for r in store.load_material_records(sid) if r["name"] == "Second.pdf")
    assert rec["pages"][7] == page_text(8) and rec["pages"][8] == page_text(9) and rec["read_by"]["cost"] == 0.01
    assert ingest.load_partial(sid, digest) == ({}, 0.0)

    # A reply that is a page short, or is cut off, is asked for again in two halves.
    (folder / "Third.pdf").write_bytes(scan(8, tall=794))
    behave["short"] = 8
    fresh_client()
    start = len(seen)
    run(reader.read_scan(sid, folder / "Third.pdf", "Third.pdf", 8))
    assert [r["pages"] for r in new_requests(start)] == [list(range(1, 9)), [1, 2, 3, 4], [5, 6, 7, 8]]
    rec = next(r for r in store.load_material_records(sid) if r["name"] == "Third.pdf")
    assert [p for p in rec["pages"]] == ["" if n == 3 else page_text(n) for n in range(1, 9)]
    assert rec["read_by"]["cost"] == 0.01, "the reply that couldn't be used was still paid for, and is counted"

    (folder / "Fourth.pdf").write_bytes(scan(2, tall=795))
    behave.update(cut=2, bare=True)
    fresh_client()
    start = len(seen)
    run(reader.read_scan(sid, folder / "Fourth.pdf", "Fourth.pdf", 2))
    assert [r["pages"] for r in new_requests(start)] == [[1, 2], [1], [2]]
    rec = next(r for r in store.load_material_records(sid) if r["name"] == "Fourth.pdf")
    assert rec["pages"] == [page_text(1), page_text(2)], "a single page with no page line is taken as that page"
    behave.clear()

    # Claude declines, or finds nothing: said plainly, nothing saved.
    (folder / "Fifth.pdf").write_bytes(scan(2, tall=796))
    behave["refuse"] = True
    fresh_client()
    try:
        run(reader.read_scan(sid, folder / "Fifth.pdf", "Fifth.pdf", 2))
        raise AssertionError("a refusal went unnoticed")
    except reader.ReaderError as e:
        assert str(e).startswith("Claude declined to read pages 1 to 2"), str(e)
    behave.clear()
    (folder / "Empty.pdf").write_bytes(scan(3, tall=797)[:])
    only_blank = pypdf.PdfWriter()
    for _ in range(2):
        only_blank.add_blank_page(width=603, height=797)  # both are "page 3", which the stand-in reads as blank
    out = io.BytesIO()
    only_blank.write(out)
    (folder / "Empty.pdf").write_bytes(out.getvalue())
    fresh_client()
    try:
        run(reader.read_scan(sid, folder / "Empty.pdf", "Empty.pdf", 2))
        raise AssertionError("a file with nothing on it became a material")
    except reader.ReaderError as e:
        assert "found nothing printed" in str(e), str(e)
    assert not any(r["name"] in ("Fifth.pdf", "Empty.pdf") for r in store.load_material_records(sid))

    # Stopping: the requests on their way finish and are kept; no new ones start.
    (folder / "Long.pdf").write_bytes(scan(30, tall=798))
    stop = {"now": False}
    fresh_client()
    start = len(seen)
    done = run(reader.read_scan(sid, folder / "Long.pdf", "Long.pdf", 30,
                                        progress=lambda n: stop.update(now=n > 0), should_stop=lambda: stop["now"]))
    assert done is None and len(new_requests(start)) == 3, [r["pages"] for r in new_requests(start)]
    assert len(ingest.load_partial(sid, ingest.file_digest(folder / "Long.pdf"))[0]) == 24

    # --- 5. The same, in the app: the file waits with its estimate until the learner says to read it -------
    sub = store.create_subject("Scans In The App")["id"]
    uploads = store.uploads_dir(sub)
    fresh_client()

    def wait(c):
        for _ in range(400):
            d = c.get(f"/api/subjects/{sub}").json()
            if not any(j["status"] in ("processing", "reading") for j in d["jobs"]):
                return d
            time.sleep(0.05)
        raise AssertionError("a file was still being read after twenty seconds")

    def upload(c, name, data):
        r = c.post(f"/api/subjects/{sub}/materials", files=[("files", (name, data, "application/pdf"))])
        assert r.status_code == 200, r.text
        return wait(c)

    def files():
        return sorted(p.name for p in uploads.iterdir())

    with TestClient(server.app, base_url="http://127.0.0.1:8765", headers={"X-Requested-With": "XMLHttpRequest"}) as c:
        start = len(seen)
        d = upload(c, "Handout.pdf", scan(13, tall=800))
        assert d["materials"] == [] and len(d["jobs"]) == 1, d
        job = d["jobs"][0]
        assert job["status"] == "scanned" and job["pages"] == 13 and job["read"] == 0 and job["can_read"], job
        assert job["estimate"] == reader.estimate(13) and set(job) <= set(server._JOB_SHOWN), job
        assert len(seen) == start, "nothing is sent to Claude until the learner asks"
        assert len(files()) == 1 and files()[0].startswith(server._INCOMING), files()

        # The same file added again while it waits takes the first one's place.
        d = upload(c, "Handout.pdf", scan(13, tall=800))
        assert len(d["jobs"]) == 1 and d["jobs"][0]["id"] != job["id"] and len(files()) == 1, (d["jobs"], files())
        job = d["jobs"][0]
        assert c.post(f"/api/subjects/{sub}/jobs/nope/read").status_code == 404

        # A failure part-way: the job says so, keeps what was read, and offers the rest at its own price.
        behave["fail"] = {10}
        r = c.post(f"/api/subjects/{sub}/jobs/{job['id']}/read")
        assert r.status_code == 200 and r.json()["status"] == "reading", r.text
        d = wait(c)
        failed = d["jobs"][0]
        assert failed["status"] == "error" and failed["can_read"] and failed["read"] == 8, failed
        assert "Claude couldn't take the request (error 400)" in failed["error"] and "8 pages already read are kept" in failed["error"]
        assert failed["estimate"] == reader.estimate(5) and d["materials"] == []
        behave.clear()
        start = len(seen)
        assert c.post(f"/api/subjects/{sub}/jobs/{job['id']}/read").status_code == 200
        d = wait(c)
        assert d["jobs"] == [] and [m["name"] for m in d["materials"]] == ["Handout.pdf"], d
        assert [r["pages"] for r in new_requests(start)] == [list(range(9, 14))]
        assert d["materials"][0]["read_by"] == {"model": "claude-haiku-5-5", "pages": 13, "cost": 0.01}
        assert files() == ["Handout.pdf"], "the original is kept under its own name; nothing else is left"
        assert not server.jobs and not server._incoming
        # The stored original is what view_page shows a page of.
        rec = store.load_material_records(sub)[0]
        assert store.original_pdf(sub, rec) == uploads / "Handout.pdf"
        seen_page = asyncio.run(ToolContext(subject_id=sub, session_id="sess-scan", get_index=lambda: subject_index(sub),
                                            minutes_elapsed=lambda: 0).run("view_page", {"file": "Handout", "page": 4}))
        assert not seen_page.is_error and seen_page.blocks[0]["kind"] == "pdf", seen_page.content

        # Stop: the pages on their way are kept, and the file waits to be carried on at the price of the rest.
        behave["delay"] = 0.4
        d = upload(c, "Long.pdf", scan(30, tall=801))
        job = d["jobs"][0]
        start = len(seen)
        assert c.post(f"/api/subjects/{sub}/jobs/{job['id']}/read").status_code == 200
        for _ in range(100):  # until the first three requests are on their way
            if len(seen) >= start + 3:
                break
            time.sleep(0.02)
        assert c.delete(f"/api/subjects/{sub}/jobs/{job['id']}").json() == {"ok": True}
        now = c.get(f"/api/subjects/{sub}").json()["jobs"][0]
        assert now["status"] == "reading" and now["stop"] is True, now
        r = c.post(f"/api/subjects/{sub}/materials", files=[("files", ("Long.pdf", scan(30, tall=801), "application/pdf"))])
        assert r.status_code == 409 and "still reading" in r.json()["detail"], r.text
        d = wait(c)
        stopped = d["jobs"][0]
        assert stopped["status"] == "scanned" and stopped["read"] == 24 and stopped["stop"] is False, stopped
        assert stopped["estimate"] == reader.estimate(6)
        behave.clear()
        start = len(seen)
        assert c.post(f"/api/subjects/{sub}/jobs/{job['id']}/read").status_code == 200
        d = wait(c)
        assert [r["pages"] for r in new_requests(start)] == [list(range(25, 31))]
        assert sorted(m["name"] for m in d["materials"]) == ["Handout.pdf", "Long.pdf"] and d["jobs"] == []

        # Dismissed, or left for half a day: the waiting copy goes. Pages already read stay for a later try.
        d = upload(c, "Other.pdf", scan(4, tall=802))
        job = d["jobs"][0]
        assert any(n.startswith(server._INCOMING) for n in files())
        assert c.delete(f"/api/subjects/{sub}/jobs/{job['id']}").json() == {"ok": True}
        assert c.get(f"/api/subjects/{sub}").json()["jobs"] == [] and files() == ["Handout.pdf", "Long.pdf"], files()
        assert c.post(f"/api/subjects/{sub}/jobs/{job['id']}/read").status_code == 404
        d = upload(c, "Other.pdf", scan(4, tall=802))
        server.jobs[d["jobs"][0]["id"]]["since"] -= server.SCAN_KEPT_S + 1
        assert c.get(f"/api/subjects/{sub}").json()["jobs"] == [] and files() == ["Handout.pdf", "Long.pdf"], files()
        assert not server.jobs and not server._incoming

        # A PDF that is damaged is still an ordinary failure, with nothing to read and nothing kept.
        d = upload(c, "Broken.pdf", b"%PDF-1.4 not really")
        assert d["jobs"][0]["status"] == "error" and "can_read" not in d["jobs"][0], d["jobs"]
        assert files() == ["Handout.pdf", "Long.pdf"]
        c.delete(f"/api/subjects/{sub}/jobs/{d['jobs'][0]['id']}")

        # --- 6. The course map: checked, saved and drafted from the Materials tab ---------------------------
        assert c.get(f"/api/subjects/{sub}/plan").json() == {"exists": False, "has_course": False}
        assert c.get(f"/api/subjects/{sub}/plan/calendar").json() == {"exists": False, "has_course": False}
        got = c.get(f"/api/subjects/{sub}/course").json()
        assert got == {"exists": False, "text": "", "errors": [], "warnings": [], "summary": "", "has_plan": False}, got

        def put(text_, check=False):
            r = c.put(f"/api/subjects/{sub}/course{'?check=1' if check else ''}", json={"text": text_})
            assert r.status_code == 200, r.text
            return r.json()

        r = put('{"units": [')
        assert not r["saved"] and r["errors"][0].startswith("This isn't valid JSON yet"), r
        r = put(json.dumps({"units": [{"code": "U1", "title": "Leases", "modules": [{"code": "U1-M1"}]}]}))
        assert not r["saved"] and r["errors"] == ['module U1-M1 needs a "title"'], r
        assert not plan.course_path(sub).exists(), "a map the planner can't use is never written"

        typed = ('{\n    "provider": "Summit Review",\n    "units": [\n        {"code": "U1", "title": "Leases", "modules": [\n'
                 '            {"code": "U1-M1", "title": "Lessee accounting", "video_min": 48, "mcqs": 30}\n        ]}\n    ]\n}')
        r = put(typed, check=True)
        assert not r["saved"] and r["errors"] == [] and r["summary"] == "1 units, 1 modules, 0 exams, for Summit Review", r
        assert not plan.course_path(sub).exists(), "checking doesn't save"
        r = put(typed)
        assert r["saved"] and r["has_plan"] is False and r["summary"].startswith("1 units"), r
        assert plan.course_path(sub).read_text(encoding="utf-8") == typed + "\n", "saved as it was typed"
        got = c.get(f"/api/subjects/{sub}/course").json()
        assert got["exists"] and got["text"] == typed + "\n" and got["errors"] == [], got
        assert c.get(f"/api/subjects/{sub}/plan").json() == {"exists": False, "has_course": True}, "the Plan tab can appear"
        assert c.get(f"/api/subjects/{sub}/plan/calendar").json() == {"exists": False, "has_course": True}
        assert plan.load_course(sub)["units"][0]["modules"][0]["mcqs"] == 30

        # A draft from pasted text: asked of the tutor's model, to a fixed shape; the gaps it marks are taken
        # out; it comes back checked and is not saved.
        start = len(seen)
        r = c.post(f"/api/subjects/{sub}/course/draft", json={"source": "Unit 1 Leases: Lessee accounting (3 videos, 48 min)"})
        assert r.status_code == 200, r.text
        draft = r.json()
        b = new_requests(start)[0]["body"]
        assert b["model"] == "claude-opus-5-5" and b["fallbacks"] == "default" and "tools" not in b
        fmt = b["output_config"]["format"]
        assert b["output_config"]["effort"] == "medium" and fmt["type"] == "json_schema" and fmt["schema"] == reader.COURSE_SCHEMA
        assert "Never estimate" in b["system"] and "<source>\nUnit 1 Leases" in b["messages"][0]["content"]
        made = json.loads(draft["text"])
        assert made["provider"] == "Summit Review" and set(made) == {"provider", "units", "exams"}
        m1, m2 = made["units"][0]["modules"]
        assert m1 == {"code": "U1-M1", "title": "Lessee accounting", "videos": 3, "video_min": 48, "mcqs": 30, "tbss": 2}
        assert m2 == {"code": "U1-M2", "title": "Lessor accounting"}, "what the source didn't give is left out, not set to 0"
        assert made["exams"] == [
            {"code": "ME1", "title": "Mini exam 1", "minutes": 60, "after": "U2", "covers": ["U1", "U2"]},
            {"code": "SE1", "title": "Simulated exam 1", "minutes": 240, "simulated": True}], made["exams"]
        assert draft["errors"] == [] and draft["summary"] == "2 units, 3 modules, 2 exams, for Summit Review", draft
        assert draft["note"] == ("Not stated in what you gave, so left out: video minutes for U1-M2; question counts for "
                                 "U1-M2. Add them from your course's own pages before saving: the plan schedules only "
                                 "the time it is told about."), draft["note"]
        assert draft["cost"] == round((8000 * 4 + 5000 * 20) / 1e6, 4)
        assert plan.course_path(sub).read_text(encoding="utf-8") == typed + "\n", "a draft is never saved by itself"
        assert put(draft["text"])["saved"] and len(plan.load_course(sub)["units"]) == 2

        # A draft can start from a material's own contents page and page headers.
        start = len(seen)
        mat = c.get(f"/api/subjects/{sub}").json()["materials"][0]
        r = c.post(f"/api/subjects/{sub}/course/draft", json={"material_id": mat["id"]})
        assert r.status_code == 200 and f"From the study material {mat['name']}" in new_requests(start)[0]["body"]["messages"][0]["content"]
        assert c.post(f"/api/subjects/{sub}/course/draft", json={"material_id": "nope"}).status_code == 404
        r = c.post(f"/api/subjects/{sub}/course/draft", json={"source": "   "})
        assert r.status_code == 400 and "Paste" in r.json()["detail"], r.text
        r = c.post(f"/api/subjects/{sub}/course/draft", json={"source": "x" * (reader.MAX_SOURCE_CHARS + 1)})
        assert r.status_code == 422 and "too much to draft from" in r.json()["detail"], r.text
        behave["draft"] = "not json at all"
        r = c.post(f"/api/subjects/{sub}/course/draft", json={"source": "Unit 1"})
        assert r.status_code == 422 and "didn't come back as a course map" in r.json()["detail"], r.text
        behave.clear()
        behave["refuse"] = True
        r = c.post(f"/api/subjects/{sub}/course/draft", json={"source": "Unit 1"})
        assert r.status_code == 422 and r.json()["detail"].startswith("Claude declined to draft the course map"), r.text
        behave.clear()
        # A draft the planner couldn't use comes back with what is wrong, for the learner to fix.
        behave["draft"] = json.dumps({**DRAFT, "exams": [{**DRAFT["exams"][0], "minutes": 0}]})
        r = c.post(f"/api/subjects/{sub}/course/draft", json={"source": "Unit 1"}).json()
        assert r["errors"] == ['exam ME1 needs "minutes" (how long it takes)'] and r["summary"] == "", r
        assert "the time allowed for ME1" in r["note"], r["note"]
        behave.clear()

        c.portal.call(S.close_client)

    # The shape the draft is asked for: every object closed, every field required (what the API can compile).
    def closed(schema, where="course"):
        if schema.get("type") == "object":
            assert schema.get("additionalProperties") is False and set(schema["required"]) == set(schema["properties"]), where
            for name, part in schema["properties"].items():
                closed(part, f"{where}.{name}")
        elif schema.get("type") == "array":
            closed(schema["items"], f"{where}[]")
    closed(reader.COURSE_SCHEMA)
    assert reader.tidy_course({"provider": " ", "units": [], "exams": []}) == {"units": []}
    full = {"units": [{"code": "U1", "title": "T", "modules": [{"code": f"M{i}", "title": "T", "video_min": 5, "mcqs": 5}
                                                               for i in range(12)]}]}
    assert reader.gaps(full) == "", "nothing missing, nothing said"
    for m in full["units"][0]["modules"]:
        del m["mcqs"]
    assert "question counts for M0, M1, M2, M3, M4, M5, M6, M7 and 4 more." in reader.gaps(full), reader.gaps(full)

    # --- 7. The command line: a scan is skipped with its price, and read only with the flag ---------------
    from tutor import cli

    (folder / "Cli.pdf").write_bytes(scan(2, tall=803))
    fresh_client()
    start = len(seen)
    assert cli.main(["add", sid, str(folder / "Cli.pdf")]) == 0
    assert len(seen) == start and not any(r["name"] == "Cli.pdf" for r in store.load_material_records(sid))
    assert cli.main(["add", sid, str(folder / "Cli.pdf"), "--read-scans"]) == 0
    assert [r["pages"] for r in new_requests(start)] == [[1, 2]]
    rec = next(r for r in store.load_material_records(sid) if r["name"] == "Cli.pdf")
    assert rec["pages"] == [page_text(1), page_text(2)] and rec["source"] == str((folder / "Cli.pdf").resolve())

    print(f"Reader tests passed ({len(seen)} requests to the stand-in).")
    api.should_exit = True


main()
