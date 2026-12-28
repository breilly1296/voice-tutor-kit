"""The server's log.

Run locally, each event is one readable line in the terminal. On Cloud Run each event is one JSON object, so
an error and its traceback arrive as a single log entry with a severity (a plain traceback would be split
into one entry per line, all at the default severity, and be hard to find).

Never log what the learner said or wrote, file contents, or keys: only what happened and where.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import warnings

log = logging.getLogger("tutor")

# What these two say by themselves about the inner faults of a PDF or a workbook names no file, and can quote what is in
# it. Whoever reads the file says what is wrong with it.
logging.getLogger("pypdf").setLevel(logging.CRITICAL)
warnings.filterwarnings("ignore", category=UserWarning, module="openpyxl")


class _CloudFormatter(logging.Formatter):
    """One JSON object per event, in the form Cloud Logging reads from a container's output."""

    def format(self, record: logging.LogRecord) -> str:
        message = record.getMessage()
        if record.exc_info:
            message += "\n" + self.formatException(record.exc_info)
        return json.dumps({"severity": record.levelname, "message": message, "logger": record.name})


def setup() -> None:
    """Send the tutor's log to the terminal, and what the libraries report with it: an error in a request that nothing here
    was ready for is in the web server's own log. Called once, by the server when it starts."""
    if log.handlers:
        return
    handler = logging.StreamHandler(sys.stderr)
    if os.environ.get("K_SERVICE"):  # set by Cloud Run
        handler.setFormatter(_CloudFormatter())
    else:
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%H:%M:%S"))
    log.addHandler(handler)
    logging.getLogger().addHandler(handler)
    log.setLevel(logging.INFO)
    log.propagate = False
