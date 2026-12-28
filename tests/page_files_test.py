"""Check what the page's own files say of each other, without a browser: scripts, styles and index.html have to agree, and
nothing else notices when they don't (one name used by two scripts stops the whole page).

    .venv\\Scripts\\python tests\\page_files_test.py
"""

import re
from collections import Counter
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "web"
PAGE = (WEB / "index.html").read_text(encoding="utf-8")
SCRIPTS = {p.name: p.read_text(encoding="utf-8") for p in sorted((WEB / "js").glob("*.js"))}
STYLES = {p.name: p.read_text(encoding="utf-8") for p in sorted((WEB / "css").glob("*.css"))}


def declared(script: str) -> list[str]:
    """The names a script gives at its top level, which all scripts of the page share."""
    names = re.findall(r"^(?:async )?function\*? (\w+)|^class (\w+)", script, re.M)
    names = [a or b for a, b in names]
    for line in re.findall(r"^(?:const|let|var) (.+)", script, re.M):
        line = re.sub(r"\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`|//.*", '""', line)
        while (inner := re.sub(r"\([^()]*\)|(?<!^)\[[^\[\]]*\]|(?<!^)\{[^{}]*\}", "0", line)) != line:
            line = inner
        if line[0] in "{[":  # const { a, b: c } = ...
            names += re.findall(r"(\w+)\s*(?=[,}\]=])", line.partition("=")[0] + "=")
        else:
            names += re.findall(r"(?:^|, *)([A-Za-z_$][\w$]*) *(?==[^=>]|,|;)", line)
    return names


def same(what: str, wrong) -> None:
    assert not wrong, f"{what}: {sorted(wrong)}"


# index.html and the files beside it.
loaded = re.findall(r'<script src="/static/js/([\w.-]+)"', PAGE)
same("in js/ but not on the page, or the other way round", set(loaded) ^ set(SCRIPTS))
same("loaded twice", {n for n, times in Counter(loaded).items() if times > 1})
same("in css/ but not on the page, or the other way round", set(re.findall(r'href="/static/css/([\w.-]+)"', PAGE)) ^ set(STYLES))

# The scripts share one scope. A name given twice as const or let stops the page; as a function, the later one wins.
assert declared("const a = 1, b = (x, c) => [x, c], d = { e: 1, f: 2 };\nlet g, h = 0;\nfunction i() {}\n"
                "const { j, k: l } = m;\nasync function n(o) {}\n  const p = 1;\n") == ["i", "n", "a", "b", "d", "g", "h", "j", "l"]
given = [(name, file) for file, script in SCRIPTS.items() for name in declared(script)]
assert len(given) > 300, len(given)
uses = Counter(re.findall(r"[\w$]+", re.sub(r"(?<!:)//.*", "", "\n".join(SCRIPTS.values()))))
same("given, and used by nothing", {f"{name} ({file})" for name, file in given if uses[name] == 1})
same("used by two scripts", {f"{n} ({', '.join(f for x, f in given if x == n)})" for n, t in Counter(n for n, _ in given).items() if t > 1})

# What the scripts look for by its id is on the page, or made by a script.
ids = re.findall(r'\sid="([^"]+)"', PAGE)
same("an id given twice", {i for i, times in Counter(ids).items() if times > 1})
everything = "\n".join(SCRIPTS.values())
made = set(re.findall(r"\bid(?::| =|=\\?) ?[\"'`]([\w-]+)[\"'`]", everything))
sought = {(i, file) for file, script in SCRIPTS.items() for i in re.findall(r"\$\([\"'`]#([\w-]+)[\"'`)\s:.\[]", script)}
assert len(sought) > 150, len(sought)
same("looked for by a script, but not there", {f"#{i} ({file})" for i, file in sought if i not in ids and i not in made})
for told in ("aria-labelledby", "aria-describedby", "aria-controls", "for"):
    said = {i for value in re.findall(rf'\s{told}="([^"]+)"', PAGE) for i in value.split()}
    same(f"{told} names something that isn't there", said - set(ids) - made)

# Colours and sizes with a name. (The server sets some too, for the drawings on the whiteboard: how long a bar is, say. Some
# are put together there: "--{board}w" is --w, and --far-w for a wide board.)
styles = "\n".join(STYLES.values())
server = "\n".join(p.read_text(encoding="utf-8") for p in (WEB.parent / "tutor").glob("*.py"))
named = set(re.findall(r"(--[\w-]+)\s*:", styles + PAGE + server)) | set(re.findall(r"[\"'`](--[\w-]+)", everything))
endings = set(re.findall(r"--\{\w+\}(\w*):", server))
used = set(re.findall(r"var\((--[\w-]+)\)", styles + PAGE + everything))
same("used in a style but never set", {u for u in used - named if u[2:].removeprefix("far-") not in endings | {"wide", "half", "phone"}})
same("named in base.css, but used nowhere", set(re.findall(r"(--[\w-]+)\s*:", STYLES["base.css"])) - used)

print("All page file checks passed.")
