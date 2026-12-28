"""Files the learner attaches to a chat message: screenshots, photos, short PDFs, and Word, PowerPoint, spreadsheet and text files.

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

A file that can't be used must never cost the session, since every later request would fail over it as well. So files
are checked when they are attached; one that is damaged or gone later leaves a line saying so in its place; and one that
Claude refuses all the same is taken out of the conversation (take_out).
"""

from __future__ import annotations

import base64
import contextlib
import re
import struct
import tempfile
import threading
import uuid
import zlib
from pathlib import Path
from typing import Callable

from . import extract, intake, kinds, store
from .log import log

MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_IMAGE_SENT = 10 * 1024 * 1024    # the API's limit for one image, as it is sent: encoded, a third bigger than the file
MAX_IMAGE_EDGE = 8000                # and for its longer side, in pixels...
MANY_IMAGES, MANY_EDGE = 20, 2000    # ...or this long, for every image in a request that has more than so many
MAX_SESSION_SENT = 28 * 1024 * 1024  # all of a session's files go with every request, which may be 32 MB altogether
MAX_PDF_PAGES = 20
MAX_TEXT_CHARS = 60_000
MAX_PER_MESSAGE = 10
CACHE_BYTES = 60 * 1024 * 1024

IMAGE_EXT = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp"}
TEXT_EXT = {".txt", ".md", ".markdown", ".csv", ".tsv", ".json"}
EXCEL_EXT = {".xlsx", ".xlsm"}
OFFICE_EXT = {ending for ending, kind in kinds.KINDS.items() if kind in ("docx", "pptx")}
PICTURE_EXT = {".heic", ".heif", ".tif", ".tiff", ".bmp"}  # that Claude can't read
_MEDIA = {**{ext: kind for kind, ext in IMAGE_EXT.items()}, ".pdf": "application/pdf", ".txt": "text/plain"}
TOO_LONG = "Add it on the Materials tab instead: the tutor searches it there rather than rereading all of it every reply."
SMALLER = "Take a screenshot of the part you need, and attach that."
_ID = re.compile(r"[0-9a-f]{10}")

REMOTE_KINDS = ("image", "pdf")  # text is small and goes inline
# An uploaded copy is deleted when its session ends. Should that never happen (the server went away for good),
# the copy expires by itself after this long.
REMOTE_DAYS = 30
REMOTE_SECONDS = REMOTE_DAYS * 86400


class AttachmentError(ValueError):
    """A file that can't be attached; the message says why, for the learner."""


# ---------------------------------------------------------------------------
# Checking a file
# ---------------------------------------------------------------------------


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


def _image_size(data: bytes, media_type: str) -> tuple[int, int]:
    """An image's width and height in pixels, once it has been followed from its first byte to its end. Raises for one
    that is cut short or damaged (struct.error, IndexError or ValueError, wherever that shows)."""
    read = {"image/png": _png_size, "image/jpeg": _jpeg_size, "image/gif": _gif_size, "image/webp": _webp_size}
    return read[media_type](data)


def _png_size(data: bytes) -> tuple[int, int]:
    at, size, pixels = 8, (0, 0), False
    while True:
        length, kind = struct.unpack_from(">I4s", data, at)
        body = data[at + 8:at + 8 + length]
        (check,) = struct.unpack_from(">I", data, at + 8 + length)
        if kind[:1].isupper() and zlib.crc32(kind + body) != check:  # (the other parts may be skipped by whoever reads it)
            raise ValueError("a part of it is damaged")
        if kind == b"IHDR":
            size = struct.unpack_from(">II", body)
        pixels = pixels or kind == b"IDAT"
        if kind == b"IEND":
            if not pixels:
                raise ValueError("there is no picture in it")
            return size
        at += 12 + length


_JPEG_MARKER = re.compile(rb"\xff[^\x00\xd0-\xd7\xff]")  # what ends a run of picture data


