"""Using a tool call while Claude is still writing it.

A board takes several seconds to write, and until now they were silent ones: the tutor wrote the board first and
spoke afterwards, in a second request. Now its words travel inside the call, in a `say` field that comes before
everything else. They are spoken as they arrive, the board is drawn line by line behind them, and the turn ends
with the call.

(The words can't simply be written before the call instead. On the current models, anything longer than a
sentence or two in front of a tool call comes back as a thinking block with its text left out: the learner would
hear nothing, and the tutor would think it had spoken.)
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass

from jiter import from_json

from . import board, shown

SAY = "say"
BOARD_TOOL = "show_on_board"
DRAFT_EVERY = 0.2  # seconds between two drafts of a board being written: often enough to look written, not redrawn


def speaks(tool_defs: list[dict]) -> set[str]:
    """The tools that carry the tutor's words. A session saved before there were any keeps its own definitions, and
    in it the tutor speaks after its tools, as it was told to."""
    return {t.get("name", "") for t in tool_defs if SAY in ((t.get("input_schema") or {}).get("properties") or {})}


@dataclass
class Piece:
    """What one more piece of a call's input brought."""

    words: str = ""             # more of what the tutor is saying
    said: bool = False          # ...and that was the last of it: the voice needn't wait to finish the sentence
    draft: dict | None = None   # the board so far, when there is more of it to show


class LiveCall:
    """One tool call, fed the pieces of its input as they arrive."""

    def __init__(self, id: str, name: str, speaks: bool, on_show: shown.Board = shown.Board(), clock=time.monotonic):  # noqa: A002
        self.id, self.name = id, name
        self._on_show = on_show  # the board an addition goes below
        self.said = ""  # what has been handed out of `say` so far
        self._raw = ""
        self._words, self._board = speaks, speaks and name == BOARD_TOOL  # what is still to be read out of it
        self._clock = clock
        self._drafted, self._drafted_at = 0, 0.0

    def feed(self, piece: str) -> Piece:
        self._raw += piece
        if not self._words and not (self._board and self._clock() - self._drafted_at >= DRAFT_EVERY):
            return Piece()
        try:
            so_far = from_json(self._raw.encode("utf-8", "surrogatepass"), partial_mode="trailing-strings")
        except ValueError:
            return Piece()  # not something to stop for: the finished call is checked before it runs
        if not isinstance(so_far, dict):
            return Piece()
        out = Piece()
        if self._words:
            words = so_far.get(SAY)
            if isinstance(words, str) and words.startswith(self.said):
                out.words, self.said = words[len(self.said):], words
            if SAY in so_far and next(reversed(so_far)) != SAY:
                # Another field has begun, so this one is whole.
                out.said, self._words = bool(self.said), False
        if self._board:
            out.draft = self._draft(so_far)
        return out

    def board_after(self) -> shown.Board:
        """What stands on the board once this call has run: the next one in the same reply adds to that."""
        try:
            call = from_json(self._raw.encode("utf-8", "surrogatepass")) if self.name == BOARD_TOOL else None
        except ValueError:
            call = None
        return shown.after(self._on_show, call) if isinstance(call, dict) else self._on_show

    def _draft(self, so_far: dict) -> dict | None:
        content = so_far.get("content")
        if not isinstance(content, str):
            return None
        whole = content.rfind("\n") + 1  # a line still being written waits for its end
        now = self._clock()
        if whole <= self._drafted or now - self._drafted_at < DRAFT_EVERY:
            return None
        mode = "append" if so_far.get("mode") == "append" and self._on_show.content else "replace"
        html = board.draft(content[:whole], first_box=self._on_show.boxes + 1 if mode == "append" else 1)
        if not html:
            return None
        self._drafted, self._drafted_at = whole, now
        return {"type": "board_draft", "id": self.id, "title": board.title(so_far.get("title")), "html": html, "mode": mode}


def said_in(content: list) -> str:
    """Everything a reply said, in the order it was said: its text, and the words inside its tool calls."""
    parts = []
    for b in content:
        get = b.get if isinstance(b, dict) else lambda k, b=b: getattr(b, k, None)
        if get("type") == "text":
            parts.append(get("text") or "")
        elif get("type") == "tool_use" and isinstance(get("input"), dict) and isinstance(get("input").get(SAY), str):
            parts.append(get("input")[SAY])
    return join(*parts)


_POINTED = re.compile(r"\{([^{}\n]{1,160})\}")


def unpointed(text: str) -> str:
    """What was said, without the braces the tutor puts around words to point at them on the board."""
    return _POINTED.sub(r"\1", text)


def join(*parts: str) -> str:
    """Put separate stretches of speech together without running their words into each other."""
    out = ""
    for p in parts:
        if p:
            out += gap(out, p) + p
    return out


def gap(before: str, after: str, joint: str = "\n\n") -> str:
    """What goes between two stretches of speech. joint: a space, for the two halves of a sentence that broke off."""
    if not before or not after or before[-1].isspace() or after[0].isspace() or (joint == " " and after[0] in ",.;:!?)"):
        return ""
    return joint
