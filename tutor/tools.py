"""The tutor's tools: study materials, the whiteboard, the progress tracker and a book club's writing ideas."""

from __future__ import annotations

import asyncio
import inspect
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Literal

from pydantic import BaseModel, ValidationError
from pypdf.errors import PyPdfError

from . import attachments, board, plan, today, store
from .log import log
from .materials import MAX_READ_PAGES, MaterialIndex, pdf_pages

Status = Literal["Not started", "In progress", "Practised with support", "Demonstrated", "Retention confirmed"]

# Streaming requests send these with eager_input_streaming on, so the server does not
# validate their inputs: every input is checked against a pydantic model below before it runs.
TOOLS = [
    {
        "name": "search_materials",
        "description": (
            "Keyword search over every page of the learner's uploaded study materials. Returns the best-matching "
            "pages with a snippet each. Use it to find practice problems, explanations, answer keys and the "
            "course's own wording. Search with distinctive words: a problem's company name, a question ID, a "
            "technical term."
        ),
        "eager_input_streaming": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search words."},
                "file": {
                    "type": "string",
                    "description": "Optional: limit the search to one file (its name or a unique part of it).",
                },
                "limit": {"type": "integer", "description": "Pages to return, 1-12. Default 6."},
            },
            "required": ["query"],
        },
    },
    {
        "name": "read_pages",
        "description": (
            f"Read the full text of up to {MAX_READ_PAGES} consecutive pages of one study-material file. Use it to "
            "get a problem's complete text and its answer explanation before presenting or grading it."
        ),
        "eager_input_streaming": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "file": {"type": "string", "description": "File name or a unique part of it."},
                "start_page": {"type": "integer", "description": "First page, as numbered in the file."},
                "end_page": {"type": "integer", "description": "Last page (inclusive). Defaults to start_page."},
            },
            "required": ["file", "start_page"],
        },
    },
    {
        "name": "view_page",
        "description": (
            "See one page of a study-material PDF as it is printed: the page itself, with its tables, figures and "
            "formulas, where read_pages gives only the words. Use it when the layout carries the meaning (which "
            "column a number sits in, a diagram, a formula that came through garbled) or when read_pages shows a "
            "page with no text. One page a call. A page seen this way costs several times what its text does and "
            "stays in the conversation, so read the text first and look only at the pages you need."
        ),
        "eager_input_streaming": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "file": {"type": "string", "description": "File name or a unique part of it."},
                "page": {"type": "integer", "description": "The page, as numbered in the file."},
            },
            "required": ["file", "page"],
        },
    },
    {
        "name": "show_on_board",
        "description": (
            "Write to the whiteboard the learner sees beside the conversation. Use it for problem text, answer "
            "choices, numbers and anything else the learner should look at rather than hear. 'replace' (default) "
            "starts a fresh board; 'append' adds below what is there.\n\n"
            "Content is markdown (headings, lists, bold, tables) plus drawings. Draw whenever an idea has a shape: "
            "a drawing teaches faster than a paragraph. A drawing is a fenced code block whose language is one of "
            "these kinds, holding JSON (except where noted):\n"
            '- taccount: {"accounts":[{"name":"Accounts receivable","debits":[["Beg. bal.",5000],["Sales",12000]],'
            '"credits":[["Collections",11760]]}]}. One or more T-accounts side by side; the balance is worked out '
            'unless "balance":false.\n'
            '- entry: {"date":"Jan 5","lines":[["Cash",11760,null],["Sales discounts",240,null],["Accounts receivable",'
            'null,12000]],"memo":"Paid within the discount period"}. A journal entry, credits indented; use '
            '"entries":[...] for several. Put "?" for an amount or account the learner must supply.\n'
            '- calc: {"lines":[["Face value",100000],["x PV factor, 5%, 5 periods","0.7835"],["Present value",78350,'
            '"total"]]}. A worked calculation with the figures lined up; a line\'s style is "total" or "final".\n'
            '- timeline: {"points":[["Dec 31, Y1","Balance sheet date"],["Feb 20, Y2","Statements issued"]],'
            '"spans":[{"from":0,"to":1,"label":"Subsequent events period"}]}. Points in order, evenly spaced; a span '
            'joins two points by position from 0; "mark":true on a point object highlights it.\n'
            '- flow: {"steps":["Identify the contract",{"title":"Identify the obligations","detail":"distinct goods '
            'or services"}],"direction":"down"}. A process; "direction":"across" for a short one.\n'
            '- tree: {"q":"Does ownership transfer?","yes":"Finance lease","no":{"q":"Purchase option reasonably '
            'certain?","yes":"Finance lease","no":"Next test"}}. A decision tree; a string is an outcome; '
            '"branches":[{"label":"...","then":...}] for answers other than yes and no.\n'
            '- chart: {"type":"bar","labels":["Y1","Y2","Y3"],"series":[{"name":"Carrying value","values":[95000,'
            '96500,98100]}],"prefix":"$"}. Bar or line, up to 4 series on one scale.\n'
            "- choices: one option per line as \"A. text\". Answer choices the learner can tap to answer: only for a "
            "question they are answering now.\n"
            "- answered: the same lines as choices, for a question the learner has already answered (on their own "
            "platform, say), shown but not tappable. End their answer's line with [picked] and, once they know the "
            "result, the right answer's line with [correct].\n"
            "- rule, key, tip, trap, note, example: markdown inside a coloured box (trap: a common exam trap).\n"
            "- svg: one <svg> document with a viewBox, for any other picture (a number line, a diagram of who owns "
            "whom). Draw in dark ink and leave the background transparent (no full-size background rectangle): the dark "
            "board shows it as light ink, colours kept. Readable text of at least 14px, no scripts or links.\n"
            "Inside drawings, **bold** works and amounts may be numbers or text."
        ),
        "eager_input_streaming": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Short board title, e.g. 'Question 12'."},
                "content": {"type": "string", "description": "Markdown, with drawings in fenced blocks."},
                "mode": {"type": "string", "enum": ["replace", "append"]},
            },
            "required": ["content"],
        },
    },
    {
        "name": "record_progress",
        "description": (
            "Set one topic's status in the learner's tracker, with the evidence. Use the module and topic names "
            "from the tracker in your instructions; a topic that isn't there is added. 'Demonstrated' requires "
            "independent=true (an exam-style problem solved correctly with no hints or teaching). 'Retention "
            "confirmed' requires the topic to have been Demonstrated in an earlier session."
        ),
        "eager_input_streaming": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "module": {"type": "string", "description": "Module (or chapter/unit) name or its code, e.g. 'F2-M3' or 'Ch. 4'."},
                "topic": {"type": "string", "description": "Topic name as written in the tracker."},
                "status": {"type": "string", "enum": store.STATUSES},
                "evidence": {
                    "type": "string",
                    "description": "One or two sentences: the problem(s), the result, and whether it was alone or assisted.",
                },
                "independent": {
                    "type": "boolean",
                    "description": "True only if the learner solved it with no hints, prompts or teaching.",
                },
                "section": {
                    "type": "string",
                    "description": "Only for a new module: the section it belongs to.",
                },
            },
            "required": ["module", "topic", "status", "evidence", "independent"],
        },
    },
    {
        "name": "keep_listening",
        "description": (
            "Say nothing this turn and keep listening. Use it when the learner hasn't finished: they are reading a "
            "question out, thinking aloud or working something through, and haven't asked you anything or given "
            "their answer yet. Use it too when what they just said was only the end of something your last reply "
            "already answered. Nothing is spoken or shown, the app waits longer before sending their next words, "
            "and those words come to you together. Call it on its own, with nothing written before it."
        ),
        "eager_input_streaming": True,
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "log_answer",
        "description": (
            "Count one first-attempt answer, silently, while the learner works through a set of questions (MCQs "
            "with you live, a practice test, a quiz). Call it as soon as you know whether their first answer to a "
            "question was right, including ones they only report (\"got that one right\"). The app keeps the running "
            "count, so you never have to keep it in your head or say it aloud; complete_plan_task uses it as the "
            "score. Logging the same question again replaces its first entry only if you set replace."
        ),
        "eager_input_streaming": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "set": {
                    "type": "string",
                    "description": "The plan item's id (e.g. 'F2-M7-mcq'), or a short name for a set that isn't in the plan.",
                },
                "question": {"type": "string", "description": "The question's ID (e.g. 'MCQ-08564'), or a few words that identify it."},
                "correct": {"type": "boolean", "description": "Whether their first answer was right."},
                "replace": {"type": "boolean", "description": "Only to correct an earlier entry for this question."},
            },
            "required": ["set", "question", "correct"],
        },
    },
    {
        "name": "save_session_summary",
        "description": (
            "Record the end of the session: a one-line summary for the session log and where to start next time. "
            "Carry still-open items from earlier sessions forward until they are resolved."
        ),
        "eager_input_streaming": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "summary": {"type": "string", "description": "One or two sentences: what was covered and how it went."},
                "modules": {"type": "array", "items": {"type": "string"}, "description": "Module codes worked today."},
                "next_start": {"type": "string", "description": "Exactly where to pick up next session."},
                "weak_spots": {"type": "array", "items": {"type": "string"}},
                "open_items": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Unfinished problems or untested topics, including ones carried over.",
                },
            },
            "required": ["summary", "next_start"],
        },
    },
]