def _jpeg_size(data: bytes) -> tuple[int, int]:
    at, size, scans = 2, None, 0
    while True:
        found = _JPEG_MARKER.search(data, at)
        if not found or (not scans and data[at:found.start()].strip(b"\xff")):
            raise ValueError("it breaks off")
        marker, at = data[found.start() + 1], found.end()
        if marker == 0xD9:
            if not size or not scans:
                raise ValueError("there is no picture in it")
            return size
        if marker == 0x01:
            continue
        (length,) = struct.unpack_from(">H", data, at)
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            height, width = struct.unpack_from(">HH", data, at + 3)
            size = (width, height)
        scans += marker == 0xDA
        at += length


def _gif_size(data: bytes) -> tuple[int, int]:
    def skip_blocks(at: int) -> int:
        while data[at]:
            at += 1 + data[at]
        return at + 1

    def colours(flags: int) -> int:
        return 3 * 2 ** ((flags & 7) + 1) if flags & 0x80 else 0

    width, height, flags = struct.unpack_from("<HHB", data, 6)
    at, pictures = 13 + colours(flags), 0
    while not (pictures and at == len(data)):  # (some programs leave the last byte out)
        kind = data[at]
        if kind == 0x3B and pictures:
            break
        if kind == 0x2C:
            at = skip_blocks(at + 10 + colours(data[at + 9]) + 1)
            pictures += 1
        elif kind == 0x21:
            at = skip_blocks(at + 2)
        else:
            raise ValueError("a part of it is damaged")
    return width, height


def _webp_size(data: bytes) -> tuple[int, int]:
    (length,) = struct.unpack_from("<I", data, 4)
    if len(data) < 8 + length:
        raise ValueError("it breaks off")
    kind = data[12:16]
    if kind == b"VP8X":
        return tuple(1 + int.from_bytes(data[at:at + 3], "little") for at in (24, 27))
    if kind == b"VP8L" and data[20] == 0x2F:
        bits = int.from_bytes(data[21:25], "little")
        return 1 + (bits & 0x3FFF), 1 + (bits >> 14 & 0x3FFF)
    if kind == b"VP8 " and data[23:26] == b"\x9d\x01\x2a":
        width, height = struct.unpack_from("<HH", data, 26)
        return width & 0x3FFF, height & 0x3FFF
    raise ValueError("a part of it is damaged")


def _check_image(name: str, data: bytes, media_type: str) -> tuple[int, int]:
    try:
        width, height = _image_size(data, media_type)
    except (struct.error, IndexError, ValueError):
        width = height = 0
    if not width or not height:
        raise AttachmentError(f"{name} is damaged or incomplete, so Claude couldn't read it. Save or download it again, or "
                              "take a screenshot of it.")
    if _sent(len(data), "image") > MAX_IMAGE_SENT:
        raise AttachmentError(f"{name} is {len(data) / 1024 / 1024:.1f} MB; an image can be 7.5 MB at most. {SMALLER}")
    if max(width, height) > MAX_IMAGE_EDGE:
        raise AttachmentError(f"{name} is {width:,} by {height:,} pixels; Claude takes images up to {MAX_IMAGE_EDGE:,} "
                              f"pixels on the longer side. {SMALLER}")
    return width, height


def _apart(name: str, data: bytes, ending: str, ask: Callable):
    """What a reading process of its own finds in a file. Not the server: a small file can be made to take all its time, or
    its memory, and a session is going on in it. (extract.py says more.)"""
    reader = extract.Reader(extract.WAITING_S)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        path = Path(folder) / f"file{ending}"
        path.write_bytes(data)
        try:
            return ask(reader, path)
        except kinds.Unreadable as e:
            if e.code == "too_long":
                raise _too_long(name) from None
            if e.code == "locked":
                raise AttachmentError(f"{name} is password-protected or encrypted, which Claude can't read. "
                                      "Save or print it as a new PDF, or take a screenshot of the page you need.") from None
            raise AttachmentError(f"{name} couldn't be read. {e}") from None
        finally:
            reader.close()


