"""Make a throwaway data folder for trying the app without touching your own data:
one subject with the made-up course from tests/fixtures, a few tracker topics, a page of notes and a study plan.

    .venv\\Scripts\\python tests\\make_test_data.py C:\\some\\empty\\folder

Then start the app on it (see the end of what this prints).
"""

import os
import shutil
import sys
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def make(folder: Path) -> tuple[str, dict]:
    """Fill the data folder the app is set to use. Returns the subject's id and its plan."""
    from tutor import plan, store
    from tutor.ingest import ingest_file

    sid = store.create_subject("Bookkeeping Basics", "A made-up course for trying the app.")["id"]
    shutil.copy(ROOT / "tests" / "fixtures" / "course.json", plan.course_path(sid))
    store.import_topics(sid, [
        {"section": "A1", "module": "A1-M1 Debits and credits", "topic": "Normal balances"},
        {"section": "A1", "module": "A1-M1 Debits and credits", "topic": "Recording a sale on account"},
        {"section": "A1", "module": "A1-M2 Adjusting entries", "topic": "Accrued expenses"},
        {"section": "A2", "module": "A2-M1 Bad debts", "topic": "Allowance method"},
    ])
    notes = folder / "notes.md"
    notes.write_text("# Debits and credits\n\nAssets and expenses rise with a debit; liabilities, equity and revenue "
                     "rise with a credit.\n\nProblem 1: Northwind Repairs bills a customer $900 for work done on account.\n",
                     encoding="utf-8")
    ingest_file(sid, notes)
    notes.unlink()
    exam = plan.study_date() + timedelta(days=45)
    return sid, plan.build(sid, exam.isoformat(), 120, 240)


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    folder = Path(sys.argv[1]).resolve()
    if folder.exists() and any(folder.iterdir()):
        sys.exit(f"{folder} isn't empty. Give a new or empty folder, so nothing of yours is mixed in.")
    folder.mkdir(parents=True, exist_ok=True)
    os.environ["TUTOR_DATA_DIR"] = str(folder)
    os.environ.setdefault("ANTHROPIC_API_KEY", "test-key-not-used")
    sys.path.insert(0, str(ROOT))
    sid, built = make(folder)
    print(f"Made {folder}\n  subject {sid}: {len(built['tasks'])} plan items, exam on {built['exam_date']}\n")
    print("To run the app on it (PowerShell), with the stand-in for Claude from tests\\fake_claude.py:")
    print("  .venv\\Scripts\\python tests\\fake_claude.py 8798 http://127.0.0.1:8766")
    print(f'  $env:TUTOR_DATA_DIR = "{folder}"; $env:TUTOR_PORT = "8766"; $env:ANTHROPIC_API_KEY = "fake"; '
          '$env:ANTHROPIC_BASE_URL = "http://127.0.0.1:8798"; $env:ELEVENLABS_API_KEY = " "; '
          '.venv\\Scripts\\python -m tutor.server')


if __name__ == "__main__":
    main()