# A book club (a subject with the discussion style) talks instead of tutoring: it has the materials, the board
# and keep_listening, keeps writing ideas instead of a tracker and answer counts, and sums a session up as a
# conversation.
_SHARED = ("search_materials", "read_pages", "view_page", "show_on_board", "keep_listening")

SAVE_IDEA_TOOL = {
    "name": "save_idea",
    "description": (
        "Keep an idea for writing in the reader's notebook: the seed of an essay, story, poem or personal piece "
        "that came up in the conversation. Save it as soon as it appears, without announcing it. To develop an "
        "idea already in the notebook, pass its id: its title and text are replaced with the ones you give, so "
        "give the whole idea as it now stands."
    ),
    "eager_input_streaming": True,
    "input_schema": {
        "type": "object",
        "properties": {
            "title": {"type": "string", "description": "A short working title."},
            "idea": {
                "type": "string",
                "description": "Two to five sentences: what the piece could be, its angle or question, and what makes "
                               "it the reader's own.",
            },
            "form": {"type": "string", "description": "What it might become: essay, short story, poem, personal essay, "
                                                      "op-ed, scene..."},
            "sources": {"type": "array", "items": {"type": "string"},
                        "description": "The passages it comes from, as the materials name them (e.g. 'Canto V, lines 100-108')."},
            "spark": {"type": "string", "description": "The reader's own words that sparked it, as near to verbatim as you can."},
            "id": {"type": "string", "description": "Only to develop an idea already in the notebook: its id, e.g. 'idea-3'."},
        },
        "required": ["title", "idea"],
    },
}

