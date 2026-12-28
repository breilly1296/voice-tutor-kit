"""Check the Progress tab, and a book club's Ideas, in a real (headless) browser, on a course of 400 topics with 30 past
sessions and a notebook of 12 ideas. (How the app is run for it: page_app.py.) Skipped, saying so, where there is no Chrome or
Edge.

    .venv\\Scripts\\python tests\\progress_page_test.py [folder for screenshots]
"""

import json
import time
from datetime import date, timedelta

import browser
from page_app import DATA, IDLE, URL, open_page, shot

browser.KEYS.update({"ArrowUp": (38, ""), "ArrowDown": (40, ""), "Delete": (46, "")})

CLUB, NEW_COURSE, NEW_CLUB = "The Odyssey", "Payroll", "Short Stories"
WIDTHS = (1440, 960, 390)

# ---------------------------------------------------------------------------
# The made-up data
# ---------------------------------------------------------------------------

SECTIONS = {
    "A1 Recording": ["Debits and credits", "Source documents", "The trial balance", "Accrued expenses", "Prepaid expenses"],
    "A2 Receivables": ["Sales on account", "Bad debts", "Notes receivable", "Factoring", "Sales tax"],
    "B1 Inventory": ["Counting inventory", "FIFO and weighted average", "Freight and discounts", "Write-downs", "Consignment"],
    "B2 Equipment": ["Buying equipment", "Straight-line depreciation", "Units of production", "Repairs", "Selling equipment"],
    "C1 Payables": ["Purchases on account", "Wages", "Warranties", "Short-term notes", "Contingencies"],
    "C2 Equity": ["Owner's capital", "Drawings", "Issuing shares", "Dividends", "Buying back shares"],
    "D1 Revenue": ["Service contracts", "Deposits", "Returns", "Long projects", "Principal or agent"],
    "D2 Statements": ["The income statement", "The balance sheet", "Closing entries", "Cash flows, direct", "Cash flows, indirect"],
}
ASPECTS = ["when it is recorded", "the journal entry", "the account and its normal side", "where it goes in the statements",
           "a correction after the books are closed", "the effect on cash", "two methods with the same numbers",
           "what has to be disclosed", "the mistake that turns up most", "a mixed problem with Northwind Repairs"]
# (As long as they are in real use: a note about 250 characters, an idea about 1,000, a session's summary about 400.)
EVIDENCE = ["Worked out the entry for Thayer Co. alone, $1,250 of wages earned by the 31st and paid on the 5th, and said why each side "
            "moves before writing it down. A second one with interest went the same way. Asked for the liability's normal side they "
            "answered at once and without looking.",
            "Two fresh problems right without help, the second with awkward dates.",
            "Got the amount alone ($340, by counting the days) but needed a hint on which account to credit: went for cash first, saw "
            "that nothing had been paid yet when asked where the money was, and put it right. Once more next time, with no hint."]
SAID = ["the expense is there even if nobody has paid yet, so it goes up now", "it is still ours until the customer has it",
        "cash goes down so that one is a credit"]


def day(n):
    """The study day so many days from today."""
    from tutor import store
    return (store.study_date() + timedelta(days=n)).isoformat()


def status_of(n):
    """The first section is done, the next two are under way, the rest hasn't been begun."""
    if n < 50:
        return "Retention confirmed" if n % 5 == 0 else "Demonstrated"
    if n < 100:
        return ("Demonstrated", "Demonstrated", "Practised with support", "In progress")[n % 4]
    return "Demonstrated" if 100 <= n < 104 else "Practised with support" if n < 107 else "Not started"


