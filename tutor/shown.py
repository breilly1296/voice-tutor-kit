"""What stands on the whiteboard, followed from one show_on_board call to the next.

A call puts up a new board ("replace"), adds below the last one ("append": its boxes are numbered on from those above), or
changes something in it ("change": the tutor sends only what is different). For the last two one has to know what the tutor
wrote before. It is always worked out from the calls themselves, in their order, so a call that is running, a page that was
reloaded and a session looked back at show the same boards.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import cached_property

from . import board


@dataclass(frozen=True)
class Board:
    """The board on show: its title, and what the tutor wrote on it, every part of it as one."""

    title: str = ""
    content: str = ""

    @cached_property
    def _drawn(self) -> board.Drawn:
        return board.draw(self.content)

    @property
    def boxes(self) -> int:
        """How many boxes to fill in it has."""
        return len(self._drawn.boxes)


@dataclass
class Put:
    """What came of a call."""

    now: Board                                          # the board on show after it
    event: dict | None = None                           # for the page; None: nothing has changed
    problems: list[str] = field(default_factory=list)   # what couldn't be drawn, found or changed, in words for the tutor
    failed: bool = False                                # something the tutor meant to show isn't there
    quoted: list[board.Quoted] = field(default_factory=list)  # the texts it quotes
    remarks: list[str] = field(default_factory=list)    # what else the tutor should see to, in whole sentences


def _text(value) -> str:
    return value if isinstance(value, str) else ""


def after(now: Board, call: dict) -> Board:
    """The board on show after a call with this input, without drawing it."""
    title, content, mode = board.title(call.get("title")), _text(call.get("content")), call.get("mode")
    if mode == "change":
        return Board(title or now.title, board.change(now.content, call.get("changes") or [])[0]) if now.content else now
    if mode == "append" and now.content:
        return Board(now.title or title, board.append(now.content, content))
    return Board(title, content)


def put(now: Board, call: dict, call_id: str = "") -> Put:
    """Carry out a call: what the page is to show, and what to tell the tutor."""
    title, mode, new = board.title(call.get("title")), call.get("mode"), after(now, call)
    if mode == "change":
        if not now.content:
            return Put(now, None, ["there is none to change yet; write one, with mode replace"], True)
        missing = board.change(now.content, call.get("changes") or [])[1]
        if new.content == now.content:
            return Put(now, None, missing or ["it says that already"], bool(missing))
        drawn = board.draw(new.content, was=now.content)
        problems, failed = missing + drawn.problems, drawn.failed or bool(missing)
    else:
        mode = "append" if mode == "append" and now.content else "replace"
        if mode == "append":
            title = "" if now.title else title
        drawn = board.draw(_text(call.get("content")), first_box=now.boxes + 1 if mode == "append" else 1,
                           was=now.content if mode == "replace" else "")  # (written out again: what is new lights up)
        problems, failed = drawn.problems, drawn.failed
    return Put(new, {"type": "board", "id": call_id, "title": title, "html": drawn.html, "mode": mode, "boxes": drawn.boxes},
               problems, failed, drawn.quoted, _remarks(now, new, mode, drawn))


CROWDED = 90  # words on a board: more than that can't be taken in beside a voice


def _remarks(now: Board, new: Board, mode: str, drawn: board.Drawn) -> list[str]:
    """What is wrong with a board that is drawn as it should be. A rule beside a question gives the answer away; but not one
    that stood there before the question came, nor one that is added (mode change) once something has been answered. A crowded
    board is said to be one when it becomes that, and again when it has grown by as much, not at every change to it."""
    out = []
    if rule := next((kind for kind, text in drawn.beside if text not in now.content), "") if mode != "change" else "":
        out.append(f"A {rule} box stands beside an open question: take it off, unless you mean them to use it. If they have "
                   "answered already, they had it in view.")
    before, lines = {*now.content.split("\n")}, {*new.content.split("\n")}
    goes_on = mode != "replace" or 2 * len(before & lines) > len(lines)  # (the same board, written out again with a change)
    was, words = now._drawn.words if goes_on else 0, drawn.words + (now._drawn.words if mode == "append" else 0)
    if words // CROWDED > was // CROWDED:
        out.append(f"The board has about {round(words, -1)} words, too many beside your voice. Unless they are the problem's own "
                   "text, split it: keep what this step needs, and the rest for a board of its own.")
    return out


def calls_in(blocks: list, tool: str) -> list[tuple[str, dict]]:
    """The calls of the board's tool in a reply: (the call's id, its input)."""
    return [(b.get("id", ""), b["input"]) for b in blocks
            if b.get("type") == "tool_use" and b.get("name") == tool and isinstance(b.get("input"), dict)]
