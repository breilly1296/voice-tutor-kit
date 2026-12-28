"""What the app reads from a PDF beyond its plain text, and what it asks Claude to read for it. No real API
calls: a local stand-in answers as the Messages API would.

- a table of figures keeps its columns; ordinary and two-column text are left alone
- the tutor's view_page tool brings one page of a PDF into the conversation, as printed
- what was filled into a form is in the text and on the printed page
- a scanned PDF is a material at once, whose pages the tutor can look at; Claude reads them only when the learner
  says so, seeing what that costs; a reading that fails, is stopped, or ends with the server keeps the pages it has,
  waits for the learner again, and never pays for a page twice
- in a PDF with some pictures among its pages, only those are read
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
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pypdf
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pypdf.generic import (ArrayObject, DecodedStreamObject, DictionaryObject, NameObject, NumberObject, RectangleObject,
                           TextStringObject)

from ports import free_port

PORT = free_port()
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
        if set(pages) & behave.get("fail", set()) or (len(pages) < 8 and set(pages) & behave.get("fail_half", set())):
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


def scan(pages: int, tall: int = 792, words: dict[int, list[str]] | None = None) -> bytes:
    """A PDF of pages that are pictures, which is what a scan is. `tall` makes two scans of the same length different
    files; words: the pages that have text instead."""
    w = pypdf.PdfWriter()
    picture = DecodedStreamObject()
    picture.set_data(b"\0" * 25 * 200)
    picture.update({NameObject(k): NameObject(v) for k, v in (("/Type", "/XObject"), ("/Subtype", "/Image"), ("/ColorSpace", "/DeviceGray"))})
    picture.update({NameObject(k): NumberObject(v) for k, v in (("/Width", 200), ("/Height", 200), ("/BitsPerComponent", 1))})
    image = w._add_object(picture.flate_encode())
    written = pypdf.PdfReader(io.BytesIO(make_pdf([lines(text) for text in (words or {}).values()]))) if words else None
    for n in range(1, pages + 1):
        if n in (words or {}):
            page = w.add_page(written.pages[list(words).index(n)])
            page.mediabox.right = 600 + n
            continue
        page = w.add_blank_page(width=600 + n, height=tall)
        draw = DecodedStreamObject()
        draw.set_data(b"q 500 0 0 700 40 40 cm /Im1 Do Q")
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/XObject"): DictionaryObject({NameObject("/Im1"): image})})
        page[NameObject("/Contents")] = w._add_object(draw)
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

    from tutor import attachments, bin, claude, config, ingest, intake, kinds, plan, reader, server, store
    from tutor import session as S
    from tutor.ingest import ScannedPdf, ingest_file
    from tutor.materials import pdf_pages
    from tutor.session import TutorSession, subject_index
    from tutor.text import Unreadable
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
        assert claude._client is None, "an API client was left open by an earlier step"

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
    got = kinds.gather(kinds.read(folder / "Book.pdf", "Book.pdf"))
    pages, tables = got["pages"], got["tables"]
    assert len(pages) == 4 and list(tables) == ["2"], (len(pages), list(tables))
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
    from tutor.search import MaterialIndex
    assert "Receivables 8,250" in MaterialIndex([old]).read("Book", 2, 2)

    # --- 2. One page of a PDF, and the tutor's tool for seeing it as printed -------------------------------
    one = pypdf.PdfReader(io.BytesIO(pdf_pages(folder / "Book.pdf", [2])))
    assert len(one.pages) == 1 and "Receivables" in one.pages[0].extract_text()
    # What a learner filled into a form, or typed onto a page, is in the page's text and on the page as printed.
    sheet = pypdf.PdfWriter(clone_from=io.BytesIO(make_pdf([lines(["1. Which account is closed last?", "2. Is it a temporary account?"])])))
    looks = sheet._add_object(DecodedStreamObject())

    def mark(kind: str, top: int, **more):
        said = {k: NameObject(v) if v[0] == "/" else TextStringObject(v) for k, v in {"Subtype": kind, **more}.items()}
        said |= {"Rect": RectangleObject((72, top - 16, 272, top)), "AP": DictionaryObject({NameObject("/N"): looks})}
        return DictionaryObject({NameObject(f"/{k}"): v for k, v in said.items()})
    sheet.pages[0][NameObject("/Annots")] = ArrayObject([
        mark("/FreeText", 640, Contents="I am not sure."), mark("/Widget", 690, FT="/Btn", TU="temporary", AS="/Yes"),
        mark("/Widget", 690, FT="/Btn", TU="permanent", AS="/Off"), mark("/Link", 700, Contents="www.example.com"),
        mark("/Widget", 710, FT="/Tx", TU="Closed last", V="Dividends")])
    sheet.write(folder / "Sheet.pdf")
    text = kinds.gather(kinds.read(folder / "Sheet.pdf", "Sheet.pdf"))["pages"][0]
    assert text.endswith("account?\n\nTyped on this page:\n- Closed last: Dividends\n- temporary: ✓\n- I am not sure."), text
    printed = pypdf.PdfReader(io.BytesIO(pdf_pages(folder / "Sheet.pdf", [1]))).pages[0]["/Annots"]
    assert [m.get_object()["/Subtype"] for m in printed] == ["/FreeText", *["/Stamp"] * 3], printed
    assert [t["name"] for t in TOOLS][:3] == ["search_materials", "read_pages", "view_page"]

    ctx = ToolContext(subject_id=sid, session_id="sess-view", get_index=lambda: subject_index(sid), minutes_elapsed=lambda: 0)
    r = asyncio.run(ctx.run("view_page", {"file": "Book", "page": 2}))
    assert not r.is_error and r.content.startswith("Book, page 2 of 4") and len(r.blocks) == 1, (r.content, r.blocks)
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
    # A new version of a file keeps its id, and what was seen of the one before isn't what stands on its pages.
    for price in ("A hammer is 4 dollars.", "A hammer is 9 dollars."):
        (folder / "Prices.pdf").write_bytes(make_pdf([lines(["Prices", "", price, "This is the list of prices of the whole shop."])]))
        ingest_file(sid, folder / "Prices.pdf")
        r = asyncio.run(ctx.run("view_page", {"file": "Prices", "page": 1}))
        stored = [{"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t2", "content": r.blocks}]}]
        inner = attachments.expand(sid, "sess-view", stored)[0]["content"][0]["content"]
        printed = pypdf.PdfReader(io.BytesIO(base64.b64decode(inner[0]["source"]["data"]))).pages[0].extract_text()
        assert price in printed, f"the tutor is shown the page of the old version: {printed}"

    # Through a whole session: the page goes back inside the tool's result, and is the same on later requests.
    async def collect(session, kind, said=""):
        return [e async for e in session.turn(kind, said)]

    fresh_client()
    session = TutorSession(sid)
    assert "view_page" in [t["name"] for t in session.tool_defs] and "view_page shows you the page itself" in session.system[0]["text"]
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
        assert e.pages == 13 and str(e) == "Scan.pdf is a scan: 13 pages of pictures, with no text to search.", str(e)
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
    assert info["page_count"] == 13 and not info["replaced"] and progress[-1] == 13, (info, progress)
    rec = next(r for r in store.load_material_records(sid) if r["name"] == "Scan.pdf")
    assert rec["pages"][0] == page_text(1) and rec["pages"][2] == "" and rec["pages"][12] == page_text(13), rec["pages"]
    assert "| Cash | 100 |" in rec["pages"][4] and rec["pictures"] == [] and rec["empty"] == [3], (rec["pictures"], rec["empty"])
    # Two requests, each 8,000 tokens in and 5,000 out at Haiku's prices: $0.0066.
    today = datetime.now().isoformat()[:10]
    assert rec["read_by"] == {"model": "claude-haiku-5-5", "pages": list(range(1, 14)), "cost": 0.0066, "on": today}, rec["read_by"]
    assert subject_index(sid).search("lease number 11")[0]["page"] == 11
    assert store.list_materials(sid)[-1]["read_by"]["model"] == "claude-haiku-5-5"

    # A request that fails: the pages that did come back are in the material, and the next try reads only the others.
    (folder / "Second.pdf").write_bytes(scan(13, tall=793))
    behave["fail"] = {12}
    try:
        run(reader.read_scan(sid, folder / "Second.pdf", "Second.pdf", 13))
        raise AssertionError("a failed request went unnoticed")
    except anthropic.BadRequestError:
        pass
    rec = next(r for r in store.load_material_records(sid) if r["name"] == "Second.pdf")
    assert rec["read_by"]["pages"] == list(range(1, 9)) and rec["pictures"] == list(range(9, 14)) and rec["read_by"]["cost"] == 0.0033
    hits = subject_index(sid).search("lessee records lease", "Second", limit=20)
    assert sorted(h["page"] for h in hits) == [1, 2, 4, 6, 7, 8], "what has been read can be searched"
    behave.clear()
    fresh_client()
    start = len(seen)
    info = run(reader.read_scan(sid, folder / "Second.pdf", "Second.pdf", 13))
    assert [r["pages"] for r in new_requests(start)] == [list(range(9, 14))] and info["replaced"], "only the pages not yet read"
    rec = next(r for r in store.load_material_records(sid) if r["name"] == "Second.pdf")
    assert rec["pages"][7] == page_text(8) and rec["pages"][8] == page_text(9) and rec["read_by"]["cost"] == 0.0066

    # The version of the app before this one kept a reading that wasn't finished beside the uploads: it isn't lost.
    (folder / "Half read.pdf").write_bytes(scan(10, tall=799))
    partial = store.uploads_dir(sid) / f".read-{store.file_digest(folder / 'Half read.pdf')}.json"
    store._write(partial, {"pages": {str(n): page_text(n) for n in range(1, 9)}, "spent": 0.0033, "saved": "2026-01-01T10:00:00"})
    fresh_client()
    start = len(seen)
    run(reader.read_scan(sid, folder / "Half read.pdf", "Half read.pdf", 10))
    assert [r["pages"] for r in new_requests(start)] == [[9, 10]] and not partial.exists()
    rec = next(r for r in store.load_material_records(sid) if r["name"] == "Half read.pdf")
    assert rec["pages"][0] == page_text(1) and rec["pages"][9] == page_text(10) and rec["read_by"]["cost"] == 0.0066, rec["read_by"]

    # More pages than the learner agreed to are never read.
    (folder / "Agreed.pdf").write_bytes(scan(9, tall=806))
    fresh_client()
    start = len(seen)
    run(reader.read_scan(sid, folder / "Agreed.pdf", "Agreed.pdf", 2))
    assert [r["pages"] for r in new_requests(start)] == [[1, 2]]

    # A reply that is a page short, or is cut off, is asked for again in two halves.
    (folder / "Third.pdf").write_bytes(scan(8, tall=794))
    behave["short"] = 8
    fresh_client()
    start = len(seen)
    run(reader.read_scan(sid, folder / "Third.pdf", "Third.pdf", 8))
    assert [r["pages"] for r in new_requests(start)] == [list(range(1, 9)), [1, 2, 3, 4], [5, 6, 7, 8]]
    rec = next(r for r in store.load_material_records(sid) if r["name"] == "Third.pdf")
    assert [p for p in rec["pages"]] == ["" if n == 3 else page_text(n) for n in range(1, 9)]
    assert rec["read_by"]["cost"] == 0.0099, "the reply that couldn't be used was still paid for, and is counted"

    (folder / "Fourth.pdf").write_bytes(scan(2, tall=795))
    behave.update(cut=2, bare=True)
    fresh_client()
    start = len(seen)
    run(reader.read_scan(sid, folder / "Fourth.pdf", "Fourth.pdf", 2))
    assert [r["pages"] for r in new_requests(start)] == [[1, 2], [1], [2]]
    rec = next(r for r in store.load_material_records(sid) if r["name"] == "Fourth.pdf")
    assert rec["pages"] == [page_text(1), page_text(2)], "a single page with no page line is taken as that page"
    behave.clear()

    # One half comes back and the other fails: the first has been paid for, and is kept.
    (folder / "Halves.pdf").write_bytes(scan(8, tall=807))
    behave.update(short=8, fail_half={6})
    fresh_client()
    try:
        run(reader.read_scan(sid, folder / "Halves.pdf", "Halves.pdf", 8))
        raise AssertionError("a failed request went unnoticed")
    except anthropic.BadRequestError:
        pass
    behave.clear()
    rec = next(r for r in store.load_material_records(sid) if r["name"] == "Halves.pdf")
    assert rec["read_by"]["pages"] == [1, 2, 3, 4] and rec["read_by"]["cost"] == 0.0066 and rec["pictures"] == [5, 6, 7, 8], rec["read_by"]
    fresh_client()
    start = len(seen)
    run(reader.read_scan(sid, folder / "Halves.pdf", "Halves.pdf", 8))
    assert [r["pages"] for r in new_requests(start)] == [[5, 6, 7, 8]]

    # A page that can't be read costs that page alone, and is named at the end.
    (folder / "Torn.pdf").write_bytes(scan(13, tall=808))
    take = reader.pdf_pages

    def torn(path, numbers):
        if 6 in numbers:
            raise Unreadable("damaged", "One of these pages couldn't be taken out of the PDF.")
        return take(path, numbers)
    reader.pdf_pages = torn
    fresh_client()
    start = len(seen)
    try:
        run(reader.read_scan(sid, folder / "Torn.pdf", "Torn.pdf", 13))
        raise AssertionError("a page that couldn't be read went unnoticed")
    except reader.ReaderError as e:
        assert str(e) == "Page 6 couldn't be taken out of the PDF.", str(e)
    reader.pdf_pages = take
    assert sorted(n for r in new_requests(start) for n in r["pages"]) == [n for n in range(1, 14) if n != 6], "each once"
    rec = next(r for r in store.load_material_records(sid) if r["name"] == "Torn.pdf")
    assert rec["pictures"] == [6] and len(rec["read_by"]["pages"]) == 12, rec["read_by"]

    # What a reply cost that couldn't be used is on record even if no other came after it.
    (folder / "Cut.pdf").write_bytes(scan(1, tall=809))
    behave["cut"] = 1
    fresh_client()
    try:
        run(reader.read_scan(sid, folder / "Cut.pdf", "Cut.pdf", 1))
        raise AssertionError("a reply that was cut off went unnoticed")
    except reader.ReaderError as e:
        assert str(e) == "Page 1 came back incomplete from Claude.", str(e)
    behave.clear()
    rec = next(r for r in store.load_material_records(sid) if r["name"] == "Cut.pdf")
    assert rec["read_by"]["pages"] == [] and rec["read_by"]["cost"] == 0.0033 and rec["pictures"] == [1], rec["read_by"]

    # Claude declines: said plainly, and the pages stay pictures.
    (folder / "Fifth.pdf").write_bytes(scan(2, tall=796))
    behave["refuse"] = True
    fresh_client()
    try:
        run(reader.read_scan(sid, folder / "Fifth.pdf", "Fifth.pdf", 2))
        raise AssertionError("a refusal went unnoticed")
    except reader.ReaderError as e:
        assert str(e).startswith("Claude declined to read pages 1 to 2"), str(e)
    behave.clear()
    rec = next(r for r in store.load_material_records(sid) if r["name"] == "Fifth.pdf")
    assert rec["pictures"] == [1, 2] and rec["read_by"]["pages"] == [], rec

    # Stopping: the requests on their way finish and are kept; no new ones start.
    (folder / "Long.pdf").write_bytes(scan(30, tall=798))
    stop = {"now": False}
    long = ingest.add_scan(sid, folder / "Long.pdf", "Long.pdf")
    fresh_client()
    start = len(seen)
    run(reader.read_into(sid, long["id"], long["pictures"], progress=lambda n: stop.update(now=n > 0), should_stop=lambda: stop["now"]))
    assert len(new_requests(start)) == 3, [r["pages"] for r in new_requests(start)]
    assert len(store.material_summary(sid, long["id"])["read_by"]["pages"]) == 24
    print("ok  a scan is read only when asked, page by page into the material, and no page twice")

    # --- 5. The same, in the app -----------------------------------------------------------------------------------
    sub = store.create_subject("Scans In The App")["id"]
    uploads = store.uploads_dir(sub)
    told: list[str] = []
    server.sessions["open"] = SimpleNamespace(id="open", subject_id=sub, ended=False, closing=None, tell=told.append)
    fresh_client()

    def wait(c):
        for _ in range(1500):
            d = c.get(f"/api/subjects/{sub}/materials").json()
            if not any(j["state"] in ("waiting", "reading", "reading_scan") for j in d["jobs"]):
                return d
            time.sleep(0.04)
        raise AssertionError(f"a file was still being read after a minute: {d['jobs']}")

    def upload(c, name, data):
        r = c.post(f"/api/subjects/{sub}/materials", files={"file": (name, data, "application/pdf")})
        assert r.status_code == 200, r.text
        return wait(c)

    def files():
        return sorted(p.name for p in uploads.iterdir() if p.name != ".jobs")

    def read(c, job, **body):
        return c.post(f"/api/subjects/{sub}/jobs/{job['id']}/read", json=body or None)

    def app():
        return TestClient(server.app, base_url="http://127.0.0.1:8765", headers={"X-Requested-With": "XMLHttpRequest"})

    def server_ends():
        """What is left of the server afterwards: the files."""
        for memory in (intake.jobs, intake.changes, intake._awake, intake._tidied, store._summaries):
            memory.clear()

    with app() as c:
        start = len(seen)
        d = upload(c, "Handout.pdf", scan(13, tall=800))
        job, m = d["jobs"][0], d["items"][0]
        assert (job["state"], job["pages"], job["done"], job["material"]) == ("scan", 13, 0, "handout"), job
        assert job["estimate"] == reader.estimate(13) and job["wanted"] == list(range(1, 14)), job
        assert m["pictures"] == list(range(1, 14)) and m["offer"] == {"pages": m["pictures"], "dollars": reader.estimate(13)["dollars"]}, m
        assert told == ['Added to the materials: "Handout", 13 pages. It is only pictures of pages: view_page shows them, '
                        "a search doesn't find them."], told
        assert len(seen) == start, "nothing is sent to Claude until the learner asks"
        assert files() == ["handout.pdf"] and store.original_pdf(sub, store.material_summary(sub, "handout")) == uploads / "handout.pdf"
        # The tutor can look at its pages already.
        seen_page = asyncio.run(ToolContext(subject_id=sub, session_id="sess-scan", get_index=lambda: subject_index(sub),
                                            minutes_elapsed=lambda: 0).run("view_page", {"file": "Handout", "page": 4}))
        assert not seen_page.is_error and seen_page.blocks[0]["kind"] == "pdf", seen_page.content
        p4 = c.get(f"/api/subjects/{sub}/materials/handout/pages/4").json()
        assert p4["picture"] and p4["text"] == "" and not p4["by_claude"], p4
        assert c.post(f"/api/subjects/{sub}/jobs/nope/read").status_code == 404

        # A failure part-way: the job says so, the pages that were read are in the material, the rest has its own price.
        behave["fail"] = {10}
        r = read(c, job)
        assert r.status_code == 200 and r.json()["state"] == "reading_scan", r.text
        d = wait(c)
        failed = d["jobs"][0]
        assert failed["state"] == "paused" and failed["done"] == 8 and failed["pages"] == 13, failed
        assert failed["error"].startswith("Claude couldn't take that request (error 400)") and failed["estimate"] == reader.estimate(5), failed
        assert d["items"][0]["pictures"] == list(range(9, 14)) and len(subject_index(sub).search("lessee records", limit=20)) == 6
        behave.clear()
        start = len(seen)
        assert read(c, failed).status_code == 200
        d = wait(c)
        assert d["jobs"] == [] and [r["pages"] for r in new_requests(start)] == [list(range(9, 14))], d["jobs"]
        assert d["items"][0]["read_by"]["pages"] == list(range(1, 14)) and d["items"][0]["read_by"]["cost"] == 0.0066, d["items"]
        assert d["items"][0]["offer"] is None and told[1:] == [
            'Claude has written out 8 pages of pictures in "Handout": a search finds them now. Still pictures: 5 pages.',
            'Claude has written out 13 pages of pictures in "Handout": a search finds them now.'], told
        assert c.get(f"/api/subjects/{sub}/materials/handout/pages/4").json()["by_claude"]

        # Pause: the pages on their way are kept, and the rest waits. Nothing is done with a file meanwhile.
        behave["delay"] = 0.4
        job = upload(c, "Long.pdf", scan(30, tall=801))["jobs"][0]
        start = len(seen)
        assert read(c, job).status_code == 200
        for _ in range(250):  # until the first three requests are on their way
            if len(seen) >= start + 3:
                break
            time.sleep(0.02)
        for r in (c.delete(f"/api/subjects/{sub}/materials/long"), c.post(f"/api/subjects/{sub}/materials/long/read-again"),
                  c.post(f"/api/subjects/{sub}/materials/long/read-pages", json={"pages": [30]}), read(c, job),
                  c.post(f"/api/subjects/{sub}/materials", params={"replace": "long"}, files={"file": ("Long.pdf", scan(2), "x")})):
            assert r.status_code == 409, r.text
        r = c.post(f"/api/subjects/{sub}/jobs/{job['id']}/pause")
        assert r.status_code == 200 and r.json()["state"] == "reading_scan" and r.json()["stopping"] is True, r.text
        stopped = wait(c)["jobs"][0]
        assert (stopped["state"], stopped["done"], stopped.get("error"), stopped["estimate"]) == ("paused", 24, None, reader.estimate(6)), stopped

        # The server ends while Claude reads: what came back is there, and nothing more is spent before a press.
        behave["delay"] = 30
        start = len(seen)
        assert read(c, stopped).status_code == 200
        for _ in range(250):
            if len(seen) > start:
                break
            time.sleep(0.02)
        saved = json.loads((uploads / ".jobs" / f"{job['id']}.json").read_text(encoding="utf-8"))
        assert saved["state"] == "reading_scan", saved
        # (And one that had only its last word missing: there is nothing left to ask about it.)
        store._write(uploads / ".jobs" / "0000dddd.json", {**saved, "id": "0000dddd", "material": "handout", "wanted": [1, 2]})
        intake.STOPPING_S = 0.2
        c.portal.call(S.close_client)
    server_ends()
    behave.clear()
    with app() as c:
        d = wait(c)
        assert [(j["state"], j["done"], j["estimate"]) for j in d["jobs"]] == [("paused", 24, reader.estimate(6))], d["jobs"]
        assert len(seen) == start + 1, "a restart asks Claude for nothing"
        # Only some of what is left; then "not now" for the others. The file's row still says what could be read.
        start = len(seen)
        assert read(c, d["jobs"][0], pages=[26, 27]).status_code == 200
        d = wait(c)
        assert [r["pages"] for r in new_requests(start)] == [[26, 27]] and d["jobs"] == [], d["jobs"]
        m = next(m for m in d["items"] if m["id"] == "long")
        assert m["offer"] == {"pages": [25, 28, 29, 30], "dollars": reader.estimate(4)["dollars"]}, m["offer"]
        start = len(seen)
        r = c.post(f"/api/subjects/{sub}/materials/long/read-pages", json={"pages": [27, 28, 99]})
        assert r.status_code == 200 and r.json()["wanted"] == [28], "a page that was read isn't read again"
        assert wait(c)["jobs"] == [] and [r["pages"] for r in new_requests(start)] == [[28]]
        r = c.post(f"/api/subjects/{sub}/materials/long/read-pages", json={"pages": [27]})
        assert r.status_code == 409 and "has read those pages already" in r.json()["detail"]["message"], r.text

        # Put away while Claude reads: the pages on their way still come in, and the job goes.
        behave["delay"] = 0.4
        job = upload(c, "Other.pdf", scan(4, tall=802))["jobs"][0]
        start = len(seen)
        assert read(c, job).status_code == 200
        while len(seen) == start:
            time.sleep(0.02)
        assert c.delete(f"/api/subjects/{sub}/jobs/{job['id']}").json() == {"ok": True}
        d = wait(c)
        assert d["jobs"] == [] and next(m for m in d["items"] if m["id"] == "other")["read_by"]["pages"] == [1, 2, 3, 4], d
        behave.clear()

        # Removed and added again, a file that Claude has read isn't paid for again; nor when it is read again by the app.
        assert c.delete(f"/api/subjects/{sub}/materials/other").status_code == 200
        assert bin.entries(sub)[0]["cost"] == 0.0033, "the bin says what it had cost"
        r = c.post(f"/api/subjects/{sub}/materials", files={"file": ("Other.pdf", scan(4, tall=802), "application/pdf")})
        assert r.json()["code"] == "restored" and wait(c)["jobs"] == [], r.text
        assert c.post(f"/api/subjects/{sub}/materials/other/read-again").status_code == 200
        d = wait(c)
        m = next(m for m in d["items"] if m["id"] == "other")
        assert m["read_by"]["pages"] == [1, 2, 3, 4] and d["jobs"] == [] and "Scanned page 4" in \
            c.get(f"/api/subjects/{sub}/materials/other/pages/4").json()["text"], m

        # A PDF with some pictures among its pages isn't a scan: it can be searched at once, and only those pages are read.
        text_ = ["Closing the books", "", *(f"Step {i}: Thayer Co. ticks off entry {i} against the bank." for i in range(30))]
        d = upload(c, "Mixed.pdf", scan(6, tall=804, words={1: text_, 2: text_, 4: text_, 6: text_}))
        m = next(m for m in d["items"] if m["id"] == "mixed")
        assert d["jobs"] == [] and m["pictures"] == [3, 5] and m["offer"]["pages"] == [3, 5], (d["jobs"], m)
        assert d["totals"]["pictures"] == 5 and "but for 2 pages of pictures" in told[-1], (d["totals"], told[-1])  # 25, 29, 30 and these
        start = len(seen)
        assert c.post(f"/api/subjects/{sub}/materials/mixed/read-pages", json={"pages": m["offer"]["pages"]}).status_code == 200
        d = wait(c)
        m = next(m for m in d["items"] if m["id"] == "mixed")
        assert [r["pages"] for r in new_requests(start)] == [[3, 5]] and m["read_by"]["pages"] == [3, 5] and m["pictures"] == []
        assert "ticks off entry 4" in c.get(f"/api/subjects/{sub}/materials/mixed/pages/4").json()["text"], "the others stay as they were"
        assert files() == ["handout.pdf", "long.pdf", "mixed.pdf", "other.pdf"], files()
        server.sessions.pop("open")
        print("ok  in the app: read on a press, paused by a failure, the learner or a restart, never paid for twice")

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

    server_ends()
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
