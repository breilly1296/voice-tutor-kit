"""Files the learner attaches to a chat message: screenshots, photos, short PDFs, text and spreadsheet files.

Each file is saved beside its session (sessions/<session id>-files/), and the conversation holds only a small
reference block for it, so the saved session stays small. Just before each request to Claude, expand() turns the
references into real image, document or text blocks. The same file always becomes the same block, so the history
the API sees never changes from one request to the next (prompt caching and preserved thinking rely on that).

The tutor can bring a file in the same way: a page of the study materials it asks to see as printed (the
view_page tool) is saved here too, and its reference sits inside that tool's result. Those always travel
inside the request, never by a stored copy.

An image or PDF can also have a copy in Claude's file storage (the session uploads it once, when it is attached).
Its block then names that copy instead of carrying the file, so a reply no longer sends megabytes each time.
Which of the two forms a file takes is settled before it is first used and kept for the session, unless the
stored copy goes missing: then the session falls back to carrying its files, and deals with what that does to
the tutor's earlier thinking.

Everything attached stays in the conversation and is read by Claude again with every reply, so the limits here
are about cost as much as API limits: long documents belong on the Materials tab, where the tutor searches them.
"""

from __future__ import annotations

import base64
import csv
import io
import json
import re
import uuid
from functools import lru_cache
from pathlib import Path

import pypdf

from . import store

MAX_FILE_BYTES = 10 * 1024 * 1024      # the API takes images up to 10 MB
MAX_SESSION_BYTES = 60 * 1024 * 1024   # all of a session's files go with every request (the API's limit is 128 MB)
MAX_PDF_PAGES = 20
MAX_TEXT_CHARS = 60_000
MAX_PER_MESSAGE = 10

IMAGE_EXT = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp"}
TEXT_EXT = {".txt", ".md", ".markdown", ".csv", ".tsv", ".json"}
TOO_LONG = "Add it on the Materials tab instead: the tutor searches it there rather than rereading all of it every reply."
_ID = re.compile(r"[0-9a-f]{10}")

REMOTE_KINDS = ("image", "pdf")  # text is small and goes inline
# An uploaded copy is deleted when its session ends. Should that never happen (the server went away for good),
# the copy expires by itself after this long.
REMOTE_DAYS = 30
REMOTE_SECONDS = REMOTE_DAYS * 86400


class AttachmentError(ValueError):
    """A file that can't be attached; the message says why, for the learner."""


def files_dir(subject_id: str, session_id: str) -> Path:
    d = store.session_log_path(subject_id, session_id).parent / f"{session_id}-files"
    d.mkdir(exist_ok=True)
    return d


