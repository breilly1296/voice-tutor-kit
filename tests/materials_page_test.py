"""The Materials tab in a real (headless) browser: the list of files and how each of them stands, what can be done with one, the
search over all of them, and the removed ones. (Adding files and the reader have tests of their own: adding_page_test.py and
reader_page_test.py.) Skipped, saying so, where there is no Chrome or Edge.

    .venv\\Scripts\\python tests\\materials_page_test.py [folder for screenshots]
"""

import json
import threading

from page_app import open_page, shot
from library_page import FILES, FOCUS, NAMES, NOTICES, ROW, choose, do, expected, looks, row_of
from made_library import SAID, epub, fill, put
from tutor import intake, library


def the_list(page):
    page.click('.tab[data-view="materials"]')
    page.wait("document.querySelectorAll('#fileList > li').length === 12")
    rows = page.js(FILES)
    for said in ("Exam guide | PDF What is it? | 8 pages | All searchable | Added today", "notes | Text What is it? | 1 page",
                 "Why the books have two sides | Web page What is it? | 1 page | All searchable | Added yesterday",
                 "Ledger drills | Practice questions | 3 pages", "Trial balance | Spreadsheet What is it? | 1 page",
                 "Northwind Repairs, a case | Something else | 1 page", "Week 1 notes | Notes | 1 page",
                 "Practice questions | Questions with answers | 24 pages", "Harbour Accounting | Textbook | 38 pages | All searchable"):
        assert any(r.startswith(said) for r in rows), (said, rows)
    garbled, scanned = (next(r for r in rows if r.startswith(name)) for name in ("Handout", "Library copy"))
    assert "| Hard to search |" in garbled and garbled.endswith("The letters came out wrong, so the tutor finds little in it."
                                                                " | Read it with Claude (about $0.09) | Check page 1"), garbled
    assert "| 1 of 7 searchable |" in scanned and scanned.endswith("Only 1 of 7 pages has text. | Read the other 6 (about $0.19)"), scanned
    assert page.js("$('#libSum').textContent") == (
        "12 files, 89 pages. The tutor can search all of them except 6 picture pages and 1 garbled file.")
    looks(page, "list")
    # On a phone what is known of a file takes a line or two, and neither begins or ends with a dot.
    page.size(390, 844, touch=True)
    lines = page.js("""[...document.querySelectorAll('#fileList > li')].map((row) => {
      const box = row.querySelector('.f-facts').getBoundingClientRect(), dot = 16, lines = new Map();
      for (const e of row.querySelectorAll('.f-facts > *')) {
        const r = e.getBoundingClientRect();
        lines.set(r.top, [...(lines.get(r.top) || []), Math.round(r.left - box.left)]);
      }
      return [...lines.values()].map((lefts) => [lefts[0] + dot, Math.min(...lefts.slice(1), 999) > 0]);
    })""")
    assert any(len(row) == 2 for row in lines) and all(line == [0, True] for row in lines for line in row), lines
    page.size(1440, 900)
    print("ok  the list says of each file what it is, its pages, when it was added and how it stands")

    # Asked for again, a list in which nothing has changed isn't touched, and one change touches one row.
    page.js("""(() => {
        window.changes = [];
        window.before = [...document.querySelectorAll("#fileList > li")];
        new MutationObserver((all) => changes.push(...all.filter((m) => m.type !== "attributes"
          || m.target.getAttribute(m.attributeName) !== m.oldValue).map((m) => m.target))).observe($("#library"),
          { subtree: true, childList: true, characterData: true, attributes: true, attributeOldValue: true });
        document.querySelector("#fileList > li:nth-child(5) .f-more").focus({ focusVisible: true });
      })()""")
    page.js("loadLibrary()")
    assert page.js("changes.map((n) => n.outerHTML || n.data)") == []
    page.js("api(materialsAt('/materials/week-2-notes'), { method: 'PATCH', json: { title: 'Prepaid costs' } }).then(loadLibrary)")
    page.wait(f"{NAMES}.includes('Prepaid costs')")
    assert page.js(f"""changes.length > 0 && changes.every((n) => {ROW('"Prepaid costs"')}.contains(n))""")
    assert page.js("before.every((r) => r.isConnected) && document.activeElement === before[4].querySelector('.f-more')")
    print("ok  rows are brought up to date in place, and the keyboard stays where it is")

    # Slides that are only pictures are no more searchable than the pages of a scan; and the tutor can look only at a PDF's.
    slides = json.dumps({"id": "week-5", "kind": "pptx", "page_count": 5, "pictures": [3, 4], "damaged": [], "odd": [], "text": "ok"})
    assert page.js(f"[searchable({slides}), healthSays({slides}).said, sumUp([{slides}])]") == [
        "3 of 5 searchable", "2 pages are pictures, which the tutor can't see. Save the file as a PDF and add that: it can look at those.",
        "1 file, 5 pages. The tutor can search all of it except 2 picture pages."]

    page.click('#libSort [data-sort="name"]')
    by_name = page.js(NAMES)
    assert by_name == sorted(by_name, key=str.lower) and by_name[0] == "Exam guide", by_name
    page.reload()
    page.wait("document.querySelectorAll('#fileList > li').length === 12")
    assert page.js(NAMES) == by_name and page.js("location.hash") == "#materials"
    page.click('#libSort [data-sort="newest"]')
    print("ok  by name or the newest first, as it was last chosen")