def _check_pdf(name: str, data: bytes) -> int:
    """How many pages a PDF has, once each of them has been found in it."""
    pages = _apart(name, data, ".pdf", lambda reader, path: reader.count(path, MAX_PDF_PAGES))
    if not pages:
        raise AttachmentError(f"{name} has no pages in it.")
    if pages > MAX_PDF_PAGES:
        raise AttachmentError(f"{name} has {pages} pages; chat attachments are limited to {MAX_PDF_PAGES}. {TOO_LONG}")
    return pages


def _too_long(name: str, length: int = 0) -> AttachmentError:
    about = f"about {length:,} characters; " if length else ""
    return AttachmentError(f"{name} is too long to attach ({about}the limit is {MAX_TEXT_CHARS:,} characters). {TOO_LONG}")


def _text(name: str, data: bytes) -> str:
    """A text file's words: UTF-8, UTF-16 where the file says so, or else as Windows programs save them."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", errors="replace")
    if b"\0" in data:
        raise AttachmentError(f"{name} isn't a text file, whatever its name says, so it can't be attached.")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _office_text(name: str, data: bytes) -> str:
    """The text of a Word, PowerPoint or Excel file, tables and notes included."""
    ending = Path(name).suffix.lower()
    if ending in EXCEL_EXT:
        return _apart(name, data, ending, lambda reader, path: reader.as_csv(path, MAX_TEXT_CHARS))
    return _apart(name, data, ending, lambda reader, path: "\n\n".join(kinds.gather(reader.read(path, name))["pages"]))


def _sent(size: int, kind: str) -> int:
    """How much of a request a file takes up."""
    return size if kind == "text" else (size + 2) // 3 * 4


# ---------------------------------------------------------------------------
# Keeping it with the session
# ---------------------------------------------------------------------------


_changing = threading.Lock()  # one file is added, or one description changed, at a time


def files_dir(subject_id: str, session_id: str) -> Path:
    return store.session_log_path(subject_id, session_id).parent / f"{session_id}-files"


def _name(filename: str) -> str:
    """The file's name, on one line and of a reasonable length, with its extension."""
    name = re.sub(r"[\x00-\x1f\x7f]+", " ", Path(filename or "").name).strip() or "attachment"
    ext = Path(name).suffix[:12]
    return name if len(name) <= 120 else name[:120 - len(ext)] + ext


def save(subject_id: str, session_id: str, filename: str, data: bytes, content_type: str = "") -> dict:
    """Check and store one attached file; returns its description. Raises AttachmentError with a reason."""
    name = _name(filename)
    ext = Path(name).suffix.lower()
    if not data:
        raise AttachmentError(f"{name} is empty.")
    image_type = _sniff_image(data)
    if len(data) > MAX_FILE_BYTES:
        raise AttachmentError(f"{name} is over 10 MB, too big to attach. {SMALLER if image_type else TOO_LONG}")

    fid = uuid.uuid4().hex[:10]
    meta: dict = {"id": fid, "name": name, "digests": [store.digest(data)]}
    if image_type:
        meta.update(kind="image", file=fid + IMAGE_EXT[image_type], edge=max(_check_image(name, data, image_type)))
    elif ext in (".png", ".jpg", ".jpeg", ".gif", ".webp") or content_type.startswith("image/"):
        raise AttachmentError(f"{name} isn't a PNG, JPEG, GIF or WebP image Claude can read.")
    elif ext == ".pdf" or content_type == "application/pdf" or data.startswith(b"%PDF"):
        meta.update(kind="pdf", pages=_check_pdf(name, data), file=fid + ".pdf")
    elif ext in TEXT_EXT or ext in EXCEL_EXT or ext in OFFICE_EXT or content_type.startswith("text/"):
        text = (_office_text if ext in EXCEL_EXT | OFFICE_EXT else _text)(name, data)
        text = text.replace("\r\n", "\n").strip()
        if not text:
            raise AttachmentError(f"{name} has no text in it.")
        if len(text) > MAX_TEXT_CHARS:
            raise _too_long(name, len(text))
        data = text.encode("utf-8", "replace")
        meta.update(kind="text", file=fid + ".txt")
        meta["digests"].append(store.digest(data))  # only the text is kept here: as a material it has this one
    else:
        how = "Save it as a JPEG or PNG first." if ext in PICTURE_EXT else kinds.SAVE_AS.get(ext) or (
            "Attach images (PNG, JPEG, GIF, WebP), PDFs, or Word, PowerPoint, Excel, CSV and text files.")
        raise AttachmentError(f"{name} can't be attached. {how}")

    meta["media_type"] = _MEDIA[Path(meta["file"]).suffix]
    d = files_dir(subject_id, session_id)
    with _changing:
        _check_room(d, meta, len(data))
        d.mkdir(exist_ok=True)
        store.write_bytes(d / meta["file"], data)
        store._write(d / f"{fid}.json", meta)  # last: without it, the file isn't an attachment
    return meta


