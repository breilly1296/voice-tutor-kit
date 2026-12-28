"""The command line: what it prints and its exit code, when things go well and when they don't.

    .venv\\Scripts\\python tests\\cli_test.py
"""

import contextlib
import io
import os
import sys
import tempfile
import zipfile
from pathlib import Path

os.environ.update(TUTOR_DATA_DIR=tempfile.mkdtemp(), ANTHROPIC_API_KEY="", ELEVENLABS_API_KEY="")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from openpyxl import Workbook  # noqa: E402

from tutor import cli, store  # noqa: E402

files = Path(tempfile.mkdtemp())


def run(*args, code: int = 0, encoding: str = "utf-8") -> str:
    """Run a command: what it printed (errors after the rest), having checked its exit code."""
    out, err = (io.TextIOWrapper(io.BytesIO(), encoding=encoding) for _ in range(2))
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            got = cli.main([str(a) for a in args])
        except SystemExit as e:  # (how argparse ends)
            got = e.code
    said = ""
    for stream in (out, err):
        stream.flush()
        said += stream.buffer.getvalue().decode(encoding).replace("\r\n", "\n")
    assert got == code, (args, got, said)
    assert (code == 0) == (not err.buffer.getvalue()), f"errors, and only errors, go where errors go: {said}"
    assert "Traceback" not in said and "Errno" not in said, said
    return said


def test_subjects():
    assert "No subjects in" in run("list")
    assert "A subject needs a name." in run("new", "  ", code=1)
    assert "id: bookkeeping-basics" in run("new", "Bookkeeping Basics", "--description", "Thayer Co.'s own course")
    assert "(a book club) with id: letters" in run("new", "Letters", "--style", "discussion")
    run("new", "Бухгалтерия")
    assert "?" in run("list", encoding="cp1252"), "a name the output has no letters for"
    assert "usage:" in run("lisst", code=2) and "usage:" in run("add", "bookkeeping-basics", code=2)
    for command in (["add", "x.txt"], ["import-topics", "x.csv"], ["check-course"]):
        assert "No subject with id 'nope'." in run(command[0], "nope", *command[1:], code=1)
    print("ok  subjects are made and listed; a mistake is said in plain words, with exit code 1 (2: a mistyped command)")

    folder = store.subject_dir("bookkeeping-basics")
    fine = (folder / "progress.json").read_text("utf-8")
    (folder / "progress.json").write_text(fine[:20], encoding="utf-8")
    said = run("list", code=1)
    assert "bookkeeping-basics: Bookkeeping Basics  (0 files, ? topics)" in said and "progress.json" in said, said
    tracker = files / "topics.csv"
    tracker.write_text("Module,Topic\nUnit 1,Accruals\nUnit 1,Deferrals\n", encoding="utf-8")
    assert "progress.json" in run("import-topics", "bookkeeping-basics", tracker, code=1)
    (folder / "progress.json").write_text(fine, encoding="utf-8")
    (folder / "subject.json").write_text("{", encoding="utf-8")
    said = run("list", code=1)
    assert "letters: Letters" in said and "subject.json" in said and "bookkeeping-basics:" not in said, said
    (folder / "subject.json").write_text('{"name": "Bookkeeping Basics"}', encoding="utf-8")
    print("ok  a damaged file is named, and the other subjects are listed all the same")


def test_files():
    good, odd = files / "Notes on accruals.txt", files / "song.mp3"
    good.write_text("Revenue is earned when the work is done.", encoding="utf-8")
    odd.write_bytes(b"\0\1")
    said = run("add", "bookkeeping-basics", good, files / "missing.pdf", files, odd, code=1)
    assert "added 1 pages" in said and "there is no file" in said and "missing.pdf" in said and "is a folder" in said, said
    assert "can't read .mp3 files" in said and "3 of the 4 files couldn't be added." in said, said
    assert [m["name"] for m in store.list_materials("bookkeeping-basics")] == [good.name]
    assert "replaced the copy already there" in run("add", "bookkeeping-basics", good)
    real, cli.ingest_file = cli.ingest_file, lambda *a: 1 / 0
    assert "couldn't be read (ZeroDivisionError). Is it damaged?" in run("add", "bookkeeping-basics", good, code=1)
    cli.ingest_file = real
    print("ok  a file that can't be added is reported, with exit code 1, and the others are added")

    assert "Read 2 topic rows; added 2 new topics." in run("import-topics", "bookkeeping-basics", files / "topics.csv")
    assert "added 0 new" in run("import-topics", "bookkeeping-basics", files / "topics.csv")
    book = Workbook()
    book.active.append(["Module", "Topic"])
    book.active.append(["Unit 2", "Depreciation"])
    book.save(files / "topics.xlsx")
    whole = (files / "topics.xlsx").read_bytes()
    for name, data in (("cut.xlsx", whole[:len(whole) // 2]), ("page.xlsx", b"<html>Sign in</html>")):
        (files / name).write_bytes(data)
        assert name in run("import-topics", "bookkeeping-basics", files / name, code=1)
    assert "missing.csv" in run("import-topics", "bookkeeping-basics", files / "missing.csv", code=1)
    real, cli.read_tracker = cli.read_tracker, lambda path: b"Caf\xe9".decode("utf-8")
    said = run("import-topics", "bookkeeping-basics", files / "topics.csv", code=1)
    cli.read_tracker = real
    assert "topics.csv couldn't be read" in said and "codec" not in said and "byte" not in said, said
    assert "added 1 new" in run("import-topics", "bookkeeping-basics", files / "topics.xlsx")
    print("ok  a tracker that is missing or damaged is reported, and changes nothing")

    # What the libraries say about a file by themselves (pypdf: "EOF marker not found") isn't passed on.
    (files / "letter.pdf").write_bytes(b"%PDF-1.7 and no more")
    said = run("add", "bookkeeping-basics", files / "letter.pdf", code=1)
    assert [line.split(":")[0] for line in said.splitlines()] == ["Reading letter.pdf …", "  not added"], said
    lists = (b'<extLst><ext xmlns:x="http://schemas.microsoft.com/office/spreadsheetml/2009/9/main" '
             b'uri="{CCE6A557-97BC-4b89-ADB6-D9C93CAAB3DF}"><x:dataValidations count="0"/></ext></extLst></worksheet>')
    with zipfile.ZipFile(files / "topics.xlsx") as z, zipfile.ZipFile(files / "lists.xlsx", "w") as changed:
        for name in z.namelist():  # with a drop-down list in it, whose choices are on another sheet
            changed.writestr(name, z.read(name).replace(b"</worksheet>", lists))
    assert "added 0 new" in run("import-topics", "bookkeeping-basics", files / "lists.xlsx")
    print("ok  only the app's own words are printed")

    assert "No course map yet. It goes in" in run("check-course", "bookkeeping-basics", code=1)
    course = store.subject_dir("bookkeeping-basics") / "course.json"
    course.write_text("{", encoding="utf-8")
    assert "course.json" in run("check-course", "bookkeeping-basics", code=1)
    course.write_text('\ufeff{"units": [{"code": "U1", "title": "One", "modules": [{"code": "M1", "title": "Accruals"}]}]}',
                      encoding="utf-8")
    assert "course.json is usable" in run("check-course", "bookkeeping-basics")
    print("ok  the course map is checked")


if __name__ == "__main__":
    test_subjects()
    test_files()
    print("Command line tests passed.")
