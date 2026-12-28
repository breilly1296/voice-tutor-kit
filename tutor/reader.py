"""Claude reading what the app's own text extraction can't: the pages of a scanned PDF, and a course's
syllabus into a course map.

Both are single requests outside any tutoring session, and both cost money, so each runs only when the learner
asks for it (a button on the page, or a command-line flag) after seeing roughly what it will cost.
"""

from __future__ import annotations

import asyncio
import base64
import json
import re
from collections import deque
from pathlib import Path
from typing import Callable

from . import config, cost, ingest, store
from .claude import client
from .pdf import pdf_pages
from .text import Unreadable

PAGES_PER_REQUEST = 8           # scanned pages sent in one request
PARALLEL = 3                    # requests on their way at once
MAX_UNREAD = 3                  # once this many pages (or groups) can't be read, the rest isn't tried either
MAX_PDF_BYTES = 20 * 1024 * 1024
MAX_REPLY_TOKENS = 32_000
# For the estimate shown before reading. A scanned page costs its picture to take in (at most 1,568 tokens on
# every model: https://platform.claude.com/docs/en/build-with-claude/pdf-support) plus a share of the
# instructions, and a full page of print to write out.
PAGE_IN, PAGE_OUT = 1_800, 1_200
MAX_SOURCE_CHARS = 120_000      # of syllabus to draft a course map from


class ReaderError(ValueError):
    """Claude couldn't do what was asked; the message says why, in words for the learner."""


async def _ask(**params):
    if config.FALLBACKS:
        # If a safety classifier declines the request, the API re-runs it on a fallback model.
        params.update(betas=["server-side-fallback-2026-07-01"], fallbacks="default")
    async with (await client()).beta.messages.stream(**params) as stream:
        return await stream.get_final_message()


def _said(response) -> str:
    return "".join(b.text for b in response.content if b.type == "text")


def _refused(response, doing: str) -> None:
    if response.stop_reason == "refusal":
        why = getattr(getattr(response, "stop_details", None), "explanation", None)
        raise ReaderError(f"Claude declined to {doing}" + (f": {why}" if why else "."))


# ---------------------------------------------------------------------------
# Scanned pages
# ---------------------------------------------------------------------------


def estimate(pages: int) -> dict:
    """Roughly what reading this many scanned pages costs with the reader model. `dollars` is None for a
    model with no price listed in cost.py."""
    a_request = cost.price(config.READER_MODEL, PAGE_IN * PAGES_PER_REQUEST, PAGE_OUT * PAGES_PER_REQUEST)
    return {"model": config.READER_MODEL, "pages": pages,
            "dollars": None if a_request is None else round(a_request / PAGES_PER_REQUEST * pages, 2)}


_PAGE_MARK = re.compile(r"^=== PAGE (\d+) ===[ \t]*$", re.MULTILINE)


def _instructions(count: int) -> str:
    return (
        f"This PDF holds {count} scanned page{'s' if count != 1 else ''} of a learner's study material. Write out "
        "what is printed on each page, so the text can be searched and read in place of the scan.\n\n"
        "For each page, in order, write a line holding exactly `=== PAGE n ===` (n counts from 1 within this "
        "PDF), and under it that page's content:\n"
        "- every word and number as printed, in reading order. Don't summarise, correct or leave anything out.\n"
        "- a table as a Markdown table with every row and column.\n"
        "- no other Markdown: a heading is a line of its own, and bold or italic print is written plainly.\n"
        "- a formula in plain text, or LaTeX where plain text would be unclear.\n"
        "- a figure, chart or photo as one line in square brackets saying what it shows, with any numbers on it.\n"
        "- a page with nothing printed on it as the single word BLANK.\n\n"
        "Write nothing before the first page line and nothing after the last page's content."
    )


def _page(text: str) -> str:
    text = text.strip()
    return "" if text == "BLANK" else text


def split_pages(reply: str, count: int) -> list[str] | None:
    """The text of each page from a reply, or None if the reply doesn't hold exactly the pages asked for."""
    marks = list(_PAGE_MARK.finditer(reply))
    if [int(m.group(1)) for m in marks] != list(range(1, count + 1)):
        return [_page(reply)] if count == 1 and not marks and reply.strip() else None
    ends = [m.start() for m in marks[1:]] + [len(reply)]
    return [_page(reply[m.end():end]) for m, end in zip(marks, ends)]