DISCUSSION_SUMMARY_TOOL = {
    "name": "save_session_summary",
    "description": (
        "Record the end of the conversation: a short summary for the session log and where to pick up next "
        "time. Carry threads still open from earlier conversations forward until they've been talked through."
    ),
    "eager_input_streaming": True,
    "input_schema": {
        "type": "object",
        "properties": {
            "summary": {"type": "string", "description": "One or two sentences: what you talked about and where it went."},
            "modules": {"type": "array", "items": {"type": "string"},
                        "description": "The parts of the book talked about, e.g. 'Canto V'."},
            "next_start": {"type": "string", "description": "Where to pick up next time: a thread, a passage, a question."},
            "open_items": {"type": "array", "items": {"type": "string"},
                           "description": "Questions and threads left open, including ones carried over."},
        },
        "required": ["summary", "next_start"],
    },
}

PLAN_TOOLS = [
    {
        "name": "complete_plan_task",
        "description": (
            "Mark an item of the study plan done (or partly done), using its id in square brackets from the plan in "
            "your instructions. For a first attempt at MCQs, a book chapter's questions, a practice test or an exam, "
            "pass the score (or let the "
            "answers you logged with log_answer give it). The plan re-packs the remaining work and returns what's "
            "next today."
        ),
        "eager_input_streaming": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string", "description": "The plan item's id, e.g. 'F3-M2-mcq'."},
                "correct": {
                    "type": "integer",
                    "description": "First-attempt number correct, if it was scored. Leave correct and total out when "
                                   "you logged the answers with log_answer: the app's count is used.",
                },
                "total": {"type": "integer", "description": "Number of questions in that first attempt."},
                "estimated": {
                    "type": "boolean",
                    "description": "True if the score is your estimate rather than a count (the platform's figure "
                                   "includes retries, say). It is kept marked as an estimate.",
                },
                "minutes": {
                    "type": "integer",
                    "description": "Only if just part of the item was done: the minutes spent on it.",
                },
                "note": {"type": "string", "description": "Optional: anything worth remembering (e.g. missed IDs)."},
            },
            "required": ["task_id"],
        },
    },
    {
        "name": "get_plan",
        "description": "The study plan for the coming days: each day's items with ids and minutes, and the pace.",
        "eager_input_streaming": True,
        "input_schema": {
            "type": "object",
            "properties": {"days": {"type": "integer", "description": "How many days ahead, 1-14. Default 7."}},
        },
    },
    {
        "name": "set_day_time",
        "description": (
            "Change how much study time a day has (0 for a day off, or more on a day with extra time), or a run of "
            "days at once with end_date, with weekend_minutes for its Saturdays and Sundays. The plan re-packs "
            "around it and says when every module's first pass and the whole plan now finish. Pass minutes as "
            "null to return the days to their normal time."
        ),
        "eager_input_streaming": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "date": {"type": "string", "description": "The day (or the first day of the run), as YYYY-MM-DD."},
                "end_date": {"type": "string", "description": "Optional: the last day of a run of days, inclusive."},
                "minutes": {"type": ["integer", "null"], "description": "Study minutes for each of those days."},
                "weekend_minutes": {
                    "type": ["integer", "null"],
                    "description": "Optional: different minutes for the Saturdays and Sundays in the run.",
                },
            },
            "required": ["date", "minutes"],
        },
    },
]

