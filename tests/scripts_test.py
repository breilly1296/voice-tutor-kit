"""The scripts around the app: which files are sent to the hosted app, what run.ps1 installs and when, how deploy.ps1 sees
that somebody is studying, and that the code can be read by the oldest Python it is said to run on. run.ps1 is run in a temporary folder with stand-ins for pip and the app; deploy.ps1 is
never run, only read.

    .venv\\Scripts\\python tests\\scripts_test.py
"""

import os
import re
import shutil
import subprocess
import sys
import tempfile
import tokenize
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_shipped():
    rules = {name: [line for line in (ROOT / name).read_text("utf-8").splitlines() if line and not line.startswith("#")]
             for name in (".gcloudignore", ".dockerignore")}
    assert rules[".gcloudignore"] == rules[".dockerignore"]
    docker = (ROOT / "Dockerfile").read_text("utf-8")
    for folder in ("tutor", "web"):
        assert f"!{folder}/**" in rules[".gcloudignore"] and f"\nCOPY {folder} ./{folder}\n" in docker, folder
    # Else a server that has been asleep compiles the whole app again before it answers.
    assert "\nRUN python -m compileall -q tutor\n" in docker.partition("\nCOPY tutor ./tutor\n")[2]
    if not shutil.which("git"):
        print("--  no git here, which is what reads the rules for uploading: not checked further")
        return
    # Every file of the app and the page, in whatever folder, and nothing else: no keys, data or tests.
    here = Path(tempfile.mkdtemp())
    app = [p.relative_to(ROOT).as_posix() for folder in ("tutor", "web") for p in (ROOT / folder).rglob("*")
           if p.is_file() and "__pycache__" not in p.parts]
    assert any(n.startswith("web/js/") for n in app) and any(n.startswith("web/css/") for n in app)
    others = [".env", "data/subjects/x/subject.json", "tests/run_all.py", "README.md", "run.ps1", ".venv/web/x.js", "x.pdf",
              "tutor/__pycache__/store.pyc", "tutor/old.pyc", "web/js/__pycache__/x.pyc"]
    for name in [*app, *others, "Dockerfile", "requirements.txt"]:
        (here / name).parent.mkdir(parents=True, exist_ok=True)
        (here / name).touch()
    subprocess.run(["git", "init", "-q", str(here)], check=True)
    sent = subprocess.run(["git", "-C", str(here), "ls-files", "--others", "-z", f"--exclude-from={ROOT / '.gcloudignore'}"],
                          check=True, capture_output=True, text=True, encoding="utf-8").stdout.split("\0")
    assert sorted(filter(None, sent)) == sorted([*app, "Dockerfile", "requirements.txt"])
    print(f"ok  the hosted app gets all {len(app)} files of the app and the page, and no keys, data or tests")


def test_old_python():
    """Python 3.11 can't read an f-string that has its own quotes or a backslash within its braces, or a line break in them if
    the string is on one line. (An older one than 3.12 needs no check here: it doesn't get this far.)"""
    files = [*(ROOT / "tutor").glob("*.py"), *(ROOT / "tests").glob("*.py")]
    for path in files:
        within = []  # of each f-string that has begun: its quotes, and how many braces are open in it
        with path.open("rb") as f:
            for t in tokenize.tokenize(f.readline):
                kind = tokenize.tok_name[t.type]
                if kind == "FSTRING_END":
                    within.pop()
                    continue
                for quotes, braces in within:
                    assert not braces or not (quotes in t.string or "\\" in t.string or kind == "COMMENT" or (
                        kind == "NL" and len(quotes) == 1)), f"{path.name}, line {t.start[0]}: only Python 3.12 can read this f-string"
                if kind == "FSTRING_START":
                    within.append([t.string.lstrip("rRfF"), 0])
                elif within and kind == "OP" and t.string in "{}":
                    within[-1][1] += 1 if t.string == "{" else -1
    print(f"ok  Python 3.11 can read all {len(files)} files of the app and its tests")


def powershell(script: str, cwd: Path, **env) -> tuple[int, str]:
    # Where PowerShell 7 runs the tests, this older one would look for its own commands among those of 7, and not find them.
    kept = {name: value for name, value in os.environ.items() if name.upper() != "PSMODULEPATH"}
    done = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script], cwd=cwd,
                          env={**kept, **env}, capture_output=True, text=True, errors="replace", timeout=120)
    return done.returncode, re.sub(r"\s+", " ", done.stdout + done.stderr)