def _check_room(d: Path, new: dict, size: int) -> None:
    """Refuse a file that would make every later request too big for the API."""
    there = [p for p in d.iterdir() if p.suffix in _MEDIA] if d.is_dir() else []
    used = sum(_sent(p.stat().st_size, "text" if p.suffix == ".txt" else "") for p in there)
    if used + _sent(size, new["kind"]) > MAX_SESSION_SENT:
        raise AttachmentError("This session already has a lot attached, and all of it goes back to Claude with every "
                              "reply. End the session and start a new one to attach more.")
    images = [p for p in there if _MEDIA[p.suffix].startswith("image/")]
    if new["kind"] == "image" and len(images) >= MANY_IMAGES:
        edges = [new["edge"], *((_load(p.with_suffix(".json")) or {}).get("edge") or 0 for p in images)]
        if max(edges) > MANY_EDGE:
            raise AttachmentError(f"This session has {len(images)} images already, as many as Claude takes at this size. "
                                  "End the session and start a new one to attach more.")


_known: dict[str, dict | None] = {}  # the descriptions of the attachments in use, by the file they are in


def _load(path: Path) -> dict | None:
    """The description of an attachment, read once and then kept in memory: it is needed before every request. None if
    it is gone, damaged, or not one this app would write (it may have come with a subject from elsewhere)."""
    if str(path) in _known:
        return _known[str(path)]
    try:
        meta = store._read_object(path, None)
        if meta is None:
            return None
    except store.DamagedFile as e:
        log.warning(f"An attachment can't be used: {e}")
        meta = {}
    name = str(meta.get("file"))
    if re.fullmatch(rf"{path.stem}\.(png|jpg|gif|webp|pdf|txt)", name):
        # What it is goes by the file's name, never by what the description says: it is what the file is served as.
        media = _MEDIA[Path(name).suffix]
        kind = {"image": "image", "text": "text"}.get(media.split("/")[0], "pdf")
        _known[str(path)] = {**meta, "id": path.stem, "name": str(meta.get("name") or name), "kind": kind,
                             "media_type": media}
    else:
        _known[str(path)] = None
    return _known[str(path)]


def _description(subject_id: str, session_id: str, fid: str) -> Path | None:
    return files_dir(subject_id, session_id) / f"{fid}.json" if _ID.fullmatch(fid or "") else None


def load(subject_id: str, session_id: str, fid: str) -> dict | None:
    """What is known of an attachment, with the path of its file. None if there is no such file to be had."""
    where = _description(subject_id, session_id, fid)
    meta = _load(where) if where else None
    if meta is None or not where.with_name(meta["file"]).is_file():
        return None
    return {**meta, "path": str(where.with_name(meta["file"]))}


