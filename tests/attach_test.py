"""Attachments: files the learner pastes or attaches to a chat message (no real API calls).

Checks what is accepted and refused, that Claude receives the files' content as image, document and text blocks,
that the saved session keeps only small references, and that the history Claude sees stays byte-identical from one
request to the next (prompt caching and preserved thinking depend on it).

    .venv\\Scripts\\python tests\\attach_test.py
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
import zipfile
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

from ports import free_port

PORT = free_port()
os.environ.update(
    TUTOR_DATA_DIR=tempfile.mkdtemp(),
    ANTHROPIC_API_KEY="test-key",
    ANTHROPIC_BASE_URL=f"http://127.0.0.1:{PORT}",
    TUTOR_FILES_API="on",  # off by default; this test is mostly about the Files API (it turns it off below too)
)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

seen: list[dict] = []
mock = FastAPI()

# A 1x1 PNG.
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")


def sse(events):
    for e in events:
        yield f"event: {e['type']}\ndata: {json.dumps(e)}\n\n"


uploads: list[dict] = []   # what the stand-in for Claude's file storage was given
deleted: list[str] = []
betas: list[str] = []      # the anthropic-beta header of each Messages request, in step with `seen`
flags = {"refuse_uploads": False, "lose_files": False, "refuse_old_thinking": False, "on_upload": None}


@mock.post("/v1/files")
async def upload_file(req: Request):
    if flags["refuse_uploads"]:
        return JSONResponse({"type": "error", "error": {"type": "permission_error", "message": "Not allowed."}}, 403)
    form = await req.form()
    f = form["file"]
    data = await f.read()
    fid = f"file_{len(uploads) + 1:03d}"
    uploads.append({"id": fid, "filename": f.filename, "mime": f.content_type, "data": data,
                    "expires_in_seconds": form.get("expires_in_seconds")})
    if flags["on_upload"]:
        flags["on_upload"]()
    return {"id": fid, "type": "file", "filename": f.filename, "mime_type": f.content_type, "size_bytes": len(data),
            "created_at": "2026-12-13T00:00:00Z", "downloadable": False, "expires_at": None}


@mock.delete("/v1/files/{file_id}")
async def delete_file(file_id: str):
    deleted.append(file_id)
    return {"id": file_id, "type": "file_deleted"}


def stored_files(body) -> list[str]:
    return [b["source"]["file_id"] for m in body["messages"] if isinstance(m["content"], list) for b in m["content"]
            if isinstance(b.get("source"), dict) and b["source"].get("type") == "file"]


@mock.post("/v1/messages")
async def messages(req: Request):
    seen.append(await req.json())
    betas.append(req.headers.get("anthropic-beta", ""))
    if flags["lose_files"] and stored_files(seen[-1]):
        missing = stored_files(seen[-1])[0]
        return JSONResponse({"type": "error", "error": {"type": "not_found_error",
                                                        "message": f"File `{missing}` not found."}}, 404)
    if flags["refuse_old_thinking"] and "block_binding" not in seen[-1]["thinking"]:
        # What the API says when thinking it is sent back was written after content that has since changed.
        return JSONResponse({"type": "error", "error": {"type": "invalid_request_error", "message": (
            "messages.1.content.0: Invalid `signature` in `thinking` block. The block is bound to a different "
            "conversation. Remove the block, or set `thinking.block_binding.prefix_mismatch_behavior` to "
            '"drop_block".')}}, 400)
    events = [
        {"type": "message_start", "message": {"id": f"msg_{len(seen)}", "type": "message", "role": "assistant",
                                              "model": "claude-opus-5-5", "content": [], "stop_reason": None,
                                              "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 1}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "What do you notice?"}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": {"output_tokens": 5}},
        {"type": "message_stop"},
    ]
    return StreamingResponse(sse(events), media_type="text/event-stream")


def pdf_bytes(pages=1, password=None):
    import pypdf
    w = pypdf.PdfWriter()
    for _ in range(pages):
        w.add_blank_page(width=200, height=200)
    if password:
        w.encrypt(password)
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


def xlsx_bytes():
    import openpyxl
    wb = openpyxl.Workbook()
    wb.active.title = "Rebates"
    wb.active.append(["Customer", "Rebate"])
    wb.active.append(["Wholesaler A", 1200])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


async def collect(session, kind, text="", files=None):
    from tutor.session import close_client

    try:
        return [e async for e in session.turn(kind, text, "", files)]
    finally:
        await close_client()  # (each asyncio.run has a loop of its own, and the connections to Claude go with it)


def main():
    server = uvicorn.Server(uvicorn.Config(mock, host="127.0.0.1", port=PORT, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", PORT), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.1)

    from tutor import attachments as A
    from tutor import store
    from tutor.session import TutorSession, close_client

    s = store.create_subject("Attach Subject")
    session = TutorSession(s["id"])
    sid, subj = session.id, s["id"]

    # Accepted: an image (recognised by its bytes, whatever the name says), a PDF, text, CSV and Excel.
    img = A.save(subj, sid, "image.png", PNG, "image/png")
    assert img["kind"] == "image" and img["media_type"] == "image/png", img
    renamed = A.save(subj, sid, "photo.jpg", PNG)  # a PNG named .jpg is still a PNG
    assert renamed["media_type"] == "image/png", renamed
    pdf = A.save(subj, sid, "question.pdf", pdf_bytes(2), "application/pdf")
    assert pdf["kind"] == "pdf" and pdf["pages"] == 2, pdf
    note = A.save(subj, sid, "notes.md", "﻿Milestones are variable consideration.\r\n".encode(), "text/markdown")
    sheet = A.save(subj, sid, "rebates.xlsx", xlsx_bytes())
    assert note["kind"] == sheet["kind"] == "text"
    assert A.public(pdf) == {"id": pdf["id"], "name": "question.pdf", "kind": "pdf", "pages": 2}

    # A Word file goes in as its text.
    office = "http://schemas.openxmlformats.org"
    said = ("The Keeper", "My first page.", "The lamp was out before the ship came.")
    essay = io.BytesIO()
    with zipfile.ZipFile(essay, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("_rels/.rels", f'<Relationships xmlns="{office}/package/2006/relationships"><Relationship Id="r1" '
                                  f'Type="{office}/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr("word/document.xml", f'<w:document xmlns:w="{office}/wordprocessingml/2006/main"><w:body>'
                                        + "".join(f"<w:p><w:r><w:t>{x}</w:t></w:r></w:p>" for x in said) + "</w:body></w:document>")
    word = A.save(subj, sid, "essay.docx", essay.getvalue())
    kept = (A.files_dir(subj, sid) / word["file"]).read_text("utf-8")
    assert word["kind"] == "text" and all(x in kept for x in said) and "<w:" not in kept, (word, kept)

    # Refused, each with a reason the learner can act on.
    def refused(name, data, ctype="", needle=""):
        try:
            A.save(subj, sid, name, data, ctype)
        except A.AttachmentError as e:
            assert needle.lower() in str(e).lower(), (name, str(e))
            return
        raise AssertionError(f"{name} should have been refused")

    refused("locked.pdf", pdf_bytes(1, password="pw"), needle="password")
    refused("long.pdf", pdf_bytes(A.MAX_PDF_PAGES + 1), needle="Materials tab")
    refused("essay.docx", b"PK\x03\x04 not really", needle="couldn't be read")
    refused("essay.doc", b"\xd0\xcf\x11\xe0" + b"\0" * 600, needle="In Word, save it as .docx or PDF")
    refused("photo.heic", b"\0\0\0 ftypheic", needle="JPEG or PNG")
    refused("song.xyz", b"la la la", needle="Attach images")
    refused("fake.png", b"this is text, not an image", "image/png", needle="isn't a PNG")
    refused("empty.txt", b"", needle="empty")
    refused("huge.txt", b"x" * (A.MAX_TEXT_CHARS + 10), needle="too long")
    refused("big.png", b"\x89PNG\r\n\x1a\n" + b"0" * A.MAX_FILE_BYTES, needle="10 MB")
    assert A.load(subj, sid, "../../etc") is None and A.load(subj, sid, "0123456789") is None

    # A message with attachments: Claude gets the files' content, after a label naming each one, then the words.
    ids = [img["id"], pdf["id"], note["id"], sheet["id"]]
    events = asyncio.run(collect(session, "message", "Is this right?", ids))
    assert [e["type"] for e in events][-1] == "usage"
    user = seen[-1]["messages"][-1]
    assert user["role"] == "user"
    types = [b["type"] for b in user["content"]]
    assert types == ["text", "image", "text", "document", "text", "text", "text"], types
    assert user["content"][0]["text"] == "[Attached image: image.png]"
    assert user["content"][1]["source"] == {"type": "base64", "media_type": "image/png",
                                            "data": base64.standard_b64encode(PNG).decode()}
    assert user["content"][3]["source"]["media_type"] == "application/pdf"
    assert base64.b64decode(user["content"][3]["source"]["data"]).startswith(b"%PDF")
    assert user["content"][4]["text"] == "[Attached file: notes.md]\nMilestones are variable consideration."
    assert "Sheet: Rebates\nCustomer,Rebate\nWholesaler A,1200" in user["content"][5]["text"], user["content"][5]
    assert user["content"][6]["text"] == "Is this right?"

    # Attachments alone, no words: still a turn. An unknown id is ignored.
    asyncio.run(collect(session, "message", "", [renamed["id"], "ffffffffff"]))
    last = seen[-1]["messages"][-1]["content"]
    assert [b["type"] for b in last] == ["text", "image"], last

    # The history Claude sees is append-only and byte-identical across requests.
    first, second = seen[-2]["messages"], seen[-1]["messages"]
    assert second[:len(first)] == first, "expanded history must not change between requests"

    # The saved session holds references only, never the files themselves.
    state_path = store.session_log_path(subj, sid).with_suffix(".state.json")
    saved = state_path.read_text(encoding="utf-8")
    assert '"type": "attachment"' in saved and base64.standard_b64encode(PNG).decode() not in saved
    # (Measured on the conversation alone: the saved state also keeps the session's prompt and tool definitions.)
    kept = len(json.dumps(json.loads(saved)["messages"]))
    assert kept < 8_000, kept

    # A restarted server sends exactly the same thing.
    restored = TutorSession.restore(sid)
    asyncio.run(collect(restored, "message", "And now?"))
    assert seen[-1]["messages"][:len(second)] == second

    # The app's view of the conversation shows the files on the learner's turns; the transcript names them.
    hist = [h for h in restored.history() if h["kind"] == "learner"]
    assert hist[0]["text"] == "Is this right?" and [f["name"] for f in hist[0]["files"]] == \
        ["image.png", "question.pdf", "notes.md", "rebates.xlsx"], hist[0]
    assert hist[1]["text"] == "" and hist[1]["files"][0]["name"] == "photo.jpg", hist[1]
    log = [json.loads(line) for line in store.session_log_path(subj, sid).read_text(encoding="utf-8").splitlines()]
    assert any(e.get("files") == ["image.png", "question.pdf", "notes.md", "rebates.xlsx"] for e in log)

    # A session can't grow past the total limit.
    old = A.MAX_SESSION_SENT
    A.MAX_SESSION_SENT = 1
    refused("one-more.png", PNG, needle="new one")
    A.MAX_SESSION_SENT = old

    # --- Claude's file storage ----------------------------------------------------------------------------
    # None of the files above were uploaded there (nothing asked for it), so they travelled inside each request.
    assert not uploads
    from tutor import config

    async def upload(sess, *metas):
        try:
            for m in metas:
                await sess.upload_attachment(m)
        finally:
            await close_client()

    def image_source(body):
        return next(b["source"] for m in body["messages"] if isinstance(m["content"], list) for b in m["content"]
                    if b.get("type") == "image")

    # An image or PDF is uploaded once, when it is attached. Text isn't: it is small and goes inline.
    session = TutorSession(subj)
    sid = session.id
    img = A.save(subj, sid, "photo of my work.png", PNG, "image/png")
    pdf = A.save(subj, sid, "question.pdf", pdf_bytes(2), "application/pdf")
    note = A.save(subj, sid, "notes.md", b"Accruals come first.", "text/markdown")
    asyncio.run(upload(session, img, pdf, note))
    assert [(u["filename"], u["mime"]) for u in uploads] == [(img["file"], "image/png"), (pdf["file"], "application/pdf")]
    assert uploads[0]["data"] == PNG and uploads[1]["data"].startswith(b"%PDF")
    # Each copy expires by itself in case the session is never closed.
    assert all(u["expires_in_seconds"] == str(A.REMOTE_SECONDS) for u in uploads), uploads[0]["expires_in_seconds"]
    assert A.public(A.load(subj, sid, img["id"])) == A.public(img), "the browser is told nothing about the stored copy"

    # Requests then name the stored copy instead of carrying the file.
    asyncio.run(collect(session, "message", "Is this right?", [img["id"], pdf["id"], note["id"]]))
    user = seen[-1]["messages"][-1]["content"]
    assert user[0]["text"] == "[Attached image: photo of my work.png]"
    assert user[1] == {"type": "image", "source": {"type": "file", "file_id": "file_001"}}, user[1]
    assert user[3] == {"type": "document", "source": {"type": "file", "file_id": "file_002"}}, user[3]
    assert user[4]["text"] == "[Attached file: notes.md]\nAccruals come first."
    assert base64.standard_b64encode(PNG).decode() not in json.dumps(seen[-1])
    # Byte-identical on the next request, and after a restart.
    first = seen[-1]["messages"]
    asyncio.run(collect(session, "message", "And this?"))
    restored = TutorSession.restore(sid)
    asyncio.run(collect(restored, "message", "And now?"))
    assert seen[-2]["messages"][:len(first)] == first and seen[-1]["messages"][:len(first)] == first

    # A stored copy disappears mid-session (deleted in the Console, say): the request that names it is refused,
    # and it goes again with the files inside, instead of every later turn failing the same way. The files
    # now look different from when the tutor's earlier thinking was written, so the API can refuse that
    # thinking: the session then asks it to leave that thinking out, from here on.
    flags["lose_files"] = flags["refuse_old_thinking"] = True
    n = len(seen)
    events = asyncio.run(collect(restored, "message", "Still there?"))
    assert any(e["type"] == "text" for e in events), events
    assert len(seen) == n + 3, len(seen) - n
    assert stored_files(seen[n]) and not stored_files(seen[n + 1]) and not stored_files(seen[n + 2])
    assert seen[n + 1]["thinking"] == {"type": "adaptive"} and "thinking-binding-controls" not in betas[n + 1]
    drop = {"type": "adaptive", "block_binding": {"prefix_mismatch_behavior": "drop_block"}}
    assert seen[n + 2]["thinking"] == drop and "thinking-binding-controls-2026-08-01" in betas[n + 2].split(",")
    assert seen[n + 2]["messages"] == seen[n + 1]["messages"], "nothing in the conversation itself changed"
    assert image_source(seen[-1]) == {"type": "base64", "media_type": "image/png",
                                      "data": base64.standard_b64encode(PNG).decode()}
    assert sorted(deleted) == ["file_001", "file_002"], deleted  # the copies it stopped using are removed
    assert "remote" not in A.load(subj, sid, img["id"])
    # It stays that way for the rest of the session, across a restart too: one request per turn, no refusals.
    n = len(seen)
    asyncio.run(collect(restored, "message", "And after that?"))
    asyncio.run(collect(TutorSession.restore(sid), "message", "And tomorrow?"))
    assert len(seen) == n + 2 and all(b["thinking"] == drop and not stored_files(b) for b in seen[n:])
    flags["lose_files"] = flags["refuse_old_thinking"] = False
    # A session nothing went wrong in never sends that setting.
    assert TutorSession(subj)._request_params()["thinking"] == {"type": "adaptive"}

    # Ending a session deletes its stored copies: nothing refers to them any more.
    session = TutorSession(subj)
    img = A.save(subj, session.id, "one.png", PNG, "image/png")
    asyncio.run(upload(session, img))
    asyncio.run(collect(session, "message", "Look", [img["id"]]))
    assert stored_files(seen[-1]) == ["file_003"]
    deleted.clear()
    asyncio.run(collect(session, "end"))
    assert session.ended and deleted == ["file_003"], deleted
    assert "remote" not in A.load(subj, session.id, img["id"])
    # A session with nothing attached ends without touching the storage, or leaving an empty folder behind.
    session = TutorSession(subj)
    asyncio.run(collect(session, "start"))
    asyncio.run(collect(session, "end"))
    assert deleted == ["file_003"] and not (store.session_log_path(subj, session.id).parent / f"{session.id}-files").exists()

    # The storage refuses the upload: the file goes inside each request, as before.
    session = TutorSession(subj)
    img = A.save(subj, session.id, "two.png", PNG, "image/png")
    flags["refuse_uploads"] = True
    asyncio.run(upload(session, img))
    flags["refuse_uploads"] = False
    assert "remote" not in A.load(subj, session.id, img["id"])
    asyncio.run(collect(session, "message", "", [img["id"]]))
    assert image_source(seen[-1])["type"] == "base64"
    # Switched off in the settings: nothing is uploaded.
    n = len(uploads)
    config.FILES_API = False
    try:
        img = A.save(subj, session.id, "three.png", PNG, "image/png")
        asyncio.run(upload(session, img))
    finally:
        config.FILES_API = True
    assert len(uploads) == n and "remote" not in A.load(subj, session.id, img["id"])
    # A session that ends while a file is still on its way to the storage: the copy is removed again, since
    # nothing will ever use it. A session that has already ended uploads nothing.
    session = TutorSession(subj)
    img = A.save(subj, session.id, "late.png", PNG, "image/png")
    flags["on_upload"] = lambda: setattr(session, "ended", True)
    n = len(uploads)
    asyncio.run(upload(session, img))
    flags["on_upload"] = None
    assert len(uploads) == n + 1 and deleted[-1] == uploads[-1]["id"], (len(uploads) - n, deleted[-1:])
    assert "remote" not in A.load(subj, session.id, img["id"])
    asyncio.run(upload(session, img))
    assert len(uploads) == n + 1

    # Through the app: attaching uploads the file, and the browser never sees the storage's id for it.
    from fastapi.testclient import TestClient

    from tutor import server as web

    with TestClient(web.app, base_url="http://127.0.0.1:8765", headers={"X-Requested-With": "XMLHttpRequest"}) as c:
        new = c.post("/api/sessions", json={"subject_id": subj}).json()["session_id"]
        n = len(uploads)
        r = c.post(f"/api/sessions/{new}/files", files=[("files", ("shot.png", PNG, "image/png")),
                                                        ("files", ("essay.docx", b"PK\x03\x04 no", "application/octet-stream"))])
        body = r.json()
        assert r.status_code == 200 and [f["name"] for f in body["files"]] == ["shot.png"] and len(body["errors"]) == 1, body
        assert len(uploads) == n + 1 and uploads[-1]["id"] not in json.dumps(body)
        assert A.load(subj, new, body["files"][0]["id"])["remote"]["file_id"] == uploads[-1]["id"]

    server.should_exit = True
    print("Attachment tests passed.")


if __name__ == "__main__":
    main()
