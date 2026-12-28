"""The tutor's tools: study materials, the whiteboard, the progress tracker and a book club's writing ideas."""

from __future__ import annotations

import asyncio
import difflib
import inspect
import json
import re
import time
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import Callable, Literal

from pydantic import BaseModel, ValidationError

from . import attachments, board, memory, plan, search, shown, store, today
from .log import log
from .pdf import pdf_pages
from .text import Unreadable
from .words import HOLDING, SMALL, fold, split

# What the tutor says, carried by the tools whose result it doesn't have to read before it speaks. It comes first in
# the call, so it is spoken while the rest of the call is still being written, and the reply ends with the call.
def _say(when: str) -> dict:
    return {"type": "string", "description": f"What you say aloud with this, word for word. Write it before the other "
                                             f"fields: they hear it at once, while you write the rest. {when}"}


Status = Literal["Not started", "In progress", "Practised with support", "Demonstrated", "Retention confirmed"]

REMEMBER_TOOL = {
    "name": "remember",
    "description": (
        "Keep a standing note on how to work with this person, for every later session: something they asked of you (\"go "
        "in order\", \"don't assume I've read it\", \"push back when I'm wrong\"), what helps or puts them off, their "
        "units. In neutral words they would be glad to read, because they can see, change and delete these notes in the "
        "app. Never something private they told you along the way, and never how they are doing: that is the tracker's "
        "job."
    ),
    "eager_input_streaming": True,
    "input_schema": {
        "type": "object",
        "properties": {
            "say": _say("An empty string when another call in the same reply carries your words."),
            "note": {"type": "string", "description": "One sentence. An empty string to take away the note named in replaces, "
                                                      "when they no longer want it."},
            "replaces": {"type": "string", "description": "The id of a note this one takes the place of, e.g. 'n3'."},
            "everywhere": {"type": "boolean", "description": "True if it should hold in all their subjects, not only this "
                                                             "one. Ask them first. Left out, a note that takes the place of "
                                                             "another holds where that one did."},
        },
        "required": ["say", "note"],
    },
}

PAUSE_TOOL = {
    "name": "pause_session",
    "description": (
        "Pause the session: the microphone goes off until they press Resume. Use it when what comes through is plainly not "
        "meant for you: people in the room talking to each other, a phone call, a television. What was overheard is "
        "thrown away, not kept: say in messages how much of it there was. Use it too when they say they need a break. "
        "Call it on its own, with nothing written before it. Someone thinking aloud, reading a question out or working "
        "something through is still in the session: that is keep_listening."
    ),
    "eager_input_streaming": True,
    "input_schema": {
        "type": "object",
        "properties": {
            "why": {"type": "string", "enum": ["not meant for me", "taking a break"]},
            "messages": {"type": "integer", "description": "How many of their last messages weren't meant for you, this one "
                                                           "included. Default 1."},
        },
        "required": ["why"],
    },
}