def acting(page):
    # The menu, with the keyboard alone: a letter goes to the next choice that starts with it, and Escape puts the focus back.
    page.js(ROW('"Trial balance"') + ".querySelector('.f-more').focus()")
    page.key("Enter")
    page.wait("document.activeElement.textContent === 'Open'")
    choices = page.js("[...document.activeElement.parentElement.children].map((b) => b.textContent)")
    assert choices == ["Open", "Rename", "What it is", "Replace with a new version", "Read again", "Download the original", "Remove"]
    page.key("d")
    assert page.js(FOCUS) == "Download the original"
    page.key("Escape")
    assert page.js("document.activeElement.classList.contains('f-more') && !document.querySelector('#fileList .menu:not(.hidden)')")
    # Near the foot of the window it opens above its button.
    page.size(1440, 600)
    page.click(f"{row_of(page, 'Trial balance')} .f-more")
    page.js("$('#main').scrollTop = 0")
    page.click(f"{row_of(page, 'Prepaid costs')} .f-more")
    at = page.js("""(() => { const box = document.querySelector("#fileList .menu:not(.hidden)");
        return [box.getBoundingClientRect(), box.previousElementSibling.getBoundingClientRect()].map((r) => [r.top, r.bottom]); })()""")
    assert 0 <= at[0][0] and at[0][1] <= at[1][0], at
    shot(page, "menu-up")
    page.key("Escape")
    page.size(1440, 900)

    # Renaming, and what a file is: one dialog, opened where they want to be in it.
    do(page, "Trial balance", "rename")
    page.wait("$('#fileDlg').open && document.activeElement.id === 'fileTitle'")
    assert page.js("$('#fileFacts').textContent").startswith("Trial balance.csv · 1 KB · added ")
    shot(page, "file-dialog")
    page.type("#fileTitle", "Week 1 notes")
    page.key("Enter")
    page.wait("$('#fileTitleSaid').textContent")
    assert page.js("$('#fileTitleSaid').textContent") == "Another file is called that already. The tutor couldn't tell them apart."
    expected(page, "409")
    page.js("$('#fileTitle').select()")
    page.type("#fileTitle", "Trial balance, March")
    page.js("$('#fileRoles input[value=other]').click()")
    page.key("Enter")
    page.wait("!$('#fileDlg').open")
    assert any(r.startswith("Trial balance, March | Something else |") for r in page.js(FILES)), page.js(FILES)
    page.click(f"{row_of(page, 'Exam guide')} .f-what button")
    page.wait("$('#fileDlg').open && document.activeElement.type === 'radio'")
    page.key("Escape")
    page.wait("!$('#fileDlg').open")
    assert page.js(FOCUS) == "What is it?"
    print("ok  a file's menu, its name and what it is, with the keyboard too")

    # Another version of a file takes its place, and the old one is kept among the removed.
    page.js("$('#replaceInput').click = () => {}")  # (the browser's own window for choosing a file)
    do(page, "Trial balance, March", "replace")
    choose(page, ("Balances.csv", b"Account,Debit,Credit\nCash,19000,\nSales,,19000\n"), into="#replaceInput")
    page.wait("!$('#binBox').classList.contains('hidden')")
    page.wait(f"!moving() && {NAMES}.includes('Trial balance, March')")
    m = page.js("library.data.items.find((m) => m.id === 'trial-balance')")
    assert (m["name"], m["title"], m["role"]) == ("Balances.csv", "Trial balance, March", "other"), m
    assert page.js("$('#libSaid').textContent") == "Trial balance, March has been replaced.", page.js("$('#libSaid').textContent")
    was = page.js("library.data.changed")
    do(page, "Week 1 notes", "again")
    page.wait(f"!moving() && library.data.changed !== {was}")  # (while it is being read, its row has another line)
    assert page.js("$('#libSaid').textContent") == "Week 1 notes has been read again."
    # Called off, it hasn't, and nobody says so.
    wait, kept = threading.Event(), intake._read_file
    intake._read_file = lambda *more: (wait.wait(30), kept(*more))[1]
    page.js("$('#libSaid').textContent = ''")
    do(page, "Trial balance, March", "again")
    row = ROW('"Trial balance, March"')
    page.wait(f"{row}.textContent.includes('Reading it again')")
    page.click(f"{row_of(page, 'Trial balance, March')} .acts button")
    page.wait(f"{row}.textContent.includes('Stopping')")
    wait.set()
    page.wait("!library.data.jobs.length")
    intake._read_file = kept
    assert page.js("$('#libSaid').textContent") == "", page.js("$('#libSaid').textContent")
    page.js("window.fetched = []; HTMLAnchorElement.prototype.click = function () { fetched.push(this.getAttribute('href')); }")
    do(page, "Trial balance, March", "download")
    page.wait("fetched.length")
    assert page.js("fetched[0]").endswith("/materials/trial-balance/original")
    print("ok  replaced, read again and downloaded")

    # Removed: gone at once, with Undo, and the keyboard goes on with the next file.
    names = page.js(NAMES)
    at = names.index("Ledger drills")
    do(page, "Ledger drills", "remove")
    page.wait(f"{NAMES}.length === 11 && {NOTICES}.some((t) => t === 'Ledger drills removed.')")
    assert page.js(FOCUS) == names[at + 1]
    shot(page, "removed")
    page.click("#notices button.small")
    page.wait(f"{NAMES}.length === 12")
    assert page.js(NAMES) == names
    do(page, "Ledger drills", "remove")
    page.wait("document.querySelectorAll('#binList > li').length === 2")
    page.click("#binBox summary")
    said = page.js("[...document.querySelectorAll('#binList .say')].map((e) => e.textContent)")
    assert said[0].startswith("Ledger drills. Removed today, kept until ") and \
        said[1].startswith("Trial balance, March. Replaced by a newer version today"), said
    page.click("#binList > li:nth-child(1) .acts button:nth-child(1)")  # Restore
    page.wait(f"{NAMES}.length === 12")
    assert "Ledger drills removed." not in page.js(NOTICES), "there is nothing left to undo"
    page.click("#binList > li:nth-child(1) .acts button:nth-child(2)")  # Delete for good, which asks once more
    page.wait("document.querySelector('#binList .danger')")
    assert page.js("$('#binList .say').textContent") == "Trial balance, March can't be brought back after this."
    assert page.js("library.data.bin.length") == 1
    looks(page, "bin")
    page.click("#binList .danger")
    page.wait("$('#binBox').classList.contains('hidden')")
    assert page.js(FOCUS) == "Materials"
    print("ok  removed with Undo, restored from the removed files, and deleted for good at the second press")


