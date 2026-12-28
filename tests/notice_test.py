"""Offline checks for the notices to a day planner (tutor/notice.py): one for several changes, none when what it reads is the
same, tried again when it didn't get through, and nobody kept waiting. The planner and Google are stand-ins on this computer.

Runs on the made-up course in tests/fixtures/course.json, in a temporary folder; data/ is never read.

    .venv\\Scripts\\python tests\\notice_test.py
"""

import json
import os
import shutil
import sys
import tempfile
import threading
import time
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parent.parent
tmp = Path(tempfile.mkdtemp())
os.environ.update(TUTOR_DATA_DIR=str(tmp), TUTOR_LINK_SUBJECT="", TUTOR_NOTIFY_URL="", TUTOR_SITE="", TUTOR_IDLE_CLOSE_HOURS="0")
os.environ.setdefault("ANTHROPIC_API_KEY", "test-key-not-used")
sys.path.insert(0, str(ROOT))

from tutor import config, link, notice, store, today  # noqa: E402
from tutor import plan as P  # noqa: E402

WAIT = 0.4


def until(what, seconds: float = 20) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if what():
            return True
        time.sleep(0.02)
    return False


class Planner:
    """Takes notices, or fails them as told."""

    def __init__(self):
        self.tries, self.fails = [], []

    def tell(self):
        self.tries.append(time.monotonic())
        if self.fails:
            raise self.fails.pop(0)


def watched(sid: str, planner: Planner, again=(0.1, 0.1, 0.1)) -> notice.Notices:
    n = notice.Notices(sid, planner.tell, wait=WAIT, again=again)
    n.start()
    return n


def make(name: str) -> str:
    sid = store.create_subject(name)["id"]
    shutil.copy(ROOT / "tests" / "fixtures" / "course.json", P.course_path(sid))
    P.build(sid, (P.study_date() + timedelta(days=45)).isoformat(), 120, 240)
    return sid


def test_one_for_many(sid: str, other: str) -> None:
    planner = Planner()
    n = watched(sid, planner)
    first, second, third = [e["task"] for e in P.load_plan(sid)["schedule"][P.study_date().isoformat()]][:1] + \
        [t["id"] for t in P.load_plan(sid)["tasks"] if P.is_open(t)][1:3]
    began = time.monotonic()
    for i in (first, second, third):
        P.complete(sid, i)
    store.add_log(sid, f"{P.study_date():%Y%m%d}-180000-aaaa", [], "Done.", minutes=40)
    assert time.monotonic() - began < WAIT + 5 and until(lambda: planner.tries)
    time.sleep(WAIT * 3)
    assert len(planner.tries) == 1, "several changes, one notice"
    print("ok  several changes within the wait are one notice")

    # Looked at, timed, noted down: none of it changes what the planner reads.
    today.view(sid)
    today.time_step(sid, today.view(sid)["current"])
    store.save_progress(sid, store.load_progress(sid))
    P.save_plan(sid, P.load_plan(sid))
    store._write(store.subject_dir(sid) / "today.json", {"date": "", "session_id": ""})
    P.update_settings(other, weekday_min=60)  # and another subject is not its business
    time.sleep(WAIT * 4)
    assert len(planner.tries) == 1, "nothing it reads has changed"
    print("ok  a step that is timed, a page that is looked at and another subject are no news")

    for change in (lambda: P.update_settings(sid, weekday_min=90),
                   lambda: store.amend_log(sid, {f"{P.study_date():%Y%m%d}-180000-aaaa": {"minutes": 55}}),
                   lambda: P.undo(sid, third)):
        was = len(planner.tries)
        change()
        assert until(lambda: len(planner.tries) == was + 1), "a change that wasn't told"
    print("ok  the goal, a session that is corrected and a step taken back are told")
    n.stop()
    P.update_settings(sid, weekday_min=100)
    time.sleep(WAIT * 2)
    assert len(planner.tries) == 4 and not store.on_saved and until(lambda: not n._thread.is_alive())