def topics():
    out = []
    for section, modules in SECTIONS.items():
        for m, module in enumerate(modules):
            for aspect in ASPECTS:
                n, status = len(out), status_of(len(out))
                t = {"section": section, "module": f"{section[:2]}-M{m + 1} {module}", "topic": f"{module}: {aspect}",
                     "status": status, "note": ""}
                if status != "Not started":
                    t.update(note=EVIDENCE[n % 3], updated=day(-1 - (150 - n) // 5), session="20261101-180000-0001")
                    if status != "In progress":
                        t["words"] = SAID[n % 3]
                    if status in ("Demonstrated", "Retention confirmed"):
                        t["demonstrated"] = t["updated"]
                out.append(t)
    return out


def review():
    def item(n, kind, ask, due, **more):
        return {"id": f"r{n}", "kind": kind, "ask": ask, "created": day(-9), "due": day(due), "step": 0, "tries": [],
                "from": "20261101-180000-0001", **more}

    def tried(result, days_ago, step=0):
        return {"tries": [{"date": day(-days_ago), "session": "20261115-180000-0001", "result": result, "step": 0}], "step": step}
    return [
        item(1, "misconception", "Which side does an accrued expense go on, and why? Credit the liability, debit the expense.", 0,
             topic="Accrued expenses: the journal entry", belief="an accrual is only recorded when it is paid.", sure=True),
        item(2, "question", "Northwind Repairs pays $900 of rent in advance: what is the entry in October? Debit prepaid rent.",
             -2, **tried("helped", 3)),
        item(3, "promise", "How a warranty is estimated? (They wanted to come back to the 3% example.)", -1),
        item(4, "question", "Units of production, Thayer Co.: 12,000 of 80,000 units at a cost of $40,000. $6,000.", -1,
             topic="Units of production: two methods with the same numbers", **tried("missed", 2)),
        item(5, "open", "The bank reconciliation was started, but not finished: the outstanding cheques are missing. $310.", 0),
        item(6, "misconception", "Two or three quick fresh cases on this, with the simplest numbers there are.", 0,
             cause="direction of a payable change"),
        item(7, "promise", "What the difference between a provision and a contingency is", 0, **{"from": ""}),
        item(8, "question", "What does FIFO do to profit when prices rise? It raises it.", 1, **tried("alone", 6, 1)),
        item(9, "question", "Straight-line depreciation of a van? $5,000 a year.", 6, **tried("alone", 1, 2)),
        item(10, "question", "Which accounts are closed? Revenue, expenses and drawings.", 30),
        item(11, "question", "What is a contra account? One that lowers another.", -20, done=day(-20), **tried("alone", 20, 3)),
        item(12, "question", "Taken off by hand.", -5, done=day(-5), removed=True),
    ]


def sessions():
    """30 past ones, newest first. The two oldest are from before a session had an id."""
    names = [f"{s[:2]}-M{m + 1} {name}" for s, modules in SECTIONS.items() for m, name in enumerate(modules)]
    out = []
    for n in range(30):
        date = day(-1 - 3 * n)
        out.append({"date": date, "modules": names[n % 9:n % 9 + 1 + n % 3], "minutes": None if n == 3 else 95 - 2 * n,
                    "summary": f"Session {30 - n}. Worked through three problems on {names[n % 9][6:].lower()} with numbers from "
                               "Northwind Repairs: two right the first time, one after a hint about the dates. The entries sit well now. "
                               "What still takes a second look is which month something belongs to when the bill comes late, so the next "
                               "session opens with one of those. Also talked about how long to keep receipts, and agreed on ten years.",
                    **({"session": f"{date.replace('-', '')}-180000-{n:04}"} if n < 28 else {}),
                    **({"files": [{"id": f"000000000{i}", "name": name, "digests": [str(i)]} for i, name in enumerate((
                        "Handout_on_bank_reconciliations_from_the_evening_class_scanned_again.pdf", "ledger.csv"))]} if n == 4 else {})})
    return out


def ideas():
    about = {
        "Waiting as a kind of work": "Twenty years of keeping a house going, told by the day. What if that were the voyage?",
        "Who gets to tell the story": "He tells the monsters himself, at a dinner, to people he needs a ship from. How much of it "
                                      "would he have said to his wife?",
        "The dog who knew": "Everybody in the hall is fooled, and the dog on the dung heap isn't. A page on being known at once.",
        "Hospitality with a knife in it": "Every host in the book either feeds a stranger or eats him.",
        "Calypso's offer": "To never grow old, on an island, with somebody kind. An essay that takes the offer seriously.",
        "A son looks for a voice": "He clears his throat in the first book and nobody takes him at his word.",
        "Lies as good manners": "The goddess lies to him, he lies to her, and both are delighted. When is that a kind of respect?",
        "The bed nobody could move": "One thing in the house that can't be carried off. What would mine be?",
        "Songs that people die of": "What do they sing? A poem that never says.",
        "What the shepherd owes": "The blinded one talks to his ram. The only tender words in that chapter are his.",
        "Ithaca from the sea": "He is put ashore asleep and doesn't know the place. Home looks like anywhere until it is named.",
        "Coming home as a stranger": "The second half begins in the wrong clothes. He has to be taken in at his own door before he "
            "can be let in, and he learns who they are by how they treat a man with nothing. So the test isn't the bow at all, that "
            "only settles it: the test is the bread, the stool and the footbath, and everybody in the house has taken it before he "
            "says his name.\n\nWhat I'd like to write is the same evening told by somebody who failed and doesn't know it. A "
            "decent man, tired, with guests to look after, who sends a beggar round to the kitchen because that is where beggars "
            "go. Nothing cruel is said. The reader knows who it is from the first line, he doesn't until the last, and in between "
            "there is only a long supper, the noise from the hall, and the old dog that has got up from its place by the door for "
            "the first time in years, and that nobody has the time to look at. The question it should leave is whether he'd have "
            "done any better had he known, or only differently.",
    }
    out = []
    for n, (title, text) in enumerate(about.items()):
        quotes = [{"text": text, "when": f"{day(-60 + 4 * n + q)}T19:0{q}:00"} for q, text in enumerate((
            "she isn't passive, she is doing the only thing that keeps the house standing",
            "it's like the weaving is a clock that she keeps setting back",
            "I keep thinking that nobody ever asks her what she did all day")[:1 + n % 3])]
        out.append({"id": f"idea-{n + 1}", "title": title, "form": ["essay", "short story", "poem"][n % 3], "idea": text,
                    "sources": ["The Odyssey, book 2", "The Odyssey, book 19"][:1 + n % 2], "quotes": quotes,
                    "created": f"{day(-60 + 4 * n)}T19:00:00", "updated": f"{day(-60 + 4 * n + 2)}T19:30:00", "sessions": []})
    out[-1].update(draft="He comes in by the back door, as strangers do.\n\nNobody looks up.",
                   earlier=[{"idea": "Something about the way he is not recognised.", "when": f"{day(-20)}T19:00:00"},
                            {"idea": "Being a stranger at home as the point of the whole second half.", "when": f"{day(-18)}T19:00:00"}])
    return out


def prepare(sid):
    from tutor import memory, store

    log = sessions()
    store.save_progress(sid, {"topics": topics(), "log": log, "review": review(),
        "left_off": {"next_start": "Finish the bank reconciliation for Northwind Repairs: the outstanding cheques come next, then "
                                   "the entry for the bank's charges. The balance in the books is $4,310 and the bank says $5,020. "
                                   "Two cheques are known; the third has to be found from the list, which is still on the whiteboard.",
                     "takeaway": "a cheque is gone from the books the day I write it, the bank only hears of it when they cash it",
                     "weak_spots": [], "open_items": [], "updated": day(-1)},
        "causes": [{"name": "direction of a payable change", "times": [
            {"date": day(-9 + 3 * n), "session": f"s{n}", "question": "Wages payable went down."} for n in range(3)]}],
        "notes": [{"id": "n1", "text": "Never assume that I have read the chapter.", "by": "learner", "updated": day(-30)},
                  {"id": "n2", "text": "Show the T-accounts before the journal entry.", "by": "tutor", "updated": day(-12)}]})
    memory.save_note(None, "Say it in a few words. I'll ask when I want more.", by="tutor")
    store.append_transcript(sid, log[0]["session"], {"role": "tutor", "text": "Where did we leave the reconciliation?"},
                            {"role": "learner", "text": "at the outstanding cheques"}, {"event": "end", "minutes": 95})
    store.append_transcript(sid, log[2]["session"], {"role": "learner", "text": "Something private."}, {"event": "end", "minutes": 91})
    club = store.create_subject(CLUB, "A book at a time.", "discussion")["id"]
    store._write(store._ideas_path(club), {"ideas": ideas()})
    talks = [{**e, "modules": [], "summary": f"Book {19 - n}. Who is let in, who has to ask, and what the house makes of a stranger "
              "who knows too much. You came back twice to the nurse, and called her silence the bravest thing in it."}
             for n, e in enumerate(log[:7])]
    store.save_progress(club, {"topics": [], "log": talks, "left_off": {
        "next_start": "Whether Penelope knows. You were on your way to the scene with the bow.", "weak_spots": [],
        "open_items": ["Why Telemachus is sent away just before his father comes", "The nurse and the scar"],
        "updated": day(-1), "read_up_to": "The Odyssey, book 19"},
        "notes": [{"id": "n1", "text": "Push back when you don't agree.", "by": "learner", "updated": day(-8)}]})
    store.create_subject(NEW_COURSE, "Not begun.")
    store.create_subject(NEW_CLUB, "Not begun.", "discussion")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

BASICS = "Bookkeeping Basics"


def at(page, name=BASICS):
    """The tab of this subject, as it is when it is first opened."""
    page.js("testNet.down = testNet.hold = ''; document.querySelectorAll('.notice').forEach((n) => n.remove())")
    page.js(f"setSubject(state.subjects.find((s) => s.name === {json.dumps(name)}).id)")
    page.wait("state.detail && planAsked")
    page.js("showView('progress'); calls.length = 0")
    return page.js("state.subjectId")


def text(page, css):
    return " ".join((page.js(f"$({json.dumps(css)}).innerText") or "").split())


def each(page, css, what):
    """What this JavaScript says of each of them (`e`)."""
    return page.js(f"[...document.querySelectorAll({json.dumps(css)})].map((e) => {what})")


def count(page, css):
    return page.js(f"document.querySelectorAll({json.dumps(css)}).length")


def visible(page, css):
    return page.js(f"!!$({json.dumps(css)})?.checkVisibility()")


def names(page, css):
    """What the rows of a list are called."""
    return each(page, f"{css} > li .what > :first-child", "e.textContent")


def row(page, css, name):
    """Marks the row (or idea) with this name, for `#row` to find."""
    page.js(f"""(() => {{ $('#row')?.removeAttribute('id');
        [...document.querySelectorAll({json.dumps(css)})].find((r) => r.textContent.includes({json.dumps(name)})).id = 'row'; }})()""")


def notice(page):
    """What the last notice says, once there is one."""
    return page.wait("$('.notice:last-child .say')?.textContent")


def undo(page):
    page.click(".notice:last-child button")
    page.wait("!$('.notice')")


def write(page, css, words, at_end=True):
    """Types in a box, after what is in it."""
    if at_end:
        page.js(f"(() => {{ const b = $({json.dumps(css)}); b.focus(); b.setSelectionRange(b.value.length, b.value.length); }})()")
    page.send("Input.insertText", text=words)


def forgive(page, *words):
    """Takes what was caused on purpose out of what the page logged."""
    for log in (page.errors, page.failed):
        log[:] = [line for line in log if not any(w in line for w in words)]


def give(page, name, data):
    """Chooses a file in the file box."""
    path = DATA / name
    path.write_text(data, encoding="utf-8")
    box = page.send("Runtime.evaluate", expression="$('#bringInFile')")["result"]["objectId"]
    page.send("DOM.setFileInputFiles", files=[str(path)], objectId=box)


def progress(sid):
    from tutor import store
    return store.load_progress(sid)


# ---------------------------------------------------------------------------
# A course
# ---------------------------------------------------------------------------

def check_next_time(page):
    from tutor import memory, store

    sid = at(page)
    ago = date.fromisoformat(day(-9))
    said = f"on {ago:%b} {ago.day}"
    left = text(page, "#leftOff")
    assert left.startswith("Where you left off yesterday Finish the bank reconciliation") and "outstanding cheques" in left, left
    assert "You said you would keep “a cheque is gone from the books the day I write it" in left, left
    assert names(page, "#dueNow") == [
        "How a warranty is estimated?", "What the difference between a provision and a contingency is",
        "Accrued expenses: the journal entry", "Direction of a payable change"], names(page, "#dueNow")
    now = text(page, "#dueNow")
    for why in (f"The tutor said {said}", "that it would come back to this. Due since yesterday.", f"You asked for this {said}",
                "“an accrual is only recorded when it is paid”. You were sure of it. Due today.",
                "This has gone wrong 3 times, the last on"):
        assert why in now, (why, now)
    assert text(page, "#dueMore") == "3 more due after these: the tutor takes 4 a session"
    assert "The tutor will also check 4 things" in page.js("$('#startNext').textContent"), "nor does the start page promise more"
    again = len(memory.topics_due(progress(sid), limit=1000, left=memory.days_left(sid)))
    assert again > 8 and text(page, "#dueTopics") == f"Topics to try again, if there's time: the first 8 of {again}", text(page, "#dueTopics")
    assert text(page, "#dueLater") == "Coming back later: 3"
    shot(page, "next-time")
    for part in ("#dueMore", "#dueTopics", "#dueLater"):
        page.click(f"{part} > summary")
    assert names(page, "#dueMore ul") == ["Northwind Repairs pays $900 of rent in advance: what is the entry in October?",
                                          "Units of production: two methods with the same numbers", "Something left open"]
    more, later = text(page, "#dueMore"), text(page, "#dueLater")
    assert "You needed help with it on" in more and "You missed it on" in more and f"Left open {said}" in more, more
    assert "Back tomorrow." in later and "You got it by yourself yesterday, 2 of 3 times. Back on" in later, later
    assert "You did it with support on" in text(page, "#dueTopics")
    whole = text(page, "#view-progress")
    for answer in ("Credit the liability", "Debit prepaid rent", "$6,000", "$310", "It raises it"):
        assert answer not in whole, "the answers aren't on show"
    page.click("#dueNow li:nth-child(3) summary")
    assert "Credit the liability, debit the expense." in text(page, "#dueNow li:nth-child(3)")

    why = text(page, "#gapsWhy")
    assert "comes back the next day" in why and "3 days and then 9" in why and why.endswith("1 thing has stuck so far."), why
    page.js("state.detail.memory.gaps = [1, 1, 3]; renderProgress()")
    why = text(page, "#gapsWhy")
    assert "With the exam this close" in why and "1 days" not in why, why

    # Got by themselves minutes after it went on the list, or missed again since: that isn't one of the three times.
    before = progress(sid)
    ask = "How is a gift to a customer recorded? As advertising."
    item, _ = memory.add_review(sid, "question", ask, session_id="s9")
    for again in (False, True):
        memory.record_review(sid, item["id"], "alone", "s10" if again else "s9")
        if again:
            memory.add_review(sid, "question", ask, session_id="s11")
        page.js("(async () => { state.detail = null; await refreshDetail(); })()")
        row(page, "#dueLater li", "How is a gift to a customer recorded?")
        assert text(page, "#row").split("? ")[1].startswith("You missed it, or needed help with it, today. Back tomorrow."), \
            (again, text(page, "#row"))
    store.save_progress(sid, before)
    print("ok  next time: where they left off, and what comes back, why and when, without its answer; the gaps in plain words")


def check_take_off(page):
    sid = at(page)
    before = progress(sid)
    page.js("$('#dueNow li:nth-child(2) .ghost').focus()")
    page.key("Enter")
    page.wait("$('#dueNow').children.length === 4 && $('#dueNow li:nth-child(2) .name').textContent.startsWith('Accrued')")
    assert notice(page).startswith("Off the list: What the difference")
    page.wait("$('#dueNow li:nth-child(2)').contains(document.activeElement)")  # the keyboard goes on with the next one
    assert text(page, "#dueMore").startswith("2 more due")
    assert next(i for i in progress(sid)["review"] if i["id"] == "r7")["removed"]
    undo(page)
    page.wait("$('#dueNow li:nth-child(2) .name').textContent.startsWith('What the difference')")
    assert progress(sid) == before

    page.js("$('#askInput').focus()")
    page.key("Enter")  # (nothing in it)
    page.send("Input.insertText", text="  how a lease is split into interest and principal ")
    page.key("Enter")
    page.wait("$('#dueNow').textContent.includes('How a lease is split into interest and principal')")
    assert page.js("[$('#askInput').value, document.activeElement.id]") == ["", "askInput"] and "next time" in notice(page)
    item = progress(sid)["review"][-1]
    assert (item["kind"], item["from"], item["due"]) == ("promise", "", day(0)), item
    page.js("testNet.down = '/review'")
    write(page, "#askInput", "What a sinking fund is for")
    page.click("#askForm button")
    page.wait("$('.notice.error')")
    assert page.js("$('#askInput').value") == "What a sinking fund is for", "what couldn't be sent is still there"
    print("ok  something is taken off the list and put back, with the keyboard too, and they can add what they want to be asked")


def check_topics(page):
    at(page)
    all_of_them = topics()
    counts = {s: sum(t["status"] == s for t in all_of_them) for s in dict.fromkeys(t["status"] for t in all_of_them)}
    done = counts["Demonstrated"] + counts["Retention confirmed"]
    assert text(page, "#topicsTotal") == f"{done} of 400 topics demonstrated"
    assert page.js("$('#topicsTotal .meter span').style.width") == f"{done / 4}%"
    parts = each(page, ".part", "[e.querySelector('summary').innerText.split(/\\s*\\n\\s*/), e.open]")
    assert len(parts) == 8 and parts[0] == [["A1 Recording", "50 of 50 demonstrated"], False], parts[0]
    assert [name for (name, _), is_open in parts if is_open] == ["A2 Receivables"], "only what is under way is open"
    assert count(page, ".topic") == 50
    row(page, ".topic", "Bad debts: the journal entry")
    seen, t = text(page, "#row"), next(t for t in all_of_them if t["topic"] == "Bad debts: the journal entry")
    assert t["note"] in seen and t["words"] not in seen and page.js("$('#row select').value") == t["status"], seen
    assert max(each(page, ".topic", "e.offsetHeight")) < 70, "two lines each, until opened"
    page.click("#row summary")
    assert f"You said: “{t['words']}”" in text(page, "#row")

    # A note that is wrong is put right where it stands, or taken away.
    page.click("#row .note button")
    assert page.js("document.activeElement === $('#row textarea') && $('#row textarea').value") == t["note"]
    assert not visible(page, "#row .note-form .pick")
    page.js("$('#row textarea').select()")
    page.send("Input.insertText", text="Got the entry right, but not the reason.")
    page.key("Enter")
    page.wait("$('#sections').textContent.includes('not the reason') && !$('#sections .editing')")
    assert notice(page) == "Note put right: Bad debts: the journal entry"
    row(page, ".topic", "Bad debts: the journal entry")
    assert page.js("document.activeElement === $('#row summary')")
    page.click("#row summary")
    seen = text(page, "#row")
    assert "You put this note right today." in seen and t["words"] in seen and page.js("$('#row select').value") == t["status"], seen
    undo(page)
    page.wait("!$('#sections').textContent.includes('not the reason')")
    row(page, ".topic", "Bad debts: the journal entry")
    page.js("$('#row summary').click(); $('#row .note button').click(); $('#row textarea').value = ''")
    page.click("#row .note-form .row > button:last-child")
    note = "[...document.querySelectorAll('.topic')].find((r) => r.innerText.includes('Bad debts: the journal entry')).querySelector('.note')"
    page.wait(f"!$('#sections .editing') && !{note}")
    assert notice(page) == "Note taken away: Bad debts: the journal entry"
    undo(page)
    page.wait(note)
    page.click("#statusMeans > summary")
    assert count(page, "#statusMeans dd") == 5 and "You did it by yourself, on a problem" in text(page, "#statusMeans")

    page.click(".part:nth-child(3) > summary")
    assert count(page, ".topic") == 100
    page.js("$('.part:nth-child(3) > summary').focus()")
    page.key("Enter")
    assert count(page, ".topic") == 50, "folded again, with the keyboard"

    def pick(status):
        page.click(f'#statusPicks [data-status="{status}"]')
        return each(page, "#statusPicks [aria-pressed=true]", "e.dataset.status")
    assert pick("In progress") == ["In progress"]
    assert page.js("[...document.querySelectorAll('.topic select')].every((s) => s.value === 'In progress')")
    assert pick("Practised with support") == ["In progress", "Practised with support"], "more than one at a time"
    both = counts["In progress"] + counts["Practised with support"]
    said = text(page, "#topicsFound")
    assert said == f"{both} of 400 topics marked In progress or Practised with support.", said
    assert count(page, ".topic") == both and count(page, ".part") == 2
    shot(page, "topics-picked")
    assert pick("In progress") == ["Practised with support"] and pick("Practised with support") == []
    assert each(page, ".part", "e.open") == [False, True, *[False] * 6], "as they left them"
    print("ok  topics by section with how far each has got, the tutor's note, their own words, and what each status means")


def check_put_back(page):
    """What is changed in a row by hand, and then isn't changed after all: the row is as it was."""
    at(page)
    name = "Bad debts: the journal entry"
    row(page, ".topic", name)
    status = page.js("$('#row select').value")
    page.js("$('#row summary').click(); $('#row .note button').click()")
    page.click("#row .note-form .ghost")
    page.wait("!$('#sections .note-form')")
    row(page, ".topic", name)
    assert page.js("document.activeElement === $('#row .note summary')"), "Cancel gives the note back"

    def undo_at_once(work):
        """Undo is pressed before the page has asked again how things are."""
        page.js("calls.length = 0; testNet.hold = '/subjects/[^/]+$'")
        work()
        notice(page)
        page.click(".notice:last-child button")
        page.wait("calls.filter(([how, url]) => how === 'GET' && /\\/subjects\\/[^/]+$/.test(url)).length === 2")
        page.js("testNet.hold = ''")
        page.wait("!$('.notice')")
        row(page, ".topic", name)
        assert page.js("[!!$('#row .note'), !!$('#row .note-form'), $('#row select').value]") == [True, False, status]

    def take_note_away():
        page.js("$('#row .note summary').click(); $('#row .note button').click(); $('#row textarea').value = ''")
        page.click("#row .note-form .row > button:last-child")

    undo_at_once(take_note_away)
    undo_at_once(lambda: page.js("""(() => { const s = $('#row select'); s.value = s.value === 'Demonstrated' ? 'Not started'
        : 'Demonstrated'; s.dispatchEvent(new Event('change', { bubbles: true })); })()"""))
    print("ok  a note or a status that isn't changed after all, by Cancel or an Undo however quick, is shown as it was")


def check_search(page):
    at(page)
    page.js("""window.made = window.said = 0; new MutationObserver((all) => { for (const { addedNodes } of all)
        for (const n of addedNodes) if (n.nodeType === 1) made += n.matches('.topic') ? 1 : n.querySelectorAll('.topic').length; })
        .observe($('#sections'), { childList: true, subtree: true });
        new MutationObserver(() => { said++; }).observe($('#topicsFound'), { childList: true })""")
    page.js("""(async (box) => { box.focus(); for (const letter of "what has to be disclosed") {
        box.value += letter; box.dispatchEvent(new Event("input")); await new Promise((done) => setTimeout(done, 10)); }
        })($('#topicFind'))""")
    page.wait("$('#topicsFound').textContent === '40 of 400 topics with “what has to be disclosed”.'")
    assert count(page, ".topic") == 40 and page.js("made") < 200, page.js("made")
    assert page.js("said") < 6, "a screen reader would hear the number of finds at every letter"
    assert page.js("document.activeElement.id") == "topicFind"

    def find(words):
        page.js("$('#topicFind').select()")
        page.send("Input.insertText", text=words)
        page.wait(f"$('#topicsFound').textContent.includes({json.dumps(words)})")
        return int(text(page, "#topicsFound").split(" ")[0].replace("No", "0"))
    has = [" ".join(t.get(k, "") for k in ("section", "module", "topic", "note", "words")).lower() for t in topics()]
    assert find("CREDIT factoring") == sum("credit" in t and "factoring" in t for t in has), "every word counts, wherever it is"
    many = find("entry")
    assert many == sum("entry" in t for t in has) > 60 and count(page, ".topic") <= 60
    folded = each(page, ".part:not([open]) .far b", "e.textContent")
    assert folded and all(b.endswith(" found") for b in folded), "the sections there is no room for say how many they have"
    page.click(".part:not([open]) > summary")
    assert count(page, ".part:not([open])") == len(folded) - 1
    assert find("zebra") == 0 and page.js("$('#sections').children.length") == 0
    page.click("#topicsAll")
    assert page.js("[$('#topicFind').value, document.activeElement.id, $('#topicsFound').textContent]") == ["", "topicFind", ""]
    assert count(page, ".topic") == 50 and not visible(page, "#topicsAll")
    print("ok  the search finds every word wherever it is, and doesn't draw the whole list for each letter")


def check_status(page):
    from tutor import store

    sid = at(page)

    def choose(status):
        """With the mouse, in the row marked #row."""
        page.js(f"""(() => {{ const s = $('#row select'); s.dispatchEvent(new PointerEvent("pointerdown", {{ bubbles: true }}));
            s.value = {json.dumps(status)}; s.dispatchEvent(new Event("change", {{ bubbles: true }})); }})()""")

    def saved(name):
        return next(t for t in progress(sid)["topics"] if t["topic"] == name)["status"]

    def counted():
        """The page says how many there are in the tracker."""
        done = sum(t["status"] in ("Demonstrated", "Retention confirmed") for t in progress(sid)["topics"])
        page.wait(f"$('#topicsTotal').textContent.startsWith('{done} of')")
        return done

    were = counted()
    name, before = "Sales on account: when it is recorded", progress(sid)
    row(page, ".topic", name)
    choose("Demonstrated")
    page.wait(f"$('#topicsTotal').textContent.startsWith('{were + 1} of')")
    row(page, ".topic", name)
    page.click("#row summary")
    was, now = next(t for t in topics() if t["topic"] == name), text(page, "#row")
    assert saved(name) == "Demonstrated" and page.js("$('#row select').className") == "st-Demonstrated"
    assert "You set this yourself today." in now and was["note"] in now and was["words"] in now, now
    assert notice(page) == f"Set to “Demonstrated”: {name}"
    shot(page, "status")
    undo(page)
    page.wait("$('#row')?.isConnected !== true")
    assert progress(sid) == before
    store.set_topic(sid, was["module"], name, "Demonstrated", was["note"], "20261116-180000-0002")  # the tutor, with the same note
    page.js("refreshDetail()")
    page.wait(f"$('#topicsTotal').textContent.startsWith('{were + 1} of')")
    row(page, ".topic", name)
    now = text(page, "#row")
    assert "You set this yourself" not in now and was["note"] in now and page.js(f"$('#row').innerText.includes(sayDate({day(0)!r}))"), now
    store.save_progress(sid, before)
    page.js("refreshDetail()")
    page.wait(f"$('#topicsTotal').textContent.startsWith('{were} of')")
    print("ok  a status is changed in place, keeps the tutor's note, and can be taken back")

    page.click('#statusPicks [data-status="In progress"]')
    name = "Bad debts: where it goes in the statements"
    row(page, ".topic", name)
    page.js("calls.length = 0; $('#row select').focus()")
    for _ in range(2):
        page.key("ArrowDown")  # through "Practised with support"
    page.wait("$('#sections').textContent.includes('You set this yourself today')")
    assert page.js("calls.filter(([how]) => how === 'PUT').length") == 1 and saved(name) == "Demonstrated"
    row(page, ".topic", name)
    assert page.js("document.activeElement === $('#row select') && $('#row select').value") == "Demonstrated", \
        "it stays where it is, and in the keyboard's reach, although it isn't in progress any more"
    undo(page)
    page.click('#statusPicks [data-status="In progress"]')

    row(page, ".topic", name)
    page.js("testNet.down = '/topic'")
    choose("Not started")
    page.wait("$('.notice.error')")
    assert page.js("$('#row select').value") == "In progress" == saved(name)
    assert "is still “In progress”. Can't reach the app" in notice(page)
    page.js("testNet.down = ''; testNet.hold = '/topic'; calls.length = 0")
    page.js("document.querySelectorAll('.notice').forEach((n) => n.remove())")
    choose("Demonstrated")
    page.wait("calls.some(([how]) => how === 'PUT')")
    choose("In progress")  # after all, while the first is still on its way
    page.js("testNet.hold = ''")
    page.wait("calls.filter(([how]) => how === 'PUT').length === 2")
    page.wait("$('#sections').textContent.includes('You set this yourself today')")
    row(page, ".topic", name)
    assert page.js("$('#row select').value") == "In progress" == saved(name)

    page.js("testNet.hold = '/topic'; calls.length = 0; document.querySelectorAll('.notice').forEach((n) => n.remove())")
    choose("Demonstrated")
    page.wait("calls.length === 1")
    page.js("testNet.hold = ''; $('#row select').focus()")
    while not page.js("!!$('.notice')"):  # it is saved while they are still looking at the others with the arrow keys
        page.key("ArrowDown")
        page.key("ArrowUp")
    assert counted() == were + 1
    print("ok  the arrow keys save once, a failure is said and put right, and the last choice counts")


def check_refresh(page):
    from tutor import memory, store

    sid = at(page)
    page.click("#dueMore > summary")
    page.click(".part:nth-child(5) > summary")
    write(page, "#askInput", "half a que")
    write(page, "#newNote textarea", "don't re")
    row(page, "#notes > li", "read the chapter")
    page.click("#row .acts button")
    write(page, "#row textarea", " yet")
    page.js("""$('#row textarea').setSelectionRange(6, 9); $('#row textarea').scrollIntoView({ block: "center" });
        window.same = [$('.part:nth-child(5) .topic'), $('#dueNow li')];
        window.top0 = $('#row textarea').getBoundingClientRect().top""")
    # What the tutor of a session does meanwhile, on this device or another.
    store.set_topic(sid, "A1-M1 Debits and credits", "Debits and credits: when it is recorded", "Retention confirmed",
                    "Got it again.", "s9")
    memory.add_review(sid, "promise", "How a van is traded in? Take the old one off the books first.", session_id="s9")
    memory.save_note(sid, "Read long numbers out one digit at a time.")
    store.add_log(sid, "29991231-180000-0001", ["C1-M2 Wages"], "Wages at the end of the month.", 40)
    page.js("refreshDetail()")
    page.wait("$('#past li .what').textContent.includes('Wages at the end')")
    page.wait("$('#notes').textContent.includes('one digit at a time')")
    row(page, "#dueNow > li", "How a van is traded in?")  # (tomorrow by its date, but "next time" can be today)
    assert "The tutor said today that it would come back to this. Due next time." in text(page, "#row"), text(page, "#row")
    page.js("$('#row').removeAttribute('id'); $('#notes .editing').id = 'row'")
    assert page.js("$('#askInput').value + $('#newNote textarea').value") == "half a quedon't re"
    assert page.js("[$('#row textarea').value, document.activeElement === $('#row textarea'), document.activeElement.selectionStart]") == [
        "Never assume that I have read the chapter. yet", True, 6]
    assert page.js("$('#dueMore').open && $('.part:nth-child(5)').open")
    assert page.js("same.every((n) => n.isConnected)"), "what hasn't changed isn't drawn again"
    assert abs(page.js("$('#row textarea').getBoundingClientRect().top - top0")) < 2, "nor moved under their hands"

    memory.save_note(sid, "Never assume that I have read anything.", "n1")  # by the tutor, while they are changing it
    page.js("refreshDetail()")
    page.wait("state.detail.memory.notes.some((n) => n.text.endsWith('read anything.'))")
    assert page.js("$('#row textarea').value").endswith("read the chapter. yet"), "what they are writing isn't replaced"
    memory.delete_note(sid, "n1")
    page.js("refreshDetail()")
    page.wait("!state.detail.memory.notes.some((n) => n.id === 'n1')")
    assert page.js("$('#row textarea').value").endswith(" yet")
    page.key("Enter")
    page.wait("!$('#notes .editing') && $('#notes').textContent.includes('the chapter. yet')")
    forgive(page, "/notes/n1")
    assert [n["by"] for n in memory.notes(progress(sid)) if n["text"].endswith(" yet")] == ["learner"]
    at(page, NEW_COURSE)
    assert page.js("$('#askInput').value + $('#newNote textarea').value") == "", "another subject starts clean"
    print("ok  what is typed, open, in focus and in view stays when the tutor changes something meanwhile")


def check_notes(page):
    from tutor import memory

    sid = at(page)
    rows = each(page, "#notes li", "e.innerText")
    assert "for all your subjects" in rows[0] and "From the tutor" in rows[0], rows
    before = memory.notes(progress(sid))
    write(page, "#newNote textarea", "Read the question out loud first.")
    page.click("#newNote .pick")
    page.key("Tab")
    page.key("Enter")
    page.wait("$('#notes').textContent.includes('Read the question out loud first.')")
    assert page.js("[$('#newNote textarea').value, $('#newNote input').checked]") == ["", False]
    mine = [(n["scope"], n["by"]) for n in memory.notes(progress(sid)) if n["text"].startswith("Read the question")]
    assert mine == [("all", "learner")], mine
    row(page, "#notes > li", "Read the question")
    page.click("#row .acts button")
    assert page.js("document.activeElement === $('#row textarea') && $('#row input').checked")
    page.js("$('#row textarea').select()")
    page.send("Input.insertText", text="Nothing of this")
    page.click("#row .note-form .ghost")
    page.wait("!$('#notes .editing')")
    assert "Nothing of this" not in text(page, "#notes") and page.js("document.activeElement.textContent") == "Edit"
    row(page, "#notes > li", "Read the question")
    page.click("#row .acts button")
    page.js("$('#row textarea').select()")
    page.send("Input.insertText", text="Read the question out loud, twice.")
    page.click("#row .note-form .pick")
    page.click("#row .note-form .row > button:last-child")
    page.wait("!$('#notes .editing') && $('#notes').textContent.includes('twice.')")
    assert page.js("document.activeElement.getAttribute('aria-label')") == "Edit: Read the question out loud, twice."
    assert [n["scope"] for n in memory.notes(progress(sid)) if n["text"].endswith("twice.")] == ["subject"]
    row(page, "#notes > li", "twice.")
    page.click("#row .acts button:last-child")
    page.wait("!$('#notes').textContent.includes('twice.')")
    assert notice(page) == "Deleted: Read the question out loud, twice." and memory.notes(progress(sid)) == before
    undo(page)
    page.wait("$('#notes').textContent.includes('twice.')")
    print("ok  how they like to be taught: whose each note is, add, change in place, delete and undo")


def check_past(page):
    at(page)
    log = page.js("state.detail.progress.log.length")
    assert page.js("$('#past').children.length") == 5 and text(page, "#pastAll") == f"Show all {log}"
    assert page.js("$('#past').getBoundingClientRect().bottom < $('#topicsTitle').getBoundingClientRect().top"), "not below hundreds of topics"
    page.js("$('#pastAll').focus()")
    page.key("Enter")
    assert page.js("$('#past').children.length") == log and page.js("$('#past').children[5].contains(document.activeElement)")
    assert page.js("$('#pastAll').getAttribute('aria-expanded')") == "true"
    last = page.js("[...document.querySelectorAll('#past li')].slice(-3).map((r) => r.querySelectorAll('button').length)")
    assert last == [1, 0, 0], "one from before sessions were kept can't be opened"
    page.click("#pastAll")
    assert page.js("$('#past').children.length") == 5
    when, line = page.js("[$('#past .name').textContent, $('#past .muted').textContent]")
    assert line == "1h 35m · A1-M1 Debits and credits", line
    assert when.split(",")[0] in ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"), when
    page.click("#past li:nth-child(1) button")
    page.wait("state.view === 'session' && $('#transcript').textContent.includes('at the outstanding cheques')")
    page.click("#backClose")
    page.wait("state.view === 'progress' && !state.sessionId")
    page.click("#past li:nth-child(2) button")  # its record is gone
    page.wait("$('.notice.error')")
    assert page.js("state.view") == "progress" and "record" in notice(page), notice(page)
    forgive(page, "/record")

    page.click("#past li:nth-child(3) button")
    page.wait("state.view === 'session' && $('#transcript').textContent.includes('Something private.')")
    page.click("#backDelete")
    page.click("#eraseDlg [value=cancel]")
    page.wait("!$('#eraseDlg').open")
    assert page.js("state.view === 'session' && !!state.sessionId")
    page.click("#backDelete")
    page.click("#eraseBtn")
    page.wait("state.view === 'progress' && !state.sessionId && !$('#eraseDlg').open")
    third = "$('#past li:nth-child(3)')"
    page.wait(f"{third}.textContent.includes('You deleted what was said in it today.')")
    assert page.js(f"{third}.querySelector('button')") is None and "Session 28." in page.js(f"{third}.textContent")
    assert notice(page).startswith("Deleted: the conversation of ") and "1h 31m" in notice(page), notice(page)
    print("ok  past sessions: five of them or all, each to look back at, and what was said in one can be deleted")


def check_import(page):
    sid = at(page)
    had = progress(sid)["topics"]
    give(page, "my topics.csv", "Section,Module,Topic,Status\nE1 Leases,E1-M1 Leases,Lease term,In progress\nE1 Leases,E1-M1 Leases,"
         "Interest and principal,Mastered\nA1 Recording,A1-M1 Debits and credits,Debits and credits: the journal entry,\n")
    page.wait("$('#bringInSays').textContent.startsWith('2 topics added')")
    assert text(page, "#bringInSays") == ("2 topics added from “my topics.csv”: 2 in E1 Leases. 1 was here already and stays as it was. "
        "The app doesn't know the status “Mastered”, so new topics with it count as not started. It goes by the five names under "
        "Topics."), text(page, "#bringInSays")
    assert page.js("$('.part:last-child').open") and count(page, ".part") == 9
    assert len(progress(sid)["topics"]) == len(had) + 2
    shot(page, "import")
    undo(page)
    page.wait("document.querySelectorAll('.part').length === 8")
    assert progress(sid)["topics"] == had and text(page, "#bringInSays") == "Taken out again."
    give(page, "same.csv", "Module,Topic\nA1-M1 Debits and credits,Debits and credits: the journal entry\n")
    page.wait("$('#bringInSays').textContent.startsWith('Nothing to add')")
    give(page, "costs.csv", "Date,Amount\n2026-01-01,900\n")
    page.wait("$('#bringInSays').className === 'problem'")
    assert "“costs.csv” couldn't be used." in text(page, "#bringInSays") and "Module and Topic" in text(page, "#bringInSays")
    forgive(page, "/import-topics")
    print("ok  a list of topics: what came in and where, what was there, what wasn't understood, and Undo")


def check_other_statuses(page):
    """A list with other statuses than here, as somebody has who marks in a spreadsheet what is done."""
    def marked(*rows):
        return "Module,Topic,Status\n" + "".join(f'"{module}","{topic}",{status}\n' for module, topic, status in rows)

    sid = at(page)
    before = progress(sid)["topics"]
    behind = ("A1-M1 Debits and credits", "Debits and credits: the journal entry", "In progress")
    give(page, "marked.csv", marked(*(("C1-M1 Purchases on account", f"Purchases on account: {a}", "Demonstrated") for a in ASPECTS[:6]),
                                    behind, ("C1-M2 Wages", "Wages: the journal entry", "")))
    page.wait("$('#bringInChanged button')")
    assert text(page, "#bringInSays") == (
        "Nothing to add: the topics in “marked.csv” are all here already, 7 of them with another status."), text(page, "#bringInSays")
    seen = each(page, "#bringInChanged li", "e.textContent")
    assert seen[0] == "Debits and credits: the journal entry: Demonstrated here, In progress in the list", "what it sets back first"
    assert seen[1] == "Purchases on account: when it is recorded: Not started here, Demonstrated in the list", seen
    assert seen[5:] == ["and 2 more. 1 of the 7 is further on here than in the list."], seen
    assert progress(sid)["topics"] == before and text(page, "#bringInChanged button") == "Take over 7 changed statuses"
    shot(page, "other-statuses")
    page.click("#bringInChanged button")
    page.wait("$('#bringInSays').textContent === '7 changed statuses taken over from “marked.csv”.'")
    assert notice(page) == "7 changed statuses taken over." and count(page, "#bringInChanged *") == 0
    assert page.js("document.activeElement.id") == "bringInBtn", "the keyboard isn't sent to the top of the page"
    page.wait("[...document.querySelectorAll('.part')].some((p) => p.textContent.includes('6 of 50 demonstrated'))")
    page.js("showTopics({ words: ['debits', 'journal'] })")
    row(page, "#sections .topic", behind[1])
    now, was = text(page, "#row"), next(t for t in before if t["topic"] == behind[1])
    assert "From the list you brought in today." in now and was["note"] in now, now
    assert page.js(f"$('#row select').value === 'In progress' && $('#row').innerText.includes(sayDate({was['updated']!r}))"), now
    page.js("showAllTopics()")
    undo(page)
    page.wait("$('#bringInSays').textContent === 'The statuses are as they were.'")
    assert progress(sid)["topics"] == before

    give(page, "one.csv", marked(behind))
    page.wait("$('#bringInChanged button')")
    assert text(page, "#bringInSays").endswith("are all here already, with another status.")
    assert text(page, "#bringInChanged button") == "Take over 1 changed status" and count(page, "#bringInChanged li") == 1
    give(page, "both.csv", marked(behind, ("E1-M1 Leases", "Lease term", "")))
    page.wait("$('#bringInSays').textContent.startsWith('1 topic added') && $('#bringInChanged button')")
    undo(page)
    page.wait("$('#bringInSays').textContent === 'Taken out again.'")
    assert count(page, "#bringInChanged *") == 0, "all of the list"

    page.js("testNet.hold = '/statuses'")  # and the next list is there before the answer about this one
    give(page, "one.csv", marked(behind))
    page.wait("$('#bringInChanged button')")
    page.click("#bringInChanged button")
    give(page, "two.csv", marked(("C1-M2 Wages", "Wages: the journal entry", "Demonstrated")))
    page.wait("$('#bringInSays').textContent.includes('two.csv') && $('#bringInChanged button')")
    page.js("testNet.hold = ''")
    assert notice(page) == "1 changed status taken over."
    page.wait(f"state.detail.progress.topics.find((t) => t.topic === {json.dumps(behind[1])}).status === {json.dumps(behind[2])}")
    assert "two.csv" in text(page, "#bringInSays") and text(page, "#bringInChanged li").startswith("Wages"), "what is offered now stays"
    undo(page)
    give(page, "one.csv", marked(behind))
    page.wait("$('#bringInChanged button')")
    at(page, NEW_COURSE)
    assert count(page, "#bringInChanged *") == 0, "it was for the other subject"
    print("ok  statuses that differ in a list: some of them, one button that takes them over, and Undo")


def check_late_answer(page):
    """Another subject is chosen before the answer comes."""
    def choose_another():
        page.wait("calls.some(([how]) => how === 'DELETE' || how === 'POST')")
        page.js(f"setSubject(state.subjects.find((s) => s.name === {json.dumps(NEW_COURSE)}).id)")
        page.wait("state.detail")
        page.js("testNet.hold = ''")

    sid = at(page)
    had = progress(sid)["topics"]
    page.js("testNet.hold = '/import-topics'")
    give(page, "late.csv", "Module,Topic\nE1-M1 Leases,Lease term\n")
    choose_another()
    assert notice(page) == "1 topic added." and len(progress(sid)["topics"]) == len(had) + 1
    undo(page)
    assert progress(sid)["topics"] == had and text(page, "#bringInSays") == "", "that is said where it was asked for"

    sid = at(page)
    page.js("testNet.hold = '/review/'")
    page.click("#dueNow li:nth-child(1) .ghost")
    choose_another()
    assert notice(page).startswith("Off the list")
    assert page.js("$('#dueNow').children.length === 0 && $('#leftOff button').checkVisibility()"), "nothing of the one before"
    undo(page)
    assert not [i for i in progress(sid)["review"] if i.get("removed") and i["id"] != "r12"], "and Undo is for the one it was done in"
    print("ok  an answer that comes after another subject was chosen changes nothing on the page")


# ---------------------------------------------------------------------------
# A book club
# ---------------------------------------------------------------------------

def check_notebook(page):
    from tutor import store

    club = at(page, CLUB)
    assert each(page, "#view-progress > .panel:not(.hidden) h2", "e.textContent") == [
        "Notebook", "Threads left open", "How I like to talk", "Past conversations"]
    titles = each(page, ".idea h3", "e.textContent")
    assert titles == [i["title"] for i in reversed(ideas())] and each(page, ".idea", "e.open") == [True] + [False] * 11
    first, idea = text(page, ".idea"), ideas()[-1]
    assert "poem · 3 quotes · a draft of 13 words" in first and " ".join(idea["idea"].split()) in first, first
    for q in idea["quotes"]:
        when = page.js(f"fmtDate({json.dumps(q['when'][:10])}, {{ month: 'short', day: 'numeric' }})")
        assert f"“{q['text']}” {when}" in first, (q, first)
    assert "From The Odyssey, book 2; The Odyssey, book 19" in first and "How it read before (2)" in first
    assert idea["earlier"][0]["idea"] not in first
    page.click(".idea .earlier summary")
    assert each(page, ".idea .earlier p", "e.textContent.slice(0, 20)")[:2] == ["Being a stranger at ", "Something about the "]
    shot(page, "notebook")

    write(page, "#ideaFind", "weaving clock")
    page.wait("document.querySelectorAll('.idea:not(.hidden)').length === 8")  # in the second quote of two in three
    page.js("$('#ideaFind').select()")
    page.send("Input.insertText", text="ram")
    page.wait("document.querySelectorAll('.idea:not(.hidden)').length === 1")
    assert text(page, ".idea:not(.hidden) mark") == "ram" and "What the shepherd owes" in text(page, ".idea:not(.hidden)")
    page.js("$('#ideaFind').select()")
    page.send("Input.insertText", text="zebra")
    page.wait("$('#ideasNone').textContent === 'No idea has “zebra” in it.'")
    page.js("$('#ideaFind').select()")
    page.key("Delete")
    page.wait("document.querySelectorAll('.idea:not(.hidden)').length === 12")
    file = page.js("fetch($('#ideasExport').href).then((r) => r.text())")
    assert file.startswith(f"# Writing ideas: {CLUB}") and "He comes in by the back door" in file

    page.click(".idea .acts button:nth-child(2)")
    page.js("$('.idea form input').select()")
    page.send("Input.insertText", text="Home, as a stranger")
    page.key("Enter")
    page.wait("$('.idea h3').textContent === 'Home, as a stranger' && $('.idea').contains(document.activeElement)")
    before = store.load_ideas(club)
    page.click(".idea .acts button:nth-child(3)")
    page.wait("document.querySelectorAll('.idea').length === 11")
    assert notice(page) == "Removed: Home, as a stranger"
    undo(page)
    page.wait("$('.idea h3').textContent === 'Home, as a stranger'")
    assert store.load_ideas(club) == before
    assert each(page, "#past li", "e.querySelectorAll('.what > *').length") == [3, 3, 3, 2, 4], "no empty line for one without a length"
    threads = text(page, "#view-progress > .panel:has(#threadsTitle)")
    assert "Where you left off yesterday Whether Penelope knows." in threads, threads
    assert "You have read up to The Odyssey, book 19." in threads and "would keep" not in threads, threads
    assert names(page, "#threads") == ["Why Telemachus is sent away just before his father comes", "The nurse and the scar"]
    print("ok  the notebook: every quote with its day, how an idea read before, search, a file of it all, rename and remove")


def check_draft(page):
    from tutor import store

    club, box, says = at(page, CLUB), ".idea:first-child textarea", "$('.idea:first-child .draft .muted').textContent"

    def draft():
        return next(i for i in store.load_ideas(club) if i["id"] == "idea-12")["draft"]

    def patches():
        return page.js("calls.filter(([how, , body]) => how === 'PATCH' && body.includes('draft')).length")
    for words in (" Only", " the", " dog", "."):
        write(page, box, words)
    assert page.js(says) == "Saving…"
    page.wait(f"{says} === 'Saved'")
    assert draft().endswith("Nobody looks up. Only the dog.") and patches() == 1, (draft(), patches())
    assert "a draft of 16 words" in text(page, ".idea summary") and page.js("document.activeElement.tagName") == "TEXTAREA"

    # The tutor adds a line to it while they write in the middle.
    store.save_idea(club, idea_id="idea-12", draft="The nurse knows the scar.")
    page.js(f"$('{box}').setSelectionRange(2, 2)")
    write(page, box, " always", at_end=False)
    page.wait(f"{says} === 'Saved' && $('{box}').value.endsWith('The nurse knows the scar.')")
    assert draft().startswith("He always comes in") and page.js(f"$('{box}').value") == draft()
    assert page.js("document.activeElement.selectionStart") == 9, "the cursor hasn't moved"
    for pause in ("\nHe waits, ", "\n\n"):  # they stop there for a moment, and a line of the tutor's comes in below
        write(page, box, pause)
        page.wait(f"{says} === 'Saved' && localStorage.getItem('tutor.drafts') === null")
        store.save_idea(club, idea_id="idea-12", draft="The tutor's line.")
        page.js("refreshDetail()")
        page.wait(f"$('{box}').value.endsWith('line.')")
        write(page, box, "Mine.", at_end=False)
        page.wait(f"{says} === 'Saved' && localStorage.getItem('tutor.drafts') === null")
        assert "Mine.\nThe tutor's line." in draft(), f"what they type on goes into their own line: {draft()!r}"

    page.js("calls.length = 0; testNet.hold = '/ideas/'")
    write(page, box, "\nAnd then")
    page.wait("calls.length === 1")
    write(page, box, " she")
    page.js("testNet.hold = ''")
    page.wait(f"{says} === 'Saved'")
    assert draft().endswith("\nAnd then she"), "what was typed while it was being saved is saved after it"
    print("ok  a draft saves itself a moment after the last key, together with what the tutor adds to it")

    page.js("testNet.down = '/ideas/'")
    write(page, box, " sits down.")
    page.wait("$('.idea .problem button')")
    why = text(page, ".idea .problem")
    assert "Not saved yet. Can't reach the app" in why and "is kept in this browser" in why, why
    assert not draft().endswith("sits down.") and page.js(f"$('{box}').value").endswith("And then she sits down.")
    shot(page, "draft-unsaved")
    at(page)  # (where the connection is back)
    at(page, CLUB)
    page.wait("localStorage.getItem('tutor.drafts') === null")
    assert draft().endswith("she sits down.") and page.js(f"$('{box}').value") == draft() and not text(page, ".idea .problem")

    page.js("testNet.down = '/ideas/'")
    write(page, box, " At last.")
    page.wait("$('.idea .problem button')")
    page.reload()
    start(page)
    at(page, CLUB)
    page.wait("localStorage.getItem('tutor.drafts') === null")
    assert draft().endswith("she sits down. At last.") and draft().count("At last.") == 1, draft()
    assert page.js(f"$('{box}').value") == draft()
    write(page, box, " He weeps.")
    page.goto(URL + "openapi.json")  # left at once
    until = time.monotonic() + 30
    while not draft().endswith("At last. He weeps."):
        assert time.monotonic() < until, draft()
        time.sleep(0.05)
    page.goto(URL)
    start(page)
    at(page, CLUB)
    assert page.js(f"$('{box}').value") == draft()
    print("ok  what couldn't be saved is said, kept in this browser over a reload, and sent; closing the page saves too")

    whole = store.load_ideas(club)
    write(page, box, " Nobody")
    store.delete_idea(club, "idea-12")  # on another device
    page.wait("$('.idea .problem').textContent")
    assert "isn't in the notebook any more. Copy what you wrote" in text(page, ".idea .problem"), text(page, ".idea .problem")
    page.js("refreshDetail()")
    page.wait("state.detail.ideas.length === 11")
    kept = [words for words in each(page, ".idea textarea", "e.value") if words]
    assert len(kept) == 1 and kept[0].endswith("Nobody"), "their words stay on the page"
    store._write(store._ideas_path(club), {"ideas": whole})  # Undo, on that device
    write(page, ".idea:last-child textarea", " laughs.")
    page.wait("localStorage.getItem('tutor.drafts') === null")
    assert draft().endswith("He weeps. Nobody laughs.") and count(page, ".idea") == 12
    assert page.js("document.activeElement.value").endswith("Nobody laughs.") and not text(page, ".idea:focus-within .problem")
    forgive(page, "/ideas/idea-12")

    page.js("$('#ideaFind').focus()")
    page.send("Input.insertText", text="laughs")
    page.wait("document.querySelectorAll('.idea:not(.hidden)').length === 1")
    page.js("$('.idea:not(.hidden) textarea').select()")
    page.send("Input.insertText", text="Nobody says a word.")
    page.wait("localStorage.getItem('tutor.drafts') === null")
    assert draft() == "Nobody says a word." and visible(page, ".idea:focus-within"), "nor does a search take it from them"
    print("ok  the words of an idea that was removed elsewhere aren't taken off the page")


# ---------------------------------------------------------------------------
# Everywhere
# ---------------------------------------------------------------------------

def check_empty(page):
    from tutor import memory

    sid = at(page, NEW_COURSE)
    for css, words in {"#leftOff": "You haven't had a session in this subject yet.",
                       "#topics": "No topics yet. The tutor adds them", "#pastNone": "None yet. A session is listed here"}.items():
        assert words in text(page, css), text(page, css)
    assert text(page, "#leftOff button") == "Start a session"
    assert not visible(page, "#comesBack") and not visible(page, "#topicFind")
    page.js("state.detail.memory.notes = []; renderNotes()")
    said = text(page, "section[aria-labelledby=notesTitle]")
    assert "what you write here" in said and "Some" not in said and "any of them" not in said, f"there are none: {said}"
    shot(page, "empty")
    give(page, "list.csv", "Module,Topic\nPayroll,Gross pay\nPayroll,Overtime\nTaxes,Withholding\n")
    page.wait("document.querySelectorAll('.part').length === 2")
    assert not visible(page, "#topicsNone")
    assert text(page, ".part .name") == "Payroll" and count(page, ".part h3") == 0, "by module, without sections"
    undo(page)
    page.wait("$('#topicsNone').checkVisibility()")
    # Nothing due but topics: those are what comes back. Two are from a list that didn't say when.
    from tutor import store
    store.import_topics(sid, [{"module": "Payroll", "topic": "Gross pay"},
                              {"module": "Payroll", "topic": "Overtime", "status": "Demonstrated", "note": "Unit 2."},
                              {"module": "Payroll", "topic": "Tips", "status": "Practised with support"}])
    store.set_topic(sid, "Payroll", "Gross pay", "Practised with support", "With the table in view.", "s1")
    prog = progress(sid)
    prog["topics"][0]["updated"] = day(-3)
    for t in prog["topics"][1:]:
        t.pop("updated", None)
    store.save_progress(sid, prog)
    at(page, NEW_COURSE)
    page.wait("$('#dueTopics').open && $('#dueTopics .rows').children.length === 3")
    seen = text(page, "#dueTopics")
    for why in ("You did it with support on", "You marked it Demonstrated. Has it stuck?",
                "You marked it Practised with support. Now by yourself?"):
        assert why in seen, seen

    at(page, NEW_CLUB)
    assert "the tutor keeps it here, in your own words" in text(page, "#ideasNone") and not visible(page, "#ideasTools")
    assert text(page, "#pickUp button") == "Start a conversation" and "A conversation is listed here" in text(page, "#pastNone")
    assert len(memory.everywhere()) == page.js("$('#notes').children.length"), "what holds for every subject holds here too"
    print("ok  with nothing there yet, each part says what will be, and what to do for it")

    for name, box in ((NEW_COURSE, "#leftOff"), (NEW_CLUB, "#pickUp")):
        at(page, name)
        page.click(f"{box} button")
        page.wait(f"sessionOpen() && {IDLE}")
        page.js("(async () => { showView('progress'); await refreshDetail(); })()")
        assert count(page, f"{box} button") == 0 and "haven't had" not in text(page, box), text(page, box)
        page.js("endSession('end')")
        page.wait("state.ended")
    print("ok  seen from here, the first session is one that is under way, not one that is still to be started")


# What would be cut off, or stands out of its place. (Meant to be: a note that ends in "…" until it is opened, and by 8px a
# button without an edge, whose words end where the row does.)
TOO_WIDE = """[document.documentElement, $("#main"), ...document.querySelectorAll("#view-progress *")].filter((e) =>
    e.checkVisibility() && e.scrollWidth > e.clientWidth + (e.closest("#view-progress") ? 8 : 0)
    && getComputedStyle(e).display !== "inline" && getComputedStyle(e).textOverflow !== "ellipsis"
    && !e.matches("textarea, input, select, .sr-only"))
    .map((e) => `${e.id || e.className || e.tagName}: ${e.scrollWidth} in ${e.clientWidth}`)"""
SMALL = """[...document.querySelectorAll("#view-progress :is(button:not(.link), a, select, summary, .pick, textarea, "
    + "input:not([type=checkbox]))")].filter((e) => e.checkVisibility() && e.getBoundingClientRect().height < 40)
    .map((e) => `${e.id || e.textContent.trim()}: ${e.getBoundingClientRect().height}`)"""


def check_styles(page):
    """Other pages have a .part and a .note of their own: every rule of this tab's styles begins at something in the tab."""
    loose = page.js("""[...document.styleSheets].filter((s) => s.href?.includes("progress.css"))
        .flatMap((s) => [...s.cssRules]).flatMap((r) => (r.selectorText ? [r] : [...r.cssRules]))
        .flatMap((r) => r.selectorText.split(/,(?![^(]*\\))/)).map((s) => s.trim())
        .filter((s) => !s.startsWith("#") || !$(s.match(/^#[\\w-]+/)[0])?.closest("#view-progress"))""")
    assert loose == [], loose
    print("ok  what is styled here is only what is here")


def check_widths(page):
    long = "Whether a cheque that was written before the end of the month, but was only cashed after it, belongs in the balance of the " \
           "bank or in that of the books, and what a_name_without_a_single_place_to_break_it_does_to_the_row_that_it_is_shown_in"
    file = "Dubliners_with_an_introduction_and_the_editors_notes_scanned.pdf"
    for name in (BASICS, CLUB):
        at(page, name)
        page.js(f"""refreshDetail().then(() => {{
            state.detail.progress.left_off.next_start += " Before that, read on in {file}.";
            for (const i of state.detail.ideas) {{ i.idea += " {file}"; i.sources = ["{file}"]; i.quotes[0].text += " {file}"; }}
            if (state.detail.ideas[0]) state.detail.ideas[0].title = "{file}";
            renderProgress();
            for (const idea of document.querySelectorAll(".idea")) idea.open = true; }})""")
        assert "Before that, read on" in text(page, "#leftOff" if name == BASICS else "#pickUp")
        if name == BASICS:
            page.js(f"""state.detail.memory.due[0].from = ""; state.detail.memory.due[0].ask = {json.dumps(long)};
                state.detail.progress.topics[50].topic = {json.dumps(long[30:180])}; renderProgress()""")
        for width in WIDTHS:
            touch = width == 390
            page.size(width, 844 if touch else 900, touch=touch)
            page.send("Emulation.setTouchEmulationEnabled", enabled=touch)
            page.wait(f"matchMedia('(pointer: coarse)').matches === {json.dumps(touch)}")
            assert page.js(TOO_WIDE) == [], (name, width, page.js(TOO_WIDE))
            if touch:
                assert page.js(SMALL) == [], (name, page.js(SMALL))
                sizes = each(page, "#view-progress :is(input, select, textarea):not([type=checkbox], [hidden])",
                             "parseFloat(getComputedStyle(e).fontSize)")
                assert sizes and min(sizes) >= 16, "an iPhone zooms in on a box with smaller text"
            for part in ("top", "bottom"):
                page.js(f"$('#main').scrollTop = {0 if part == 'top' else 1e6}")
                shot(page, f"{'course' if name == BASICS else 'club'}-{width}-{part}")
        page.send("Emulation.setTouchEmulationEnabled", enabled=False)
        page.size(1280, 800)
    print("ok  it fits at 1440, 960 and 390 px, a file's long name too, and on a phone everything is big enough for a finger")


def check_quiz(page):
    sid = at(page)
    page.click("#dueNow li:nth-child(1) .acts button")
    page.wait(f"sessionOpen() && {IDLE} && $('.bubble.tutor')")
    name = "How a warranty is estimated?"
    assert text(page, "#sessionAbout") == f"Quiz me on this from my review list: {name}", text(page, "#sessionAbout")
    page.js("showView('progress')")
    row(page, ".topic", "Sales on account: the journal entry")
    page.click("#row .acts button")
    page.wait("state.view === 'session'")
    page.wait("[...document.querySelectorAll('.bubble.learner')].at(-1)?.textContent.includes("
              "'Quiz me on A2-M1 Sales on account: Sales on account: the journal entry')")
    page.wait(IDLE)

    page.js("settings.mode = 'ptt'; showView('progress'); $('#topicFind').focus()")
    page.key("Tab")
    page.key(" ")  # (which is for talking, everywhere else)
    assert page.js("[document.activeElement.getAttribute('aria-pressed'), listen.pttHeld]") == ["true", False]
    write(page, "#askInput", "What goodwill is")
    page.key("Enter")
    assert "the tutor knows" in notice(page)
    page.wait("$('#comesBack').textContent.includes('What goodwill is')")
    page.click("#past li:nth-child(2) button")
    page.wait("[...document.querySelectorAll('.notice .say')].some((n) => n.textContent.startsWith('End the session'))")
    assert page.js("sessionOpen() && state.view") == "progress"
    from tutor import shared
    assert len([s for s in shared.sessions.values() if s.subject_id == sid and not s.ended]) == 1, "and it goes on"
    print("ok  Quiz me starts a session on it, or says so in the one that is open; Space presses what the keyboard is on")


def start(page):
    """The requests the page makes, for the checks to count: [method, address, body]."""
    page.wait("state.subjects.length && state.view && !resuming")
    page.js("""window.calls = []; (() => { const real = window.fetch;
        window.fetch = (url, options = {}) => {
            calls.push([options.method || "GET", String(url), String(options.body)]);
            return real(url, options);
        }; })()""")


if __name__ == "__main__":
    with open_page(prepare, patience=60) as page:
        page.send("Emulation.setFocusEmulationEnabled", enabled=True)  # as in the window somebody is working in
        start(page)
        for check in (check_next_time, check_topics, check_put_back, check_search, check_status, check_past, check_take_off,
                      check_import, check_other_statuses, check_late_answer, check_notes, check_refresh, check_notebook,
                      check_empty, check_styles, check_widths, check_draft, check_quiz):
            check(page)
    print("All checks of the Progress tab passed.")
