"""Attached files that are damaged, cut short, too big, gone later, or refused by Claude: none may cost the session.

    .venv\\Scripts\\python tests\\badfiles_test.py
"""

import base64
import io
import json
import os
import struct
import sys
import tempfile
import threading
import time
import zipfile
import zlib
from pathlib import Path

os.environ.update(TUTOR_DATA_DIR=tempfile.mkdtemp(), ANTHROPIC_API_KEY="", ELEVENLABS_API_KEY="")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import openpyxl  # noqa: E402
import pypdf  # noqa: E402

from tutor import attachments as A  # noqa: E402
from tutor import store  # noqa: E402

SUBJECT = store.create_subject("Bookkeeping Basics")["id"]


def new_session(n=[0]):
    n[0] += 1
    return f"20261224-120000-{n[0]:04x}"


def png(width=4, height=3, filler=0):
    """A whole PNG; filler adds that many bytes to it, in a part that readers skip."""
    def part(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    rows = zlib.compress(b"".join(b"\0" + b"\x40" * width for _ in range(height)))
    return (b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
            + (part(b"teSt", b"x" * filler) if filler else b"") + part(b"IDAT", rows) + part(b"IEND", b""))


def jpeg(width=16, height=8):
    """Built like one from a camera: a preview inside a header, picture data with escaped bytes, two scans."""
    def part(marker, body):
        return bytes([0xFF, marker]) + struct.pack(">H", len(body) + 2) + body
    preview = b"Exif\0\0" + b"\xff\xd8\xff\xd9"
    scan = part(0xDA, b"\1\1\0\0\x3f\0") + b"\x12\xff\x00\x34\xff\xd0\x56"
    return (b"\xff\xd8" + part(0xE1, preview) + part(0xDB, b"\0" + b"\1" * 64) + b"\xff"
            + part(0xC2, struct.pack(">BHHB", 8, height, width, 1) + b"\1\x11\0") + part(0xC4, b"\0" * 20)
            + scan + scan + b"\xff\xd9")


def gif(width=5, height=6):
    return (b"GIF89a" + struct.pack("<HHBBB", width, height, 0x80, 0, 0) + b"\0" * 6 + b"\x21\xf9\x04\0\0\0\0\0"
            + b"\x2c" + struct.pack("<HHHHB", 0, 0, width, height, 0) + b"\x02\x03\x44\x01\x00\x00" + b"\x3b")


def webp(kind=b"VP8L", width=7, height=9):
    body = {b"VP8L": b"\x2f" + ((width - 1) | (height - 1) << 14).to_bytes(4, "little"),
            b"VP8 ": b"\x10\0\0\x9d\x01\x2a" + struct.pack("<HH", width, height),
            b"VP8X": b"\0\0\0\0" + (width - 1).to_bytes(3, "little") + (height - 1).to_bytes(3, "little")}[kind] + b"\0" * 7
    inside = b"WEBP" + kind + struct.pack("<I", len(body)) + body
    return b"RIFF" + struct.pack("<I", len(inside)) + inside


def pdf(pages=1):
    w = pypdf.PdfWriter()
    for _ in range(pages):
        w.add_blank_page(width=200, height=200)
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


def workbook(cells):
    wb = openpyxl.Workbook()
    wb.active.title = "Till"
    for (row, column), value in cells.items():
        wb.active.cell(row, column, value)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def refused(name, data, *needles, session=None, ctype=""):
    session = session or new_session()
    was = sorted(A.files_dir(SUBJECT, session).glob("*")) if A.files_dir(SUBJECT, session).exists() else []
    try:
        A.save(SUBJECT, session, name, data, ctype)
    except A.AttachmentError as e:
        assert all(n in str(e) for n in needles), (needles, str(e))
        assert sorted(A.files_dir(SUBJECT, session).glob("*")) == was, "nothing is kept of a refused file"
        return
    raise AssertionError(f"{name} should have been refused")


def test_checked_when_added():
    session = new_session()
    whole = {"a.png": (png(), 4), "a.jpg": (jpeg(), 16), "a.gif": (gif(), 6), "b.webp": (webp(), 9),
             "c.webp": (webp(b"VP8 "), 9), "d.webp": (webp(b"VP8X"), 9)}
    for name, (data, edge) in whole.items():
        assert A.save(SUBJECT, session, name, data)["edge"] == edge, name
        for cut in {max(14, len(data) // 3), len(data) // 2, len(data) - 9, len(data) - 2}:
            refused(name, data[:cut], "damaged or incomplete")
    broken = bytearray(png())
    broken[20] ^= 1
    refused("flipped.png", bytes(broken), "damaged")
    refused("page.png", b"<html>Not found</html>", "isn't a PNG")
    print("ok  an image is taken only if it is whole, from its first byte to its last")

    assert A.save(SUBJECT, session, "wide.png", png(8000, 2))["edge"] == 8000
    refused("panorama.png", png(8001, 2), "8,001 by 2 pixels", "screenshot of the part")
    assert A.save(SUBJECT, session, "big.png", png(filler=7_800_000))
    refused("bigger.png", png(filler=7_900_000), "7.5 MB at most", "screenshot")  # it grows by a third when it is sent
    refused("huge.png", png(filler=A.MAX_FILE_BYTES), "over 10 MB", "screenshot")
    print("ok  an image too big to be sent is refused when it is added, with what to do about it")

    assert A.save(SUBJECT, session, "short.pdf", pdf(3))["pages"] == 3
    for share in (0.4, 0.95):
        refused("cut.pdf", pdf(3)[:int(len(pdf(3)) * share)], "couldn't be read", "damaged")
    refused("page.pdf", b"<html>Please sign in</html>", "couldn't be read", "damaged")
    refused("empty.pdf", pdf(0), "no pages")
    print("ok  a PDF is taken only if every one of its pages is there")

    long = A.save(SUBJECT, session, "x" * 200 + ".png", png())["name"]
    assert len(long) == 120 and long.endswith(".png"), long
    assert A.save(SUBJECT, session, "two\nlines\x00.md", b"text")["name"] == "two lines .md"
    print("ok  a long name keeps its ending")


def text_of(session, meta):
    return A.expand(SUBJECT, session, [{"role": "user", "content": [A.reference(meta)]}])[0]["content"][0]["text"]


def test_texts_and_workbooks():
    session = new_session()
    for name, data in {"utf8.txt": "Café, 3 €".encode(), "bom.txt": "\ufeffCafé, 3 €".encode(),
                       "windows.csv": "Café, 3 €".encode("cp1252"), "notepad.txt": "Café, 3 €".encode("utf-16")}.items():
        meta = A.save(SUBJECT, session, name, data)
        assert text_of(session, meta) == f"[Attached file: {name}]\nCafé, 3 €", text_of(session, meta)
    refused("program.txt", b"MZ\x90\0\3\0\0\0", "isn't a text file")
    print("ok  text is read right however it was saved")

    # Not in the server itself: a small file can be made to take all its time, or its memory. One stray cell far out used
    # to mean reading millions of empty ones (13 seconds, with the app standing still).
    A.kinds.as_csv = A.kinds.read = A.kinds.pdf.count = None
    t0 = time.monotonic()
    meta = A.save(SUBJECT, session, "stray.xlsx", workbook({(1, 1): "Cash", (2, 2): 12.5, (20_000, 800): "x"}))
    text = text_of(session, meta)
    assert text.startswith("[Attached file: stray.xlsx]\nSheet: Till\nCash\n,12.5\n"), text[:80]
    assert time.monotonic() - t0 < 10, time.monotonic() - t0
    many = workbook({(r, c): "Northwind Repairs" for r in range(1, 3001) for c in range(1, 5)})
    refused("ledger.xlsx", many, "too long", "60,000", "Materials tab")
    refused("cut.xlsx", many[:5000], "couldn't be read", "damaged")
    bomb = io.BytesIO(workbook({(1, 1): "Cash"}))
    with zipfile.ZipFile(bomb, "a", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/more.xml", b" " * 5_000_000)
    refused("bomb.xlsx", bomb.getvalue(), "unpacks to far more")
    A.extract.WAITING_S, was = 0.001, A.extract.WAITING_S
    for name, data in (("slow.xlsx", workbook({(1, 1): "Cash"})), ("slow.pdf", pdf()), ("slow.docx", b"PK\3\4")):
        refused(name, data, "takes too long")
    A.extract.WAITING_S = was
    print("ok  a workbook is read from its first cell, and no further than the limit; nothing is waited for without end")


def test_room():
    session = new_session()
    A.MAX_SESSION_SENT, was = 100_000, A.MAX_SESSION_SENT
    A.save(SUBJECT, session, "a.png", png(filler=50_000))
    refused("b.png", png(filler=30_000), "a lot attached", session=session)  # 80,000 bytes, but 107,000 as they are sent
    A.save(SUBJECT, session, "c.txt", b"x" * 30_000)
    A.MAX_SESSION_SENT = was
    session = new_session()
    for i in range(A.MANY_IMAGES - 1):
        A.save(SUBJECT, session, f"{i}.png", png(1200, 1))
    A.save(SUBJECT, session, "tall.png", png(1, 2400))
    refused("one more.png", png(), "20 images", session=session)  # with more than 20, none may be over 2,000 pixels
    A.save(SUBJECT, session, "but a page.pdf", pdf())
    print("ok  a session never holds more than one request can carry")


def attached(session, *metas, words="Is this right?"):
    return {"role": "user", "content": [*(A.reference(m) for m in metas), {"type": "text", "text": words}]}


def gone(name):
    return {"type": "text", "text": f"[Attached file {name} couldn't be read.]"}


def test_damaged_later():
    session = new_session()
    folder = A.files_dir(SUBJECT, session)
    a, b, c, d, e = (A.save(SUBJECT, session, n, data) for n, data in
                     (("a.png", png()), ("b.pdf", pdf()), ("c.txt", b"notes"), ("d.png", png(5)), ("e.txt", b"more")))
    said = [attached(session, a, b, c, d, e), {"role": "assistant", "content": "Yes."}]
    whole = A.expand(SUBJECT, session, said)
    kinds = [x["type"] for x in whole[0]["content"]]
    assert kinds == ["text", "image", "text", "document", "text", "text", "image", "text", "text"], kinds
    A.forget(session)  # as after a restart
    (folder / a["file"]).unlink()
    (folder / f"{b['id']}.json").write_text("{ cut sho", encoding="utf-8")
    (folder / f"{c['id']}.json").unlink()
    (folder / f"{d['id']}.json").write_text(json.dumps({**d, "file": "../../progress.json"}), encoding="utf-8")
    (folder / e["file"]).write_bytes(b"\xff\xfe\xfa")
    now = A.expand(SUBJECT, session, said)
    assert now[0]["content"] == [*map(gone, ("a.png", "b.pdf", "c.txt", "d.png", "e.txt")), whole[0]["content"][-1]], now
    assert all(A.load(SUBJECT, session, m["id"]) is None for m in (a, b, c, d)) and now[1] == said[1]
    (folder / a["file"]).write_bytes(png())  # (a sync program had moved it away for a moment)
    assert A.expand(SUBJECT, session, said) == now, "what Claude is sent doesn't change back and forth"
    A.set_remote(SUBJECT, session, c["id"], "file_1")
    assert not (folder / f"{c['id']}.json").exists() and A.drop_remote(SUBJECT, session) == []
    print("ok  a file that is gone or damaged later leaves a line in its place, and the session goes on")

    assert A.load(SUBJECT, "20261224-120000-ffff", "0123456789") is None
    assert not A.files_dir(SUBJECT, "20261224-120000-ffff").exists(), "looking makes no folder"
    # What a file is goes by its name, so a description from elsewhere can't have it served as a web page.
    f = A.save(SUBJECT, session, "f.txt", b"<script>")
    A.forget(session)
    (folder / f"{f['id']}.json").write_text(json.dumps({**f, "media_type": "text/html"}), encoding="utf-8")
    assert A.load(SUBJECT, session, f["id"])["media_type"] == "text/plain"
    print("ok  a description that has been changed can't point at other files or pass one off as a page")


def test_refused_by_claude():
    session = new_session()
    a, b, c, page = (A.save(SUBJECT, session, n, data) for n, data in
                     (("a.png", png()), ("b.pdf", pdf()), ("notes.txt", b"notes"), ("Chapter 2 page 7.pdf", pdf())))
    said = [{"role": "user", "content": "Hello"}, {"role": "assistant", "content": "Hello."}, attached(session, a, c, b),
            {"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "view_page", "input": {}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": [
                {"type": "text", "text": "Page 7, as printed:"}, A.reference(page)]}]}]

    def about(text):
        return A.about_error(SUBJECT, session, said, text)

    sent = A.expand(SUBJECT, session, said)
    for i, block in enumerate(sent[2]["content"]):  # wherever the API points in what it was sent, the right file is found
        what = about(f"messages.2.content.{i}.image.source.base64.data: Could not process image")
        assert what == [a["id"], a["id"], c["id"], b["id"], b["id"], None][i], (i, block["type"], what)
    for place in ("messages.4.content.0.tool_result.content.1.document.source", "messages.4.content.0.content.1"):
        assert about(f"{place}: The PDF specified was not valid.") == page["id"]
    assert about("messages.4.content.0.tool_result.content.0: text is wrong") is None
    assert about("messages.1.content.0: Invalid `signature` in `thinking` block.") is None
    assert about("messages.9.content.0: Could not process image") is None
    assert about("Could not process image") == a["id"] and about("The PDF specified was not valid.") == page["id"]
    assert about("prompt is too long") is None
    print("ok  an error from the API is traced to the file it is about")

    assert A.take_out(SUBJECT, session, said, 400, "messages.1.content.0: Invalid `signature` in `thinking` block.") == []
    assert A.take_out(SUBJECT, session, said, 529, "Overloaded: could not process image") == []
    assert A.take_out(SUBJECT, session, said, 400, "messages.2.content.1.image.source: Could not process image") == ["a.png"]
    A.forget(session)
    now = A.expand(SUBJECT, session, said)
    assert now[2]["content"] == [gone("a.png"), *sent[2]["content"][2:]] and now[4] == sent[4]
    assert Path(A.load(SUBJECT, session, a["id"])["path"]).read_bytes() == png(), "the learner can still open it"
    assert A.take_out(SUBJECT, session, said, 400, "Could not process image") == [], "no other image is left to blame"
    assert A.take_out(SUBJECT, session, said, 400, "messages.4.content.0.tool_result.content.1: invalid") == [page["name"]]
    now = A.expand(SUBJECT, session, said)
    assert now[4]["content"][0]["content"][1] == {"type": "text", "text": f"[{page['name']} couldn't be read.]"}
    A.mark_unreadable(SUBJECT, session, "ffffffffff")  # one that isn't there: nothing happens
    print("ok  a file Claude refuses is taken out of the conversation, once and for good")

    session = new_session()
    metas = [A.save(SUBJECT, session, f"{n}.png", png(filler=n)) for n in (1000, 9000, 3000, 2000)]
    said = [attached(session, *metas)]
    assert A.take_out(SUBJECT, session, said, 413, "Request exceeds the maximum size") == ["9000.png"]
    assert [x for x in A.expand(SUBJECT, session, said)[0]["content"] if x["type"] == "text"][1] == gone("9000.png")
    print("ok  when a request is too big altogether, the biggest files go first")


def test_cache():
    cache = A._Cache(1000)
    folder = Path(tempfile.mkdtemp()) / "20261224-120000-aaaa-files"
    folder.mkdir()
    for n in range(5):
        (folder / f"{n}.txt").write_text(str(n) * 300, encoding="utf-8")
    (folder / "big.txt").write_text("b" * 5000, encoding="utf-8")
    paths = [str(folder / f"{n}.txt") for n in range(5)]
    first = cache.get(paths[0], "text")
    assert cache.get(paths[1], "text") and cache.get(paths[2], "text") and cache.held == 900
    assert cache.get(paths[0], "text") is first  # used last now, so 1 goes when 3 comes
    cache.get(paths[3], "text")
    assert cache.held == 900 and set(cache._files) == {paths[0], paths[2], paths[3]}
    assert cache.get(str(folder / "big.txt"), "text") == "b" * 5000 and cache.held <= 1000
    threads = [threading.Thread(target=lambda: [cache.get(p, "text") for p in paths * 20]) for _ in range(8)]
    [t.start() for t in threads], [t.join() for t in threads]
    assert cache.held == sum(map(len, cache._files.values())) <= 1000
    cache.drop("20261224-120000-bbbb-files")
    assert cache._files
    cache.drop(folder.name)
    assert not cache._files and cache.held == 0
    session = new_session()
    meta = A.save(SUBJECT, session, "a.png", png())
    said = [attached(session, meta)]
    one, two = A.expand(SUBJECT, session, said), A.expand(SUBJECT, session, said)
    assert one[0]["content"][1]["source"]["data"] is two[0]["content"][1]["source"]["data"], "read and encoded once"
    assert base64.b64decode(one[0]["content"][1]["source"]["data"]) == png()
    A.forget(session)
    assert not [p for p in (*A._cache._files, *A._known) if session in p]
    assert A.expand(SUBJECT, session, said) == one
    print("ok  the files kept ready in memory stay within a limit, and go when their session ends")


if __name__ == "__main__":
    test_checked_when_added()
    test_texts_and_workbooks()
    test_room()
    test_damaged_later()
    test_refused_by_claude()
    test_cache()
    print("Damaged file tests passed.")