# Streaming requests send these with eager_input_streaming on, so the server does not
# validate their inputs: every input is checked against a pydantic model below before it runs.
TOOLS = [
    {
        "name": "search_materials",
        "description": (
            "Search every page of the study materials for the words a page would use: a question's ID, a company's name, a "
            "technical term, a heading, or a line of the text, which is found word for word. You get the best pages with a "
            "few lines of each, and are told plainly what isn't there. Set read to true when you need the page itself and "
            "not only where it is: the text of the best one then comes with the answer, and saves you a read_pages."
        ),
        "eager_input_streaming": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "The words to look for."},
                "file": {"type": "string", "description": "Optional: search this file only (its name, or a clear part of it)."},
                "read": {"type": "boolean", "description": "Give the whole text of the best page too. Default false."},
                "limit": {"type": "integer", "description": "Pages to list, 1-12. Default 6."},
            },
            "required": ["query"],
        },
    },
    {
        "name": "read_pages",
        "description": (
            "Read pages of one study-material file: as many in a row as fit in one answer, about eight full ones. It says "
            "where it stopped. Use it to have a problem's whole text and its official explanation in front of you before "
            "you put it to the learner or judge an answer."
        ),
        "eager_input_streaming": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "file": {"type": "string", "description": "The file's name, or a clear part of it."},
                "start_page": {"type": ["integer", "string"], "description": "The first page: 118 as the file counts them, or "
                                                                            '"printed 104" for the number on the page itself.'},
                "end_page": {"type": ["integer", "string"], "description": "The last page. Default: start_page."},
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
                "file": {"type": "string", "description": "The file's name, or a clear part of it."},
                "page": {"type": ["integer", "string"], "description": 'The page: 118 as the file counts them, or "printed 104".'},
            },
            "required": ["file", "page"],
        },
    },
    {
        "name": "material_contents",
        "description": "The headings of one study-material file with their pages, more of them than your instructions have room for.",
        "eager_input_streaming": True,
        "input_schema": {
            "type": "object",
            "properties": {"file": {"type": "string", "description": "The file's name, or a clear part of it."}},
            "required": ["file"],
        },
    },
    {
        "name": "set_reading_position",
        "description": (
            "Keep how far they have got in a book that they read for its own sake: a novel, a poem, a play (a textbook or notes "
            "don't need it). What comes after that page is marked NOT READ YET for you from then on, in later sessions too, so "
            "that you give nothing away. Call it when they say where they are; if they name a chapter, find its last page with "
            "material_contents first. When the book is in several files, one for each canto or chapter, name the one they are "
            "in: those before it then count as read, and those after it as not begun."
        ),
        "eager_input_streaming": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "say": _say("An empty string when another call in the same reply carries your words."),
                "file": {"type": "string", "description": "The book's name, or a clear part of it."},
                "page": {"type": ["integer", "string"], "description": 'The last page they have read: 118 as the file counts '
                                                                       'them, or "printed 104".'},
            },
            "required": ["say", "file", "page"],
        },
    },
    {
        "name": "show_on_board",
        "description": board.GUIDE,
        "eager_input_streaming": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "say": _say("Usually the question the board is for. An empty string only when another call in the "
                            "same reply carries your words."),
                "mode": {"type": "string", "enum": ["replace", "append", "change"]},
                "title": {"type": "string", "description": "Short board title, e.g. 'Question 12'. Leave it out when "
                                                           "the board keeps the one it has."},
                "content": {"type": "string", "description": "For replace and append: markdown, with drawings in "
                                                             "fenced blocks."},
                "changes": {"type": "array", "description": "For change: [[old, new], ...].",
                            "items": {"type": "array", "items": {"type": "string"}}},
            },
            "required": ["say"],
        },
    },
    {
        "name": "record_progress",
        "description": (
            "Set one topic's status in the learner's tracker, with the evidence. Use the module and topic names "
            "from the tracker in your instructions; a topic that isn't there is added. What each status means:\n"
            "- In progress: begun, and they can't do it yet without being led.\n"
            "- Practised with support: done with a hint, a worked example or the rule in view.\n"
            "- Demonstrated: a fresh problem solved correctly, with a sound reason, no help on it, and nothing about it on the "
            "board. A topic you taught today can be Demonstrated today, if a later problem was solved like that; give them "
            "that problem instead of leaving everything they practise at 'Practised with support'.\n"
            "- Retention confirmed: the same again, days after it was Demonstrated. The app keeps the date and says if it is "
            "too soon.\n"
            "A status can also go down, when they no longer have something."
        ),
        "eager_input_streaming": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "say": _say("An empty string when another call in the same reply carries your words."),
                "module": {"type": "string", "description": "Module (or chapter/unit) name or its code, e.g. 'F2-M3' or 'Ch. 4'."},
                "topic": {"type": "string", "description": "Topic name as written in the tracker."},
                "status": {"type": "string", "enum": store.STATUSES},
                "evidence": {
                    "type": "string",
                    "description": "One or two sentences: the problem(s), the result, and whether it was alone or assisted.",
                },
                "learner_words": {
                    "type": "string",
                    "description": "The learner's own words that show it, quoted from this session as they came through "
                                   "(a phrase is enough), or the answer they tapped. Never your words, and never what they "
                                   "left unsaid. Empty only for 'In progress'.",
                },
                "independent": {
                    "type": "boolean",
                    "description": "True only if the learner solved it with no hint, prompt or teaching on it, and with the "
                                   "rule off the board.",
                },
                "section": {
                    "type": "string",
                    "description": "Only for a new module: the section it belongs to.",
                },
            },
            "required": ["say", "module", "topic", "status", "evidence", "learner_words", "independent"],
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
            "Count one first-attempt answer, silently: each question of a set (MCQs with you live, a practice test, a "
            "quiz), and each problem, journal entry or row of a simulation you work through together, in a set with a "
            "name of its own. Call it as soon as you know whether their first answer was right, including ones they "
            "only report (\"got that one right\"). The app keeps the running count, so you never have to keep it in your "
            "head or say it aloud; complete_plan_task uses it as the score. Logging the same question again replaces "
            "its first entry only if you set replace."
        ),
        "eager_input_streaming": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "say": _say("An empty string when another call in the same reply carries your words."),
                "set": {
                    "type": "string",
                    "description": "The plan item's id (e.g. 'F2-M7-mcq'), or a short name for a set that isn't in the plan.",
                },
                "question": {"type": "string", "description": "The question's ID (e.g. 'MCQ-08564'), or a few words that identify it."},
                "correct": {"type": "boolean", "description": "Whether their first answer was right."},
                "reason": {
                    "type": "string", "enum": ["sound", "partly", "wrong", "guessed", "not given"],
                    "description": "How good their own reason for the answer was, whether or not the answer was right.",
                },
                "cause": {
                    "type": "string",
                    "description": "For a miss, or a right answer for a wrong reason, once you know what was behind it: the kind of "
                                   "mistake in a few words that would fit other questions too (\"mixes up cost and carrying "
                                   "value\", \"skipped the word 'except'\"). If it is one of the 'Kinds of mistake so far', give it in "
                                   "those very words: the app counts them over the sessions.",
                },
                "was_sure": {"type": "boolean", "description": "They said they were sure, or plainly were."},
                "replace": {"type": "boolean", "description": "Only to correct an earlier entry for this question, or to give its "
                                                              "cause once you know it."},
            },
            "required": ["say", "set", "question", "correct", "reason"],
        },
    },
    {
        "name": "schedule_review",
        "description": (
            "Put something on the review list, for the app to hand back to you when it is due: a misconception that came "
            "out, a question they missed or got only with your help, or something you told them you would come back to. "
            "Do it when it happens, not at the end. An item comes back tomorrow, then after longer each time they get it "
            "alone, until it has stuck. One item is one thing you could ask in one question."
        ),
        "eager_input_streaming": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "say": _say("An empty string when another call in the same reply carries your words."),
                "kind": {
                    "type": "string", "enum": ["misconception", "question", "promise"],
                    "description": "misconception: they believe something that isn't so. question: missed, or got with "
                                   "help. promise: you said you would come back to it, or start with it next time.",
                },
                "ask": {
                    "type": "string",
                    "description": "What to put to them when it comes back, complete enough to use without today's "
                                   "conversation: a fresh question or case with its answer, not the one they just did.",
                },
                "belief": {"type": "string", "description": "For a misconception: what they believed, near to their own words."},
                "sure": {"type": "boolean", "description": "They were sure of it, and wrong: it is brought back before the others."},
                "topic": {"type": "string", "description": "The topic it belongs to, as the tracker names it."},
                "in_days": {"type": "integer", "description": "Days until it comes back: 0 for later in this session, 1 (default) "
                                                              "for tomorrow. A promise for tomorrow opens the next session, "
                                                              "even if that is still today."},
            },
            "required": ["say", "kind", "ask"],
        },
    },
    {
        "name": "record_review",
        "description": (
            "Say what became of an item from the review list once you have put it to them: alone (right, with a sound "
            "reason and no help), helped, or missed. The app sets when it comes back. drop takes it off the list: only "
            "when it no longer matters, or they ask you to."
        ),
        "eager_input_streaming": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "say": _say("An empty string when another call in the same reply carries your words."),
                "id": {"type": "string", "description": "The item's id from the review list, e.g. 'r12'."},
                "result": {"type": "string", "enum": ["alone", "helped", "missed", "drop"]},
            },
            "required": ["say", "id", "result"],
        },
    },
    REMEMBER_TOOL,
    PAUSE_TOOL,
    {
        "name": "save_session_summary",
        "description": (
            "Save where this session got to: a short summary for the session log, and how the next session opens. What "
            "should come back later goes on the review list as it happens (schedule_review), not here. Only once they "
            "say they are stopping, or the app tells you they have: a request to sum up or tie things together is part "
            "of the session, not its end."
        ),
        "eager_input_streaming": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "say": _say("Your goodbye. An empty string when another call in the same reply carries your words."),
                "summary": {"type": "string", "description": "One or two sentences: what was covered, what they can now do "
                                                             "alone, and what still needed help."},
                "modules": {"type": "array", "items": {"type": "string"}, "description": "Module codes worked today."},
                "next_start": {"type": "string", "description": "How the next session opens: the first question or step, exactly "
                                                                "where you stopped. If your goodbye tells them what comes "
                                                                "first next time, it is this. The app shows it to them when "
                                                                "they come back: put no notes to yourself in it."},
                "takeaway": {"type": "string", "description": "What they said they would keep from today, if they said it: the "
                                                              "heart of it, in their own words. The app shows it to them when "
                                                              "they come back."},
            },
            "required": ["say", "summary", "next_start"],
        },
    },
]

# A book club (a subject with the discussion style) talks instead of tutoring: it has the materials, the board
# and keep_listening, keeps writing ideas instead of a tracker and answer counts, and sums a session up as a
# conversation.
_SHARED = ("search_materials", "read_pages", "view_page", "material_contents", "set_reading_position", "show_on_board",
           "keep_listening", "remember", "pause_session")