TOOL_STATUS = {
    "search_materials": "Searching your materials…",
    "read_pages": "Reading the materials…",
    "view_page": "Looking at the page…",
    "show_on_board": "Writing on the board…",
    "record_progress": "Updating your tracker…",
    "save_session_summary": "Saving the session…",
    "complete_plan_task": "Updating your plan…",
    "get_plan": "Checking your plan…",
    "set_day_time": "Re-planning…",
    # Neither of these is the learner's business while it happens.
    "keep_listening": "",
    "log_answer": "",
}

LISTEN_TOOL = "keep_listening"

DISCUSSION_TOOLS = [t for t in TOOLS if t["name"] in _SHARED] + [SAVE_IDEA_TOOL, DISCUSSION_SUMMARY_TOOL]
# The other kinds of subject (kinds.py) keep the tracker like a course; the silent count of first answers is for
# working through sets of questions, which none of them does.
KIND_TOOLS = [t for t in TOOLS if t["name"] != "log_answer"]
TOOL_STATUS["save_idea"] = "Noting an idea…"


class _SearchIn(BaseModel):
    query: str
    file: str | None = None
    limit: int = 6


class _ReadIn(BaseModel):
    file: str
    start_page: int
    end_page: int | None = None


class _ViewIn(BaseModel):
    file: str
    page: int


class _BoardIn(BaseModel):
    content: str
    title: str = ""
    mode: Literal["replace", "append"] = "replace"


class _ProgressIn(BaseModel):
    module: str
    topic: str
    status: Status
    evidence: str
    independent: bool
    section: str = ""


class _ListenIn(BaseModel):
    pass


class _AnswerIn(BaseModel):
    set: str
    question: str
    correct: bool
    replace: bool = False


class _SummaryIn(BaseModel):
    summary: str
    next_start: str
    modules: list[str] = []
    weak_spots: list[str] = []
    open_items: list[str] = []


class _IdeaIn(BaseModel):
    title: str
    idea: str
    form: str = ""
    sources: list[str] = []
    spark: str = ""
    id: str | None = None


class _CompleteIn(BaseModel):
    task_id: str
    correct: int | None = None
    total: int | None = None
    minutes: int | None = None
    note: str = ""
    estimated: bool = False


class _GetPlanIn(BaseModel):
    days: int = 7


class _DayTimeIn(BaseModel):
    date: str
    minutes: int | None
    end_date: str | None = None
    weekend_minutes: int | None = None


_INPUTS = {
    "search_materials": _SearchIn,
    "read_pages": _ReadIn,
    "view_page": _ViewIn,
    "show_on_board": _BoardIn,
    "record_progress": _ProgressIn,
    "save_session_summary": _SummaryIn,
    "keep_listening": _ListenIn,
    "log_answer": _AnswerIn,
    "save_idea": _IdeaIn,
    "complete_plan_task": _CompleteIn,
    "get_plan": _GetPlanIn,
    "set_day_time": _DayTimeIn,
}


