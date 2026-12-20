"""Run the offline tests, one after another, and say which passed.

    .venv\\Scripts\\python tests\\run_all.py              all of them
    .venv\\Scripts\\python tests\\run_all.py plan today   only these (names without _test.py)

Each test is a plain program that stops with an error when a check fails, so nothing needs installing beyond
the app's own requirements. None of them calls Claude or ElevenLabs, and none reads the data folder: each
works in a temporary folder, with made-up keys. They run one at a time because several start a stand-in for
the Claude API on the same local port.

The exit code is 0 only if every test passed, so this can gate a deploy (deploy.ps1 runs it first).
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent
TIMEOUT_S = 300

# What every test starts from: no real keys, and none of the settings a .env file in the project might hold
# (the app reads that file unless a setting is already given; an empty one means "the default"). A test that
# needs something else sets it itself.
CLEAN = {
    "ANTHROPIC_API_KEY": "test-key-not-used", "ANTHROPIC_BASE_URL": "http://127.0.0.1:9", "ANTHROPIC_WORKSPACE_ID": " ",
    "ELEVENLABS_API_KEY": " ", "ELEVENLABS_VOICE": " ", "TUTOR_MODEL": "", "TUTOR_READER_MODEL": "", "TUTOR_EFFORT": "", "TUTOR_SPEED": "", "TUTOR_MAX_TOKENS": "",
    "TUTOR_FALLBACKS": "", "TUTOR_COMPACTION": "", "TUTOR_EARLIER_THINKING": "", "TUTOR_CACHE_TTL": "", "TUTOR_FILES_API": "", "TUTOR_HOST": "",
    "TUTOR_PORT": "", "PORT": "", "TUTOR_DAY_START_HOUR": "", "TUTOR_IDLE_CLOSE_HOURS": "", "TUTOR_ALLOWED_HOSTS": "",
    "TUTOR_OPEN_NETWORK": "", "K_SERVICE": "",
    "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8",
}


def main(argv: list[str]) -> int:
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
    started = time.time()
    for script in scripts:
        t0 = time.time()
        try:
            run = subprocess.run([sys.executable, str(script)], cwd=ROOT, env=env, capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=TIMEOUT_S)
            ok, output = run.returncode == 0, (run.stdout + run.stderr).strip()
            why = f"exit code {run.returncode}"
        except subprocess.TimeoutExpired as e:
            ok, why = False, f"still running after {TIMEOUT_S} seconds"
            output = "".join(x if isinstance(x, str) else x.decode("utf-8", "replace") for x in (e.stdout, e.stderr) if x)
        print(f"{'ok  ' if ok else 'FAIL'}  {script.stem:<16} {time.time() - t0:5.1f}s", flush=True)
        if not ok:
            failed.append(script.stem)
            print(f"      {why}; the end of its output:")
            for line in output.splitlines()[-25:]:
                print(f"      | {line}")
    total = f"{len(scripts)} test{'s' if len(scripts) != 1 else ''} in {time.time() - started:.0f}s"
    if failed:
        print(f"\n{len(failed)} of {total} FAILED: {', '.join(failed)}")
        return 1
    print(f"\nAll {total} passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