def searching(page):
    # The first search reads all the files in, which takes seconds for a shelf of long books: that is said.
    wait, kept = threading.Event(), library.subject_index
    library.subject_index = lambda subject_id: (wait.wait(30), kept(subject_id))[1]
    page.type("#libSearch", "debits and credits")
    page.wait("$('#foundSaid').textContent === 'Looking through your files…'")
    page.js("look()")
    assert page.js("!!$('#found').getClientRects().length && !$('#filesBox').getClientRects().length")
    page.key("Escape")
    assert page.js("!$('#found').getClientRects().length && !!$('#filesBox').getClientRects().length"), "called off"
    page.type("#libSearch", "debits and credits")
    page.wait("$('#found').getClientRects().length")
    wait.set()
    page.wait("document.querySelector('#foundList .hit')")
    assert "Looking" not in page.js("$('#foundSaid').textContent")
    library.subject_index = kept
    page.click("#foundClose")
    page.type("#libSearch", "expense is one that has been used up")
    page.wait("library.found")
    assert page.js("$('#filesBox').classList.contains('hidden') && $('#foundSaid').textContent").startswith(
        "“expense is one that has been used up” stands word for word on ")
    first = page.js("""(() => { const hit = $("#foundList .hit");
        return [hit.querySelector("a").textContent, hit.querySelector(".muted").textContent, hit.querySelector("mark").textContent]; })()""")
    assert first[0].startswith("Page ") and "(printed " in first[0] and "word for word" in first[1], first
    assert " ".join(first[2].split()) == "expense is one that has been used up", "the phrase is marked as one"
    files = page.js("[...document.querySelectorAll('.found-file')].map((f) => [f.querySelector('h4').textContent, f.querySelectorAll('.hit').length])")
    assert files[0] == ["Harbour Accounting", 3] and len(files) > 2, files
    looks(page, "search")
    page.click(".found-file > button")
    assert page.js("document.querySelectorAll('.found-file:first-child .hit').length") > 3 and page.js(FOCUS).startswith("Page ")

    page.js("searchFor('day entry amount wages')")
    page.wait("library.found?.query.startsWith('day entry')")
    said = page.js("[...document.querySelectorAll('#foundList .h-text')].map((p) => p.textContent.replace(/\\s+/g, ' ')).join(' ~ ')")
    assert "|" not in said and "Day · Entry · Amount · 31 March · Wages expense to wages payable · 4,200 · 1 April" in said, (
        said, "a table is found without its bars")
    marked = page.js("[...document.querySelectorAll('#foundList mark')].map((m) => m.textContent)")
    assert "Amount" in marked and all(m.strip() == m and m.replace(" ", "").isalpha() for m in marked), marked
    assert page.js("noBars('the chance of P(A | B) is |x|')") == "the chance of P(A | B) is |x|"

    page.js("searchFor('deprecation zebra')")
    page.wait("library.found?.query === 'deprecation zebra'")
    assert page.js("[...document.querySelectorAll('#foundSaid p')].map((p) => p.textContent)") == [
        "No page has much of this. These come nearest.", "“zebra” isn't in any of these files.",
        "“deprecation” isn't in these files. Did you mean depreciation?"]
    shot(page, "search-near")
    page.click("#foundSaid button")
    page.wait("library.found?.query === 'depreciation zebra'")
    page.js("searchFor('northwind')")
    page.wait("library.found?.query === 'northwind'")
    assert page.js("$('#foundSaid p').textContent") == "The file called that: Northwind Repairs, a case"
    page.js("searchFor('ac')")
    page.wait("library.found?.query === 'ac'")
    assert page.js("$('#foundSaid p').textContent") == "The file called that: Harbour Accounting", "not Practice questions"
    page.js("searchFor('?')")
    page.wait("library.found?.query === '?'")
    assert page.js("$('#foundSaid').textContent") == "The tutor finds nothing about “?” in these files."
    page.js("""searchFor('"used up but not yet paid"')""")
    page.wait("library.found?.query.startsWith('\"')")
    assert page.js("$('#foundSaid').textContent").startswith("“used up but not yet paid” stands word for word on ")
    page.js("searchFor('xylophone')")
    page.wait("library.found?.query === 'xylophone'")
    assert page.js("$('#foundSaid').textContent") == "The tutor finds nothing about “xylophone” in these files."
    page.js("testNet.down = 'materials/search'")
    page.js("searchFor('cash')")
    page.wait("$('#foundSaid .problem')")
    assert page.js("$('#foundSaid').textContent").startswith("The search didn't work. Can't reach the app.")
    page.js("testNet.down = ''")

    # From a page that was found into the file, and back to where they were.
    page.js("searchFor('allowance for doubtful accounts')")
    page.wait("library.found?.query.startsWith('allowance')")
    page.click("#foundList .hit a")
    page.wait("reader.shown && reader.find")
    assert page.js("$('#findBox').value") == "allowance for doubtful accounts" and page.js("document.querySelector('#pageText mark.on')?.textContent")
    page.js("history.back()")
    page.wait("!reader.id && !$('#found').classList.contains('hidden')")
    assert page.js(FOCUS).startswith("Page ") and page.js("$('#libSearch').value").startswith("allowance")
    page.click("#foundClose")
    page.wait("!$('#filesBox').classList.contains('hidden')")
    assert page.js("[$('#libSearch').value, document.activeElement.id]") == ["", "libSearch"]
    print("ok  the search shows what the tutor would find, what isn't there and what it may be called, and leads to the page")


