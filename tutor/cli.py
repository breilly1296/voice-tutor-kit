"""Command-line setup: create subjects, add big material files from disk, import a tracker.

    python -m tutor.cli list
    python -m tutor.cli new "CPA FAR" --description "Becker FAR, exam Jan 30"
    python -m tutor.cli new "Inferno" --style discussion --description "A book club on Dante's Inferno"
    python -m tutor.cli add cpa-far "C:/path/FAR-F1.pdf" "C:/path/FAR-F2.pdf"
    python -m tutor.cli add cpa-far "C:/path/scanned-notes.pdf" --read-scans
    python -m tutor.cli import-topics cpa-far "C:/path/FAR Topic Tracker.xlsx"
    python -m tutor.cli check-course cpa-far
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from pathlib import Path

from . import plan, store
from .ingest import ScannedPdf, ingest_file, read_tracker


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


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m tutor.cli")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="List subjects and their materials")
    n = sub.add_parser("new", help="Create a subject")
    n.add_argument("name")
    n.add_argument("--description", default="", help="Course, exam, textbook: context for the tutor")
    n.add_argument("--style", default="", choices=list(store.STYLES),
                   help="'discussion' for a book club (open conversation and writing ideas, no tutoring or tracker); "
                        "'language', 'interview', 'teach-back' or 'rehearsal' for those kinds of practice")
    n.add_argument("--language", default="", help="For language practice: the language's code, e.g. es-ES")
    a = sub.add_parser("add", help="Add study material files (PDF, TXT, MD) to a subject")
    a.add_argument("subject")
    a.add_argument("files", nargs="+", type=Path)
    a.add_argument("--read-scans", action="store_true",
                   help="Have Claude read a scanned PDF (pictures of pages) into text. Uses your Claude credits.")
    t = sub.add_parser("import-topics", help="Import topics from an .xlsx/.csv tracker")
    t.add_argument("subject")
    t.add_argument("file", type=Path)
    c = sub.add_parser("check-course", help="Check a subject's course map (course.json) before planning from it")
    c.add_argument("subject")
    args = p.parse_args(argv)

    if args.cmd == "list":
        for s in store.list_subjects():
            mats = store.list_materials(s["id"])
            prog = store.load_progress(s["id"])
            print(f"{s['id']}: {s['name']}  ({len(mats)} files, {len(prog['topics'])} topics)")
            for m in mats:
                print(f"    {m['name']} ({m['page_count']} pages)")
        return 0
    if args.cmd == "new":
        try:
            s = store.create_subject(args.name, args.description, args.style, args.language)
        except ValueError as e:
            print(e, file=sys.stderr)
            return 1
        kind = " (a book club)" if store.is_discussion(s) else f" ({s['style']})" if s.get("style") else ""
        print(f"Created subject '{s['name']}'{kind} with id: {s['id']}")
        return 0
    try:
        store.get_subject(args.subject)
    except KeyError:
        print(f"No subject with id {args.subject!r}. Run 'list' to see ids.", file=sys.stderr)
        return 1
    if args.cmd == "add":
        for f in args.files:
            t0 = time.time()
            print(f"Reading {f.name} …", flush=True)
            try:
                try:
                    info = ingest_file(args.subject, f.resolve())
                except ScannedPdf as scan:
                    from . import reader

                    if not args.read_scans:
                        print(f"  skipped: {scan} Claude can read it into text, {_cost(reader.estimate(scan.pages))}: "
                              "run this again with --read-scans.", file=sys.stderr)
                        continue
                    print(f"  It is a scan: Claude reads its {scan.pages} pages, {_cost(reader.estimate(scan.pages))}. "
                          "Pages already read on an earlier try aren't read again.")
                    info = _read_scan(args.subject, f.resolve(), scan.pages)
                did = "replaced the copy already there with" if info["replaced"] else "added"
                print(f"  {did} {info['page_count']} pages in {time.time() - t0:.0f}s")
            except (ValueError, OSError) as e:
                print(f"  skipped: {e}", file=sys.stderr)
            except Exception as e:  # noqa: BLE001 - a failed request to Claude; the pages read so far are kept
                print(f"  stopped: {type(e).__name__}: {e}\n  The pages already read are kept: run the same command "
                      "to carry on.", file=sys.stderr)
        return 0
    if args.cmd == "import-topics":
        rows = read_tracker(args.file)
        added = store.import_topics(args.subject, rows)
        print(f"Read {len(rows)} topic rows; added {added} new topics.")
        return 0
    if args.cmd == "check-course":
        path = plan.course_path(args.subject)
        try:
            course = store._read(path, None)
        except store.DamagedFile as e:
            print(e, file=sys.stderr)
            return 1
        if course is None:
            print(f"No course map yet. It goes in {path} (docs/using-it.md describes it).", file=sys.stderr)
            return 1
        errors, warnings = plan.check_course(course)
        for line in errors:
            print(f"  must fix: {line}", file=sys.stderr)
        for line in warnings:
            print(f"  note: {line}")
        if errors:
            return 1
        print(f"{path.name} is usable: {plan.course_summary(course)}.")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
