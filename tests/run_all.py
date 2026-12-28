"""Run the offline tests, several at a time, and say which passed.

    .venv\\Scripts\\python tests\\run_all.py              all of them
    .venv\\Scripts\\python tests\\run_all.py plan today   only these (names without _test.py)
    .venv\\Scripts\\python tests\\run_all.py --at-once 1  one after another, on a computer that is short of memory

Each test is a plain program that stops with an error when a check fails, so nothing needs installing beyond
the app's own requirements. None of them calls Claude or ElevenLabs, and none reads the data folder: each
works in a temporary folder, with made-up keys, and any stand-in for the Claude API gets a free port of its own.
Those folders are in one that is taken away at the end.

The exit code is 0 only if every test passed, so this can gate a deploy (deploy.ps1 runs it first).
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent
TIMEOUT_S = 300
AT_ONCE = max(1, min(6, (os.cpu_count() or 2) // 2))

# What every test starts from: no real keys, and none of the settings a .env file in the project might hold
# (the app reads that file unless a setting is already given; an empty one means "the default"). A test that
# needs something else sets it itself.
CLEAN = {
    "ANTHROPIC_API_KEY": "test-key-not-used", "ANTHROPIC_BASE_URL": "http://127.0.0.1:9", "ANTHROPIC_WORKSPACE_ID": " ",
    "ELEVENLABS_API_KEY": " ", "ELEVENLABS_VOICE": " ", "TUTOR_MODEL": "", "TUTOR_READER_MODEL": "", "TUTOR_EFFORT": "", "TUTOR_SPEED": "", "TUTOR_MAX_TOKENS": "",
    "TUTOR_FALLBACKS": "", "TUTOR_COMPACTION": "", "TUTOR_EARLIER_THINKING": "", "TUTOR_CACHE_TTL": "", "TUTOR_FILES_API": "", "TUTOR_HOST": "",
    "TUTOR_PORT": "", "PORT": "", "TUTOR_DAY_START_HOUR": "", "TUTOR_IDLE_CLOSE_HOURS": "", "TUTOR_ALLOWED_HOSTS": "",
    "TUTOR_OPEN_NETWORK": "", "TUTOR_LINK_SUBJECT": "", "TUTOR_SITE": "", "TUTOR_NOTIFY_URL": "", "K_SERVICE": "",
    "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8",
}


def run(script: Path, env: dict) -> tuple[str, str, float]:
    """Run one test: what went wrong ("" when it passed), what it printed, and how long it took."""
    t0 = time.time()
    try:
        done = subprocess.run([sys.executable, str(script)], cwd=ROOT, env=env, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=TIMEOUT_S)
        why, output = f"exit code {done.returncode}" if done.returncode else "", done.stdout + done.stderr
    except subprocess.TimeoutExpired as e:
        why = f"still running after {TIMEOUT_S} seconds"
        output = "".join(x if isinstance(x, str) else x.decode("utf-8", "replace") for x in (e.stdout, e.stderr) if x)
    return why, output.strip(), time.time() - t0


def main(argv: list[str]) -> int:
    at_once = AT_ONCE
    if "--at-once" in argv:
        i = argv.index("--at-once")
        at_once = max(1, int(argv[i + 1]))
        argv = argv[:i] + argv[i + 2:]
    scripts = sorted(TESTS.glob("*_test.py"))
    if argv:
        wanted = {a.removesuffix(".py").removesuffix("_test") for a in argv}
        unknown = wanted - {s.stem.removesuffix("_test") for s in scripts}
        if unknown:
            print(f"No such test: {', '.join(sorted(unknown))}. There are: "
                  f"{', '.join(s.stem.removesuffix('_test') for s in scripts)}.", file=sys.stderr)
            return 2
        scripts = [s for s in scripts if s.stem.removesuffix("_test") in wanted]
    env = {**os.environ, **CLEAN}
    env.pop("TUTOR_DATA_DIR", None)  # each test makes its own temporary one
    failed: list[str] = []
    skipped = 0
    started = time.time()
    with (tempfile.TemporaryDirectory(prefix="voice-tutor-tests-", ignore_cleanup_errors=True) as folder,
          ThreadPoolExecutor(at_once) as pool):
        env.update(TEMP=folder, TMP=folder, TMPDIR=folder)
        running = {pool.submit(run, script, env): script for script in scripts}
        for one in as_completed(running):
            name, (why, output, took) = running[one].stem, one.result()
            left_out = not why and "\nskipped" in f"\n{output.lower()}"  # (it has said why: there is no browser, say)
            skipped += left_out
            print(f"{'FAIL' if why else 'skip' if left_out else 'ok  '}  {name:<16} {took:5.1f}s", flush=True)
            if why:
                failed.append(name)
                print(f"      {why}; the end of its output:")
                for line in output.splitlines()[-25:]:
                    print(f"      | {line}")
    total = f"{len(scripts)} test{'s' if len(scripts) != 1 else ''} in {time.time() - started:.0f}s"
    if failed:
        print(f"\n{len(failed)} of {total} FAILED: {', '.join(sorted(failed))}")
        return 1
    print(f"\nAll {total} passed." if not skipped else f"\nNone of {total} failed, but {skipped} "
          f"{'was' if skipped == 1 else 'were'} skipped: there is no Chrome or Edge here to open the page in.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