def other_subjects(page):
    ids = dict(page.js("state.subjects.map((s) => [s.name, s.id])"))
    page.js(f"setSubject({json.dumps(ids['Payroll Basics'])})")
    page.wait("library.data && !$('#emptyBox').classList.contains('hidden')")
    assert page.js("[$('#emptyTitle').textContent, $('#emptySay').textContent, $('#libSum').textContent]") == [
        "Nothing here yet", "Add your textbook, notes or practice questions, and the tutor will use them.", ""]
    assert page.js(f"[...document.querySelectorAll('#library :is(button, input)')].filter((e) => e.getClientRects().length).map((e) => e.textContent)") == ["Add files"]
    looks(page, "empty")
    page.js("window.opened = 0; $('#materialInput').click = () => { opened++; }")
    page.click("#addFirstBtn")
    assert page.js("opened") == 1
    choose(page, ("Payslips.txt", b"Gross pay less the deductions is net pay."))
    page.wait(f"{NAMES}.length === 1 && $('#emptyBox').classList.contains('hidden')")
    assert page.js("$('#libSum').textContent") == "1 file, 1 page. The tutor can search all of it."

    # Chapters that were added in one go stand in the order of their names, between what came after them and before.
    page.js(f"setSubject({json.dumps(ids['Wages'])})")
    page.wait(f"library.data && {NAMES}.length === 12")
    page.click('#libSort [data-sort="newest"]')
    assert page.js(NAMES) == ["Answers", *(f"Chapter {n}" for n in range(1, 11)), "Syllabus"], page.js(NAMES)
    assert not page.js("[...document.querySelectorAll('.f-what button')].some((b) => b.getClientRects().length)"), "asked of twelve files"
    assert page.js("searchable({ text: 'ok', page_count: 1300, pictures: [1], damaged: [] })") == "1,299 of 1,300 searchable"
    # A file whose letters came out wrong isn't one that the tutor can search.
    summed = page.js("""((...texts) => sumUp(texts.map((text) => ({ text, page_count: 4, pictures: [], damaged: [] }))))""" + "('ok', 'garbled')")
    assert summed == "2 files, 8 pages. The tutor can search all of them except 1 garbled file.", summed
    summed = page.js("sumUp([{ text: 'garbled', page_count: 4, pictures: [], damaged: [] }])")
    assert summed == "1 file, 4 pages. The letters came out wrong, so the tutor finds little in it.", summed
    print("ok  files that were added together are in the order of their names")

    page.js(f"setSubject({json.dumps(ids['Reading Circle'])})")
    page.wait(f"library.data && {NAMES}.length === 3")
    page.click('#libSort [data-sort="name"]')
    assert page.js("$('#filesTitle').textContent") == "What you're reading" and page.js("$('#hereHint').getClientRects().length") == 1
    assert page.js(NAMES) == ["Harbour Street", "Harbour Street, part 2", "Harbour Street, part 3"]
    page.js("api(materialsAt('/materials/harbour-street-part-2'), { method: 'PATCH', json: { position: { page: 1 } } }).then(loadLibrary)")
    page.wait("!$('#hereHint').getClientRects().length")
    said = [r.split(" | ")[-1] for r in page.js(FILES)]
    assert said == ["You've read it.", "You're on page 1. The tutor gives nothing away after it.",
                    "You haven't got to this one, so the tutor gives nothing of it away."], said
    looks(page, "club")
    page.js("searchFor('ledger closes')")
    page.wait("library.found?.query === 'ledger closes'")
    later = "[...document.querySelectorAll('.found-file')].find((f) => f.textContent.startsWith('Harbour Street, part 3'))"
    assert page.js(f"[{later}.querySelector('.h-text').textContent, {later}.querySelectorAll('mark').length]") == [
        "This is past the page you've got to. Show it", 0], "what comes later isn't shown unasked"
    page.js(f"{later}.querySelector('.h-text button').click()")
    assert page.js(f"{later}.querySelector('mark').textContent.toLowerCase()") == "ledger"
    page.js(f"setSubject({json.dumps(ids['Second Circle'])})")
    page.wait("library.subject !== null && library.data && !$('#emptyBox').classList.contains('hidden')")
    assert page.js("$('#emptyTitle').textContent") == "What are you reading?" and page.js("$('#libSearch').value") == ""
    looks(page, "club-empty")
    print("ok  a subject with nothing in it makes adding obvious, and a book club speaks of what is being read")

    # The list can't be had: it says so, and is asked for again.
    page.js("testNet.down = '/materials$'")
    page.js(f"setSubject({json.dumps(ids['Payroll Basics'])})")
    page.wait("$('#libWait button')")
    assert page.js("$('#libWait').textContent").startswith("Your files couldn't be listed. Can't reach the app.")
    page.js("testNet.down = ''")
    page.click("#libWait button")
    page.wait(f"{NAMES}.length === 1 && $('#libWait').classList.contains('hidden')")
    print("ok  when the server can't be reached, the list says so and can be asked for again")


def prepare(sid):
    from tutor import store

    fill(sid)
    for name, style in (("Payroll Basics", ""), ("Reading Circle", "discussion"), ("Second Circle", "discussion")):
        made = store.create_subject(name, "", style=style)["id"]
        for n in range(1, 4) if name == "Reading Circle" else ():
            book = epub("Harbour Street", [(f"Evening {n}", [*SAID * 3, "The ledger closes." if n == 3 else "The ledger is open."])])
            put(made, f"Harbour Street, part {n}.epub", book, 4 - n)
    made = store.create_subject("Wages", "")["id"]
    for n, name in enumerate(["Answers", *(f"Chapter {n}" for n in (2, 10, 1, 3, 9, 4, 8, 5, 7, 6)), "Syllabus"]):
        put(made, f"{name}.txt", f"{name}. {SAID[0]}".encode(), {0: 0, 11: 3}.get(n, 2 + n / 10_000))


with open_page(prepare, width=1440, height=900) as page:
    for part in (the_list, acting, searching, other_subjects):
        part(page)
print("Materials page tests passed.")
