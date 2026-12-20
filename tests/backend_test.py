"""The server's own housekeeping, which the learner never sees but would feel, against a scripted stand-in for
the Messages API. No real API calls.

- Tools run on a worker thread, so the server keeps answering (and the voice keeps streaming) while one works;
  a tool that fails is named in the server log; its transcript entries go in with the call, in one write.
- A reply that keeps quiet for a while still sends something, so the connection isn't dropped.
- An Excel tracker can be imported (Windows can't remove a file a workbook still holds open).
- Progress is dated by the study day, which runs past midnight, like the plan.
- Settings out of range stop the app with a message instead of being quietly changed.
- A material's record (every page of the file) is read once for its summary, until the file changes.
- A session starts without waiting for the search index; the index is built once, in the background.
- A change to one material indexes that one again, not the others; search scores are BM25 as they were.
- The plan's views count each task's parts as before; every save is on disk before it replaces the old file.

    .venv\\Scripts\\python tests\\backend_test.py
"""

import asyncio
import io
import json
import logging
import math
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from datetime import date, datetime
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

ROOT = Path(__file__).resolve().parent.parent
PORT = 8794
os.environ.update(
    TUTOR_DATA_DIR=tempfile.mkdtemp(),
    ANTHROPIC_API_KEY="test-key",
    ANTHROPIC_BASE_URL=f"http://127.0.0.1:{PORT}",
    TUTOR_FILES_API="off",
    TUTOR_DAY_START_HOUR="4",
    TUTOR_IDLE_CLOSE_HOURS="0",
)
sys.path.insert(0, str(ROOT))

requests_seen: list[dict] = []
script: list = []  # what the stand-in answers next: (blocks, stop_reason), or ("wait", seconds, step)
mock = FastAPI()


def sse(events):
    for e in events:
        yield f"event: {e['type']}\ndata: {json.dumps(e)}\n\n"


def message(blocks, stop_reason):
    events = [{"type": "message_start", "message": {
        "id": f"msg_{len(requests_seen)}", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
        "content": [], "stop_reason": None, "stop_sequence": None,
        "usage": {"input_tokens": 100, "output_tokens": 1, "cache_read_input_tokens": 50,
                  "cache_creation_input_tokens": 10}}}]
    for i, (start, deltas) in enumerate(blocks):
        events.append({"type": "content_block_start", "index": i, "content_block": start})
        events += [{"type": "content_block_delta", "index": i, "delta": d} for d in deltas]
        events.append({"type": "content_block_stop", "index": i})
    events += [{"type": "message_delta", "delta": {"stop_reason": stop_reason, "stop_sequence": None},
                "usage": {"output_tokens": 42}}, {"type": "message_stop"}]
    return events


THINKING = ({"type": "thinking", "thinking": "", "signature": ""}, [{"type": "signature_delta", "signature": "sig"}])


def tool(name, args, tid):
    return ({"type": "tool_use", "id": tid, "name": name, "input": {}},
            [{"type": "input_json_delta", "partial_json": json.dumps(args)}])


def says(words):
    return ([THINKING, ({"type": "text", "text": ""}, [{"type": "text_delta", "text": words}])], "end_turn")


@mock.post("/v1/messages")
async def messages(req: Request):
    requests_seen.append(await req.json())
    if not script:
        return JSONResponse({"type": "error", "error": {"type": "invalid_request_error", "message": "unscripted"}}, 400)
    step = script.pop(0)
    if step[0] == "wait":  # Claude taking its time before the first word
        await asyncio.sleep(step[1])
        step = step[2]
    return StreamingResponse(sse(message(*step)), media_type="text/event-stream")