def _change(path: Path, **new) -> None:
    """Change an attachment's description, if there still is one: a value of None takes the entry out."""
    with _changing:
        meta = _load(path)
        if meta is not None:
            meta = {k: v for k, v in {**meta, **new}.items() if v is not None}
            store._write(path, meta)
            _known[str(path)] = meta


def set_remote(subject_id: str, session_id: str, fid: str, file_id: str) -> None:
    """Record that this attachment has a copy in Claude's file storage, to be named in requests from now on."""
    _change(files_dir(subject_id, session_id) / f"{fid}.json", remote={"file_id": file_id})


def drop_remote(subject_id: str, session_id: str) -> list[str]:
    """Stop naming the uploaded copies of a session's attachments; returns their ids, for deleting them."""
    d = files_dir(subject_id, session_id)
    ids = []
    for path in sorted(d.glob("*.json")) if d.is_dir() else []:
        remote = (_load(path) or {}).get("remote") or {}
        if remote.get("file_id"):
            ids.append(remote["file_id"])
            _change(path, remote=None)
    return ids


# ---------------------------------------------------------------------------
# What was sent, once the session is over. The tutor of the next one has none of it, so it has to know that there was
# something: each session's entry in the log says so ("files"), which saves looking through the folders of all of them.
# ---------------------------------------------------------------------------


def sent(subject_id: str, session_id: str, messages: list[dict]) -> list[dict]:
    """The files the learner sent in a conversation that can be kept in the materials: [{id, name, digests}]. Not their
    pictures, which can't be, nor the pages of the materials that the tutor looked at."""
    out = {}
    for b in (b for m in messages if isinstance(m.get("content"), list) for b in m["content"] if _is_reference(b)):
        meta = load(subject_id, session_id, b.get("id", ""))
        if meta and meta["kind"] != "image":
            digests = meta.get("digests", [])
            if not digests and meta["kind"] == "pdf":  # an earlier version of the app kept none
                with contextlib.suppress(OSError):  # (a session ends all the same)
                    digests = [store.file_digest(Path(meta["path"]))]
            out[(meta["name"], *digests)] = {"id": meta["id"], "name": meta["name"], "digests": digests}
    return list(out.values())


def not_kept(subject_id: str, files: list[dict], materials: list[dict]) -> list[dict]:
    """Which of the files sent in a session (see sent) aren't among the materials by now: [{id, name}]. They are told by
    their content, as they may go by another name there, or have given way to a newer version since; by the name where
    nothing else is known, from earlier versions of the app."""
    there = [*materials, *intake.coming(subject_id)]

    def same(f: dict, m: dict) -> bool:
        if f.get("digests") and m.get("digest"):
            return any(d in f["digests"] for d in (m["digest"], *m.get("before", ())))
        return Path(f["name"]).stem.lower() == Path(m["name"]).stem.lower()
    return [public(f) for f in files if not any(same(f, m) for m in there)]


def fill() -> int:
    """The first time, say in the log which files were sent in the sessions there have been (one that ends says so itself).
    Returns how many entries that made. Safe to call at every start."""
    n = 0
    for sid in (s["id"] for s in store.list_subjects()):
        try:
            prog = store.load_progress(sid)
            new = {e["session"]: {"files": []} for e in prog["log"] if e.get("session") and "files" not in e
                   and not e.get("erased") and e["session"] not in (prog.get("open") or {})}
            if not new:
                continue
            folder = store.subject_dir(sid) / "sessions"
            for session in new.keys() & {p.name.removesuffix("-files") for p in folder.glob("*-files")}:
                with contextlib.suppress(store.DamagedFile):  # (it can't be looked back at with its files either)
                    state = store._read_object(folder / f"{session}.state.json", None) or {}
                    new[session] = {"files": sent(sid, session, state.get("messages") or [])}
            store.amend_log(sid, new)
            n += len(new)
        except store.DamagedFile as e:
            log.warning(f"Skipping {sid}: {e}")
    return n


def public(meta: dict) -> dict:
    """What the browser is told about an attachment."""
    return {k: meta[k] for k in ("id", "name", "kind", "pages") if k in meta}


