"""Reading files in a process of its own.

A long PDF takes minutes of processor time. On a thread of the server, every one of those would hold up the voice of a
running session (Python runs one thread at a time). A process of its own leaves the server alone, can be stopped at any
page, gives all its memory back when it ends, and if a damaged file brings it down, only that file is lost: the server
and what is being said stay up. It imports nothing but the modules that read files: no settings, no keys.

The server's side is Reader. The other side is this file run as a program (python -m tutor.extract), which takes one
request a line ({do, path, ...}, see _answer) and answers with events, one a line, the last with `end`.
"""

from __future__ import annotations

import contextlib
import json
import os
import queue
import subprocess
import sys
import threading
from pathlib import Path
from typing import Iterator

from . import kinds, pdf
from .text import DAMAGED, Unreadable

PAGE_S = 240       # a page (or a file of another kind) that takes longer than this is given up...
WAITING_S = 40     # ...and a file somebody is waiting for in the middle of a session, after this long
MAX_LOST = 5       # and after so many, so is the file
TOO_BIG = "This file needs more memory than there is here. Split it into parts and add those."
TOO_SLOW = "This file takes too long to read. Split it into parts and add those."


class Stopped(Exception):
    """The reading was stopped from outside."""


class _Died(Exception):
    """The reading process ended, or made no progress."""

    def __init__(self, slow: bool = False):
        super().__init__()
        self.reason = Unreadable("too_big", TOO_SLOW) if slow else Unreadable("damaged", DAMAGED, "the reading process ended")