def _sniff_image(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def _xlsx_text(data: bytes, name: str) -> str:
    import openpyxl

    try:
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:
        raise AttachmentError(f"{name} couldn't be opened as an Excel workbook.")
    out = []
    for ws in wb.worksheets:
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\n")
        for row in ws.iter_rows(values_only=True):
            if any(v is not None and str(v).strip() for v in row):
                writer.writerow(["" if v is None else v for v in row])
        if buf.getvalue().strip():
            out.append(f"Sheet: {ws.title}\n{buf.getvalue()}")
    return "\n".join(out)


def save(subject_id: str, session_id: str, filename: str, data: bytes, content_type: str = "") -> dict:
    """Check and store one attached file; returns its description. Raises AttachmentError with a reason."""
    name = (Path(filename or "").name or "attachment")[:120]
    ext = Path(name).suffix.lower()
    if not data:
        raise AttachmentError(f"{name} is empty.")
    if len(data) > MAX_FILE_BYTES:
        raise AttachmentError(f"{name} is over 10 MB, too big to attach. {TOO_LONG}")
    d = files_dir(subject_id, session_id)
    used = sum(p.stat().st_size for p in d.iterdir() if p.suffix != ".json")
    if used + len(data) > MAX_SESSION_BYTES:
        raise AttachmentError("This session already has a lot attached, and all of it goes back to Claude with every "
                              "reply. End the session and start a new one to attach more.")

    fid = uuid.uuid4().hex[:10]
    meta: dict = {"id": fid, "name": name}
    image_type = _sniff_image(data)
    if image_type:
        meta.update(kind="image", media_type=image_type, file=fid + IMAGE_EXT[image_type])
    elif ext in (".png", ".jpg", ".jpeg", ".gif", ".webp") or content_type.startswith("image/"):
        raise AttachmentError(f"{name} isn't a PNG, JPEG, GIF or WebP image Claude can read.")
    elif ext == ".pdf" or content_type == "application/pdf" or data.startswith(b"%PDF"):
        try:
            reader = pypdf.PdfReader(io.BytesIO(data))
            encrypted = reader.is_encrypted
            pages = 0 if encrypted else len(reader.pages)
        except Exception:
            # Some encryption (AES) makes the reader fail outright rather than report it.
            if b"/Encrypt" not in data:
                raise AttachmentError(f"{name} couldn't be read as a PDF.")
            encrypted, pages = True, 0
        if encrypted:
            raise AttachmentError(f"{name} is password-protected or encrypted, which Claude can't read. "
                                  "Save or print it as a new PDF, or take a screenshot of the page you need.")
        if pages > MAX_PDF_PAGES:
            raise AttachmentError(f"{name} has {pages} pages; chat attachments are limited to {MAX_PDF_PAGES}. {TOO_LONG}")
        meta.update(kind="pdf", media_type="application/pdf", pages=pages, file=fid + ".pdf")
    elif ext in TEXT_EXT or ext == ".xlsx" or content_type.startswith("text/"):
        text = _xlsx_text(data, name) if ext == ".xlsx" else data.decode("utf-8-sig", errors="replace")
        text = text.replace("\r\n", "\n").strip()
        if not text:
            raise AttachmentError(f"{name} has no text in it.")
        if len(text) > MAX_TEXT_CHARS:
            raise AttachmentError(f"{name} is too long to attach (about {len(text):,} characters; the limit is "
                                  f"{MAX_TEXT_CHARS:,}). {TOO_LONG}")
        data = text.encode("utf-8")
        meta.update(kind="text", media_type="text/plain", file=fid + ".txt")
    else:
        raise AttachmentError(f"{name} can't be attached. Attach images (PNG, JPEG, GIF, WebP), PDFs, or text, CSV "
                              "and Excel files; for a Word file, save it as a PDF first.")

    (d / meta["file"]).write_bytes(data)
    (d / f"{fid}.json").write_text(json.dumps(meta), encoding="utf-8")
    return meta


def load(subject_id: str, session_id: str, fid: str) -> dict | None:
    if not _ID.fullmatch(fid or ""):
        return None
    path = files_dir(subject_id, session_id) / f"{fid}.json"
    if not path.is_file():
        return None
    meta = json.loads(path.read_text(encoding="utf-8"))
    meta["path"] = str(path.with_name(meta["file"]))
    return meta


def _existing_dir(subject_id: str, session_id: str) -> Path | None:
    d = store.session_log_path(subject_id, session_id).parent / f"{session_id}-files"
    return d if d.is_dir() else None


def set_remote(subject_id: str, session_id: str, fid: str, file_id: str) -> None:
    """Record that this attachment has a copy in Claude's file storage, to be named in requests from now on."""
    path = files_dir(subject_id, session_id) / f"{fid}.json"
    meta = json.loads(path.read_text(encoding="utf-8"))
    meta["remote"] = {"file_id": file_id}
    path.write_text(json.dumps(meta), encoding="utf-8")


def drop_remote(subject_id: str, session_id: str) -> list[str]:
    """Stop naming the uploaded copies of a session's attachments; returns their ids, for deleting them."""
    d = _existing_dir(subject_id, session_id)
    ids = []
    for path in sorted(d.glob("*.json")) if d else []:
        try:
            meta = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        remote = meta.pop("remote", None)
        if remote and remote.get("file_id"):
            ids.append(remote["file_id"])
            path.write_text(json.dumps(meta), encoding="utf-8")
    return ids


def public(meta: dict) -> dict:
    """What the browser is told about an attachment."""
    return {k: meta[k] for k in ("id", "name", "kind", "pages") if k in meta}


def reference(meta: dict) -> dict:
    """The block the conversation keeps in place of the file itself."""
    return {"type": "attachment", **public(meta)}


@lru_cache(maxsize=24)
def _encoded(path: str, kind: str) -> str:
    data = Path(path).read_bytes()
    return data.decode("utf-8") if kind == "text" else base64.standard_b64encode(data).decode("ascii")


def _expand_block(subject_id: str, session_id: str, b: dict) -> list[dict]:
    meta = load(subject_id, session_id, b.get("id", ""))
    name = b.get("name", "attachment")
    if meta is None:
        return [{"type": "text", "text": f"[Attached file {name} is no longer available.]"}]
    if meta["kind"] == "text":
        return [{"type": "text", "text": f"[Attached file: {name}]\n{_encoded(meta['path'], 'text')}"}]
    label = {"type": "text", "text": f"[Attached {'image' if meta['kind'] == 'image' else 'PDF'}: {name}]"}
    remote = meta.get("remote") or {}
    if remote.get("file_id"):
        # Should the stored copy be gone (expired, deleted), the request fails and the session switches its
        # files to the other form: see TutorSession._run_tool_loop.
        source = {"type": "file", "file_id": remote["file_id"]}
    else:
        source = {"type": "base64", "media_type": meta["media_type"], "data": _encoded(meta["path"], meta["kind"])}
    return [label, {"type": "image" if meta["kind"] == "image" else "document", "source": source}]


def _in_result(subject_id: str, session_id: str, b: dict) -> list[dict]:
    """A file a tool brought into the conversation, as it goes inside that tool's result: the file alone
    (the tool's own words introduce it), and always carried in the request itself."""
    meta = load(subject_id, session_id, b.get("id", ""))
    if meta is None or meta["kind"] not in ("image", "pdf"):
        return [{"type": "text", "text": f"[{b.get('name', 'The file')} is no longer available.]"}]
    return [{"type": "image" if meta["kind"] == "image" else "document",
             "source": {"type": "base64", "media_type": meta["media_type"], "data": _encoded(meta["path"], meta["kind"])}}]


def _is_reference(b) -> bool:
    return isinstance(b, dict) and b.get("type") == "attachment"


def expand(subject_id: str, session_id: str, messages: list[dict]) -> list[dict]:
    """The conversation as Claude receives it: attachment references replaced by the files' content.

    A reference sits either in a learner's message (a file they attached) or inside a tool's result (a page
    of the materials the tutor asked to see).
    """
    out = []
    for m in messages:
        c = m.get("content")
        if m.get("role") == "user" and isinstance(c, list):
            blocks: list[dict] = []
            changed = False
            for b in c:
                if _is_reference(b):
                    blocks += _expand_block(subject_id, session_id, b)
                    changed = True
                elif (isinstance(b, dict) and b.get("type") == "tool_result" and isinstance(b.get("content"), list)
                      and any(_is_reference(x) for x in b["content"])):
                    inner = [y for x in b["content"]
                             for y in (_in_result(subject_id, session_id, x) if _is_reference(x) else [x])]
                    blocks.append({**b, "content": inner})
                    changed = True
                else:
                    blocks.append(b)
            if changed:
                m = {**m, "content": blocks}
        out.append(m)
    return out