def _span(numbers: list[int]) -> str:
    return f"page {numbers[0]}" if len(numbers) == 1 else f"pages {numbers[0]} to {numbers[-1]}"


async def _read_group(path: Path, numbers: list[int], totals: dict) -> dict[int, str] | None:
    """Claude's reading of a few consecutive pages, in one request. None if they are too much for one, or if the reply
    doesn't hold the pages asked for: they are then read in two halves. A page that can't be read even by itself is a
    ReaderError."""
    try:
        data = await asyncio.to_thread(pdf_pages, path, numbers)
    except Unreadable:
        data = None
    if data is None:
        problem = "couldn't be taken out of the PDF."
    elif len(data) > MAX_PDF_BYTES:
        problem = f"is too big to send to Claude ({len(data) // 2**20} MB)."
    else:
        response = await _ask(
            model=config.READER_MODEL,
            max_tokens=min(config.MAX_TOKENS, MAX_REPLY_TOKENS),
            output_config={"effort": "low"},  # copying out a page needs care, not deliberation
            messages=[{"role": "user", "content": [
                {"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                                "data": base64.standard_b64encode(data).decode("ascii")}},
                {"type": "text", "text": _instructions(len(numbers))},
            ]}],
        )
        cost.add(totals, response)
        _refused(response, f"read {_span(numbers)}")
        if response.stop_reason != "max_tokens" and (texts := split_pages(_said(response), len(numbers))):
            return dict(zip(numbers, texts))
        problem = "came back incomplete from Claude."
    if len(numbers) == 1:
        raise ReaderError(f"Page {numbers[0]} {problem}")
    return None


async def read_pages(path: Path, numbers: list[int], on_pages: Callable[[dict[int, str], dict], None] | None = None,
                     should_stop: Callable[[], bool] | None = None) -> dict:
    """Have Claude write out these pages (counted from 1) of a scanned PDF.

    on_pages(texts, usage so far) is called, off the event loop and one call at a time, with what each request
    brings: that is where to keep the pages, because every one of them has been paid for. At the end it is called
    once more without any, for what the last requests cost. Returns the usage for everything read (the shape of
    cost.blank()).

    A page that Claude can't read costs that page alone: it is passed over, and why is raised at the end. After any
    other failure (no connection, no credit) the requests on their way still finish and report, and no new ones start.
    """
    totals = cost.blank()
    waiting = deque(numbers[i:i + PAGES_PER_REQUEST] for i in range(0, len(numbers), PAGES_PER_REQUEST))
    report = asyncio.Lock()
    unread: list[ReaderError] = []
    failed = False

    async def work() -> None:
        nonlocal failed
        while waiting and not failed and len(unread) < MAX_UNREAD and not (should_stop and should_stop()):
            group = waiting.popleft()
            try:
                texts = await _read_group(path, group, totals)
            except ReaderError as e:
                unread.append(e)
                continue
            except BaseException:
                failed = True
                raise
            if texts is None:
                half = len(group) // 2
                waiting.extendleft((group[half:], group[:half]))
            elif on_pages:
                async with report:
                    await asyncio.to_thread(on_pages, texts, dict(totals))

    results = await asyncio.gather(*(work() for _ in range(PARALLEL)), return_exceptions=True)
    if on_pages:
        await asyncio.to_thread(on_pages, {}, dict(totals))
    for e in (*results, *unread):
        if isinstance(e, BaseException):
            raise e
    return totals


async def read_into(subject_id: str, material_id: str, numbers: list[int], progress: Callable[[int], None] | None = None,
                    should_stop: Callable[[], bool] | None = None) -> None:
    """Have Claude write out these pages of a material, a PDF, and put them into its record.

    Each group of pages goes in as it comes back, so whatever ends this early (an error, a restart, the learner), what
    has been paid for is there to be searched, and isn't read again. progress(pages read so far) is called as they come."""
    def find() -> Path | None:
        return store.original_pdf(subject_id, store.material_summary(subject_id, material_id))

    path = await asyncio.to_thread(find)
    if path is None:
        raise ReaderError("The app no longer has the PDF these pages are in. Add it again.")
    read, spent, entered = 0, 0.0, cost.blank()

    def keep(texts: dict[int, str], usage: dict) -> None:
        nonlocal read, spent, entered
        cost.record("scan", subject_id, material_id, cost.since(entered, usage))  # as it goes: it may be stopped half-way
        entered = dict(usage)
        if not texts and usage["cost"] <= spent:
            return
        ingest.put_texts(subject_id, material_id, texts, config.READER_MODEL, usage["cost"] - spent)
        read, spent = read + len(texts), usage["cost"]
        if progress:
            progress(read)

    await read_pages(path, numbers, on_pages=keep, should_stop=should_stop)


async def read_scan(subject_id: str, path: Path, name: str, count: int, progress: Callable[[int], None] | None = None) -> dict:
    """Make a material of a scanned PDF, with its pages read by Claude: what ingest_file does for a file that has text
    of its own, and returns. count: how many pages the learner has agreed to; no more than that are read."""
    info = await asyncio.to_thread(ingest.add_scan, subject_id, path, name)
    pages = (info["pictures"] or [])[:count]
    await read_into(subject_id, info["id"], pages, progress)
    return info


# ---------------------------------------------------------------------------
# A course map from a syllabus
# ---------------------------------------------------------------------------

# Every field is required and none can be absent: the draft says "the source doesn't say" with 0, "" or an
# empty list, and tidy_course() takes those out. (Optional fields and "this or nothing" types are what make a
# schema slow or impossible for the API to compile.) There is no free-text field for remarks: tried against
# the API, one came back empty one time and with a stray aside the next, so gaps() says what is missing.
_MODULE = {
    "type": "object",
    "properties": {
        "code": {"type": "string"},
        "title": {"type": "string"},
        "videos": {"type": "integer", "description": "Number of lecture videos; 0 if the source doesn't say."},
        "video_min": {"type": "integer", "description": "Their total length in minutes at normal speed; 0 if not stated."},
        "mcqs": {"type": "integer", "description": "Number of multiple-choice or short practice questions; 0 if not stated."},
        "tbss": {"type": "integer", "description": "Number of simulations or long worked problems; 0 if not stated."},
    },
    "required": ["code", "title", "videos", "video_min", "mcqs", "tbss"],
    "additionalProperties": False,
}
_EXAM = {
    "type": "object",
    "properties": {
        "code": {"type": "string"},
        "title": {"type": "string"},
        "minutes": {"type": "integer", "description": "Time allowed, in minutes; 0 if the source doesn't say."},
        "simulated": {"type": "boolean", "description": "True for a full-length mock of the real exam."},
        "after": {"type": "string", "description": "Code of the unit a smaller exam follows; empty for a simulated exam."},
        "covers": {"type": "array", "items": {"type": "string"}, "description": "Codes of the units it tests."},
    },
    "required": ["code", "title", "minutes", "simulated", "after", "covers"],
    "additionalProperties": False,
}
COURSE_SCHEMA = {
    "type": "object",
    "properties": {
        "provider": {"type": "string", "description": "Name of the course platform or publisher; empty if not named."},
        "units": {"type": "array", "items": {
            "type": "object",
            "properties": {"code": {"type": "string"}, "title": {"type": "string"},
                           "modules": {"type": "array", "items": _MODULE}},
            "required": ["code", "title", "modules"],
            "additionalProperties": False,
        }},
        "exams": {"type": "array", "items": _EXAM},
    },
    "required": ["provider", "units", "exams"],
    "additionalProperties": False,
}

DRAFT_SYSTEM = """You turn a course's own description (a syllabus, a contents page, a list of lessons copied from \
the course's website) into the course map a study planner works from. The learner checks and corrects your draft \
before it is used, and the planner schedules real study time from its numbers, so a gap you leave is far better \
than a number you guessed.

- Units are the course's top-level parts (chapters, sections, weeks), in course order. Modules are the lessons \
inside a unit, in order. If the source has only one level, make each lesson a module inside one unit per \
chapter-like group, or a single unit when there are no groups.
- Use the course's own codes where it has them (F1, F1-M2). Where it has none, make short ones: U1, U2 for units, \
and the unit's code, a hyphen and M1, M2 for its modules (U1-M1). Every code must be unique.
- Titles as the source words them, without the code repeated in front.
- videos, video_min, mcqs and tbss hold only numbers the source states for that module. Put 0 for anything it \
doesn't state. Never estimate, average or spread a course-wide total across modules.
- exams are the course's own tests (mini exams, mock exams, simulated exams), never the real exam the learner is \
studying for. A simulated exam is a full-length mock: mark it simulated and leave `after` empty. A smaller exam \
names the unit it comes after and the units it covers.
- Include only what the source describes. Leave out admin, welcome and "how to use this course" items."""


def tidy_course(draft: dict) -> dict:
    """A drafted course map as the planner's file wants it: without the 0s, empty strings and empty lists
    the draft uses to say the source didn't tell."""
    course: dict = {}
    if str(draft.get("provider") or "").strip():
        course["provider"] = str(draft["provider"]).strip()
    course["units"] = []
    for u in draft.get("units") or []:
        unit = {"code": str(u.get("code") or "").strip(), "title": str(u.get("title") or "").strip(), "modules": []}
        for m in u.get("modules") or []:
            module = {"code": str(m.get("code") or "").strip(), "title": str(m.get("title") or "").strip()}
            for key in ("videos", "video_min", "mcqs", "tbss"):
                value = m.get(key)
                if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
                    module[key] = int(value)
            unit["modules"].append(module)
        course["units"].append(unit)
    exams = []
    for e in draft.get("exams") or []:
        minutes = e.get("minutes")
        exam = {"code": str(e.get("code") or "").strip(), "title": str(e.get("title") or "").strip(),
                "minutes": int(minutes) if isinstance(minutes, (int, float)) and not isinstance(minutes, bool) else 0}
        if e.get("simulated") is True:
            exam["simulated"] = True
        else:
            if exam["code"].upper().startswith("SE"):
                exam["simulated"] = False  # or the planner would take it for one, by its code
            if str(e.get("after") or "").strip():
                exam["after"] = str(e["after"]).strip()
        covers = [str(c).strip() for c in e.get("covers") or [] if str(c).strip()]
        if covers:
            exam["covers"] = covers
        exams.append(exam)
    if exams:
        course["exams"] = exams
    return course


def _some(codes: list[str], most: int = 8) -> str:
    return ", ".join(codes[:most]) + (f" and {len(codes) - most} more" if len(codes) > most else "")


def gaps(course: dict) -> str:
    """A line for the learner on what a drafted map lacks that the planner counts time from: presumably
    what the source didn't say. "" if nothing is missing."""
    modules = [m for u in course.get("units", []) for m in u.get("modules", [])]
    missing = [
        ("video minutes for", [m["code"] for m in modules if not m.get("video_min")]),
        ("question counts for", [m["code"] for m in modules if not m.get("mcqs")]),
        ("the time allowed for", [e["code"] for e in course.get("exams", []) if not e.get("minutes")]),
    ]
    said = [f"{what} {_some(codes)}" for what, codes in missing if codes]
    if not said:
        return ""
    return ("Not stated in what you gave, so left out: " + "; ".join(said) + ". Add them from your course's own "
            "pages before saving: the plan schedules only the time it is told about.")


async def draft_course(source: str) -> tuple[dict, str, dict]:
    """(a course map drafted from the course's own description, a line for the learner on what it lacks,
    the usage). The draft is not checked or saved here."""
    source = source.strip()
    if len(source) > MAX_SOURCE_CHARS:
        raise ReaderError(f"That is too much to draft from (about {len(source):,} characters; the limit is "
                          f"{MAX_SOURCE_CHARS:,}). Paste just the contents page or the list of lessons.")
    response = await _ask(
        model=config.MODEL,
        max_tokens=min(config.MAX_TOKENS, MAX_REPLY_TOKENS),
        system=DRAFT_SYSTEM,
        output_config={"effort": "medium", "format": {"type": "json_schema", "schema": COURSE_SCHEMA}},
        messages=[{"role": "user", "content": f"<source>\n{source}\n</source>\n\nWrite the course map for this course."}],
    )
    totals = cost.blank()
    cost.add(totals, response)
    _refused(response, "draft the course map")
    if response.stop_reason == "max_tokens":
        raise ReaderError("The course map came out too long to finish. Draft it from a shorter list, a part of the "
                          "course at a time.")
    try:
        draft = json.loads(_said(response))
        if not isinstance(draft, dict):
            raise ValueError("not an object")
    except ValueError:
        raise ReaderError("Claude's draft didn't come back as a course map. Try again.") from None
    course = tidy_course(draft)
    return course, gaps(course), totals