def reference(meta: dict) -> dict:
    """The block the conversation keeps in place of the file itself."""
    return {"type": "attachment", **public(meta)}


# ---------------------------------------------------------------------------
# Sending it
# ---------------------------------------------------------------------------


class _Cache:
    """The files as they are sent, so that they aren't read and encoded again for every request: the ones used last, up
    to a number of bytes, until their session ends."""

    def __init__(self, limit: int) -> None:
        self.limit, self.held, self._files, self._guard = limit, 0, {}, threading.Lock()

    def get(self, path: str, kind: str) -> str:
        with self._guard:
            if path in self._files:
                self._files[path] = self._files.pop(path)  # used last
                return self._files[path]
        data = store._patiently(Path(path).read_bytes, Path(path))
        ready = data.decode("utf-8") if kind == "text" else base64.standard_b64encode(data).decode("ascii")
        with self._guard:
            if path not in self._files:
                self._files[path] = ready
                self.held += len(ready)
            while self.held > self.limit:
                self.held -= len(self._files.pop(next(iter(self._files))))
        return ready

    def drop(self, folder: str) -> None:
        with self._guard:
            for path in [p for p in self._files if Path(p).parent.name == folder]:
                self.held -= len(self._files.pop(path))


_cache = _Cache(CACHE_BYTES)


def forget(session_id: str) -> None:
    """Let go of what is kept in memory for a session's attachments: it has ended."""
    folder = f"{session_id}-files"
    _cache.drop(folder)
    for path in [p for p in list(_known) if Path(p).parent.name == folder]:
        _known.pop(path, None)


def _ready(subject_id: str, session_id: str, b: dict, carried: bool = False) -> tuple[dict | None, str]:
    """The attachment a reference stands for and its file as it is sent ("" if the request names a stored copy instead,
    unless it has to be carried). (None, "") if it can't be sent: it is gone or damaged, or Claude has refused it."""
    where = _description(subject_id, session_id, b.get("id", ""))
    meta = _load(where) if where else None
    if meta is None or meta.get("unreadable"):
        return None, ""
    if not carried and (meta.get("remote") or {}).get("file_id"):
        return meta, ""
    try:
        return meta, _cache.get(str(where.with_name(meta["file"])), meta["kind"])
    except (FileNotFoundError, UnicodeDecodeError) as e:
        log.warning(f"An attachment of session {session_id} can't be used ({type(e).__name__}).")
        # Should it turn up again, the session goes on without it: what Claude has been sent mustn't change back and forth.
        _known[str(where)] = {**meta, "unreadable": True}
        return None, ""


def _expand_block(subject_id: str, session_id: str, b: dict) -> list[dict]:
    meta, data = _ready(subject_id, session_id, b)
    name = b.get("name", "attachment")
    if meta is None:
        return [{"type": "text", "text": f"[Attached file {name} couldn't be read.]"}]
    if meta["kind"] == "text":
        return [{"type": "text", "text": f"[Attached file: {name}]\n{data}"}]
    label = {"type": "text", "text": f"[Attached {'image' if meta['kind'] == 'image' else 'PDF'}: {name}]"}
    if not data:
        # Should the stored copy be gone (expired, deleted), the request fails and the session switches its
        # files to the other form: see TutorSession._run_tool_loop.
        source = {"type": "file", "file_id": meta["remote"]["file_id"]}
    else:
        source = {"type": "base64", "media_type": meta["media_type"], "data": data}
    return [label, {"type": "image" if meta["kind"] == "image" else "document", "source": source}]


def _in_result(subject_id: str, session_id: str, b: dict) -> list[dict]:
    """A file a tool brought into the conversation, as it goes inside that tool's result: the file alone
    (the tool's own words introduce it), and always carried in the request itself."""
    meta, data = _ready(subject_id, session_id, b, carried=True)
    if meta is None or meta["kind"] not in REMOTE_KINDS:
        return [{"type": "text", "text": f"[{b.get('name', 'The file')} couldn't be read.]"}]
    return [{"type": "image" if meta["kind"] == "image" else "document",
             "source": {"type": "base64", "media_type": meta["media_type"], "data": data}}]


