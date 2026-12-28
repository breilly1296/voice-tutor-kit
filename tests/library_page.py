"""What the tests of the Materials tab have in common: what its rows say, choosing files on it, working a file's menu, and a
look at it in three sizes."""

import json
import time

from page_app import shot

VISIBLE = "(e) => e.getClientRects().length > 0 && e.textContent.trim()"
WORDS = f"""(row, parts) => [...row.querySelectorAll(parts)].filter({VISIBLE}).map((e) => e.innerText.replace(/\\s+/g, " ").trim())"""
FILES = f"[...document.querySelectorAll('#fileList > li')].map((r) => ({WORDS})(r, '.f-name, .f-what, .f-pages, .f-health, .f-added, .say, .acts > *').join(' | '))"
ADDING = f"[...document.querySelectorAll('#addingList > li')].map((r) => ({WORDS})(r, '.c-name, .say, .acts > *').join(' | '))"
NOTICES = "[...document.querySelectorAll('#notices .say')].map((e) => e.textContent)"
NAMES = "[...document.querySelectorAll('#fileList .f-name')].map((e) => e.textContent)"
FOCUS = "((e) => e.textContent.trim() || e.id)(document.activeElement)"
ROW = "[...document.querySelectorAll('#fileList > li')].find((r) => r.querySelector('.f-name').textContent === {})".format
SIZES = ((1440, 900), (960, 800), (390, 844))


def choose(page, *files: tuple[str, bytes], into: str = "#materialInput") -> None:
    """Choose files on the page, as in the browser's own window for it. files: (name, what is in it)."""
    page.js(f"""(() => {{
        const chosen = new DataTransfer(), input = document.querySelector({json.dumps(into)});
        for (const [name, bytes] of {json.dumps([(name, list(data)) for name, data in files])}) {{
          chosen.items.add(new File([new Uint8Array(bytes)], name));
        }}
        input.files = chosen.files;
        input.dispatchEvent(new Event("change", {{ bubbles: true }}));
      }})()""")


def row_of(page, name: str) -> str:
    """A selector for a file's row, wherever it is in the list by now."""
    return f"#fileList > li:nth-child({page.js(NAMES).index(name) + 1})"


def do(page, name: str, what: str) -> None:
    """Open a file's menu and press one of its choices."""
    row = row_of(page, name)
    page.click(f"{row} .f-more")
    page.click(f"{row} [data-do={what}]")


def expected(page, *failed: str) -> None:
    """The requests that were meant to be refused, and nothing else, were."""
    assert [f.split()[0] for f in page.failed] == list(failed), page.failed
    page.failed.clear()
    page.errors.clear()


def looks(page, name: str, *sizes) -> None:
    """A picture at each size, where nothing sticks out at the side or out of its button, one button at most is green, and on a
    phone everything is big enough for a finger."""
    for width, height in sizes or SIZES:
        page.size(width, height, touch=width < 500)
        page.send("Emulation.setTouchEmulationEnabled", enabled=width < 500)
        page.wait(f"matchMedia('(pointer: coarse)').matches === {str(width < 500).lower()}")  # (it takes a moment)
        page.wait("!document.querySelector('#pagePrint.turning, #pagePrint .loading')")  # the printed page beside the text is there
        shot(page, f"{name}-{width}")
        wide = page.js("[document.documentElement.scrollWidth, $('#main').scrollWidth - $('#main').clientWidth]")
        assert wide[0] <= width and wide[1] <= 0, (name, width, wide)
        out = page.js(f"""[...document.querySelectorAll('#view-materials :is(button, a.button):not(.sr-only)')].filter({VISIBLE})
            .filter((b) => b.scrollWidth > b.clientWidth + 1).map((b) => [b.textContent, b.scrollWidth, b.clientWidth])""")
        assert not out, (name, width, out)
        green = page.js(f"[...document.querySelectorAll('button.primary')].filter({VISIBLE}).map((b) => b.textContent)")
        assert len(green) <= 1, (name, width, green)
        if width < 500:
            measured = f"""[...document.querySelectorAll('#view-materials :is(button, a, input, summary)')].filter(
                (e) => e.getClientRects().length && !e.closest('.sr-only, p')).map((e) => {{
                  const r = e.getBoundingClientRect(), after = getComputedStyle(e, "::after");
                  return [e.textContent.trim() || e.id, r.width, after.position === "absolute" ? 99 : r.height]; }})
                .filter(([, w, h]) => w < 40 || h < 40)"""
            for wait in (.05, .1, .2, .4, 0):  # (nor do the styles for fingers come at once)
                if not (small := page.js(measured)):
                    break
                time.sleep(wait)
            assert not small, (name, small)
    page.size(1440, 900)
    page.send("Emulation.setTouchEmulationEnabled", enabled=False)
    page.js("new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)))")  # it has taken its new shape