def _fmt(m: int) -> str:
    h, r = divmod(int(m), 60)
    return f"{h}h {r:02d}m" if h else f"{r}m"


def _day_text(dv: dict) -> str:
    lines = [f"{dv['weekday']} {dv['date']} ({_fmt(dv['budget'])} planned):"]
    for e in dv["entries"]:
        state = "done" if e["done"] else "to do"
        lines.append(f"- [{e['task']}] {state}: {e['label']}: {e['title']} ({_fmt(e['minutes'])})")
    return "\n".join(lines if dv["entries"] else lines + ["- nothing scheduled"])


def _pace_only(sm: dict) -> str:
    if sm["status"] == "behind":
        return (f"Pace: behind; {_fmt(sm['overflow_min'])} of work no longer fits before {plan.goal(sm)}."
                f"{plan.short_text(sm)}")
    if sm["status"] == "tight":
        return f"Pace: tight; everything fits but runs to {sm['main_finish']}, so missed days must be made up."
    return f"Pace: on track; the planned work finishes {sm['main_finish']}."


def _pace_text(sm: dict) -> str:
    return f"{_pace_only(sm)} {plan.content_text(sm)}"


def _when(iso: str | None, goal: str = "the exam") -> str:
    return f"{plan._d(iso).strftime('%a %b')} {plan._d(iso).day}" if iso else f"not before {goal}"


def _tally_text(name: str, entries: list[dict], of: int | None = None) -> str:
    right = sum(1 for e in entries if e["correct"])
    missed = [e["question"] for e in entries if not e["correct"]]
    text = f"{name}: {right} of {len(entries)} right on the first attempt"
    if of:
        text += f" ({len(entries)} of its {of} questions logged)"
    return text + (f"; missed: {', '.join(missed)}." if missed else ".")


render_board = board.render_html  # the board as HTML, for a session's history


@dataclass
class ToolResult:
    content: str
    is_error: bool = False
    events: list[dict] = field(default_factory=list)
    # More for Claude than words: references to files (see attachments.reference) that go back with the text.
    blocks: list[dict] = field(default_factory=list)
    # Entries for the session's transcript (what was put on the board, recorded...). The session writes them
    # with its own entry for the call, in one go.
    log: list[dict] = field(default_factory=list)


