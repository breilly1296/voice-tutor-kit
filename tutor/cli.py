"""Command-line setup: create subjects, add big material files from disk, import a tracker.

    python -m tutor.cli list
    python -m tutor.cli new "CPA FAR" --description "Becker FAR, exam Jan 30"
    python -m tutor.cli new "Inferno" --style discussion --description "A book club on Dante's Inferno"
    python -m tutor.cli add cpa-far "C:/path/FAR-F1.pdf" "C:/path/FAR-F2.pdf"
    python -m tutor.cli add cpa-far "C:/path/scanned-notes.pdf" --read-scans
    python -m tutor.cli import-topics cpa-far "C:/path/FAR Topic Tracker.xlsx"
    python -m tutor.cli check-course cpa-far

It can be used while the app is running: whichever of the two is changing a file, the other waits for it.

The exit code is 0 when it is done, 1 when it couldn't be done or not all of it (what went wrong is printed), and 2 when
the command itself was mistyped. A scan that is waiting for --read-scans is not an error.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from pathlib import Path

from . import kinds, plan, store
from .ingest import ScannedPdf, ingest_file, read_tracker


def _problem(message: object) -> int:
    """Say what went wrong, where errors go. Returns the exit code for it."""
    print(message, file=sys.stderr)
    return 1


def _words(e: Exception) -> str:
    """An error in plain words. The app's own errors are that already; the system's come with numbers and quotes."""
    if isinstance(e, OSError) and not isinstance(e, store.InUse) and e.strerror:
        return f"{e.filename}: {e.strerror}." if e.filename else f"{e.strerror}."
    return str(e) or type(e).__name__


def _cost(estimate: dict) -> str:
    dollars = estimate["dollars"]
    about = "" if dollars is None else "for under 1 cent " if dollars < 0.01 else f"for about ${dollars:.2f} "
    return f"{about}with {estimate['model']}"


def _read_scan(subject_id: str, path: Path, pages: int) -> dict | None:
    """Have Claude read a scanned PDF (this spends Claude credits). Imported here: only this needs the API."""
    from . import reader, session

    def progress(read: int) -> None:
        print(f"\r  Claude has read {read} of {pages} pages", end="", flush=True)

    async def read() -> dict | None:
        try:
            return await reader.read_scan(subject_id, path, path.name, pages, progress=progress)
        finally:
            await session.close_client()

    try:
        return asyncio.run(read())
    finally:
        print()


def _list(args) -> int:
    subjects, damaged = store.list_subjects(), [d["message"] for d in store.damaged_subjects()]
    for s in subjects:
        mats, topics = store.list_materials(s["id"]), "?"
        try:
            topics = len(store.load_progress(s["id"])["topics"])
        except store.DamagedFile as e:
            damaged.append(str(e))
        print(f"{s['id']}: {s['name']}  ({len(mats)} files, {topics} topics)")
        for m in mats:
            print(f"    {m['name']} ({m['page_count']} pages)")
    if not subjects:
        print(f"No subjects in {store.DATA_DIR} yet.")
    return _problem("\n".join(damaged)) if damaged else 0


def _new(args) -> int:
    s = store.create_subject(args.name, args.description, args.style)
    kind = " (a book club)" if store.is_discussion(s) else ""
    print(f"Created subject '{s['name']}'{kind} with id: {s['id']}")
    return 0


def _add(args) -> int:
    failed = 0
    for path in args.files:
        print(f"Reading {path.name} …", flush=True)
        t0, by_claude = time.time(), False
        try:
            if not path.is_file():
                raise ValueError(f"there is no file {path}" if not path.is_dir() else f"{path} is a folder")
            try:
                info = ingest_file(args.subject, path.resolve())
            except ScannedPdf as scan:
                from . import reader

                if not args.read_scans:
                    print(f"  skipped: {scan} Claude can read it into text, {_cost(reader.estimate(scan.pages))}: "
                          "run this again with --read-scans.", file=sys.stderr)
                    continue
                print(f"  It is a scan: Claude reads its {scan.pages} pages, {_cost(reader.estimate(scan.pages))}. "
                      "Pages already read on an earlier try aren't read again.")
                by_claude = True
                info = _read_scan(args.subject, path.resolve(), scan.pages)
            did = "replaced the copy already there with" if info["replaced"] else "added"
            print(f"  {did} {info['page_count']} pages in {time.time() - t0:.0f}s")
        except (ValueError, OSError) as e:
            failed += _problem(f"  not added: {_words(e)}")
        except Exception as e:  # noqa: BLE001 - a failed request to Claude, or a file broken in a way of its own
            if by_claude:
                from .shared import claude_problem

                failed += _problem(f"  stopped: {claude_problem(e)}\n  The pages already read are kept: run the same "
                                   "command to carry on.")
            else:
                failed += _problem(f"  not added: {path.name} couldn't be read ({type(e).__name__}). Is it damaged?")
    if failed and len(args.files) > 1:
        _problem(f"{failed} of the {len(args.files)} files couldn't be added.")
    return 1 if failed else 0


def _import_topics(args) -> int:
    try:
        rows = read_tracker(args.file)
    except Exception as e:  # noqa: BLE001 - a workbook can be broken in more ways than its reader has names for
        if isinstance(e, (ValueError, OSError)) and not isinstance(e, UnicodeError):
            raise  # (it says in words what is wrong)
        raise ValueError(f"{args.file.name} couldn't be read ({type(e).__name__}). Is it damaged? Opening it in Excel and "
                         "saving it as a workbook (.xlsx) may help.") from e
    added = store.import_topics(args.subject, rows)
    print(f"Read {len(rows)} topic rows; added {added} new topics.")
    return 0


def _check_course(args) -> int:
    path = plan.course_path(args.subject)
    course = store._read(path, None)
    if course is None:
        return _problem(f"No course map yet. It goes in {path} (the README describes it).")
    errors, warnings = plan.check_course(course)
    for line in errors:
        _problem(f"  must fix: {line}")
    for line in warnings:
        print(f"  note: {line}")
    if errors:
        return 1
    print(f"{path.name} is usable: {plan.course_summary(course)}.")
    return 0


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m tutor.cli")
    sub = p.add_subparsers(dest="cmd", required=True)

    def command(run, name: str, what: str, of_subject: bool = True) -> argparse.ArgumentParser:
        c = sub.add_parser(name, help=what, description=what)
        c.set_defaults(run=run)
        if of_subject:
            c.add_argument("subject", help="The subject's id, as 'list' shows it")
        return c

    command(_list, "list", "List subjects and their materials", of_subject=False)
    n = command(_new, "new", "Create a subject", of_subject=False)
    n.add_argument("name")
    n.add_argument("--description", default="", help="Course, exam, textbook: context for the tutor")
    n.add_argument("--style", default="", choices=["", store.DISCUSSION],
                   help="'discussion' for a book club: open conversation and writing ideas, no tutoring or tracker")
    a = command(_add, "add", "Add study material files to a subject")
    a.add_argument("files", nargs="+", type=Path, help=kinds.TAKEN)
    a.add_argument("--read-scans", action="store_true",
                   help="Have Claude read a scanned PDF (pictures of pages) into text. Uses your Claude credits.")
    t = command(_import_topics, "import-topics", "Import topics from an .xlsx/.csv tracker")
    t.add_argument("file", type=Path)
    command(_check_course, "check-course", "Check a subject's course map (course.json) before planning from it")
    return p


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):  # a name in another alphabet, on its way to a file or another program
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    args = _parser().parse_args(argv)
    try:
        if "subject" in args:
            try:
                store.get_subject(args.subject)
            except KeyError:
                return _problem(f"No subject with id {args.subject!r}. Run 'list' to see ids.")
        return args.run(args)
    except (ValueError, OSError) as e:  # a damaged file, one that another program has open, a full disk
        return _problem(_words(e))
    except KeyboardInterrupt:
        return _problem("Stopped.")


if __name__ == "__main__":
    sys.exit(main())