def test_deploy():
    code, said = powershell(f"""
        $problems = $null
        $script = [Management.Automation.Language.Parser]::ParseFile('{ROOT / "deploy.ps1"}', [ref]$null, [ref]$problems)
        if ($problems) {{ throw $problems }}
        $function = $script.Find({{ $args[0] -is [Management.Automation.Language.FunctionDefinitionAst] }}, $true)
        Invoke-Expression $function.Extent.Text
        $now = [DateTimeOffset]::Parse('2026-12-23T10:05:30-05:00')
        $listing = '     51200  2026-12-23T15:02:10Z  gs://x-data/subjects/bookkeeping-basics/sessions/20261223-1.jsonl',
                   '      1200  2026-12-23T15:05:31Z  gs://x-data/subjects/letters/sessions/20261223-2.jsonl',
                   '      9000  2026-12-23T14:40:00Z  gs://x-data/subjects/rentals/sessions/20261223-3.jsonl',
                   '      9000  2026-12-22T15:04:00Z  gs://x-data/subjects/rentals/sessions/20261222-3.jsonl',
                   'TOTAL: 4 objects, 70400 bytes (68.75kiB)'
        (Get-RecentSession $listing $now) -join '; '
        "none: $(@(Get-RecentSession $null $now).Count)"
    """, ROOT)
    assert code == 0 and said.strip() == "bookkeeping-basics, 3 min ago; letters, 0 min ago none: 0", said
    text = (ROOT / "deploy.ps1").read_text("utf-8")
    order = [text.index(part) for part in ("run_all.py", "gcloud storage ls", "Read-Host", "& gcloud @gcloudArgs")]
    assert order == sorted(order), order
    # The day planner's link comes after the website, from the same build, and can't be opened by just anybody or write.
    link = text.partition("$linkArgs = @(")[2]
    assert text.index("& gcloud @gcloudArgs") < text.index("$linkArgs = @(") < text.index("& gcloud @linkArgs")
    for part in ('"--image", $image', "--args=-m,tutor.link", "tutor-link@$Project", '"--no-allow-unauthenticated"', "readonly=true"):
        assert part in link, part
    assert (ROOT / "tutor" / "link.py").exists() and "--source" not in link and "secret" not in link
    print("ok  deploy.ps1 has no mistakes in its syntax, and sees which sessions were used a moment ago")


def test_run():
    here = Path(tempfile.mkdtemp()) / "an app"
    (here / "tutor").mkdir(parents=True)
    shutil.copy(ROOT / "run.ps1", here)
    (here / "tutor" / "config.py").write_text("PORT = 9\n")  # nothing answers there, so no browser is opened
    (here / "tutor" / "server.py").write_text("print('The app has started.')\n")
    needs = here / "requirements.txt"
    needs.write_text("something==1.0\n")
    made = here.parent / "made"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(made)], check=True)
    pip = made / "Lib" / "site-packages" / "pip"
    pip.mkdir()
    (pip / "__init__.py").touch()
    (pip / "__main__.py").write_text("import pathlib, sys\nhere = pathlib.Path('.')\n"
                                     "print('pip', *sys.argv[1:])\nsys.exit(int((here / 'pip.code').read_text()))\n")
    (here.parent / "python.cmd").write_text('@xcopy /e /i /q "%~dp0made" .venv >nul\n')
    note = here / ".venv" / "installed.txt"

    def run(pip_code: int, starts: bool = True, installs: bool = True,
            path: str = f"{here.parent};{os.environ['PATH']}") -> str:
        (here / "pip.code").write_text(str(pip_code))
        code, said = powershell("& '.\\run.ps1'", here, PATH=path)
        assert ("The app has started." in said) == starts and ("pip install" in said) == installs, said
        assert (code == 0) == starts, (code, said)
        return said

    windows = os.environ["SystemRoot"] + "\\System32"
    said = run(0, starts=False, installs=False, path=f"{windows};{windows}\\WindowsPowerShell\\v1.0")
    assert "Python isn't installed" in said and not (here / ".venv").exists(), said
    said = run(1, starts=False)
    assert "couldn't be installed" in said and not note.exists(), said
    said = run(0)  # the first install was cut short: it is done again
    assert "-r requirements.txt" in said and note.exists(), said
    run(0, installs=False)
    print("ok  run.ps1 installs what the app needs the first time, and again if that was cut short")
    was = note.read_text()
    needs.write_text("something==2.0\n")
    assert "WARNING" in run(1) and note.read_text() == was
    run(0)
    assert note.read_text() != was
    print("ok  and when requirements.txt has changed; without a connection the app starts with what is there")


if __name__ == "__main__":
    test_shipped()
    test_old_python()
    if os.name == "nt":
        test_deploy()
        test_run()
    print("Script tests passed.")