def _is_reference(b) -> bool:
    return isinstance(b, dict) and b.get("type") == "attachment"


def _inner(b) -> list:
    """What is inside a tool's result, if it is made of blocks."""
    result = isinstance(b, dict) and b.get("type") == "tool_result" and isinstance(b.get("content"), list)
    return b["content"] if result else []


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
                elif any(_is_reference(x) for x in _inner(b)):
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


# ---------------------------------------------------------------------------
# When Claude refuses one all the same
# ---------------------------------------------------------------------------

_PLACE = re.compile(r"messages\.(\d+)\.content\.(\d+)(?:(?:\.tool_result)?\.content\.(\d+))?")


def _references(messages: list[dict]) -> list[dict]:
    """The attachments in a conversation, in order."""
    return [x for m in messages if isinstance(m.get("content"), list) for b in m["content"] for x in (b, *_inner(b))
            if _is_reference(x)]


def about_error(subject_id: str, session_id: str, messages: list[dict], said: str) -> str | None:
    """Which attachment (its id) an error from the API is about, going by the place in the conversation it names. One that
    speaks of an image or a PDF without naming a place is put down to the last of those attached. None: it is about
    something else."""
    place = _PLACE.search(said)
    if place:
        at, block, inside = int(place[1]), int(place[2]), int(place[3] or 0)
        content = messages[at].get("content") if at < len(messages) else None
        for b in content if isinstance(content, list) else []:
            block -= len(_expand_block(subject_id, session_id, b)) if _is_reference(b) else 1
            if block < 0:  # this is the one, as the conversation was sent
                found = b if _is_reference(b) else next(iter(_inner(b)[inside:]), None)
                return found["id"] if _is_reference(found) else None
        return None
    words = {"image": r"\bimages?\b", "pdf": r"\b(pdf|document)s?\b"}
    kinds = [kind for kind, word in words.items() if re.search(word, said, re.I)]
    for b in reversed(_references(messages)):
        meta, _ = _ready(subject_id, session_id, b)
        if meta and meta["kind"] in kinds:
            return b["id"]
    return None


def mark_unreadable(subject_id: str, session_id: str, fid: str) -> None:
    """Send no more of this attachment than a line saying it couldn't be read. (The learner can still open it.)"""
    path = _description(subject_id, session_id, fid)
    if path:
        _change(path, unreadable=True)


def take_out(subject_id: str, session_id: str, messages: list[dict], status: int, said: str) -> list[str]:
    """When Claude refuses a request because of a file in it, take that file out of the conversation; when the request is
    too big altogether (status 413), the biggest files until the rest fits. Returns their names, for telling the learner.
    With none, the refusal is about something else, and asking again won't help."""
    if status == 413:
        sizes = {}
        for b in _references(messages):
            meta, data = _ready(subject_id, session_id, b)
            if data and meta["kind"] in REMOTE_KINDS:
                sizes[b["id"]] = len(data)
        room, ids = min(MAX_SESSION_SENT, sum(sizes.values()) * 3 // 4), []
        for fid in sorted(sizes, key=lambda f: -sizes[f]):
            if sum(sizes[f] for f in sizes if f not in ids) <= room:
                break
            ids.append(fid)
    else:
        found = about_error(subject_id, session_id, messages, said) if status == 400 else None
        ids = [found] if found and _ready(subject_id, session_id, {"id": found})[0] else []
    names = {b["id"]: b.get("name", "attachment") for b in _references(messages)}
    for fid in ids:
        mark_unreadable(subject_id, session_id, fid)
        log.warning(f"Session {session_id}: an attachment was taken out of the conversation, as Claude refused it "
                    f"(status {status}).")
    return [names[fid] for fid in ids]