def transcript(subject_id: str, session_id: str) -> list[dict]:
    path = store.session_log_path(subject_id, session_id)
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def settings_problems(**env) -> list[str]:
    """What the app's settings check says about these values, in a fresh process (settings are read at start)."""
    run = subprocess.run(
        [sys.executable, "-c", "import json; from tutor import config; print(json.dumps(config.PROBLEMS))"],
        cwd=ROOT, env={**os.environ, "TUTOR_DAY_START_HOUR": "", "TUTOR_IDLE_CLOSE_HOURS": "", **env},
        capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    return [p for p in json.loads(run.stdout) if p.split("=")[0] in env]


server = uvicorn.Server(uvicorn.Config(mock, host="127.0.0.1", port=PORT, log_level="warning"))
threading.Thread(target=server.run, daemon=True).start()
for _ in range(50):
    try:
        socket.create_connection(("127.0.0.1", PORT), timeout=0.2).close()
        break
    except OSError:
        time.sleep(0.1)

from fastapi.testclient import TestClient  # noqa: E402

from tutor import board, store  # noqa: E402
from tutor import plan as P  # noqa: E402
from tutor import server as web  # noqa: E402
from tutor import session as S  # noqa: E402
from tutor.log import log  # noqa: E402
from collections import Counter  # noqa: E402

from tutor import materials as M  # noqa: E402
from tutor.materials import build_record  # noqa: E402

sid = store.create_subject("Backend Subject")["id"]
store.import_topics(sid, [{"section": "P1", "module": "M1 Basics", "topic": "Accrued expenses"}])

# --- Settings out of range are refused, not quietly changed ----------------------------------------------
assert settings_problems(TUTOR_DAY_START_HOUR="13") == \
    ["TUTOR_DAY_START_HOUR='13' must be a whole number from 0 to 12."], settings_problems(TUTOR_DAY_START_HOUR="13")
assert settings_problems(TUTOR_DAY_START_HOUR="4.5") and settings_problems(TUTOR_DAY_START_HOUR="soon")
assert settings_problems(TUTOR_DAY_START_HOUR="0") == [] and settings_problems(TUTOR_DAY_START_HOUR="12") == []
assert settings_problems(TUTOR_IDLE_CLOSE_HOURS="200") == ["TUTOR_IDLE_CLOSE_HOURS='200' must be a number from 0 to 168."]
assert settings_problems(TUTOR_IDLE_CLOSE_HOURS="-1") and settings_problems(TUTOR_IDLE_CLOSE_HOURS="0.5") == []
print("Settings: out-of-range values are refused")

# --- Progress is dated by the study day: past midnight still counts for the day before ---------------------


class LateNight(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2025, 3, 2, 1, 30)  # 1:30 at night, before the day starts at 4 (and not today's date)


real_datetime, store.datetime = store.datetime, LateNight
try:
    assert store.study_date() == date(2025, 3, 1) and P.study_date() == date(2025, 3, 1)
    store.add_log(sid, "20250301-230000-late", ["M1 Basics"], "Worked late.", 50)
    topic, _, _ = store.set_topic(sid, "M1 Basics", "Accrued expenses", store.STATUSES[-1])
    store.save_left_off(sid, "Deferred revenue", [], [])
finally:
    store.datetime = real_datetime
prog = store.load_progress(sid)
assert prog["log"][-1]["date"] == "2025-03-01", prog["log"][-1]
assert topic["updated"] == "2025-03-01" and prog["left_off"]["updated"] == "2025-03-01", (topic, prog["left_off"])
assert P.study_date is store.study_date  # one rule for the plan and the tracker
print("Study day: work at 1:30 is dated the day before")

# --- Every save is on disk before it takes the old file's place ------------------------------------------
synced, real_fsync = [], os.fsync
os.fsync = lambda fd: (synced.append(fd), real_fsync(fd))[1]
try:
    store.save_left_off(sid, "Deferred revenue", [], [])
    assert len(synced) == 1, synced
    other = store.create_subject("Plan Subject")["id"]
    P.save_course_text(other, (ROOT / "tests" / "fixtures" / "course.json").read_text(encoding="utf-8"))
    assert len(synced) >= 2, synced
finally:
    os.fsync = real_fsync
print("Saves: flushed to disk before they replace a file")

# --- The plan's views count each task's parts (the days it is spread over) as before ---------------------
shutil.copy(ROOT / "tests" / "fixtures" / "course.json", P.course_path(other))
P.build(other, "2027-01-28", 120, 240, today=date(2026, 12, 14))
pl = P.load_plan(other)


def parts(task_id):
    return sum(1 for day in pl["schedule"].values() for x in day if x["task"] == task_id)


shown = [e for d in P.calendar(pl, date(2026, 12, 14))["days"] for e in d["entries"]]
shown += [e for w in P.weeks(pl, date(2026, 12, 14)) for d in w["days"] for e in d["entries"]]
sm = P.summary(pl, date(2026, 12, 14))
shown += sm["today"]["entries"] + [e for d in sm["upcoming"] for e in d["entries"]]
for e in shown:
    assert e.get("parts_left") == (parts(e["task"]) if parts(e["task"]) > 1 else None), e
assert any(e.get("parts_left") for e in shown), "the course has tasks spread over several days"
print(f"Plan views: {len(shown)} entries, parts counted right")

# --- A material's record is read once for its summary, until its file changes ------------------------------
record = build_record("notes", "Notes.md", ["# Notes\n\nCash and accruals.", "Deferred revenue, page two."])
record["source"] = "C:/books/Notes.md"
store.save_material_record(sid, record)
reads, real_read = [], store._read
store._read = lambda path, default: (reads.append(Path(path).name), real_read(path, default))[1]
try:
    listed = store.list_materials(sid)
    assert listed == [{"id": "notes", "name": "Notes.md", "page_count": 2}], listed
    assert reads == ["notes.json"], reads
    reads.clear()
    assert store.list_materials(sid) == listed and store.material_from(sid, "Notes.md", "C:/books/Notes.md") == "notes"
    assert reads == [], f"read again though unchanged: {reads}"
    store.material_summaries(sid)[0]["name"] = "Changed by a caller"  # a copy: the cache keeps its own
    assert store.list_materials(sid) == listed
    # Changed by the app, or by another program (the command line): read again, once.
    store.save_material_record(sid, {**record, "name": "Notes v2.md"})
    assert store.list_materials(sid)[0]["name"] == "Notes v2.md" and reads == ["notes.json"], reads
    path = store.materials_dir(sid) / "notes.json"
    path.write_text(json.dumps({**record, "page_count": 3, "pages": record["pages"] + ["Three."]}), encoding="utf-8")
    assert store.list_materials(sid)[0]["page_count"] == 3 and reads == ["notes.json"] * 2, reads
finally:
    store._read = real_read
store.save_material_record(sid, record)
summaries, full = store.material_summaries(sid), store.load_material_records(sid)
assert [s["id"] for s in summaries] == [r["id"] for r in full]
for s, r in zip(summaries, full):
    assert all(s.get(k) == r.get(k) for k in ("name", "page_count", "sections", "contents", "source", "read_by")), s
print("Materials: a record is read once until it changes")

# --- A session starts without waiting for the search index, which is built once, in the background ----------
gate, built = threading.Event(), []


class SlowIndex(S.MaterialIndex):
    def __init__(self, sources):
        gate.wait(20)
        super().__init__(sources)
        built.append(threading.current_thread().name)


real_index, S.MaterialIndex = S.MaterialIndex, SlowIndex
S._indexes.pop(sid, None)
try:
    t0 = time.monotonic()
    s = S.TutorSession(sid)
    assert time.monotonic() - t0 < 10 and built == [], "the session waited for the index"
    assert "Notes.md" in json.dumps(s.system), "the tutor is still told about the material"
    gate.set()
    index = S.subject_index(sid)  # a search that arrives meanwhile waits for that build: no second one
    assert built == [f"index-{sid}"] and S.subject_index(sid) is index, built
    assert index.search("deferred revenue"), "the index built in the background works"
finally:
    S.MaterialIndex = real_index
print("Index: built in the background, once")

# --- A change to one material indexes that one again; the others are kept as they were ----------------------
indexed, real_part = [], S.FileIndex


class CountedPart(real_part):
    __slots__ = ()

    def __init__(self, record):
        indexed.append(record["name"])
        super().__init__(record)


S.FileIndex = CountedPart
try:
    extra = build_record("extra", "Extra.txt", ["Leases: the lessee records a lease liability.", "Deferred taxes."])
    store.save_material_record(sid, extra)
    index = S.subject_index(sid)
    assert indexed == ["Extra.txt"], f"Notes.md was indexed again: {indexed}"
    assert [h["file"] for h in index.search("deferred")] == ["Extra.txt", "Notes.md"]
    assert index.page_count == 4 and S.subject_index(sid) is index and indexed == ["Extra.txt"]
    store.save_material_record(sid, {**extra, "pages": ["Leases only now.", "Nothing deferred here, a longer page."]})
    index = S.subject_index(sid)
    assert indexed == ["Extra.txt"] * 2 and index.search("liability") == [], indexed
    store.delete_material(sid, "extra")
    index = S.subject_index(sid)
    assert indexed == ["Extra.txt"] * 2 and [h["file"] for h in index.search("deferred")] == ["Notes.md"], indexed
finally:
    S.FileIndex = real_part
print("Index: a changed material is indexed again on its own")

# --- Search scores: BM25 over every page, each word counted in whichever of its spellings a page has ---------


def bm25(records, query, only=None, limit=6):
    """Search worked out the slow way, page by page, as the index did before it kept words by page."""
    pages = [(r, n, Counter(M.tokenize(text))) for r in records for n, text in enumerate(r["pages"])]
    total = max(len(pages), 1)
    avg = sum(sum(tf.values()) for _, _, tf in pages) / total or 1.0
    words = [[f for f in M.word_forms(t) if any(tf[f] for _, _, tf in pages)] for t in dict.fromkeys(M.tokenize(query))]
    words = [forms for forms in words if forms]
    weights = []
    for forms in words:
        d = sum(1 for _, _, tf in pages if any(tf[f] for f in forms))
        weights.append(math.log(1 + (total - d + 0.5) / (d + 0.5)))
    k1, b, scored = M.MaterialIndex.k1, M.MaterialIndex.b, []
    for r, n, tf in pages:
        score, length = 0.0, sum(tf.values())
        for forms, w in zip(words, weights):
            f = sum(tf[x] for x in forms)
            if f:
                score += w * (f * (k1 + 1) / (f + k1 * (1 - b + b * length / avg)))
        if score > 0 and (only is None or r["id"] == only):
            scored.append((score, r["name"], n + 1))
    scored.sort(key=lambda x: x[0], reverse=True)  # a tie keeps the materials' order
    return [(name, page, round(score, 2)) for score, name, page in scored[:limit]]


books = [
    build_record("f2", "FAR-F2-Leases.pdf", ["Leases and the lessee. A lease liability.", "Lease payments, leases.",
                                             "Tax on leases: deferred taxes.", "", "Liabilities 1,250 units"]),
    build_record("f20", "FAR-F20-Tax.md", ["Income tax. The tax basis.", "Taxes: status of the liability.",
                                           "Leases leases leases lease.", "Tax on leases: deferred taxes."]),
    build_record("same", "Same.txt", ["Tax on leases: deferred taxes."] * 3),
]
index = M.MaterialIndex(books)
queries = ["lease", "leases", "liability", "liabilities", "tax", "taxes deferred", "basis status", "1250 units",
           "lease liability tax", "LEASES, Liabilities!", "the of and", "nothing here", "f2", ""]
for q in queries:
    for only in (None, "f2", "same"):
        for limit in (3, 12):
            got = [(h["file"], h["page"], h["score"]) for h in index.search(q, only, limit)]
            assert got == bm25(books, q, only, limit), (q, only, limit, got, bm25(books, q, only, limit))
hit = index.search("deferred taxes", "f20")[0]
assert hit["section"] == "Tax on leases: deferred taxes." and hit["snippet"].startswith("Tax on leases"), hit
print(f"Index: {len(queries) * 6} searches score as BM25 did")

# --- Tools run off the event loop; a failing one is logged; their entries go in with the call --------------
loop_thread, tool_threads, real_render = [], [], board.render


def render_where(content):
    tool_threads.append(threading.get_ident())
    return real_render(content)


async def call(name, args):
    loop_thread.append(threading.get_ident())
    return await s.tools.run(name, args)


board.render = render_where
try:
    r = asyncio.run(call("show_on_board", {"title": "T", "content": "**x**"}))
finally:
    board.render = real_render
assert not r.is_error and r.log == [{"board": "T", "content": "**x**"}], r
assert tool_threads and tool_threads[0] != loop_thread[0], "the tool ran on the event loop"


class Grab(logging.Handler):
    def __init__(self):
        super().__init__()
        self.records = []

    def emit(self, record):
        self.records.append(record)


def broken(content):
    raise RuntimeError("boom")


grab = Grab()
log.addHandler(grab)
board.render = broken
try:
    r = asyncio.run(s.tools.run("show_on_board", {"title": "T", "content": "the learner's secret words"}))
finally:
    board.render = real_render
    log.removeHandler(grab)
assert r.is_error and r.content == "Tool failed: RuntimeError: boom", r  # what Claude is told is unchanged
logged = [x for x in grab.records if x.levelno >= logging.ERROR]
assert len(logged) == 1 and "show_on_board" in logged[0].getMessage() and s.id in logged[0].getMessage(), logged
assert logged[0].exc_info and "secret" not in logged[0].getMessage()  # where it broke, never what was said
print("Tools: run on a worker thread; a failure is logged")

# --- Through the server: a quiet reply keeps the connection alive, the server keeps answering meanwhile -----
web.KEEP_ALIVE_S = 0.2
appends, real_append = [], store.append_transcript
store.append_transcript = lambda subject_id, session_id, *entries: (appends.append(len(entries)),
                                                                    real_append(subject_id, session_id, *entries))[1]
headers = {"X-Requested-With": "XMLHttpRequest"}
with TestClient(web.app, base_url="http://127.0.0.1:8765", headers=headers) as c:
    new = c.post("/api/sessions", json={"subject_id": sid}).json()["session_id"]
    script[:] = [("wait", 1.0, says("Here you go."))]
    stream = c.post(f"/api/sessions/{new}/turn", json={"kind": "start"})
    chunks = [x for x in stream.text.split("\n\n") if x]
    assert ": keep-alive" in chunks, chunks
    # The page reads only "data: " lines; the keep-alives in between change nothing it sees.
    assert all(x.startswith("data: ") or x == ": keep-alive" for x in chunks), chunks
    events = [json.loads(x[6:]) for x in chunks if x.startswith("data: ")]
    assert "".join(e["text"] for e in events if e["type"] == "text") == "Here you go." and events[-1]["type"] == "done"

    # A slow tool (board drawing here) doesn't hold up the server's other answers.
    started = threading.Event()

    def slow_render(content):
        started.set()
        time.sleep(1.5)
        return real_render(content)

    board.render = slow_render
    script[:] = [([THINKING, tool("show_on_board", {"title": "Q1", "content": "**2 + 2**"}, "toolu_1")], "tool_use"),
                 says("Take a look.")]
    appends.clear()
    replies = []
    turn = threading.Thread(target=lambda: replies.append(
        c.post(f"/api/sessions/{new}/turn", json={"kind": "message", "text": "Show me"})))
    turn.start()
    try:
        assert started.wait(10), "the tool never ran"
        t0 = time.monotonic()
        assert c.get("/api/voice/status").status_code == 200
        waited = time.monotonic() - t0
    finally:
        turn.join(30)
        board.render = real_render
    assert waited < 1.0, f"the server stopped answering for {waited:.1f}s while a tool worked"
    assert "Take a look." in replies[0].text
    entries = transcript(sid, new)
    at = next(i for i, e in enumerate(entries) if e.get("board") == "Q1")
    assert entries[at + 1]["tool"] == "show_on_board" and not entries[at + 1]["error"], entries[at:at + 2]
    assert 2 in appends, f"the board and the call went in separately: {appends}"

    # An Excel tracker imports (its file is let go of, so the upload's temporary folder can be removed).
    from openpyxl import Workbook
    wb = Workbook()
    wb.active.append(["Section", "Module", "Topic"])
    wb.active.append(["P2", "M2 Revenue", "Deferred revenue"])
    wb.active.append(["P2", "M2 Revenue", "Unearned income"])
    buf = io.BytesIO()
    wb.save(buf)
    xlsx = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    got = c.post(f"/api/subjects/{sid}/import-topics", files={"file": ("tracker.xlsx", buf.getvalue(), xlsx)})
    assert got.status_code == 200 and got.json() == {"added": 2, "rows": 2}, got.text
    assert {t["topic"] for t in store.load_progress(sid)["topics"]} >= {"Deferred revenue", "Unearned income"}
store.append_transcript = real_append
print("Server: keep-alives while Claude is quiet; answers while a tool works; .xlsx trackers import")

print("Backend tests passed.")