SAVE_IDEA_TOOL = {
    "name": "save_idea",
    "description": (
        "Keep an idea for writing in the reader's notebook: the seed of an essay, story, poem or personal piece that came "
        "up in the conversation. For a new idea give a title and what the piece could be. To add to one already there, "
        "pass its id and only what is new: quotes are added to those it has, never replaced. What matters most are "
        "quotes: the reader's best sentences, word for word, are the material the piece will be made of. Save without "
        "announcing it."
    ),
    "eager_input_streaming": True,
    "input_schema": {
        "type": "object",
        "properties": {
            "say": _say("An empty string when another call in the same reply carries your words."),
            "id": {"type": "string", "description": "The id of the idea to add to, e.g. 'idea-3'. Leave out for a new idea."},
            "quotes": {"type": "array", "items": {"type": "string"},
                       "description": "The reader's own words worth keeping, one sentence or thought each, exactly as they said them "
                                      "(without the ums)."},
            "draft": {"type": "string", "description": "A line of the piece itself, when they have said one: their words, exactly. "
                                                       "It is added at the end of the draft."},
            "title": {"type": "string", "description": "A short working title. Needed for a new idea."},
            "idea": {
                "type": "string",
                "description": "Two or three sentences: what the piece could be, its angle or question. Needed for a new idea; "
                               "for one already there only when the idea itself has changed (it replaces the old text, so read "
                               "the idea first).",
            },
            "form": {"type": "string", "description": "What it might become: essay, short story, poem, personal essay, "
                                                      "op-ed, scene..."},
            "sources": {"type": "array", "items": {"type": "string"},
                        "description": "The passages it comes from, as the materials name them (e.g. 'Canto V, lines 100-108')."},
        },
        "required": ["say"],
    },
}

READ_IDEA_TOOL = {
    "name": "read_idea",
    "description": "One idea from the notebook in full: its text, every quote kept with it, and the draft so far.",
    "eager_input_streaming": True,
    "input_schema": {
        "type": "object",
        "properties": {"id": {"type": "string", "description": "The idea's id, e.g. 'idea-3'."}},
        "required": ["id"],
    },
}

DISCUSSION_SUMMARY_TOOL = {
    "name": "save_session_summary",
    "description": (
        "Save where the conversation got to: a short summary for the session log and where to pick up next time. Only "
        "once they say they are stopping, or the app tells you they have: a request to tie their thoughts together is "
        "part of the conversation, not its end."
    ),
    "eager_input_streaming": True,
    "input_schema": {
        "type": "object",
        "properties": {
            "say": _say("Your goodbye. An empty string when another call in the same reply carries your words."),
            "summary": {"type": "string", "description": "One or two sentences: what you talked about and where it went."},
            "modules": {"type": "array", "items": {"type": "string"},
                        "description": "The parts of the book talked about, e.g. 'Canto V'."},
            "read_up_to": {"type": "string", "description": "How far they have read, as the book counts it, e.g. 'Canto III'."},
            "next_start": {"type": "string", "description": "Where to pick up next time: a thread, a passage, a question. If your "
                                                            "goodbye tells them, it is this. The app shows it to them when they "
                                                            "come back."},
            "open_items": {"type": "array", "items": {"type": "string"},
                           "description": "The threads worth coming back to, five at most. This list takes the place of the last "
                                          "one: keep what is still open, leave out what has been talked through, and give an "
                                          "empty list if nothing is left. The app offers them to the reader to choose from, so "
                                          "word each for the reader, with no notes to yourself."},
        },
        "required": ["say", "summary", "next_start"],
    },
}

PLAN_TOOLS = [
    {
        "name": "complete_plan_task",
        "description": (
            "Record what became of an item of the study plan, using its id in square brackets from the plan in your "
            "instructions. For a first attempt at MCQs, a book chapter's questions, a practice test or an exam, pass "
            "the score (or let the answers you logged with log_answer give it); for simulations too, if they know it. A "
            "recall quiz with fewer than six in ten right counts as covered. The plan re-packs the remaining work and "
            "returns what's next today."
        ),
        "eager_input_streaming": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string", "description": "The plan item's id, e.g. 'F3-M2-mcq'."},
                "outcome": {
                    "type": "string", "enum": ["done", "covered", "skipped", "undo"],
                    "description": "done (what it is if you leave this out): they did it themselves. covered: the two of you "
                                   "talked it through, or you did the explaining; it stays on the plan and comes round again "
                                   "in two days. skipped: they decide to leave it out of the plan. undo: take back what was "
                                   "recorded last for it, or put back an item that was left out.",
                },
                "correct": {
                    "type": "integer",
                    "description": "First-attempt number correct, if it was scored. Leave correct and total out when "
                                   "you logged the answers with log_answer: the app's count is used.",
                },
                "total": {
                    "type": "integer",
                    "description": "Number of questions in that first attempt. If the set is done in parts, only this part's: "
                                   "the parts are added up.",
                },
                "missed": {
                    "type": "array", "items": {"type": "string"},
                    "description": "The IDs or numbers of the questions they missed, if they give them. The plan names them "
                                   "again when it's time to work through the misses.",
                },
                "estimated": {
                    "type": "boolean",
                    "description": "True if the score is your estimate rather than a count (the platform's figure "
                                   "includes retries, say). It is kept marked as an estimate.",
                },
                "count": {
                    "type": "integer",
                    "description": "Only if just part of the item was done: how many of its questions, videos or pages.",
                },
                "minutes": {
                    "type": "integer",
                    "description": "Only if just part of the item was done and it can't be counted: how much of its planned time "
                                   "that is.",
                },
                "spent": {"type": "integer", "description": "Optional: the minutes it really took, if they say so."},
                "note": {"type": "string", "description": "Optional: anything else worth remembering."},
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
    "material_contents": "Looking at the contents…",
    "show_on_board": "Writing on the board…",
    "record_progress": "Updating your tracker…",
    "save_session_summary": "Saving the session…",
    "complete_plan_task": "Updating your plan…",
    "get_plan": "Checking your plan…",
    "set_day_time": "Re-planning…",
    "save_idea": "Noting an idea…",
    "read_idea": "Opening the notebook…",
    # None of these is the learner's business while it happens.
    "keep_listening": "",
    "pause_session": "",
    "log_answer": "",
    "schedule_review": "",
    "record_review": "",
    "remember": "",
    "set_reading_position": "",
}

YOUNG = 10  # minutes: a session that has hardly begun when the day's last item is ticked off

LISTEN_TOOL = "keep_listening"
PAUSE = PAUSE_TOOL["name"]
QUIET_TOOLS = (LISTEN_TOOL, PAUSE)  # called alone, the reply ends with them and nothing is said

# What these do outlasts the reply that did it. (The board and the answer count can be put back as they were.)
LASTING_TOOLS = {"record_progress", "save_session_summary", "save_idea", "complete_plan_task", "set_day_time",
                 "schedule_review", "record_review", "remember", "set_reading_position"}

DISCUSSION_TOOLS = [{**t, "description": board.CLUB_GUIDE} if t["name"] == "show_on_board" else t
                    for t in TOOLS if t["name"] in _SHARED] + [SAVE_IDEA_TOOL, READ_IDEA_TOOL, DISCUSSION_SUMMARY_TOOL]


class _SearchIn(BaseModel):
    query: str
    file: str | None = None
    read: bool = False
    limit: int = 6


class _ReadIn(BaseModel):
    file: str
    start_page: int | str
    end_page: int | str | None = None


class _ViewIn(BaseModel):
    file: str
    page: int | str


class _ContentsIn(BaseModel):
    file: str


class _Spoken(BaseModel):
    say: str = ""  # spoken by the session as it arrives (see live.py): nothing for the tool itself to do


class _PositionIn(_Spoken, _ViewIn):
    pass


class _BoardIn(_Spoken):
    content: str = ""
    title: str = ""
    mode: Literal["replace", "append", "change"] = "replace"
    changes: list | dict | str = []  # (a pair by itself, {old: new} and JSON as text are understood too: see board.change)


class _ProgressIn(_Spoken):
    module: str
    topic: str
    status: Status
    evidence: str
    independent: bool
    section: str = ""
    learner_words: str | None = None  # (None: a session from before it was asked for)


class _ListenIn(BaseModel):
    pass


class _AnswerIn(_Spoken):
    set: str
    question: str
    correct: bool
    reason: Literal["sound", "partly", "wrong", "guessed", "not given"] | None = None
    cause: str = ""
    was_sure: bool = False
    replace: bool = False


class _ScheduleIn(_Spoken):
    kind: Literal["misconception", "question", "promise"]
    ask: str
    belief: str = ""
    sure: bool = False
    topic: str = ""
    in_days: int = 1


class _ReviewIn(_Spoken):
    id: str
    result: Literal["alone", "helped", "missed", "drop"]


class _RememberIn(_Spoken):
    note: str = ""
    replaces: str = ""
    everywhere: bool | None = None


class _PauseIn(BaseModel):
    why: Literal["not meant for me", "taking a break"] = "not meant for me"
    messages: int = 1


class _SummaryIn(_Spoken):
    summary: str
    next_start: str
    modules: list[str] = []
    read_up_to: str = ""
    takeaway: str = ""
    # (None: not given. A tutoring session has the review list for these now; what is there from before it stays.)
    weak_spots: list[str] | None = None
    open_items: list[str] | None = None


class _IdeaIn(_Spoken):
    title: str = ""
    idea: str = ""
    form: str = ""
    sources: list[str] = []
    quotes: list[str] = []
    draft: str = ""
    spark: str = ""  # one quote, as sessions from before `quotes` give it
    id: str | None = None


class _ReadIdeaIn(BaseModel):
    id: str


class _CompleteIn(BaseModel):
    task_id: str
    outcome: Literal["done", "covered", "skipped", "undo"] = "done"
    correct: int | None = None
    total: int | None = None
    missed: list[str] = []
    count: int | None = None
    minutes: int | None = None
    spent: int | None = None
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
    "material_contents": _ContentsIn,
    "set_reading_position": _PositionIn,
    "show_on_board": _BoardIn,
    "record_progress": _ProgressIn,
    "save_session_summary": _SummaryIn,
    "keep_listening": _ListenIn,
    "pause_session": _PauseIn,
    "log_answer": _AnswerIn,
    "schedule_review": _ScheduleIn,
    "record_review": _ReviewIn,
    "remember": _RememberIn,
    "save_idea": _IdeaIn,
    "read_idea": _ReadIdeaIn,
    "complete_plan_task": _CompleteIn,
    "get_plan": _GetPlanIn,
    "set_day_time": _DayTimeIn,
}


