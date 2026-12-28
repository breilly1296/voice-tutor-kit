"""Tells a day planner that what it reads of this app (link.py) has changed. Off unless TUTOR_NOTIFY_URL is set.

The notice is empty: the planner reads the link again when it gets one, so one that is lost or comes twice does no harm. It
is signed by Google as the account the app runs as, so it can only be sent from Google Cloud.

Every save of a file the answer is made from is heard of (store.on_saved). A while after the first, with whatever came in
between, the answer is worked out again, and if it is the one the planner was told of last, nothing is sent: a step that is
only being timed, or a page that was looked at, is no news. All of that is in a thread of its own, so nobody waits for it.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

import httpx2

from . import config, link, store
from .log import log

WAIT_S = 10                # several changes within this time are one notice
AGAIN_S = (10, 60, 300)    # when it didn't get through, it is tried again after each of these
PATIENCE_S = 60            # the planner reads the link before it answers
MADE_FROM = ("subject.json", "progress.json", "plan.json", "course.json")
GOOGLE = "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/identity"


class Refused(Exception):
    """The planner doesn't take notices from this app: asking again wouldn't change that."""


def send(url: str) -> None:
    """One notice. Raises if it didn't get through."""
    to = urlsplit(url)
    with httpx2.Client(timeout=PATIENCE_S) as web:
        token = web.get(GOOGLE, params={"audience": f"{to.scheme}://{to.netloc}", "format": "full"},
                        headers={"Metadata-Flavor": "Google"}, timeout=10)
        token.raise_for_status()
        said = web.post(url, json={}, headers={"Authorization": f"Bearer {token.text.strip()}"})
    if said.status_code in (401, 403, 404):
        raise Refused(f"it answered {said.status_code}")
    said.raise_for_status()


class Notices:
    def __init__(self, subject_id: str, tell: Callable[[], None], wait: float = WAIT_S, again: tuple[float, ...] = AGAIN_S):
        self.subject_id, self.tell, self.wait, self.again = subject_id, tell, wait, again
        self.told: dict | None = None  # the answer as it was when the planner was last told
        self._changed, self._over = threading.Event(), threading.Event()
        self._thread = threading.Thread(target=self._run, name="notices", daemon=True)

    def start(self) -> None:
        store.on_saved.append(self.saved)
        self._thread.start()

    def stop(self) -> None:
        if self.saved in store.on_saved:
            store.on_saved.remove(self.saved)
        self._over.set()
        self._changed.set()

    def saved(self, path: Path) -> None:
        if path.name in MADE_FROM and path.parent == store.subjects_root() / self.subject_id:
            self._changed.set()

    def _run(self) -> None:
        while self._changed.wait() and not self._over.wait(self.wait):
            self._changed.clear()  # (before it is read: what is saved from here on is another change)
            try:
                self._news()
            except Exception as e:  # noqa: BLE001 - whatever it is, the next change is told of again
                log.exception(f"A change could not be told ({type(e).__name__})")

    def _news(self) -> None:
        now = link.study(self.subject_id)
        if now == self.told:
            return
        for pause in (*self.again, None):
            try:
                self.tell()
            except Refused as e:
                log.warning(f"The planner refused a notice: {e}")
                return
            except Exception as e:  # noqa: BLE001 - no connection, no token, or an answer that says so
                if pause is None:
                    log.warning(f"The planner could not be told of a change ({type(e).__name__}). It reads it the next time it asks.")
                elif self._changed.wait(pause):
                    return  # something else changed meanwhile, or the app stops: that is told instead
            else:
                self.told = now
                log.info("The planner was told of a change")
                return


def start() -> Notices | None:
    """Tell the planner of changes from now on, if there is one."""
    if not (config.NOTIFY_URL and config.LINK_SUBJECT):
        return None
    url = config.NOTIFY_URL
    notices = Notices(config.LINK_SUBJECT, lambda: send(url))
    notices.start()
    return notices