def test_again(sid: str) -> None:
    planner = Planner()
    n = watched(sid, planner)
    planner.fails = [OSError("no connection")] * 2
    P.update_settings(sid, weekday_min=110)
    assert until(lambda: len(planner.tries) == 3 and n.told)
    planner.fails = [OSError("no connection")] * 9
    P.update_settings(sid, weekday_min=115)
    assert until(lambda: len(planner.tries) == 7)
    time.sleep(WAIT * 2)
    assert len(planner.tries) == 7, "once, three times more, and then no longer"
    planner.fails = []
    store.save_progress(sid, store.load_progress(sid))  # nothing new in it, but the last change was never told
    assert until(lambda: len(planner.tries) == 8)
    planner.fails = [notice.Refused("it answered 403")]
    P.update_settings(sid, weekday_min=120)
    assert until(lambda: len(planner.tries) == 9)
    time.sleep(WAIT * 2)
    assert len(planner.tries) == 9, "a no is a no"
    n.stop()

    # While it waits to try again, another change takes its place, and nobody who saves waits for any of it.
    planner, n = Planner(), None
    n = watched(sid, planner, again=(60, 60, 60))
    planner.fails = [OSError("no connection")]
    P.update_settings(sid, weekday_min=125)
    assert until(lambda: len(planner.tries) == 1)
    began = time.monotonic()
    P.update_settings(sid, weekday_min=130)
    assert time.monotonic() - began < 5 and until(lambda: len(planner.tries) == 2 and n.told == link.study(sid))
    n.stop()
    # A plan that can't be read for a moment stops nothing.
    planner = Planner()
    n = watched(sid, planner)
    text = P.plan_path(sid).read_text("utf-8")
    store.write_text(P.plan_path(sid), "{ not json")
    time.sleep(WAIT * 3)
    assert not planner.tries and n._thread.is_alive()
    store.write_text(P.plan_path(sid), text)
    assert until(lambda: len(planner.tries) == 1)
    n.stop()
    print("ok  one that didn't get through is tried three times more, or told with the next change; a refusal is not")


def test_sent() -> None:
    seen, answers = [], [200, 503, 403]

    class Stand(BaseHTTPRequestHandler):
        def do_GET(self):  # Google's side: a token for whom it is asked for
            q = parse_qs(urlsplit(self.path).query)
            assert self.headers["Metadata-Flavor"] == "Google" and q["format"] == ["full"]
            self.answer(200, f"token-for-{q['audience'][0]}\n")

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            seen.append((self.path, self.headers["Authorization"], json.loads(body)))
            self.answer(answers.pop(0), "{}")

        def answer(self, code, text):
            self.send_response(code)
            self.send_header("Content-Length", str(len(text)))
            self.end_headers()
            self.wfile.write(text.encode())

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Stand)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    was, notice.GOOGLE = notice.GOOGLE, f"{base}/identity"
    try:
        notice.send(f"{base}/inner/changed")
        assert seen == [("/inner/changed", f"Bearer token-for-{base}", {})], seen
        for kind in (Exception, notice.Refused):
            try:
                notice.send(f"{base}/inner/changed")
                raise AssertionError("it was not taken")
            except kind as e:
                assert isinstance(e, notice.Refused) == (kind is notice.Refused) and not isinstance(e, AssertionError), e
    finally:
        notice.GOOGLE = was
        server.shutdown()
    print("ok  a notice says nothing but that it is one, with a token of Google's for that planner alone")


def test_off(sid: str) -> None:
    assert notice.start() is None and not store.on_saved, "without the settings nobody is told"
    from fastapi.testclient import TestClient

    from tutor.server import app
    with TestClient(app):
        assert not store.on_saved
    config.NOTIFY_URL, config.LINK_SUBJECT = "https://planner.example/inner/changed", sid
    with TestClient(app):
        assert len(store.on_saved) == 1
    assert not store.on_saved
    print("ok  off unless it is set up; the app begins and ends it")


if __name__ == "__main__":
    basics, letters = make("Bookkeeping Basics"), make("Letters")
    test_one_for_many(basics, letters)
    test_again(basics)
    test_sent()
    test_off(basics)
    print("Notice tests passed.")