class Reader:
    """The server's end: starts the process when there is something to read, and keeps it for the next file."""

    program = [sys.executable, "-m", "tutor.extract"]

    def __init__(self, patience: float | None = None):
        self.patience = patience  # in seconds, if it isn't PAGE_S
        self._process: subprocess.Popen | None = None
        self._lines: queue.Queue[bytes] = queue.Queue()
        self._stopped = False

    def read(self, path: Path, name: str) -> Iterator[dict]:
        """What kinds.read gives, and raises. A page of a PDF that brings the process down, or never comes to an end, is
        marked as damaged like any other that can't be read."""
        self._stopped = False
        first, total, lost = 1, 0, 0
        while True:
            try:
                for event in self._ask("read", path, name=name, first=first):
                    if "n" in event:
                        first = event["n"] + 1
                    elif "pages" in event:
                        if total:
                            continue  # it said so the first time
                        total = event["pages"] if event["kind"] == "pdf" else 0
                    yield event
                return
            except _Died as e:
                lost += 1
                if not total or lost > MAX_LOST:
                    raise e.reason from None
                if first <= total:
                    yield {"n": first, "text": "", "damaged": True}
                    first += 1

    def look(self, path: Path, numbers: list[int]) -> dict:
        """What pdf.look gives."""
        return self._answer("look", path, numbers=numbers)

    def unlock(self, path: Path, password: str, copy: Path) -> None:
        """What pdf.unlock does."""
        self._answer("unlock", path, password=password, copy=str(copy.absolute()))

    def count(self, path: Path, most: int) -> int:
        """What pdf.count gives."""
        return self._answer("count", path, most=most)["pages"]

    def as_csv(self, path: Path, most: int) -> str:
        """What kinds.as_csv gives."""
        return self._answer("csv", path, most=most)["text"]

    def _answer(self, do: str, path: Path, **more) -> dict:
        self._stopped = False
        try:
            return next(self._ask(do, path, **more))
        except _Died as e:
            raise e.reason from None

    def stop(self) -> None:
        """Stop what is being read, from another thread: the reading raises Stopped."""
        self._stopped = True
        if self._process:
            self._process.kill()

    def close(self) -> None:
        """End the process."""
        process, self._process = self._process, None
        if process:
            process.kill()
            process.wait()
            with contextlib.suppress(OSError):
                process.stdin.close()

    def _start(self) -> None:
        # What the process is told of the server's surroundings leaves out its keys.
        env = {k: v for k, v in os.environ.items()
               if not any(word in k.upper() for word in ("KEY", "TOKEN", "SECRET", "PASSWORD", "CREDENTIAL"))}
        self._process = process = subprocess.Popen(
            self.program, cwd=Path(__file__).parents[1], env=env,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self._lines = lines = queue.Queue()

        def listen() -> None:
            with process.stdout as said:
                for line in said:
                    lines.put(line)
            lines.put(b"")  # it has ended
        threading.Thread(target=listen, name="extract", daemon=True).start()

    def _ask(self, do: str, path: Path, **more) -> Iterator[dict]:
        """The events that answer one request."""
        if self._process is None or self._process.poll() is not None:
            self.close()
            self._start()
        over = False
        try:
            try:
                # (The process has the app's own folder for its current one, whatever this one's is.)
                self._process.stdin.write(json.dumps({"do": do, "path": str(path.absolute()), **more}).encode() + b"\n")
                self._process.stdin.flush()
            except OSError:
                raise _Died from None
            while not over:
                try:
                    line = self._lines.get(timeout=self.patience or PAGE_S)
                except queue.Empty:
                    raise _Died(slow=True) from None
                if self._stopped:
                    raise Stopped
                if not line.endswith(b"\n"):  # nothing, or a line cut short
                    raise _Died
                event = json.loads(line)
                over = "end" in event or "error" in event
                if "error" in event:
                    raise Unreadable(event["code"], event["error"], event["fault"])
                yield event
        finally:
            if not over:  # what it still had to say would be taken for the answer to the next request
                self.close()


# ---------------------------------------------------------------------------
# The process itself
# ---------------------------------------------------------------------------


def _memory_here() -> int | None:
    """How much memory a container allows everything in it together, if this is one that says."""
    for path in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        try:
            limit = int(Path(path).read_text())
        except (OSError, ValueError):
            continue
        if limit < 2**36:  # a number beyond any sense means there is no limit
            return limit
    return None


def _take_second_place() -> None:
    """Leave the processor and the memory to the server. A container that runs out of memory is ended as a whole, with
    the session that is going on in it: this process then fails first, on its own file.

    Not on Windows: there, a computer busy with something else gives a process of lower priority no time at all."""
    if os.name == "nt":
        return
    with contextlib.suppress(OSError):  # not every container allows it
        os.nice(10)
    if limit := _memory_here():
        import resource

        with contextlib.suppress(OSError, ValueError):  # (RLIMIT_AS would count memory that is only set aside as well)
            resource.setrlimit(resource.RLIMIT_DATA, (limit * 6 // 10,) * 2)


def _answer(do: str, path: str, **more) -> Iterator[dict]:
    try:
        if do == "read":
            yield from kinds.read(Path(path), **more)
        elif do == "look":
            yield {"end": True, **pdf.look(Path(path), **more)}
        elif do == "count":
            yield {"end": True, "pages": pdf.count(Path(path), **more)}
        elif do == "csv":
            yield {"end": True, "text": kinds.as_csv(Path(path), **more)}
        elif do == "unlock":
            pdf.unlock(Path(path), more["password"], Path(more["copy"]))
            yield {"end": True}
    except Unreadable as e:
        yield {"error": str(e), "code": e.code, "fault": e.fault}
    except MemoryError:
        yield {"error": TOO_BIG, "code": "too_big", "fault": ""}
    except OSError as e:
        yield {"error": "The file couldn't be opened. Add it again.", "code": "gone", "fault": type(e).__name__}


def main() -> None:
    _take_second_place()
    requests: queue.Queue[bytes] = queue.Queue()

    def listen() -> None:
        for line in sys.stdin.buffer:
            requests.put(line)
        os._exit(0)  # the server has gone, or wants no more: whatever is being read is for nobody
    threading.Thread(target=listen, daemon=True).start()
    while True:
        for event in _answer(**json.loads(requests.get())):
            sys.stdout.buffer.write(json.dumps(event).encode() + b"\n")
            sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