def _fmt(m: int) -> str:
    h, r = divmod(int(m), 60)
    return f"{h}h {r:02d}m" if h else f"{r}m"


def _pace_text(sm: dict) -> str:
    return plan.pace_text(sm) + (f" {plan.content_text(sm)}" if sm["days_left"] > 0 else "")


def _when(iso: str | None, goal: str = "the exam") -> str:
    return f"{plan._d(iso).strftime('%a %b')} {plan._d(iso).day}" if iso else f"not before {goal}"


def tally_event(tally: dict) -> dict:
    """The count to show: the answers of the session, whichever set they belong to (a problem has one of its own)."""
    answers = [e["correct"] for entries in tally.values() for e in entries]
    return {"type": "tally", "correct": sum(answers), "total": len(answers)}


def _tally_text(name: str, entries: list[dict], of: int | None = None) -> str:
    right = sum(1 for e in entries if e["correct"])
    missed = [e["question"] for e in entries if not e["correct"]]
    text = f"{name}: {right} of {len(entries)} right on the first attempt"
    if of:
        text += f" ({len(entries)} of its {of} questions logged)"
    return text + (f"; missed: {', '.join(missed)}." if missed else ".")


def was_said(quote: str, said: list[str]) -> bool:
    """Whether the learner said this, give or take what a tidy quotation leaves out (an "um", a false start, a word speech
    recognition got wrong). `said` is their messages, in order; one thought can run over two of them."""
    def words(text: str) -> list[str]:
        return re.findall(r"[^\W_]+", text.lower())
    want = words(quote)
    if not want:
        return False
    heard = [words(x) for x in said]
    for one in [*heard, *(a + b for a, b in zip(heard, heard[1:]))]:
        same = sum(m.size for m in difflib.SequenceMatcher(None, want, one, autojunk=False).get_matching_blocks())
        if same >= 0.6 * len(want):
            return True
    return False


def in_their_words(text: str, said: list[str]) -> bool:
    """Whether the learner said something like it, in whatever order and form: at least half of its longer words are theirs."""
    def longer(x: str) -> set[str]:
        return {w[:4] for w in re.findall(r"[^\W_]{4,}", x.lower())}
    want = longer(text)
    return was_said(text, said) or bool(want) and any(len(want & longer(x)) >= len(want) / 2 for x in said)


def _sentences(text: str) -> list[str]:
    return [x for x in re.split(r"(?<=[.!?…])\s+|\n+", text) if re.search(r"\w", x)]


_CUT = re.compile(r"\[?(?:…|(?:\.\s?){3,})\]?")  # words left out of a quotation
# A line after a ">" that is the tutor's own, if no book has it: a question, or something with a name to it ("A title: ...").
_OWN = re.compile(r".*\?$|[^.!?]{1,30}:\s")
_BY_HEART = re.compile(r"\bfrom (?:\w+ )?memory\b|\bby heart\b", re.I)


def _over_the_page(index: search.MaterialIndex, line: str) -> str:
    """The id of a file that has a line just so, but begins it on one page and ends it on the next, with a page number or a
    heading between them. "" if none has."""
    said = [fold(w) for w in split(line)]
    for f in index.files:
        for n in range(2, len(said) - 1):
            pages = {page for page, _ in f.where(said[:n])}
            if not pages:
                break
            if any(page - 1 in pages for page, _ in f.where(said[n:])):
                return f.record["id"]
    return ""


