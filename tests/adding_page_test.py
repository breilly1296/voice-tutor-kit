"""Adding files on the Materials tab, in a real (headless) browser: chosen, dropped or pasted, what stands in the way of each,
how far it is, and what can be done about it. Skipped, saying so, where there is no Chrome or Edge.

    .venv\\Scripts\\python tests\\adding_page_test.py [folder for screenshots]
"""

import json
import threading

from page_app import open_page, shot
from library_page import ADDING, FILES, NAMES, NOTICES, ROW, choose, do, expected, looks, row_of
from made_library import NOTES, WEEK_1, locked, put, scan
from pdf_maker import lines, make_pdf
from tutor import intake, reader


def adding(page):
    page.click('.tab[data-view="materials"]')
    page.wait(f"{NAMES}.length === 2")
    # Pieces of 1,000 bytes instead of 16 MB. The third can't be written the first time; the fourth waits for us.
    intake.PIECE_BYTES, kept, tries, go = 1000, intake.take_piece, [], threading.Event()

    def slowly(job, number, data):
        tries.append(number)
        if tries == [0, 1, 2]:
            raise OSError("the disk is busy")
        if number == 3:
            assert go.wait(30)
        return kept(job, number, data)

    intake.take_piece = slowly
    page.js("Object.assign(uploads, { whole: 1000, pauses: [400, 400] }); library.data.piece_bytes = 1000")
    long = b"\n\n".join(b"Entry %d: cash is debited, sales are credited." % n for n in range(104))
    choose(page, ("Long notes.txt", long))
    page.wait(f"{ADDING}[0]?.startsWith('Long notes.txt | The connection dropped. Trying again | Cancel')")
    page.wait(f"{ADDING}[0].startsWith('Long notes.txt | Uploading, 6')")
    assert 0.5 < page.js("$('#addingList progress').value") < 0.7
    assert page.js("!!" + ROW('"notes"')), "the list stays"
    looks(page, "uploading", (1440, 900))
    go.set()
    page.wait(f"{NAMES}.includes('Long notes') && !{ADDING}.length")
    assert tries == [0, 1, 2, 2, 3, 4], tries
    assert page.js("$('#libSaid').textContent") == "Long notes is ready: 2 pages." and page.js(NOTICES) == []
    expected(page, "500")
    # Called off on the way: nothing of it is left, here or there.
    go.clear()
    tries[:] = [9]
    choose(page, ("Longer notes.txt", long + b"\n\nThe end."))
    page.wait(f"/Uploading, [68]/.test({ADDING}[0])")  # (the fourth piece is on its way, or it has gone and waits for an answer)
    page.click("#addingList .acts button")
    page.wait(f"!{ADDING}.length")
    page.wait("api(materialsAt('/jobs')).then((d) => !d.jobs.length)")
    go.set()
    assert "Longer notes" not in page.js(NAMES)
    # Given up after a few tries: it says why, and goes on from there when asked to.
    intake.take_piece = lambda *_: (_ for _ in ()).throw(OSError("the disk is busy"))
    page.js("uploads.pauses = []")
    choose(page, ("Longer notes.txt", long + b"\n\nThe end."))
    page.wait(f"{ADDING}[0]?.endsWith('| Try again | Dismiss')")
    assert page.js("$('#addingList .work').classList.contains('bad')")
    page.js("look()")  # (the server has the pieces before, and a job for them)
    assert page.js("library.data.jobs.length") == 1 and len(page.js(ADDING)) == 1, page.js(ADDING)
    page.js("callOff(uploads.all[0])")
    assert page.js(ADDING) == [], "nor is it there again once it has been dismissed"
    page.wait("api(materialsAt('/jobs')).then((d) => !d.jobs.length)")
    choose(page, ("Longer notes.txt", long + b"\n\nThe end."))
    page.wait(f"{ADDING}[0]?.endsWith('| Try again | Dismiss')")
    intake.take_piece = kept
    page.click("#addingList .acts button")
    page.wait(f"{NAMES}.includes('Longer notes')")
    expected(page, "500", "500")
    page.js("uploads.whole = 2 ** 24")
    print("ok  a big file goes in pieces: how far it is, what got lost sent again, called off, and tried again")

    # A title may end with a full stop of its own.
    assert page.js("['Thayer Co..pdf', 'Notes.v2.MD', 'Notes', '.pdf'].map(endingOf)") == [".pdf", ".md", "", ""]

    # Many at once. What can be told of a file here is said before anything is sent.
    choose(page, ("Essay.doc", b"old"), ("Song.xyz", b"x"), ("README", b"x"), ("Empty.txt", b""), ("Week 1, again.md", WEEK_1),
           ("Week 1 notes.md", NOTES.encode()), ("Petty cash.pdf", locked("ledger")), ("Scanned handout.pdf", scan(6)),
           ("Broken.pdf", b"%PDF-1.4 nothing here"))
    page.wait("document.querySelector('#addingList input[type=password]')")
    page.wait(f"!moving() && !uploads.all.some(underWay) && {ADDING}.length === 8")
    rows, takes = page.js(ADDING), "PDF, Word, PowerPoint, Excel, EPUB, web pages, CSV, text and Markdown"
    assert rows[:5] == [
        "Essay.doc | The app can't read .doc files. In Word, save it as .docx or PDF. | Dismiss",
        f"Song.xyz | The app can't read .xyz files. It takes {takes}. | Dismiss",
        "README | This file's name doesn't end in what kind of file it is (.pdf, say). Rename it, then add it again. | Dismiss",
        "Empty.txt | This file is empty. | Dismiss",
        "Week 1, again.md | You already have this file. | Open Week 1 notes | Dismiss"], rows
    assert rows[5].startswith("Week 1 notes.md | You already have a file called Week 1 notes.md from ") and \
        rows[5].endswith(". | Replace it | Keep both | Don't add it"), rows
    assert sorted(rows[6:]) == ["Broken.pdf | This file is damaged. Try downloading it again. | Dismiss",
                                "Petty cash.pdf | This PDF needs a password. The password isn't kept. | Dismiss"], rows
    expected(page)
    looks(page, "adding")
    # What is being typed stays, whatever arrives meanwhile.
    page.type("#addingList input[type=password]", "petty")
    page.js("loadLibrary()")
    assert page.js("[document.activeElement.type, document.activeElement.value]") == ["password", "petty"]
    # (The answer is there before the page has seen that the file was being read, so its row stays as it is.)
    page.js("window.realLook = look; look = () => new Promise((done) => setTimeout(done, 1000)).then(realLook)")
    page.key("Enter")
    page.wait(f"{ADDING}.some((t) => t.includes('That password'))")
    page.js("look = realLook")
    page.wait("document.activeElement.type === 'password' && !document.activeElement.value")
    page.type("#addingList input[type=password]", "ledger")
    page.key("Enter")
    page.wait(f"{NAMES}.includes('Petty cash')")
    page.click("#addingList > li:nth-child(6) .acts button:nth-child(2)")  # Keep both
    page.wait(f"{ADDING}.length === 6 && !moving()")
    assert sum(n.startswith("Week 1 notes") for n in page.js(NAMES)) == 2, page.js(NAMES)
    for left in range(5, -1, -1):
        page.click("#addingList > li .acts button:last-child")
        page.wait(f"{ADDING}.length === {left}")
    print("ok  each file that can't go in says why, and what can be done; a password is asked for in its row")

    # Two files with the same in them, dropped together: one is read, and it is said what became of the other.
    drawn = make_pdf([lines([f"Lesson {n}", "Cash is an asset."]) for n in range(40)])
    wait, kept = threading.Event(), intake._read_file
    intake._read_file = lambda *more: (wait.wait(30), kept(*more))[1]
    choose(page, ("Lesson.pdf", drawn), ("The same lesson.pdf", drawn))
    page.wait(f"!uploads.all.length && {ADDING}.length")
    first, other = sorted(("Lesson.pdf", "The same lesson.pdf"), key=lambda name: not page.js(ADDING)[0].startswith(name))
    assert len(page.js(ADDING)) == 1 and page.js("$('#libSaid').textContent") == f"{other} is the same file as {first}.", (
        page.js(ADDING), page.js("$('#libSaid').textContent"))
    wait.set()
    page.wait(f"{NAMES}.includes({json.dumps(first[:-4])}) && !{ADDING}.length")
    intake._read_file = kept
    do(page, first[:-4], "remove")
    page.wait("library.data.bin.length === 1")
    print("ok  two files with the same in them are one")

    # A scan: what it is, what reading it costs, and nothing spent before the press.
    row = next(r for r in page.js(FILES) if r.startswith("Scanned handout"))
    assert "| 6 pages | Not searchable yet |" in row and row.endswith(
        "6 pages of pictures, no text yet. Claude can read them for about $0.19. | Read with Claude | Choose pages | Not now"), row
    page.click(f"{row_of(page, 'Scanned handout')} .acts button:nth-child(2)")
    page.wait("$('#pagesDlg').open")
    assert page.js("[$('#pagesBox').value, $('#pagesSaid').textContent, $('#pagesGo').textContent]") == [
        "1-6", "6 pages, about $0.19 of your Claude credits.", "Read 6 pages (about $0.19)"]
    for typed, said in (("1-9", "This file has 6 pages: there is no page 9."), ("two", "Write page numbers and ranges, such as 2-7, 12."),
                        ("", "Which pages should Claude read?"), ("1-3, 5", f"4 pages, about ${reader.estimate(4)['dollars']} of your Claude credits.")):
        page.js(f"(() => {{ $('#pagesBox').value = {json.dumps(typed)}; $('#pagesBox').dispatchEvent(new Event('input')); }})()")
        assert page.js("$('#pagesSaid').textContent") == said, (typed, page.js("$('#pagesSaid').textContent"))
    shot(page, "pages-dialog")
    page.key("Enter")
    page.wait("!$('#pagesDlg').open && !moving() && " + ROW('"Scanned handout"') + "?.textContent.includes('4 of 6 searchable')")
    row = next(r for r in page.js(FILES) if r.startswith("Scanned handout"))
    assert row.endswith("2 pages are pictures: the tutor can look at them, but can't search them. | Read them (about $0.06)"), row
    print("ok  a scan says what reading it costs, which pages can be chosen, and what is left")

    # Out of the bin again, without being sent.
    do(page, "Long notes", "remove")
    page.wait("library.data.bin.length === 2")
    page.js("window.sent = []; window.really = request; request = (u, ...more) => { sent.push(u.name); return really(u, ...more); }")
    choose(page, ("Long notes, again.txt", long))
    page.wait(f"{NAMES}.includes('Long notes')")
    assert page.js("sent") == [] and page.js("$('#libSaid').textContent") == "Long notes was among the removed files, and is back."
    print("ok  a removed file that is added again comes back as it was")

    # Dropped anywhere on the page, or pasted. On another tab a file isn't opened in place of the app.
    drag = """(type, name, dir = false) => { const data = new DataTransfer(); data.items.add(new File(["Cash is an asset."], name));
        DataTransferItem.prototype.webkitGetAsEntry = () => ({ isDirectory: dir, name });
        const e = new DragEvent(type, { bubbles: true, cancelable: true, dataTransfer: data });
        document.body.dispatchEvent(e); return e.defaultPrevented; }"""
    assert page.js(f"({drag})('dragover', 'Dropped.txt')") is True
    assert page.js("[$('#dropHere').classList.contains('hidden'), $('#dropHere').textContent]") == [False, "Drop to add to Bookkeeping Basics"]
    shot(page, "drop")
    page.js(f"({drag})('drop', 'Dropped.txt')")
    page.wait(f"{NAMES}.includes('Dropped') && $('#dropHere').classList.contains('hidden')")
    page.js(f"({drag})('drop', 'My course', true)")
    assert "My course is a folder. Open it, and drop the files inside." in page.js(NOTICES), page.js(NOTICES)
    page.js("""(() => { const data = new DataTransfer(); data.items.add(new File(["Equity is what is left."], "Pasted.txt"));
        document.body.dispatchEvent(new ClipboardEvent("paste", { bubbles: true, cancelable: true, clipboardData: data })); })()""")
    page.wait(f"{NAMES}.includes('Pasted')")
    page.click('.tab[data-view="progress"]')
    assert page.js(f"({drag})('dragover', 'Lost.txt') && ({drag})('drop', 'Lost.txt')") is True and page.js("uploads.all.length") == 0
    page.click('.tab[data-view="materials"]')
    print("ok  files are dropped anywhere on the page, or pasted")

    # Everything else that a file on its way can be.
    subject, now = page.js("state.subjectId"), intake._now()
    states = {
        "uploading": ({}, "Only part of it has arrived. Add the same file again and it goes on from there. | Dismiss"),
        "waiting": ({}, "Next in line | Cancel"),
        "reading": ({"done": 120, "pages": 440}, "Reading it, page 120 of 440 | Cancel"),
        "reading_scan": ({"done": 8, "pages": 60}, "Claude is reading it, 8 of 60 pages | Stop"),
        "paused": ({"done": 48, "pages": 60, "code": "restart", "estimate": {"dollars": 0.37}},
                   "Claude stopped at 48 of 60 pages, when the app was restarted. | Carry on (about $0.37) | Not now"),
        "failed": ({"code": "error", "error": "The app couldn't take this file in (OSError)."},
                   "The app couldn't take this file in (OSError). | Try again | Dismiss"),
    }
    for state, (more, _) in states.items():
        intake.jobs[state] = {"id": state, "subject_id": subject, "name": f"Long textbook {state}.pdf", "state": state,
                              "status": "scanned", "added": now, "updated": now, **more}
    page.js("look()")
    page.wait(f"{ADDING}.length === 6")
    assert page.js(ADDING) == [f"Long textbook {state}.pdf | {said}" for state, (_, said) in states.items()], page.js(ADDING)
    looks(page, "states")
    for state in states:
        del intake.jobs[state]
    page.js("look()")
    page.wait(f"!{ADDING}.length")
    print("ok  a file in any other state says how it stands, and what can be done")

    # On the hosted app a sign-in can run out: the file is turned away before it reaches the app, and sent again once that is
    # renewed. (A stand-in for the request that is turned away, and for the window in which it is renewed.)
    page.js("""(() => {
        const Real = XMLHttpRequest;
        Object.assign(window, { turnAway: 1, renewals: 0, open: () => { renewals++; return { closed: false, close() {} }; } });
        window.XMLHttpRequest = function () {
          if (turnAway-- < 1) return new Real();
          const x = Object.assign(new EventTarget(), { upload: new EventTarget(), status: 401, responseText: "" });
          const send = () => setTimeout(() => x.dispatchEvent(new Event("load")));
          return Object.assign(x, { open() {}, setRequestHeader() {}, abort() {}, send });
        };
      })()""")
    choose(page, ("Rent.txt", b"Rent is paid on the first."))
    page.wait(f"{NAMES}.includes('Rent')")
    assert page.js("renewals") == 1
    # Called off meanwhile, it isn't sent after all.
    page.js("turnAway = 1")
    choose(page, ("Rates.txt", b"Rates are paid in March."))
    page.wait("renewals === 2")
    page.click("#addingList .acts button")
    page.wait("!signInRenewal")
    page.js("new Promise((done) => setTimeout(done, 400))")
    there = page.js("api(materialsAt('/materials')).then((d) => [...d.items, ...d.jobs].map((x) => x.name))")
    assert "Rent.txt" in there and "Rates.txt" not in there, there
    print("ok  a file is sent again when the sign-in has been renewed, unless it was called off")


with open_page(lambda sid: put(sid, "Week 1 notes.md", WEEK_1, 21, role="notes"), width=1440, height=900) as page:
    adding(page)
print("Adding files: page tests passed.")