@dataclass
class ToolContext:
    subject_id: str
    session_id: str
    get_index: Callable[[], MaterialIndex]
    minutes_elapsed: Callable[[], int]
    summary_saved: bool = False
    # New topic names the tutor has been asked about once (a similar topic existed) and may now add.
    new_topics_confirmed: set = field(default_factory=set)
    viewed: dict = field(default_factory=dict)  # pages already brought in: (material id, page) -> the file
    # First-attempt answers logged with log_answer, by set (a plan item's id, or a name): [{question, correct}].
    tally: dict = field(default_factory=dict)

    async def run(self, name: str, raw_input) -> ToolResult:
        """Check a tool call's input and run it. The tools read and write the data files, which can be slow (on
        the hosted app each is a trip to the bucket), so they run on a worker thread: the server goes on
        streaming the reply and the voice meanwhile. A session runs its tool calls one at a time."""
        model = _INPUTS.get(name)
        if model is None:
            return ToolResult(f"Unknown tool: {name}", is_error=True)
        try:
            args = model.model_validate(raw_input)
        except ValidationError as e:
            # Treat a malformed or truncated input like invalid JSON: don't run it, let the model retry.
            return ToolResult(
                json.dumps({"INVALID_JSON": json.dumps(raw_input, default=str), "errors": e.errors(include_url=False)},
                           default=str),
                is_error=True,
            )
        fn = getattr(self, f"_{name}")
        try:
            return await (fn(args) if inspect.iscoroutinefunction(fn) else asyncio.to_thread(fn, args))
        except KeyError as e:
            return ToolResult(f"Not found: {e.args[0]!r}. Check the file names or plan ids in your instructions.", True)
        except ValueError as e:
            return ToolResult(str(e), is_error=True)
        except Exception as e:  # a failing tool must still answer its tool_use block
            # Not the tutor's doing: a bug, or the data files. Say so in the server log, with where it happened.
            log.exception(f"Tool {name} failed in session {self.session_id} ({type(e).__name__})")
            return ToolResult(f"Tool failed: {type(e).__name__}: {e}", is_error=True)

    def _search_materials(self, a: _SearchIn) -> ToolResult:
        index = self.get_index()
        if not index.page_count:
            return ToolResult("No study materials have been uploaded for this subject.")
        hits = index.search(a.query, a.file, max(1, min(a.limit, 12)))
        if not hits:
            return ToolResult(f"No pages matched {a.query!r}. Try other or fewer words.")
        lines = [f"{h['file']} p.{h['page']}" + (f" [{h['section']}]" if h["section"] else "") + f": {h['snippet']}"
                 for h in hits]
        return ToolResult("\n\n".join(lines))

    def _read_pages(self, a: _ReadIn) -> ToolResult:
        index = self.get_index()
        end = a.end_page if a.end_page is not None else a.start_page
        return ToolResult(index.read(a.file, a.start_page, end))

    def _view_page(self, a: _ViewIn) -> ToolResult:
        index = self.get_index()
        rec = index.resolve_file(a.file)
        if rec is None:
            raise KeyError(a.file)
        count = rec["page_count"]
        if not 1 <= a.page <= count:
            return ToolResult(f"{rec['name']} has pages 1 to {count}.", is_error=True)
        meta = self.viewed.get((rec["id"], a.page))
        if meta is None:
            original = store.original_pdf(self.subject_id, rec)
            if original is None:
                return ToolResult(f"The original of {rec['name']} isn't a PDF the app still has, so its pages can't "
                                  "be shown as printed. read_pages gives their text.", is_error=True)
            try:
                data = pdf_pages(original, [a.page])
                # Kept with the session like a file the learner attached, so the page Claude is sent is the
                # same bytes on every later request.
                meta = attachments.save(self.subject_id, self.session_id, f"{Path(rec['name']).stem} page {a.page}.pdf",
                                        data, "application/pdf")
            except attachments.AttachmentError as e:
                return ToolResult(f"That page can't be shown as printed: {e} read_pages gives its text.", is_error=True)
            except (PyPdfError, OSError, IndexError) as e:
                return ToolResult(f"That page couldn't be taken out of the file ({type(e).__name__}). read_pages gives "
                                  "its text.", is_error=True)
            self.viewed[(rec["id"], a.page)] = meta
        label = rec["labels"][a.page - 1]
        return ToolResult(f"{rec['name']}, page {a.page} of {count}" + (f" ({label})" if label else "") + ", as printed:",
                          blocks=[attachments.reference(meta)])

    def _show_on_board(self, a: _BoardIn) -> ToolResult:
        html, problems = board.render(a.content)
        event = {"type": "board", "title": a.title.strip(), "html": html, "mode": a.mode}
        logged = [{"board": a.title, "content": a.content}]
        if problems:
            return ToolResult("The board shows it, but these drawings couldn't be drawn and appear as raw text: "
                              + "; ".join(problems) + ". Fix them and show the board again (mode replace).",
                              events=[event], log=logged)
        return ToolResult("The board now shows it.", events=[event], log=logged)

    def _keep_listening(self, a: _ListenIn) -> ToolResult:
        # Reached only when keep_listening came with other tools in the same reply (alone, the session ends the
        # turn itself without running it): then the reply goes on, and is heard.
        return ToolResult("Not done: you used other tools in the same reply, so what you write next is spoken as "
                          "usual. To stay quiet, call keep_listening on its own.", is_error=True)

    def _log_answer(self, a: _AnswerIn) -> ToolResult:
        name, q = a.set.strip(), a.question.strip()
        if not name or not q:
            return ToolResult("Not logged: give the set and the question.", is_error=True)
        entries = self.tally.setdefault(name, [])
        earlier = next((e for e in entries if e["question"].lower() == q.lower()), None)
        if earlier and not a.replace:
            return ToolResult(f"Already logged {q} for {name} as {'right' if earlier['correct'] else 'wrong'} (first "
                              f"attempts count once). Pass replace=true only to correct that entry. "
                              + _tally_text(name, entries), is_error=True)
        if earlier:
            earlier["correct"] = a.correct
        else:
            entries.append({"question": q, "correct": a.correct})
        right = sum(1 for e in entries if e["correct"])
        event = {"type": "tally", "set": name, "correct": right, "total": len(entries)}
        return ToolResult("Logged. " + _tally_text(name, entries), events=[event])

    def _record_progress(self, a: _ProgressIn) -> ToolResult:
        prog = store.load_progress(self.subject_id)
        module = store.find_module(prog, a.module) or a.module
        prev = store.find_topic(prog, module, a.topic)
        if prev is None:
            # No topic by that name. If a similar one exists, ask which is meant instead of guessing: a guess
            # either changes the wrong topic or leaves a near-duplicate in the tracker.
            near = store.similar_topics(prog, module, a.topic)
            asked = (module, a.topic.strip().lower())
            if near and asked not in self.new_topics_confirmed:
                self.new_topics_confirmed.add(asked)
                names = "; ".join(f"'{t['topic']}'" for t in near[:4])
                return ToolResult(
                    f"Not recorded: {module} has no topic named '{a.topic}'. Similar topics there: {names}. If you "
                    "mean one of those, record it under that exact name. If this is a separate topic, call "
                    "record_progress again with the same name and it will be added.",
                    is_error=True,
                )
        if a.status in ("Demonstrated", "Retention confirmed") and not a.independent:
            return ToolResult(
                f"Not recorded: '{a.status}' needs an exam-style problem solved with no help. Record "
                "'Practised with support' now, and give a fresh problem to solve alone if you want to test it.",
                is_error=True,
            )
        if a.status == "Retention confirmed":
            if not prev or prev["status"] not in ("Demonstrated", "Retention confirmed"):
                return ToolResult(
                    "Not recorded: 'Retention confirmed' needs the topic to have been Demonstrated in an earlier "
                    "session first. Record 'Demonstrated' instead.",
                    is_error=True,
                )
            if prev.get("session") == self.session_id:
                return ToolResult(
                    "Not recorded: it was Demonstrated earlier in this same session. Retention is confirmed in a "
                    "later session; keep it at 'Demonstrated'.",
                    is_error=True,
                )
        note = a.evidence.strip() + (" (alone)" if a.independent and "alone" not in a.evidence.lower() else "")
        topic, previous, created = store.set_topic(
            self.subject_id, module, a.topic, a.status, note, self.session_id, a.section
        )
        was = "new topic" if created else f"was {previous['status']}"
        event = {"type": "progress", "module": topic["module"], "topic": topic["topic"], "status": topic["status"]}
        return ToolResult(f"Recorded {topic['module']} · {topic['topic']}: {topic['status']} ({was}).",
                          events=[event], log=[{"progress": topic}])

    def _complete_plan_task(self, a: _CompleteIn) -> ToolResult:
        if a.total is not None and (a.total <= 0 or a.correct is None or not 0 <= a.correct <= a.total):
            return ToolResult("Not recorded: the score needs correct between 0 and total.", is_error=True)
        task = plan._find(plan.current(self.subject_id), a.task_id)
        was_done = task["done"]
        correct, total, note = a.correct, a.total, a.note
        logged = self.tally.get(a.task_id) or []
        counted = ""
        if total is None and logged:
            # The answers logged live are the score: counted, not remembered.
            correct, total = sum(1 for e in logged if e["correct"]), len(logged)
            counted = _tally_text("Score from the answers you logged", logged, task.get("counts"))
            missed = [e["question"] for e in logged if not e["correct"]]
            extra = f"Counted live: {correct}/{total}" + (f" of {task['counts']} questions" if task.get("counts") else "")
            note = "; ".join(x for x in (note.strip(), extra + (f"; missed {', '.join(missed)}" if missed else "")) if x)
        out = today.finish(self.subject_id, a.task_id, part=bool(a.minutes), minutes=a.minutes, correct=correct,
                           total=total, note=note, estimated=a.estimated)
        t = out["task"]
        if was_done:
            msg = [f"Score recorded for {t['title']}." if total else f"{t['title']} was already ticked off."]
        else:
            msg = [f"Ticked off {t['title']}{' (part of it)' if not t['done'] else ''}."]
        if counted:
            msg.append(counted)
        for n in out["added"]:
            msg.append(f"Added to the plan because the first attempt was low: [{n['id']}] {n['title']}.")
        if out["next_task"]:
            nt = out["next_task"]
            msg.append(f"Next step (the app now shows it): {today.describe(nt, out['platform'])}. {nt['detail']}")
        else:
            msg.append("That was the last step planned for today: wrap up the day now (record progress for the "
                       "topics worked today, save the session summary, then say goodbye with what tomorrow starts with).")
        sm = plan.summary(plan.current(self.subject_id), days=1)
        msg.append(_pace_text(sm))
        return ToolResult("\n".join(msg), events=[{"type": "plan"}],
                          log=[{"plan_done": t["id"], "result": t.get("result")}])

    def _get_plan(self, a: _GetPlanIn) -> ToolResult:
        pl = plan.current(self.subject_id)
        if not pl:
            return ToolResult("There is no study plan for this subject yet.")
        sm = plan.summary(pl, days=max(1, min(a.days, 14)))
        parts = [f"{'Finish the book by' if sm['book'] else 'Exam'} {sm['exam_date']} ({sm['days_left']} days). "
                 f"{_pace_text(sm)} "
                 f"{sm['progress']['pct']}% of the planned work done.", _day_text(sm["today"])]
        parts += [_day_text(dv) for dv in sm["upcoming"]]
        return ToolResult("\n\n".join(parts))

    def _set_day_time(self, a: _DayTimeIn) -> ToolResult:
        before = plan.summary(plan.current(self.subject_id), days=0)
        out = plan.set_days(self.subject_id, a.date, a.end_date, a.minutes, a.weekend_minutes)
        sm = plan.summary(out["plan"], days=0)
        first, last = plan._d(a.date), plan._d(a.end_date or a.date)
        span = _when(a.date) if first == last else f"{_when(a.date)} to {_when(last.isoformat())} ({out['days']} days)"
        if a.minutes is None and a.weekend_minutes is None:
            what = "back to the normal time"
        elif a.weekend_minutes is not None and a.weekend_minutes != a.minutes and first != last:
            what = (f"{_fmt(a.minutes) if a.minutes is not None else 'the normal time'} on weekdays and "
                    f"{_fmt(a.weekend_minutes)} on weekends")
        else:
            what = "a day off" if a.minutes == 0 and first == last else f"{_fmt(a.minutes)} a day"
        lines = [f"Done: {span} set to {what}."]
        labels = ((("content_finish", "Every chapter's first pass (reading, questions, misses and scenarios)"),
                   ("main_finish", "The whole plan, part reviews and recall quizzes included,")) if sm["book"] else
                  (("content_finish", "Every module's first pass (lessons, questions and misses)"),
                   ("main_finish", "The whole plan, practice tests, mini exams and reviews included,")))
        for key, label in labels:
            was, now = before.get(key), sm.get(key)
            if key == "content_finish" and not sm["content_left"]:
                continue
            change = f" (was {_when(was, plan.goal(sm))})" if was != now else " (unchanged)"
            lines.append(f"{label} now finishes {_when(now, plan.goal(sm))}{change}.")
        if sm["status"] != "on_track":
            lines.append(_pace_only(sm))
        days_off = plan.holidays(first, last)
        if days_off and first != last:
            named = ", ".join(f"{_when(d.isoformat())} ({n})" for d, n in days_off)
            lines.append(f"In that run: {named}. If the learner hasn't said how they'll study on those days, ask, "
                         "and set them on their own.")
        return ToolResult("\n".join(lines), events=[{"type": "plan"}])

    def _save_idea(self, a: _IdeaIn) -> ToolResult:
        idea, created = store.save_idea(self.subject_id, a.title, a.idea, a.form, a.sources, a.spark, self.session_id,
                                        a.id)
        event = {"type": "idea", "id": idea["id"], "title": idea["title"], "created": created}
        did = "Saved as" if created else "Updated"
        return ToolResult(f"{did} {idea['id']}: {idea['title']}. Develop it later with this id.", events=[event],
                          log=[{"idea": idea}])

    def _save_session_summary(self, a: _SummaryIn) -> ToolResult:
        store.save_left_off(self.subject_id, a.next_start, a.weak_spots, a.open_items)
        store.add_log(self.subject_id, self.session_id, a.modules, a.summary, self.minutes_elapsed())
        self.summary_saved = True
        return ToolResult("Session summary saved.", events=[{"type": "progress"}])