@dataclass
class ToolResult:
    content: str
    is_error: bool = False
    # It did its job, but there is something in it the tutor has to deal with now rather than next time.
    unfinished: bool = False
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
    get_index: Callable[[], search.MaterialIndex]
    minutes_elapsed: Callable[[], int]
    summary_saved: bool = False
    said: Callable[[], list[str]] = lambda: []  # what the learner has said in the session, message by message
    attached: Callable[[], bool] = lambda: False  # whether they have given a file to look at in it
    last_active: Callable[[], float] = time.time  # when they last did anything in it
    ideas_read: set = field(default_factory=set)  # ideas read in full, which may then be rewritten
    # What the tutor has been asked about, and may now do: add a new topic (a similar one existed), tick off an item of the
    # plan that doesn't look done. And what else it is told once in a session and no more.
    said_once: set = field(default_factory=set)
    viewed: dict = field(default_factory=dict)  # pages already brought in: (material id and version, page) -> the file
    quoted: dict = field(default_factory=dict)  # lines quoted on the board so far -> the id of the file that has them, or ""
    # First-attempt answers logged with log_answer, by set (a plan item's id, or a name): [{question, correct}].
    tally: dict = field(default_factory=dict)
    whiteboard: shown.Board = shown.Board()  # what stands on it now
    # What came of the session, for its recap: (module, topic) -> (its status before the session, its status now); the
    # titles of the plan items ticked off; the ids of the ideas saved or added to.
    moved: dict = field(default_factory=dict)
    ticked: list = field(default_factory=list)
    ideas_touched: list = field(default_factory=list)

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
        except search.UnclearFile as e:
            sent = "" if e.fits else await asyncio.to_thread(lambda: self._sent_before(self.get_index(), e.ref))
            return ToolResult(" ".join(filter(None, (str(e), sent))), is_error=True)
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
        return ToolResult(search.answer(index, a.query, a.file, max(1, min(a.limit, 12)), a.read,
                                        lambda wanted: self._sent_before(index, wanted)))

    def _sent_before(self, index: search.MaterialIndex, wanted: str) -> str:
        """What there is to say of the files they sent in earlier sessions that aren't among the materials, for when what is
        wanted isn't there: first those with the most of its words in their name, then the latest. "" if there are none."""
        try:
            entries = [e for e in store.load_progress(self.subject_id)["log"] if e.get("session") != self.session_id]
        except (OSError, ValueError):  # what the tutor asked for comes first, and does without this
            return ""
        materials, sent = list(index.records.values()), {}
        for e in entries:
            for f in attachments.not_kept(self.subject_id, e.get("files") or [], materials):
                sent.setdefault(f["name"], e["date"])
        if not sent:
            return ""
        words = store.key_words(wanted)
        names = sorted(sent, key=lambda name: -len(words & store.key_words(Path(name).stem)))
        return ("Files they sent in earlier sessions and didn't keep in the materials, so you can't look them up: "
                + search.listed([f'"{name}" ({_when(sent[name])})' for name in names], most=5, quote="")
                + '. If they mean one of these, tell them that "Keep in materials" stands beside it on the '
                + ("Ideas tab, under Past conversations." if index.reader else "Progress tab, under Past sessions."))

    def _read_pages(self, a: _ReadIn) -> ToolResult:
        return ToolResult(search.read(self.get_index(), a.file, a.start_page, a.end_page))

    def _material_contents(self, a: _ContentsIn) -> ToolResult:
        return ToolResult(search.contents(self.get_index(), a.file))

    def _page_of(self, a: _ViewIn) -> tuple[dict, str, int]:
        """The file and the page the tutor means: its record, what the tutor calls it, and the number of the page in it."""
        index = self.get_index()
        rec = index.file(a.file).record
        return rec, index.names[rec["id"]], search.page_number(rec, a.page)

    def _set_reading_position(self, a: _PositionIn) -> ToolResult:
        from . import ingest, intake  # (here: they import the sessions, which import this)
        rec, name, page = self._page_of(a)
        ingest.describe(self.subject_id, rec["id"], {"position": {"page": page, "on": store.study_date().isoformat()},
                                                     "role": rec.get("role") or "reading"})  # (that is what this is for)
        intake.announce(self.subject_id)
        later = search.later_files(list(self.get_index().records.values()), rec)
        return ToolResult(f"Noted: they have read {name} up to p. {page}. Searches mark what comes after it."
                          + (" The files after it in the same book count as not begun." if later else ""))

    def _view_page(self, a: _ViewIn) -> ToolResult:
        rec, name, page = self._page_of(a)
        key = (f"{rec['id']} {rec.get('digest') or ''}", page)  # (a new version of a file has the old one's id)
        meta = self.viewed.get(key)
        if meta is None:
            original = store.original_pdf(self.subject_id, rec)
            if original is None:
                return ToolResult(f"The original of {name} isn't a PDF the app still has, so its pages can't "
                                  "be shown as printed. read_pages gives their text.", is_error=True)
            try:
                data = pdf_pages(original, [page])
                # Kept with the session like a file the learner attached, so the page Claude is sent is the
                # same bytes on every later request.
                meta = attachments.save(self.subject_id, self.session_id, f"{Path(rec['name']).stem} page {page}.pdf",
                                        data, "application/pdf")
            except (attachments.AttachmentError, Unreadable, OSError) as e:
                return ToolResult(f"That page can't be shown as printed: {e} read_pages gives its text.", is_error=True)
            self.viewed[key] = meta
        label = rec["labels"][page - 1]
        return ToolResult(f"{name}, page {page} of {rec['page_count']}" + (f" ({label})" if label else "") + ", as printed:",
                          blocks=[attachments.reference(meta)])

    def _show_on_board(self, a: _BoardIn) -> ToolResult:
        changing = a.mode == "change"
        if not changing and not a.content.strip():
            return ToolResult("Nothing was written: content is empty. For the changes to a board, use mode change.", is_error=True)
        got = shown.put(self.whiteboard, a.model_dump())
        if got.event is None:
            answer = "The board is as it was: " + "; ".join(got.problems) + "."
        else:
            answer = "The board now shows it." if not got.problems else "The board shows it, but: " + "; ".join(got.problems) + "."
            if boxes := got.event["boxes"]:
                answer += " Boxes: " + "; ".join(f"{b['n']} {b['label'] or '(no name)'}" for b in boxes) + "."
            answer += "".join(" " + remark for remark in got.remarks)
        wrote = got.now.content if changing else a.content
        answer += (misquoted := self._misquoted(got.quoted, bool(_BY_HEART.search(f"{a.say}\n{got.now.title}\n{wrote}"))))
        if got.failed:
            answer += (f" The board reads:\n{got.now.content}" if changing and got.now.content else
                       " Put it right with mode change, or write the board again.")
        self.whiteboard = got.now
        return ToolResult(answer, unfinished=got.failed or bool(misquoted), events=[got.event] if got.event else [],
                          log=[{"board": got.now.title, "content": wrote}] if got.event else [])

    @cached_property
    def _subject(self) -> dict:
        """The subject's own record, as it was when a tool first needed it."""
        return store.get_subject(self.subject_id)

    @property
    def _club(self) -> bool:
        return store.is_discussion(self._subject)

    def _misquoted(self, texts: list[board.Quoted], by_heart: bool) -> str:
        """What to tell the tutor of the lines quoted on the board that aren't as the materials have them, or are nowhere in
        them (if it hasn't said that they are from memory: by_heart); each line once. (In a book club what stands after a ">"
        is a quotation too; in a course it can be anything.)"""
        index, near, lost = None, [], []
        for text in texts:
            lines = [x.strip() for line in text.lines for x in _CUT.split(line) if len(x.split()) >= 5][:40]
            new, missing = [x for x in lines if x not in self.quoted], {}
            if not new or not (text.passage or self._club):
                continue
            index = index or self.get_index()
            if not index or not index.files:
                return ""
            for line in new:
                hit = next(iter(index.find(line, limit=1).hits), None)
                whole = hit.file_id if hit and hit.quote == "exact" else _over_the_page(index, line)
                self.quoted[line] = whole or (hit.file_id if hit and hit.quote else "")
                if whole:
                    continue
                if hit and hit.quote:
                    near.append(f'You wrote "{line[:160]}", but {hit.file}, p. {hit.page} has: "{hit.snippet}"')
                elif text.passage or not _OWN.match(line):
                    missing[line] = (f' (the nearest: {hit.file}, p. {hit.page}: "{hit.snippet}")'
                                     if hit and hit.share >= search.WEAK and not hit.ahead else "")
            own = self._their_words() if missing else []
            missing = [f'"{line[:160]}"{nearest}' for line, nearest in missing.items()
                       if not all(was_said(x, own) for x in _sentences(line))]
            if missing and not by_heart and self._worth_saying(index, text.source, {self.quoted[x] for x in lines} - {""}):
                lost += missing
        return ((" A passage has to be word for word. " + " ".join(near[:4]) + " Put it right with mode change." if near else "")
                + (f" Not found as quoted: {'; '.join(lost[:4])}. Check it, or say that it is from memory. If it isn't a "
                   "quotation, leave it." if lost else ""))

    def _worth_saying(self, index: search.MaterialIndex, source: str, found: set[str]) -> bool:
        """Whether to tell the tutor of lines that aren't in the materials. Not where the text they would be in can't be relied
        on, nor once the learner has sent a file: they can be from that. And of another text only the first time in a session:
        the tutor may know it by heart.
        found: the files that have other lines of the same text. Where none has, its source tells: in a course it names one of
        the files; in a book club it is the book's unless there is a name in it that the book doesn't have."""
        names = {fold(w) for w in split(source) if w[0].isupper()} - SMALL - HOLDING
        found = found or {f.record["id"] for f in index.files if names & f.called}
        others = names - {fold(w) for w in split(self._subject.get("name", ""))}  # (a book in many files may be called this)
        if self.attached() or any(
                r.get("text") in ("garbled", "check") or len(r.get("empty") or ()) > max(2, len(r["pages"]) / 10)
                for id_, r in index.records.items() if id_ in found or not found):
            return False
        if found or self._club and all(any(n in f.known for f in index.files) for n in others):
            return True
        first = "another text" not in self.said_once
        self.said_once.add("another text")
        return first

    def _their_words(self) -> list[str]:
        """What the learner has said, sentence by sentence: in this session, and in the notebook of a book club."""
        said = [*self.said()]
        for i in store.load_ideas(self.subject_id) if self._club else ():
            said += [i["title"], i["idea"], i.get("draft") or "", *(q["text"] for q in i["quotes"])]
        return [x for text in said for x in _sentences(text)]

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
                              f"attempts count once). Pass replace=true only to correct that entry or give its cause. "
                              + _tally_text(name, entries), is_error=True)
        if earlier:
            earlier["correct"] = a.correct
            for k in ("cause", "sure"):
                earlier.pop(k, None)
        else:
            earlier = {"question": q, "correct": a.correct}
            entries.append(earlier)
        if a.reason:
            earlier["reason"] = a.reason
        if a.was_sure:
            earlier["sure"] = True
        times = 0
        if a.cause.strip():
            earlier["cause"], times = self._cause(a.cause.strip(), but=earlier)
        text = "Logged. " + _tally_text(name, entries)
        if a.correct and a.reason in ("partly", "wrong", "guessed"):
            text += (" Right by a guess, which isn't known yet" if a.reason == "guessed" else " Right, but not for a sound reason"
                     ) + ": don't leave it there."
        elif not a.correct and not a.cause.strip():
            text += (" What was behind it isn't known yet: find that out before you put it right, then log it again with replace "
                     "and the cause.")
        if times:
            text += (f" The same thing was behind {times} earlier miss{'es' if times > 1 else ''} ({earlier['cause']}). Repairing "
                     "this question won't be enough: go down to what it rests on, with the simplest case there is, until they "
                     "can say what is going on; then a few quick ones alone, then back to this one.")
        if not a.correct and a.was_sure:
            text += " They were sure of it, so it is likely to return: put it on the review list (schedule_review, with sure)."
        return ToolResult(text, events=[tally_event(self.tally)])

    def _cause(self, name: str, but: dict) -> tuple[str, int]:
        """The name a cause of mistakes is counted under, and how many misses it was behind before this one: in earlier
        sessions, and so far in this one."""
        known = memory.find_cause(store.load_progress(self.subject_id).get("causes", []), name)
        times = [t for t in known["times"] if t.get("session") != self.session_id] if known else []
        here = [e for entries in self.tally.values() for e in entries if e.get("cause") and e is not but]
        name = known["name"] if known else next((e["cause"] for e in here if memory.find_cause([{"name": e["cause"]}], name)), name)
        return name, len(times) + sum(1 for e in here if e["cause"] == name)

    def _schedule_review(self, a: _ScheduleIn) -> ToolResult:
        item, fresh = memory.add_review(self.subject_id, a.kind, a.ask, a.belief, a.topic, a.in_days, self.session_id, a.sure)
        when = ("today" if item["due"] <= store.study_date().isoformat() else "at the start of the next session"
                if item["kind"] == "promise" and a.in_days <= 1 else f"on {_when(item['due'])}")
        return ToolResult(f"{'On' if fresh else 'Already on'} the review list as {item['id']}: it comes back {when}.",
                          events=[{"type": "progress"}], log=[{"review": item}])

    def _record_review(self, a: _ReviewIn) -> ToolResult:
        item = memory.record_review(self.subject_id, a.id, a.result, self.session_id)
        answer = f"{item['id']}: {'off the list' if item.get('done') else 'back on ' + _when(item['due'])}."
        if a.result == "missed" and not item.get("done") and ("missed", item["id"]) not in self.said_once:
            self.said_once.add(("missed", item["id"]))
            answer += " Put it right now, if you haven't, and ask it once more before this session ends."
        return ToolResult(answer, events=[{"type": "progress"}], log=[{"review": item}])

    def _remember(self, a: _RememberIn) -> ToolResult:
        old = a.replaces.strip()
        was = None if old.startswith("a") else self.subject_id  # the list it is on: its id says so
        to = was if old and a.everywhere is None else None if a.everywhere else self.subject_id
        if old and not a.note.strip():
            try:
                memory.delete_note(was, old)
            except KeyError:
                return ToolResult(f"There is no note {old} any more.")
            return ToolResult(f"The note {old} is gone, and no longer holds.", events=[{"type": "progress"}], log=[{"note_gone": old}])
        try:
            note = memory.save_note(to, a.note, old if to == was else "")
        except KeyError:  # the one it replaces is gone already
            note = memory.save_note(to, a.note)
        if old and to != was:
            try:
                memory.delete_note(was, old)
            except KeyError:
                pass
        scope = "" if to else " for all their subjects"
        return ToolResult(f"Kept as {note['id']}{scope}. They can see and change it in the app.", events=[{"type": "progress"}],
                          log=[{"note": note}])

    def _pause_session(self, a: _PauseIn) -> ToolResult:
        # Reached only when it came with other tools in the same reply: see _keep_listening.
        return ToolResult("Not done: you used other tools in the same reply. Call pause_session on its own.", is_error=True)

    def _record_progress(self, a: _ProgressIn) -> ToolResult:
        prog = store.load_progress(self.subject_id)
        module = store.find_module(prog, a.module) or a.module
        prev = store.find_topic(prog, module, a.topic)
        if prev is None:
            # No topic by that name. If a similar one exists, ask which is meant instead of guessing: a guess
            # either changes the wrong topic or leaves a near-duplicate in the tracker.
            near = store.similar_topics(prog, module, a.topic)
            asked = (module, a.topic.strip().lower())
            if near and asked not in self.said_once:
                self.said_once.add(asked)
                names = "; ".join(f"'{t['topic']}'" + (f" in {t['module']}" if t["module"] != module else "") for t in near[:4])
                return ToolResult(
                    f"Not recorded: {module} has no topic named '{a.topic}'. There is: {names}. If you mean one of those, "
                    "record it under that exact name and module. If this is a separate topic, call record_progress again "
                    "with the same name and it will be added.",
                    is_error=True,
                )
        if a.status in ("Demonstrated", "Retention confirmed") and not a.independent:
            purpose = self._subject.get("purpose") or ("exam" if memory.days_left(self.subject_id) else "")
            what = "an exam-style problem" if purpose == "exam" else "a fresh problem or situation"
            return ToolResult(
                f"Not recorded: '{a.status}' needs {what} solved with no help. Record 'Practised with support' now, and give "
                "them one to do alone if you want to test it.",
                is_error=True,
            )
        if a.status == "Retention confirmed":
            if not prev or prev["status"] not in ("Demonstrated", "Retention confirmed"):
                return ToolResult(
                    "Not recorded: 'Retention confirmed' needs the topic to have been Demonstrated in an earlier "
                    "session first. Record 'Demonstrated' instead.",
                    is_error=True,
                )
            days = memory.days_since(prev)
            days = memory.LONG_AGO if days is None else days
            enough = memory.retention_days(memory.days_left(self.subject_id))
            if prev["status"] == "Demonstrated" and days < enough:
                when = "earlier today" if days < 1 else "yesterday" if days == 1 else f"{days} days ago"
                return ToolResult(
                    f"Not recorded: it was Demonstrated {when}, and that it has lasted shows only {enough} days after. Keep it "
                    "at 'Demonstrated'; the app brings it back when it is time.",
                    is_error=True,
                )
        words = (a.learner_words or "").strip()
        if a.learner_words is not None and a.status not in ("Not started", "In progress") and not was_said(words, self.said()):
            return ToolResult(
                "Not recorded: learner_words has to be something they said in this session, as it came through, and "
                "nothing they said is close to that. Quote them, or record only what they did show.", is_error=True)
        note = a.evidence.strip() + (" (alone)" if a.independent and "alone" not in a.evidence.lower() else "")
        topic, previous, created = store.set_topic(
            self.subject_id, module, a.topic, a.status, note, self.session_id, a.section, words
        )
        key = (topic["module"], topic["topic"])
        self.moved[key] = (self.moved[key][0] if key in self.moved else previous["status"] if previous else "", topic["status"])
        was = "new topic" if created else f"was {previous['status']}"
        event = {"type": "progress", "module": topic["module"], "topic": topic["topic"], "status": topic["status"]}
        return ToolResult(f"Recorded {topic['module']} · {topic['topic']}: {topic['status']} ({was}).",
                          events=[event], log=[{"progress": topic}])

    def _complete_plan_task(self, a: _CompleteIn) -> ToolResult:
        if a.outcome == "undo":
            return self._undo_plan_task(a.task_id)
        if a.correct is not None and a.total is None:
            return ToolResult(f"Not recorded: {a.correct} right out of how many? The score needs total too.", is_error=True)
        if a.total is not None and (a.total <= 0 or a.correct is None or not 0 <= a.correct <= a.total):
            return ToolResult("Not recorded: the score needs correct between 0 and total.", is_error=True)
        pl = plan.current(self.subject_id)
        task, for_today = plan._find(pl, a.task_id), plan.minutes_today(pl, a.task_id)
        was_done, logged, asked = task["done"], self.tally.get(a.task_id) or [], ("ticked off", a.task_id)
        if a.outcome == "done" and not (was_done or a.minutes or a.total or asked in self.said_once):
            if why := self._not_shown(pl, task):
                self.said_once.add(asked)
                return ToolResult(f"Not ticked off: {why}", is_error=True)
        correct, total, missed, live = a.correct, a.total, a.missed, ""
        if a.outcome == "done" and total is None and logged:
            # The answers logged live are the score: counted, not remembered.
            correct, total, live = sum(1 for e in logged if e["correct"]), len(logged), self.session_id
            missed = [e["question"] for e in logged if not e["correct"]]
        # All of it, unless the minutes, a count or a score of only some of its questions say otherwise.
        out = today.finish(self.subject_id, a.task_id, part=None if a.minutes or a.count or total else False,
                           minutes=a.minutes, count=a.count, spent=a.spent, correct=correct, total=total, note=a.note,
                           estimated=a.estimated, outcome=a.outcome, missed=missed, session=live)
        t, outcome = out["task"], out["outcome"]  # (a recall quiz with too few right isn't done, whatever was said)
        if outcome == "done" and not was_done and t["title"] not in self.ticked:
            self.ticked.append(t["title"])
        elif outcome != "done" and t["title"] in self.ticked:  # it turns out that it wasn't
            self.ticked.remove(t["title"])
        if was_done and outcome == "done":
            msg = [f"Score recorded for {t['title']}." if total else f"{t['title']} was already ticked off."]
        else:
            became = today.what_became(out)
            msg = [f"{became[0].upper()}{became[1:]}.{' Tell them so.' if out['too_few'] else ''}"]
        if out["part"]:
            msg.append("If they did all of it, call this again with its id alone.")
        elif (t["done"] and not (was_done or a.minutes or a.count or total and task.get("counts"))
                and 0 < for_today < plan.remaining(task)):
            only = plan.share(task, for_today) or f"{_fmt(for_today)} of it"
            msg.append(f"That is all of it, with the {_fmt(plan.remaining(task) - for_today)} that weren't for today. "
                       f"If they did only today's part ({only}), take it back (undo), and record how much they did.")
        if live:
            msg.append(_tally_text("Score from the answers you logged", logged, task.get("counts")))
        if total and (t["result"]["correct"], t["result"]["total"]) != (correct, total):
            msg.append(f"With the parts before: {t['result']['correct']} of {t['result']['total']}.")
        for n in out["added"]:
            msg.append(f"Added to the plan because the first attempt was low: [{n['id']}] {n['title']}.")
        if out["next_task"]:
            nt = out["next_task"]
            msg.append(f"Next step (the app now shows it): {today.describe(nt, out['platform'], out['plan'])}. {nt['detail']}")
        else:
            msg.append(f"That was the last item planned for today. {self._after_the_last()}")
        msg.append(_pace_text(plan.summary(out["plan"], days=0)))
        return ToolResult("\n".join(msg), events=[{"type": "plan"}],
                          log=[{"plan_done": t["id"], "outcome": outcome, "result": t.get("result")}])

    def _not_shown(self, pl: dict, task: dict) -> str:
        """Why an item they do with the tutor doesn't look done: too few of a recall quiz's questions are logged, or this
        session has recorded nothing on what it goes over (a teach-back, a review of misses). "" if it does."""
        kind, code, logged = task["kind"], task.get("module"), self.tally.get(task["id"]) or []
        if kind == "quiz" and len(logged) < today.QUIZ:
            return (f"only {len(logged)} of its three to five questions {'is' if len(logged) == 1 else 'are'} logged under set "
                    f"{task['id']}. Ask the rest and log them, or record it as covered if you only talked it through. If they "
                    "want it out of the plan for good, use outcome skipped.")
        if plan.KINDS[kind]["where"] == plan.TUTOR and kind != "final" and not self._on_record(pl, code):
            return (f"this session has recorded nothing{f' on {code}' if code else ''}. If they did it themselves, record what "
                    "they showed and call this again. If you only talked it through, call it with outcome covered.")
        return ""

    def _on_record(self, pl: dict, code: str | None) -> bool:
        """Whether this session has recorded a topic, an answer or a question brought back on a module of the plan (None: on
        any). Answers in a set of its own name can be on that module, so they count; those for another module's item don't."""
        module_of = {t["id"]: t.get("module") for t in pl["tasks"]}
        if any(not code or module_of.get(name, code) == code for name in self.tally):
            return True
        progress = store.load_progress(self.subject_id)
        module = store.find_module(progress, code) if code else None  # (None: the tracker doesn't name the plan's modules)
        if any(module in (None, m) for m, _ in self.moved):
            return True
        tried = [i for i in progress.get("review", []) if any(t.get("session") == self.session_id for t in i.get("tries", []))]
        return any(not code or store.find_topic(progress, module, i.get("topic", "")) for i in tried)

    def _after_the_last(self) -> str:
        """What is left to do when nothing of the day's plan is."""
        owed = [i["id"] for i in memory.due(store.load_progress(self.subject_id), session_id=self.session_id)
                if not any(t.get("session") == self.session_id for t in i.get("tries", []))]
        if owed:
            return (f"Tell them so. Still to bring back today: {', '.join(owed[:memory.SHOWN])}. Go on with those, unless they "
                    "want to stop.")
        if self.minutes_elapsed() < YOUNG:
            return ("Tell them so, and ask whether they want to leave it there or use the time for something: a fresh problem "
                    "on their weakest topic, say.")
        return ("Close the day with them, unless they want to go on: first ask, without the board, what they would keep from it. "
                "Then record what isn't recorded yet, save the session and say goodbye.")

    def _undo_plan_task(self, task_id: str) -> ToolResult:
        before = plan._find(plan.current(self.subject_id), task_id)
        pl = today.take_back(self.subject_id, task_id, any_day=True)
        t = plan._find(pl, task_id)
        if t == before:
            return ToolResult(f"Nothing was recorded for {t['title']}, so there is nothing to take back.")
        if t["title"] in self.ticked:
            self.ticked.remove(t["title"])
        return ToolResult(f"Taken back. {t['title']} is on the plan again, with {_fmt(plan.remaining(t))} to do. "
                          f"{_pace_text(plan.summary(pl, days=0))}", events=[{"type": "plan"}],
                          log=[{"plan_undone": t["id"]}])

    def _get_plan(self, a: _GetPlanIn) -> ToolResult:
        pl = plan.current(self.subject_id)
        if not pl:
            return ToolResult("There is no study plan for this subject yet.")
        sm = plan.summary(pl, days=max(1, min(a.days, 14)))
        parts = [f"{plan.due_text(sm)} {_pace_text(sm)} {sm['progress']['pct']}% of the planned work is done."]
        if sm["days_left"] > 0:
            parts += [plan.day_text(pl, dv) for dv in (sm["today"], *sm["upcoming"])]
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
            lines.append(plan.pace_text(sm))
        days_off = plan.holidays(first, last)
        if days_off and first != last:
            named = ", ".join(f"{_when(d.isoformat())} ({n})" for d, n in days_off)
            lines.append(f"In that run: {named}. If the learner hasn't said how they'll study on those days, ask, "
                         "and set them on their own.")
        return ToolResult("\n".join(lines), events=[{"type": "plan"}])

    def _save_idea(self, a: _IdeaIn) -> ToolResult:
        idea_id = (a.id or "").strip()
        old = next((i for i in store.load_ideas(self.subject_id) if i["id"] == idea_id), None) if idea_id else None
        if old and a.idea.strip() and a.idea.strip() != old["idea"] and idea_id not in self.ideas_read \
                and len(old["idea"]) > store.IDEA_SHOWN:
            # Only the start of it is in the tutor's instructions: rewritten from that, the rest would be lost.
            self.ideas_read.add(idea_id)
            return ToolResult(f"Not changed yet: you have only seen the start of {idea_id}. This is all of it:\n"
                              f"{old['idea']}\nSend its new text again, with whatever of this still belongs there. (To add "
                              "their words, quotes is enough.)", is_error=True)
        said = self.said()
        quotes = [a.spark.strip()] if a.spark.strip() else []  # (from a session from before `quotes`: taken as given)
        not_theirs = []
        for q in a.quotes:
            if q.strip():
                (quotes if was_said(q, said) else not_theirs).append(q.strip())
        draft = a.draft.strip()
        if draft and not was_said(draft, said):
            not_theirs.append(draft)
            draft = ""
        idea, created = store.save_idea(self.subject_id, a.title, a.idea, a.form, a.sources, quotes, draft, self.session_id,
                                        idea_id or None)
        self.ideas_read.add(idea["id"])
        if idea["id"] not in self.ideas_touched:
            self.ideas_touched.append(idea["id"])
        event = {"type": "idea", "id": idea["id"], "title": idea["title"], "created": created}
        text = f"{'Saved as' if created else 'Updated'} {idea['id']}: {idea['title']}. Add to it later with this id."
        if not_theirs:
            text += (" Left out, because nothing they said in this session is close to it: "
                     + "; ".join(f'"{q[:120]}"' for q in not_theirs) + ". Quotes and draft lines are their words, as they came through.")
        return ToolResult(text, events=[event], log=[{"idea": idea}])

    def _read_idea(self, a: _ReadIdeaIn) -> ToolResult:
        idea = next((i for i in store.load_ideas(self.subject_id) if i["id"] == a.id.strip()), None)
        if idea is None:
            raise ValueError(f"No idea {a.id!r} in the notebook.")
        self.ideas_read.add(idea["id"])
        lines = [f"{idea['id']}: {idea['title']}" + (f" ({idea['form']})" if idea.get("form") else ""), idea["idea"]]
        if idea.get("sources"):
            lines.append("From: " + ", ".join(idea["sources"]))
        lines += ["Their words:"] + [f"- {q['text']}" for q in idea["quotes"]] if idea["quotes"] else []
        lines += ["The draft so far:", idea["draft"]] if idea.get("draft") else ["Nothing of it is written yet."]
        return ToolResult("\n".join(lines))

    def _save_session_summary(self, a: _SummaryIn) -> ToolResult:
        theirs = in_their_words(a.takeaway, self.said())
        store.save_left_off(self.subject_id, a.next_start, a.weak_spots, a.open_items and a.open_items[:8], self.session_id,
                            a.read_up_to, as_of=self.last_active(), takeaway=a.takeaway if theirs else "")
        store.add_log(self.subject_id, self.session_id, a.modules, a.summary, self.minutes_elapsed())
        self.summary_saved = True
        left_out = "" if theirs or not a.takeaway.strip() else " The takeaway was left out: they said nothing close to it."
        return ToolResult(f"Session summary saved.{left_out}", events=[{"type": "progress"}])
