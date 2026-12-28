"""Offline checks for the search over the study materials and for what the tutor is told about them (no API calls, no files):
words in other forms and spellings, quotations with wrong words, numbered parts and page numbers as people say them, items
that run over several pages, plain words about what isn't there, and texts that keep within their limits.

    .venv\\Scripts\\python tests\\search_test.py
"""

import json
import random
import re
import sys
import time
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tutor.search import FileIndex, MaterialIndex, UnclearFile, answer, block, contents, later_files, read  # noqa: E402
from tutor.words import headings  # noqa: E402

# ---------------------------------------------------------------------------
# A small made-up library
# ---------------------------------------------------------------------------

chance = random.Random(4)


def filler(sentences: int) -> str:
    """Sentences with nothing in them, so that the pages have the same common words, as real ones do."""
    who = "The clerk|The owner|A careful bookkeeper|The auditor|Every shop|The new partner".split("|")
    does = "dates|checks|signs|copies|files|counts".split("|")
    what = "the receipt|each invoice|the petty cash|the bank slip|the running total|a carbon copy".split("|")
    when = "before noon|at the end of the week|once a month|in blue ink|without delay|after the shop closes".split("|")
    said = [" ".join(map(chance.choice, (who, does, what, when))) + "." for _ in range(sentences)]
    return "\n".join(" ".join(said[i:i + 2]) for i in range(0, sentences, 2))


CHAPTERS = {
    "Keeping a journal": {"Debits and credits": "Debits stand on the left and credits on the right.",
                          "Posting to the ledger": "Posting carries each amount from the journal to its own account."},
    "The trial balance": {"Finding a slip": "A difference that divides by nine points to two swapped figures.",
                          "Suspense accounts": "Until the slip is found, the difference is parked in a suspense account."},
    "Wear and tear": {"Straight-line method": "The cost less the scrap value is spread evenly over the years of use.",
                      "Reducing balance": "Each year takes the same share of what is left, so the first years bear most."},
    "Renting and leasing": {"Rent paid ahead": "Rent paid ahead is an asset until the month it belongs to has gone by.",
                            "Deposits": "A deposit comes back, so it isn't an expense at all."},
}


def textbook() -> dict:
    """Three pages in front (i-iii), then five for each chapter; a problem page closes each, and an answer key the book."""
    pages = ["Bookkeeping Basics\nA first course", "", "Preface\nThis book began as a drawer of notes. " + filler(8)]
    outline = []
    for c, (chapter, sections) in enumerate(CHAPTERS.items(), 1):
        outline.append({"t": f"Chapter {c}: {chapter}", "p": len(pages) + 1, "l": 1})
        pages.append(f"C H A P T E R {c}\n{chapter}\n{filler(14)}")
        for s, (section, says) in enumerate(sections.items(), 1):
            outline.append({"t": f"{c}.{s} {section}", "p": len(pages) + 1, "l": 2})
            pages.append(f"{c}.{s} {section}\n{filler(8)}\n{says}\n{filler(8)}")
            if s == 1:
                pages.append(f"{filler(16)}")
        pages.append(f"Problems\nProblem 1. Thayer Co. owes ${c}1,250.00 for shelves.\n{filler(4)}\nProblem 2. {filler(8)}")
    outline.append({"t": "Answers", "p": len(pages) + 1, "l": 1})
    pages.append("Answers\n" + "\n".join(f"Chapter {c}, problem {n}. {filler(1)}" for c in range(1, 5) for n in (1, 2)))
    pages[1] = "Contents\n" + "\n".join(f"{e['t']} . . . . . {e['p'] - 3}" for e in outline)
    return {"v": 2, "id": "basics", "name": "Bookkeeping Basics.pdf", "title": None, "role": "textbook", "kind": "pdf",
            "page_count": len(pages), "pages": pages, "outline": outline, "empty": [], "text": "ok", "position": None,
            "tables": {}, "printed": ["i", "ii", "iii"] + [str(n) for n in range(1, len(pages) - 2)]}


def question_bank() -> dict:
    """Twelve questions, each with its explanation on the next page, and one long exercise over four pages."""
    makers = "Northwind Repairs|Thayer Co.|Pell & Daughters|Osier Mills|Larkfield Dairy|Quill Street Books".split("|")
    pages = []
    for n in range(12):
        price = f"${(n + 7) * 1130:,}"
        pages += [f"{n + 1}\nMCQ-{1040 + n}Q{n + 1} Amounts owed\n{makers[n % 6]} bought {n + 3} benches for {price} on "
                  f"credit. {filler(4)} What does it owe?\nA. ${n + 1},480\nB. ${n + 2},675\nC. {price}\nD. Nothing yet.",
                  f"Explanation\nChoice C is correct. {filler(8)}"]
    for i in range(4):
        pages.append(("" if i else "Exercise: Opening the books of Osier Mills\n") + filler(14) + "\nTBS-20417")
    return {"v": 2, "id": "bank", "name": "Practice questions.pdf", "title": None, "role": "questions+answers",
            "kind": "pdf", "page_count": len(pages), "pages": pages, "outline": [], "printed": None, "text": "ok"}


VERSE = {  # canto: a line on each of its three pages
    1: ("I keep the rope, I keep the lantern low,", "and Maroel said: the river has no door,",
        "Whoever drinks forgets the way."),
    2: ("There stood a gate that nobody had hung,", "O thou who countest every oar and stone,",
        "Not Berand I, nor am I Corvin,"),
    3: ("The third bank is the one that no one sees,", "and all the reeds leaned over to be told,",
        "She gave the coin away."),
    4: ("At last the water let the lantern go,", "and Ysmene wept, who had not wept before,",
        "The boat came home alone."),
}


def poem() -> dict:
    """A long poem without an outline or printed numbers: "The reader is on page 6"."""
    def dull() -> str:
        words = "slow dark still cold|water willow evening shore|went lay turned moved|stones boat mud reeds".split("|")
        return "and {} the {} {} beside the {}".format(*(chance.choice(w.split()) for w in words))
    pages = []
    for canto, lines in VERSE.items():
        for i, line in enumerate(lines):
            head = f"CANTO {['', 'I', 'II', 'III', 'IV'][canto]}\n" if i == 0 else ""
            pages.append("\n".join([head + dull(), *[dull() for _ in range(5)], line, *[dull() for _ in range(6)]]))
    return {"v": 2, "id": "ferryman", "name": "The Ferryman.txt", "title": None, "role": "reading", "kind": "text",
            "page_count": 12, "pages": pages, "outline": None, "printed": None, "text": "ok",
            "position": {"page": 6, "on": "2026-03-02"}}


LIBRARY = [
    textbook(), question_bank(), poem(),
    # Records made before there were outlines, roles and printed numbers have little more than their pages.
    {"id": "week-4", "name": "Week 4 notes.docx", "page_count": 2, "pages": [
        "Stock\nStock is counted on the last Friday. The write-down of spoiled goods goes through at once.",
        "Café Zoë keeps its till in Þórshöfn."]},
    {"id": "week-5", "name": "Week 5 notes.docx", "page_count": 1, "pages": [
        "Wages\nWages are booked on pay-day, with the em-\nployer's share, and long-\nterm loans by the quarter. "
        "The carryover is checked."]},
    {"id": "russian", "name": "Тетрадь.txt", "page_count": 2, "pages": [
        "Глава первая\nПриход и расход записываются каждый вечер.",
        "Глава вторая\nСклад проверяется весной, когда сходит снег."]},
    {"id": "greek", "name": "Σημειώσεις.txt", "page_count": 1, "pages": [
        "Κεφάλαιο δεύτερο\nΟ ταμίας μετρά τα κέρματα κάθε πρωί."]},
]
index = MaterialIndex([FileIndex(r) for r in LIBRARY])
BOOK, BANK, VERSES = LIBRARY[0]["pages"], LIBRARY[1]["pages"], LIBRARY[2]["pages"]


def top(query: str, file: str | None = None, among: MaterialIndex = index) -> tuple[str, int, int] | None:
    """The best hit of a search: its file's id and its pages."""
    hits = among.find(query, file).hits
    return (hits[0].file_id, hits[0].page, hits[0].to) if hits else None


def small(*pages: str) -> MaterialIndex:
    """An index of one file with just these pages."""
    return MaterialIndex([{"id": "small", "name": "Small.txt", "pages": list(pages)}])


def refused(call) -> str:
    """What is said about a file's name or a page that isn't clear or isn't there."""
    try:
        call()
    except (UnclearFile, ValueError) as e:
        return str(e)
    raise AssertionError("it was taken for a file and a page")


def page_with(text: str, pages: list[str]) -> int:
    """The one page that has this text."""
    found = [n for n, p in enumerate(pages, 1) if text in p]
    assert len(found) == 1, (text, found)
    return found[0]


# --- The same calls as the index before it -----------------------------------------------------------------
rows = index.search("suspense account", None, 3)
assert list(rows[0]) == ["file", "page", "section", "score", "snippet"], rows[0]
assert rows[0]["file"] == "Bookkeeping Basics.pdf" and rows[0]["page"] == page_with("parked in a suspense", BOOK), rows[0]
assert rows[0]["section"] == "Chapter 2: The trial balance > 2.2 Suspense accounts", rows[0]
assert index.page_count == sum(len(r["pages"]) for r in LIBRARY) and MaterialIndex([]).search("anything") == []
assert [len(index.search("the clerk", limit=n)) for n in (1, 2, 9)] == [1, 2, 9]
assert all(index.resolve_file(name)["id"] == "bank" for name in ("Practice questions.pdf", "practice", "bank"))
assert index.resolve_file("notes") is None and index.resolve_file("") is None and index.resolve_file("no such thing") is None
assert index.read("The Ferryman", 1).startswith("=== The Ferryman · page 1/12")
for unclear, says in (("notes", '"notes" could be "Week 4 notes" or "Week 5 notes". Say which.'),
                      ("no such thing", 'No file is called "no such thing". The files are "Bookkeeping Basics", ')):
    for call in (lambda: index.search("stock", unclear), lambda: index.find("stock", unclear),
                 lambda: index.read(unclear, 1), lambda: contents(index, unclear)):
        assert refused(call).startswith(says), refused(call)
assert refused(lambda: read(small("Tides"), "maps")) == 'No file is called "maps". There is only "Small".'
assert refused(lambda: read(MaterialIndex([]), "maps")) == "There are no study materials yet."
assert issubclass(UnclearFile, KeyError), "what the callers so far look out for"
weeks = MaterialIndex([{"id": name[0], "name": name, "pages": [""]} for name in ("Notes, week 4.pdf", "Week 42.pdf")])
for name, file in (("week 4", "N"), ("the notes of week four", "N"), ("week 42", "W"), ("42", "W")):
    assert weeks.resolve_file(name)["id"] == file, name
print("ok  the index is made, searched and read as before, and a name that isn't clear says which files it could be")

# --- Words in other forms, spellings and scripts -----------------------------------------------------------
debit, debits = index.find("debit").hits[0], index.find("debits").hits[0]
assert debit.page == debits.page == page_with("Debits stand on", BOOK)
assert debit.score == debits.score, "a plural counts as the word itself"
assert top("where do I post things in a ledger")[1] == page_with("Posting carries", BOOK), "posting, ledger"
assert top("spoilt goods") == ("week-4", 1, 1), "spoiled"
# "write-down", "carryover", "em-\nployer" and "long-\nterm" on the pages
for query, week in (("writedown", "week-4"), ("carry over", "week-5"), ("employer", "week-5"), ("long term", "week-5")):
    found = index.find(query)
    assert found.hits[0].file_id == week and not found.missing, (query, found)
    assert found.hits[0].marks, (query, "is marked in the excerpt, also where it is two words")
assert not index.find("employer").near and not index.find("the carry over").near, "found as words, not as misspellings"
assert top("cafe zoe") == top("Thorshofn") == ("week-4", 2, 2), "accents, and letters English doesn't have"
assert top("когда проверяют склад весной") == ("russian", 2, 2) and top("μετρα κερματα") == ("greek", 1, 1)
owed = page_with("$11,250.00", BOOK)
assert top("$11,250.00") == top("11250") == top("11,250") == ("basics", owed, owed)
found = index.find("eleven thousand two hundred and fifty dollars")
assert found.hits[0].page == owed and found.hits[0].share == 1 and not found.missing, "a number said in words"
assert top("nine benches")[1] == page_with("bought 9 benches", BANK) and index.find("nine benches").hits[0].share == 1
found = index.find("Maroell and the door")
assert found.near == {"Maroell": ["maroel"]} and found.hits[0].page == page_with("Maroel", VERSES) and not found.missing, found
assert 0.5 < found.hits[0].share < 1, "it may be another word"
print("ok  plurals, related forms, accents, other scripts, cut words, numbers in digits and in words, a name misspelt")

# Words that look alike and mean different things are kept apart; words of one origin are found, after the word itself.
for alike in ("lessor lessee less", "par parent", "annuity annual", "factor fact", "creditor credit", "equity equal",
              "customer custom", "city cited", "early ear", "plane plan", "planed planned"):
    pages = [f"The word {word} is on this page." for word in alike.split()]
    for n, word in enumerate(alike.split(), 1):
        found = small(*pages, *["Nothing."] * 6).find(word)
        assert [h.page for h in found.hits] == [n], (word, found)
for asked, said in (("depreciate", "depreciation"), ("planning", "planned"), ("carrying", "carried"), ("carried", "carry"),
                    ("deferral", "defer"), ("defer", "deferral"), ("statement", "stated"), ("disposing", "disposal"),
                    ("contingent", "contingencies"), ("складу", "склад"), ("κέρμα", "κέρματα")):
    found = small("Nothing much.", f"It is {said} at length.").find(asked)
    assert [h.page for h in found.hits] == [2] and not found.near and not found.missing, (asked, found)
found = small("Depreciation, more depreciation, still depreciation.", "To depreciate a cart.", "Carts.").find("depreciate")
assert [h.page for h in found.hits] == [2, 1], "the word itself comes before its relatives, however often those are there"
assert len(found.hits[1].marks) == 3, "the relatives are marked too"
found = small("Depreciation is put off.", "Now depreciation, now more of that depreciation, and at last all of the "
              "depreciation that was put off.").find("depreciate")
assert [h.page for h in found.hits] == [2, 1], "where there are only relatives, how often they are there counts"
found = small("They want it.", "Wanted: a clerk.", *["Nothing."] * 6).find("wanted")
assert [h.page for h in found.hits] == [2], "a small word isn't a relative"
# A letter that belongs to a word goes with it, though "t" and "a" are small words, and "account" is on every page of the book.
letters = small("A T-account has two sides.", "An S corporation, for its R&D.", "Gains go on Schedule D.", "Wages go on Schedule A.",
                *["Don't close the account and the accounts of a corporation (D. Marsh); a schedule isn't an account."] * 8)
for query, page in (("T-account", 1), ("t accounts", 1), ("show me the T account", 1), ("S corporation", 2), ("R&D", 2), ("Schedule D", 3), ("Schedule A", 4)):
    assert [(h.page, h.share) for h in letters.find(query).hits][:1] == [(page, 1)], (query, letters.find(query).hits)
assert len(letters.find("don't account").hits) > 1 and len(letters.find("D. Marsh").hits) > 1, "what is left of a word, and a name"
assert letters.find("account " * 60 + "S corporation").hits, "a long question is cut short, in the middle of a name too"
found = small("The S&P 500 fell.", "Nothing much.").find("S&P 500")
assert found.hits[0].page == 1 and not found.missing, "not a page 500"
# Letters that stand for a name have signs between them in one book and none in the next.
for said, asks in (("PP&E wears out.", ("PPE", "what is PPE?", "pp&e")), ("PPE wears out.", ("PP&E",)), ("The P&L shows it.", ("P&L", "the P&L")),
                   ("Goods go F.O.B. destination.", ("FOB destination", "f.o.b.")), ("Goods go FOB destination.", ("F.O.B. destination",)),
                   ("The A/R clerk waits.", ("AR clerk", "A/R")), ("Under US GAAP it is.", ("U.S. GAAP",)), ("The CPA signs.", ("a C.P.A.",))):
    signed = small("A cost of R and D.", said, "Let us see which of its costs these are, and what a P. Lane or an E. Marsh pays.")
    for query in asks:
        found = signed.find(query)
        assert [(h.page, h.share) for h in found.hits][:1] == [(2, 1)] and not found.missing and not found.weak, (said, query, found)
hit = small("Nothing much.", "It wears out. " * 60 + "So does PP&E.").find("PPE").hits[0]
assert [hit.snippet[a:b] for a, b in hit.marks] == ["PP&E"], hit
found = small("Taxes are due in spring.", "Nothing much.").find("taxation")
assert found.near == {"taxation": ["taxes"]} and [h.page for h in found.hits] == [1], "too little in common to say nothing"
# Vowel signs that are characters of their own belong to the word they stand in, and points on a word needn't be typed.
signs = small("\u05e9\u05b8\u05c1\u05dc\u05d5\u05b9\u05dd \u05e8\u05b7\u05d1", "किराया क्रेडिट", "임차료는 자산이다")
for query, page, marked in (("\u05e9\u05dc\u05d5\u05dd", 1, "\u05e9\u05b8\u05c1\u05dc\u05d5\u05b9\u05dd"), ("क्रेडिट", 2, "क्रेडिट"), ("임차료는", 3, "임차료는")):
    hit = signs.find(query).hits[0]
    assert (hit.page, [hit.snippet[a:b] for a, b in hit.marks]) == (page, [marked]), (query, hit)
# The small figures of a formula are found as they are typed; on a longer word they are a footnote's mark, and no part of it.
figures = small("Burning methane gives CO₂ and H₂O.", "Light goes 3 × 10⁸ m/s.", "The area is x².", "The rent² is a cost.",
                "The bond pays 5½%.", "It has 5 rooms, 1 or 2 of them empty.")
for query, page in (("CO2", 1), ("what gives CO2 and H2O", 1), ("H₂O", 1), ("10^8", 2), ("x^2", 3), ('"rent is a cost"', 4),
                    ("5 1/2%", 5), ("5½% bond", 5)):
    found = figures.find(query)
    assert (found.hits[0].page, found.hits[0].share, found.missing) == (page, 1, []), (query, found)
short = small("The case is closed.", "A gray cat.")
assert short.find("grey").near == {"grey": ["gray"]}
assert short.find("cash").missing == ["cash"], "of so short a word only the vowels may differ"
print("ok  a lessor isn't a lessee: words that only look alike aren't taken for each other, words of one origin are")

# A file's name goes for all of its pages.
assert top("Bookkeeping Basics suspense") == ("basics", 12, 12)
hit = index.find("Bookkeeping Basics suspense account").hits[0]
assert hit.page == 12 and hit.share == 1 and hit.quote is None, "two words of the four aren't nearly a quotation"
for query, file in (("practice question", "bank"), ("week five notes", "week-5"), ("the notes of week 4", "week-4")):
    found = index.find(query)
    assert (found.hits[0].file_id, found.hits[0].page) == (file, 1) and not found.missing, (query, found)
assert top("Osier Mills practice questions")[0] == "bank"
winds = MaterialIndex([{"id": "w", "name": "Winds.txt", "pages": ["The wings are spread."]}])
assert winds.find("winds").hits and not winds.find("winds").near, "the file's name has it: that isn't a misspelling"
print("ok  a file is found by its name, and its name together with a topic finds the page on that topic")

# --- Quotations --------------------------------------------------------------------------------------------
found = index.find("there stood a gate that nobody had hung")
assert (found.hits[0].page, found.hits[0].quote) == (4, "exact"), found.hits
hits = index.find("the difference is parked in a suspense account").hits
assert [h.page for h in hits] == [12], "pages with one of the words are far below the best: they only get in the way"
found = index.find("there stood a gate that nobody had built")
assert (found.hits[0].page, found.hits[0].quote) == (4, "near"), found.hits
assert top("there was a gate which nobody had built") == ("ferryman", 4, 4), "with three words of eight wrong"
found = index.find("O you who counted every oar and stone")
assert (found.hits[0].page, found.hits[0].quote) == (5, "near"), found.hits
found = index.find("nobody go lantern water")  # the words of two lines, in no order
assert found.hits and all(h.quote is None for h in found.hits), found.hits
assert top("not Berand I nor am I", "ferryman") == ("ferryman", 6, 6), "small words count in a quotation"
hits = small("What is it all about?", "To do it, or not to do it.").find("to do it or not to do it").hits
assert hits[0].page == 2 and hits[0].quote == "exact", "and where there is nothing else, they are what is looked for"
found = small("It cost $200.", "It cost two hundred dollars.").find("two hundred dollars")
assert [h.page for h in found.hits] == [2, 1] and found.hits[0].quote == "exact", "in the words of the query, or in digits"
# A journal writes its months in short, and is asked for them by their names (or the other way round).
journal = small("Dec. 31  Rent expense 1,200", "On 30 Sep and on Sept. 9 the wages are paid.", "In March nothing is owed.", "It may.",
                "Sales fell in the 2nd quarter.")
for query, page in (("entry on December 31", 1), ("December", 1), ("September 9", 2), ("30 September", 2), ("Mar.", 3), ("Sep 9", 2),
                    ("second quarter", 5)):
    found = journal.find(query)
    assert found.hits[0].page == page and set(found.missing) <= {"entry"}, (query, found)
print("ok  a line of verse is found by its words, also with some of them wrong, and it says which of the two it is")

# --- Numbered parts and page numbers, as people say them ---------------------------------------------------
for said in ("chapter 3", "chapter three", "the third chapter", "ch. 3", "Chapter III"):
    assert top(said, "basics") == ("basics", 14, 18), (said, top(said, "basics"))
assert top("canto IV") == top("the fourth canto") == top("canto four") == ("ferryman", 10, 12), top("canto IV")
assert top("глава вторая") == top("глава 2") == ("russian", 2, 2), "not the English book's second chapter"
assert top("κεφάλαιο 2") == ("greek", 1, 1)
assert top("chapter 3 problem 2", "basics")[1] == len(BOOK), "the answers name both; the chapter's own problems come next"
assert index.find("chapter 3 problem 2", "basics").hits[1].page == 18
hits = index.find("page 12", "basics").hits
assert (hits[0].page, hits[0].printed) == (15, "12") and hits[1].page == 12, "the number printed on the page comes first"
assert top("printed page iii", "basics")[1] == 3
# Where a book counts the pages of each chapter anew, "3-2" is page 2 of chapter 3, not page 3 or one that speaks of it.
by_chapter = [(chapter, n) for chapter in (1, 2, 3) for n in (1, 2, 3)]
review = MaterialIndex([{"id": "review", "name": "Review.pdf", "printed": [f"F{chapter}–{n}" for chapter, n in by_chapter],
                         "pages": [f"{filler(4)} There is more of it on page F{c % 3 + 1}–2." for c, _ in by_chapter]}])
for said in ("page F3-2", "printed page f3-2", "printed F3-2", "what is on p. F3–2?"):
    found = review.find(said)
    assert (found.hits[0].page, found.hits[0].share, found.missing) == (8, 1, []), (said, found)
assert read(review, "review", "printed F3-2").startswith("=== Review · page 8/9 (printed F3–2) ===")
hits = index.find("the page I was on, about a deposit").hits
assert hits[0].page == page_with("A deposit comes back", BOOK) and hits[0].share == 1
assert not any(h.printed == "i" for h in hits), "that isn't the page numbered i"
heads = ("C H A P T E R  1", "T I D E S", "C H A P T E R  2")  # headings with spaces between the letters
spaced = MaterialIndex([{"id": "s", "name": "S.txt", "pages": [f"{head}\n{filler(6)} The tides turn." for head in heads]}])
assert top("chapter 2", among=spaced) == ("s", 3, 3) and spaced.find("tides").hits[0].section == "TIDES"
# "Section 3.2" is headed "3.2": what it is called is only looked for where a file says it.
for said in ("section 3.2", "chapter 3.2", "what does section 3.2 say about depreciation"):
    found = index.find(said)
    assert (found.hits[0].file_id, found.hits[0].page) == ("basics", 17) and "section" not in found.missing, (said, found.missing)
assert not index.find("section 3.2").weak and not index.find("section 3.2").missing, index.find("section 3.2")
tables = small("2.1 Stock\nTable 2.1 has the counts.", "The figures of 2.1 come from the table above.", "3.1 Rent")
assert top("table 2.1", among=tables)[1] == 1 and index.find("theorem 3.2").missing == ["theorem"], "that is another thing"
# "Exercise 4-13" is headed "E4-13" in many books, a brief exercise "BE4-13", and a problem "PR 4-3A".
heads = ("E3-13 Wages", "E4-13 Rent", "BE4-13 Fees", "P4-13 Leases", "PR 4-3A Cash", "Example 4-13", "E5-1 to E5-12")
drill = small(*(f"{head}\n\nThe clerk of week 4 pays what is owed, 13 dollars. Record the entries." for head in heads))
for said, page in (("exercise 4-13", 2), ("do exercise 4-13 with me", 2), ("E4-13", 2), ("brief exercise 4-13", 3), ("problem 4-13", 4),
                   ("problem 4-3A", 5), ("example 4-13", 6)):
    found = drill.find(said)
    assert (found.hits[0].page, found.hits[0].share, found.missing) == (page, 1, []), (said, found)
# The two halves of a number may have a dash or a point between them, or be said apart. The figure itself comes before the
# pages that only speak of it, in whichever way they are printed.
for dash, other in "-.", ".-", "–.":
    book = MaterialIndex([{"id": "b", "name": "Book.pdf", "pages": [f"{line}\n{filler(6)}" for line in (
        "Chapter 3 Cash", f"Figure 3{dash}4 shows the steps of the cash cycle. The rents are in\nTable 4{dash}13. The owner",
        f"Figure 2 says who counts.\nFigure 3{dash}4 The cash cycle", "Figure 2: 3 of the 4 clerks count to 13.", "Chapter 4 Rent",
        f"Exercise 4{dash}13 Rent paid early", f"Table 4{dash}13. Rents", f"Exercise 3{dash}13 Petty cash", "Chapter 5 Pay")],
        "outline": [{"t": t, "p": p, "l": 1}
                    for t, p in (("Chapter 3 Cash", 1), ("Chapter 4 Rent", 5), ("Chapter 5 Pay", 9))]}])
    for ask, page in ((f"figure 3{other}4", 3), (f"fig. 3{dash}4", 3), (f"what does figure 3{other}4 show?", 3),
                      (f"exercise 4{other}13", 6), ("exercise 13 in chapter 4", 6), ("chapter 4, exercise 13", 6),
                      (f"table 4{other}13", 7), ("E4-13", 6), ("figure 2", 4)):
        found = book.find(ask)
        first = found.hits[0]
        assert (first.page, first.to, first.share, found.missing) == (page, page, 1, []), (dash, ask, found)
print("ok  chapters, cantos and pages are found by their numbers: digits, words or Roman numerals, first page to last")

# Most lists of questions only number them: "5." is question 5, in a file or under a heading that says what they are.
def asked(n: int) -> str:
    return f"{n}. Osier Mills rents a press for ${n},150 a month. What is the entry?\nA. ${n}0\nB. ${n},150"


quiz = {"id": "quiz", "name": "Week 6 quiz.txt", "pages": ["\n".join(map(asked, on)) for on in ((1, 2, 3), (4, 5, 6), (7, 8))]}
bank = {"id": "sheet", "name": "Bank.csv", "pages": [
    "| No | Question | Answer |\n|---|---|---|\n" + "\n".join(f"| {n} | What is a {word}? | B |" for n, word in on)
    for on in ((*enumerate(("journal", "ledger", "voucher"), 41),), (*enumerate(("receipt", "slip"), 44),))]}
steps = {"id": "steps", "name": "Closing the month.pdf", "pages": [
    f"Closing the month\n1. Count the cash.\n2. Rule off the journal.\n3. Post it.\n{filler(6)}", filler(9),
    "Exercises\n1. Close the books of Thayer Co.\n2. Do it again for April.", "3. What was left out?\n4. Why?"],
    "outline": [{"t": "Closing the month", "p": 1, "l": 1}, {"t": "Exercises", "p": 3, "l": 1}]}
lists = MaterialIndex([quiz, bank, steps])
for ask, file, at in (("question 5", "Week 6 quiz", 2), ("problem 8", "Week 6 quiz", 3), ("question 5 of the week 6 quiz", None, 2),
                      ("question 42", None, 1), ("question 45", "Bank", 2), ("exercise 1", "Closing", 3), ("exercise 4", "Closing", 4)):
    found = lists.find(ask, file)
    assert found.hits[0].page == at and not found.missing and not found.weak, (ask, file, found)
assert "5. Osier Mills rents a press for $5,150" in lists.find("question 5").hits[0].snippet, lists.find("question 5").hits[0].snippet
assert lists.find("question 9").missing == ["question 9"] and lists.find("question 9").hits == []
assert [h.page for h in lists.find("exercise 3", "Closing").hits] == [4], "a step isn't an exercise"
# A real book's: a space before the point, and "Questions 51" on top of page 51, which doesn't call any question so.
book = [f"{at + 48} Rents\n{filler(6)}" if at not in (3, 4, 5) else
        f"Questions {at + 48}\n" + "\n".join(f"{n} .\n 2.{at} What does the rent of a press come to?" for n in (2 * at - 5, 2 * at - 4))
        for at in range(1, 7)]
book = MaterialIndex([{"id": "b", "name": "Rents.pdf", "pages": book, "printed": [str(n) for n in range(49, 55)]}])
assert [h.page for h in book.find("question 5").hits] == [5] and not book.find("question 5").missing, book.find("question 5")
answers = [f"Question {n}\nWhich of these are assets?\n1. Cash\n2. Rent owed\n3. A van" for n in (41, 42, 43)]
assert MaterialIndex([{"id": "q", "name": "Questions.txt", "pages": answers}]).find("question 2").missing == ["question 2"], "a choice"
print("ok  a question is found by its number, also where the file only has the number")

# --- Items with a name of their own ------------------------------------------------------------------------
assert top("TBS-20417") == top("tbs 20417") == top("20417") == ("bank", 25, 28), "all four pages, and the first one first"
assert top("MCQ-1044") == top("question MCQ-1044Q5") == ("bank", 9, 9), "also where the ID has run into the next word"
assert top("TBS-20417 opening the books")[1:] == (25, 28)
assert top("u3l5", among=small("U2 L5 Stock", "U3 L4 Stock", "U3 L5 Stock")) == ("small", 3, 3), "written apart in the file"
print("ok  an ID finds its item, all of its pages, and also where it is glued to the next word")

# --- What isn't there ---------------------------------------------------------------------------------------
found = index.find("volcanic eruptions in the ledger")
assert found.missing == ["volcanic", "eruptions"] and found.weak and found.hits, found
found = index.find("volcanic eruptions")
assert found.missing == ["volcanic", "eruptions"] and found.weak and not found.hits and not found.elsewhere, found
found = index.find("suspense account", "week 4")
assert not found.hits and found.elsewhere == [{"file": "Bookkeeping Basics", "page": 12}], found
assert not index.find("suspense account").weak and not index.find("suspense account").elsewhere
assert top("credits", "bank")[0] == "bank" and not index.find("credits", "basics").elsewhere, "it is there, but no better"
for nothing in ("", "  ", "?!"):
    assert index.find(nothing) == index.find(nothing, "basics") and index.find(nothing).weak and not index.find(nothing).hits
assert index.find("what is this all about").weak, "small words only"
print("ok  words that are nowhere are named, a match without half of them is called weak, a better file is pointed out")

# --- Lists of headings, and headings themselves -------------------------------------------------------------
two = "suspense accounts, reducing balance"  # two sections: only the table of contents has all of the words
assert [h.page for h in index.find(two, "basics").hits[:2]] == [12, 17], "the pages themselves, not the table of contents"
assert top(f"table of contents: {two}", "basics")[1] == 2, "unless that is asked for"
assert top("renting and leasing", "basics")[1] == 19
assert top("straight-line method", "basics")[1] == page_with("spread evenly", BOOK)
rows = "It treats of these:\n1.1 Tides\n1.2 Winds\n1.3 Currents\nand of nothing else that a sailor would ask for."
assert top("winds", among=small(f"{filler(4)}\n{rows}", f"1.2 Winds\n{filler(8)}")) == ("small", 2, 2), "a list of headings"
said = ["Question 4", "A. Debit cash", "B. Credit cash", "It is the last week of the month, and the bill has come but isn't paid yet."]
assert headings(said) == ["Question 4"], ("two answers to pick from aren't headings", headings(said))
assert headings(["A. Leases", *said[3:]]) == ["A. Leases"], "a single one is"
header = [f"Tides and winds\n{filler(6)}{more}" for more in ("", "", "", " The tides and the winds, winds and tides.")]
assert top("tides and winds", among=small(*header)) == ("small", 1, 1), "a line on top of every page counts where it begins"
# Where a chapter ends, its questions and its summary say a thing more often than the page that explains it.
ends = [f"8.6 What the bank says\n{filler(6)}\nA bank reconciliation explains why the books and the bank differ. The clerk makes a "
        f"bank reconciliation once a month.\n{filler(8)}",
        f"Key Terms\n{filler(12)}\nA bank reconciliation says why the books and the bank differ.",
        f"Exercise Set A\n{filler(4)}\nThayer Co. has asked its new clerk for a bank reconciliation. Is this one a bank reconciliation that "
        f"the bank would agree with?\n{filler(6)}\nCorrect the bank reconciliation, and say what was wrong with it.",
        *(f"9.{n} Petty cash\n{filler(12)}" for n in range(1, 6))]
parted = [{"t": text.split("\n")[0], "p": n, "l": 1} for n, text in enumerate(ends, 1)]
chapter = MaterialIndex([{"id": "end", "name": "End.pdf", "pages": ends, "outline": parted}])
assert top("bank reconciliation", among=chapter) == ("end", 1, 1), "where it is explained comes first"
assert top("bank reconciliation exercise", among=chapter) == ("end", 3, 3), "unless the exercises are asked for"
print("ok  the pages themselves come before the table of contents, and those that explain before those that ask")

# --- A part by its number -----------------------------------------------------------------------------------
# It begins where the contents have it, whatever else goes by that number: the list of a chapter's sections, a table, a page
# that only refers to it, the answers at the end of the book.
rents = [f"How to use this book\nChapter 1 is about rents.\nChapter 2 is about wages.\n{filler(6)}",
         f"Rents\nIn this chapter\n1.1 What rent is\n1.2 When it is paid\n{filler(8)}", f"1.1 What rent is\n{filler(9)}", filler(12),
         f"1.2 When it is paid\n{filler(9)}", f"Wages\n{filler(12)}", f"{filler(6)}\nTable 1.1\nUse the figures in Appendix B.\n{filler(3)}",
         "Answers\nChapter 1\n1. B\n2. C\n3. A", "Chapter 2\n1. A\n2. C\n3. B", f"B Tables\n{filler(9)}"]
parted = [("Chapter 1 Rents", 2, 1), ("1.1 What rent is", 3, 2), ("1.2 When it is paid", 5, 2), ("Chapter 2 Wages", 6, 1),
          ("Answers", 8, 1), ("Chapter 1", 8, 2), ("Chapter 2", 9, 2), ("Appendix B Tables", 10, 1)]
rents = MaterialIndex([{"id": "rents", "name": "Rents.pdf", "pages": rents, "outline": [dict(zip("tpl", e)) for e in parted]}])
for ask, on in (("chapter 1", (2, 5)), ("Chapter two", (6, 7)), ("section 1.1", (3, 4)), ("1.2", (5, 5)), ("appendix b", (10, 10))):
    assert top(ask, among=rents) == ("rents", *on), (ask, [(h.page, h.to, h.score) for h in rents.find(ask).hits])
cantos = [f"Canto {n}" for n in range(1, 6)]
lines = ["\n".join(["The cantos", "Water", *cantos, "Fire", *cantos]), *(f"{canto}\n{filler(6)}" for canto in cantos),
         f"{cantos[0]}\n{filler(6)}", filler(6), filler(6), *(f"{canto}\n{filler(6)}" for canto in cantos[1:])]
parted = [("Water", 2, 1), *((canto, n, 2) for n, canto in enumerate(cantos, 2)),
          ("Fire", 7, 1), *((canto, n, 2) for n, canto in zip((7, 10, 11, 12, 13), cantos))]
elements = MaterialIndex([{"id": "e", "name": "Elements.epub", "pages": lines, "outline": [dict(zip("tpl", e)) for e in parted]}])
assert [(h.page, h.to) for h in elements.find("canto 1").hits][:2] == [(2, 2), (7, 9)], "of two it is the first, not the longer one"
# Which of them is meant is said by the part it is in, though no page of it has that name.
for ask, on in (("canto 1 of fire", (7, 9)), ("fire canto 1", (7, 9)), ("Water, canto four", (5, 5)), ("canto 4 of fire", (12, 12))):
    assert top(ask, among=elements) == ("e", *on), (ask, [(h.page, h.to, h.score) for h in elements.find(ask).hits])
assert elements.find("canto 4 of fire").hits[0].section == "Fire > Canto 4"
below = [*parted[:6], ("Above the moon", 7, 1), *((t, n, level + 1) for t, n, level in parted[6:])]
elements = MaterialIndex([{"id": "e", "name": "Elements.epub", "pages": lines, "outline": [dict(zip("tpl", e)) for e in below]}])
assert top("canto 4 above the moon", among=elements) == ("e", 12, 12), "it may be named by any of the titles that it stands under"
parted = [("Book 1", 1, 1), ("Chapter 1", 1, 2), ("Chapter 2", 7, 2), ("Book 2", 8, 1), ("Chapter 1", 8, 2), ("Chapter 2", 10, 2)]
lines = ["\n".join([*(t for t, n, _ in parted if n == page), filler(6)]) for page in range(1, 11)]
wealth = MaterialIndex([{"id": "w", "name": "Wealth.epub", "pages": lines, "outline": [dict(zip("tpl", e)) for e in parted]}])
for ask, on in (("book 2 chapter 1", (8, 9)), ("chapter 2 of book 2", (10, 10)), ("book 1, chapter 1", (1, 6)), ("book 2", (8, 10))):
    assert top(ask, among=wealth) == ("w", *on), (ask, [(h.page, h.to, h.score) for h in wealth.find(ask).hits])
print("ok  a chapter, a section or an appendix that is asked for by its number is found where it begins")

# --- What a hit tells ---------------------------------------------------------------------------------------
found = index.find("suspense account")
hit = found.hits[0]
assert json.loads(json.dumps(asdict(found)))["hits"][0]["snippet"] == hit.snippet, "the page shows these as they are"
assert "parked in a suspense account" in hit.snippet and len(hit.snippet) <= 430, "the words, not the page's heading"
assert {hit.snippet[a:b].lower() for a, b in hit.marks} == {"suspense", "account"}, hit
assert hit.printed == "9" and hit.page == 12 and hit.file == "Bookkeeping Basics" and hit.share == 1 and not hit.ahead, hit
assert {h.page: h.ahead for h in index.find("the lantern").hits} == {1: False, 10: True}, "the reader is on page 6"
twins = MaterialIndex([dict(LIBRARY[3], id=i) for i in ("one", "two")])
assert len(set(twins.names.values())) == 2 and twins.file(twins.names["two"]).record["id"] == "two", twins.names
# Several headings on one page: a hit is in the part that it stands in, and the page in the one that it begins in.
notes = {"v": 2, "id": "week", "name": "Week 4.md", "pages": [
    "Notes of the evening class\n\n# Prepaid costs\n\nA prepaid cost is an asset. " + filler(12)
    + "\n\n## The entry\n\nCash goes down when it is paid. " + filler(12) + "\n\n# Unearned fees\n\nA customer has paid early. " + filler(4),
    "The fee is earned in March. " + filler(12) + "\n\n# Homework\n\nCount the coins."],
    "outline": [{"t": "Prepaid costs", "p": 1, "l": 1}, {"t": "The entry", "p": 1, "l": 2}, {"t": "Unearned fees", "p": 1, "l": 1},
                {"t": "Homework", "p": 2, "l": 1}]}
one = MaterialIndex([notes])
for ask, part in (("prepaid cost asset", "Prepaid costs"), ("cash goes down", "Prepaid costs > The entry"), ("the entry", "Prepaid costs > The entry"),
                  ("what are unearned fees", "Unearned fees"), ("customer paid early", "Unearned fees"),
                  ("fee is earned in March", "Unearned fees"), ("homework", "Homework"), ("count the coins", "Homework")):
    assert one.find(ask).hits[0].section == part, (ask, one.find(ask).hits[0].section)
hit = one.find("a customer has paid early").hits[0]
assert "Unearned fees A customer has paid early." in hit.snippet and "#" not in hit.snippet, "the sign of a heading isn't in a Word file"
assert [hit.snippet[a:b] for a, b in hit.marks][-3:] == ["customer", "paid", "early"], hit
due = MaterialIndex([{"v": 2, "id": "d", "name": "Due.pdf", "kind": "pdf", "pages": ["Overdue:\n# 1042 Northwind Repairs\n# 1057 Thayer Co."]}])
assert "# 1042 Northwind" in due.find("Northwind").hits[0].snippet, "but in a PDF it is what is printed there"
two = MaterialIndex([{**notes, "pages": ["CHAPTER I.\n\nOF CASH\n\n" + filler(12) + "\n\nCHAPTER II.\n\nOF DEBTS\n\n" + filler(12)],
                      "outline": [{"t": "CHAPTER I. OF CASH", "p": 1, "l": 1}, {"t": "CHAPTER II. OF DEBTS", "p": 1, "l": 1}]}])
for ask, part in (("chapter 1", "CHAPTER I. OF CASH"), ("chapter 2", "CHAPTER II. OF DEBTS")):
    hit = two.find(ask).hits[0]
    assert hit.section == part and part in hit.snippet, (ask, hit.section, hit.snippet)
assert read(one, "Week 4", 1, 2).count("===") == 4 and "page 1/2 · Prepaid costs ===" in read(one, "Week 4"), read(one, "Week 4")[:200]
assert "page 2/2 · Unearned fees ===" in read(one, "Week 4", 2), read(one, "Week 4", 2)[:200]
print("ok  a hit has its place in the file, both page numbers, its words marked, and whether the reader is that far")

# --- What the search tool says ------------------------------------------------------------------------------
NOWHERE = "say you can't find it; don't quote from memory"
assert answer(MaterialIndex([]), "leases") == "There are no study materials to search yet."
said = answer(index, "suspense account")
SECTION = "Chapter 2: The trial balance > 2.2 Suspense accounts"
assert said.startswith(f"1. Bookkeeping Basics p. 12 (printed 9) · {SECTION}\n"), said
assert NOWHERE not in said and "answers too" not in said, "nothing is said about what is as it should be"
said = answer(index, "volcanic eruptions")
assert said.startswith("Nothing found. ") and NOWHERE in said.lower(), said
assert 'Not in any file: "volcanic" and "eruptions".' in said, said
said = answer(index, "volcanic eruptions in the ledger")
assert said.startswith("No good match: no page has half of these words.") and NOWHERE in said, said
assert "\n\n1. Bookkeeping Basics p. " in said, said
said = answer(index, "suspense account", "week 4")
assert said == ('Nothing found. Not in "Week 4 notes": "suspense" and "account". '
                "There is a better match in Bookkeeping Basics, p. 12."), said
first, hit = answer(index, "wages", "notes").split("\n\n")
assert first == '"notes" could be "Week 4 notes" or "Week 5 notes": those were searched.', first
assert hit.startswith("1. Week 5 notes p. 1"), hit
said = answer(index, "stock account", "notes")
assert 'Not in "Week 4 notes" or "Week 5 notes": "account".' in said and "\n1. Week 4 notes p. 1" in said, said
first, hit = answer(index, "wages", "the atlas").split("\n\n")
assert first == 'No file is called "the atlas": all of them were searched.' and hit.startswith("1. Week 5 notes p. 1")
assert '"Maroell" isn\'t there; the closest spelling is "maroel".' in answer(index, "Maroell")
assert "1. The Ferryman p. 4 · CANTO II · these exact words\n" in answer(index, "there stood a gate that nobody")
assert "1. The Ferryman p. 4 · CANTO II · nearly these words\n" in answer(index, "there stood a gate that somebody hung")
said = answer(index, "benches from Larkfield Dairy")
assert said.endswith('"Practice questions" has the answers too: don\'t say or show one before the learner has answered.')
print("ok  the search says how good the match is, where else to look, and when to say that it can't be found")

said = answer(index, "canto four")
assert "1. The Ferryman p. 10–12 · CANTO IV · NOT READ YET\n" in said, said
assert "The reader has got to p. 6 of The Ferryman. Don't quote or hint at what is marked NOT READ YET" in said, said
assert "NOT READ YET" not in answer(index, "canto one")
halfway = MaterialIndex([poem() | {"position": {"page": 5, "on": "2026-03-02"}}])
said = answer(halfway, "canto two", read_best=True)
assert "p. 4–6 · CANTO II · NOT READ YET after p. 5" in said and "page 5/12" in said and "page 6/12" not in said, said
assert "===" not in answer(index, "canto four", read_best=True), "the text of what isn't read yet isn't added unasked"
studied = MaterialIndex([textbook() | {"position": {"page": 5, "on": "2026-03-02"}}], reader=True)
assert "NOT READ" not in answer(studied, "suspense account"), "a textbook has no secrets, not even in a book club"
assert "The reader" not in read(studied, "basics", 12)
print("ok  a page past the reader's place is marked, and its text isn't given along")

# The same poem in four files, one for each canto. The reader's place is in the second.
apart = [{"id": f"c{n}", "name": f"Canto {n:02} {title}.txt", "page_count": 3, "pages": VERSES[3 * n - 3:3 * n]}
         for n, title in enumerate(("I The Rope", "II The Gate", "III The Reeds", "IV The Lantern"), 1)]
notes = {"id": "notes", "name": "Canto 03 notes.txt", "page_count": 1, "pages": ["The reeds listen."], "role": "notes"}
apart = [apart[2], notes, apart[1] | {"position": {"page": 1, "on": "2026-03-02"}}, apart[0],
         apart[3] | {"name": "scan.txt", "title": "Canto 04 The Lantern"}]
shelf = MaterialIndex(apart, reader=True)
assert shelf.read_to == {"c1": 3, "c2": 1, "c3": 0, "c4": 0, "notes": None}, shelf.read_to
assert set(MaterialIndex(apart).read_to.values()) == {None}, "in a course the next chapter is there to be taught"
novel = [r | {"role": "reading"} if r["id"] == "c2" else r for r in apart]
assert MaterialIndex(novel).read_to == shelf.read_to, "unless it is said to be a book that is read for its own sake"
assert [r["id"] for r in later_files(apart, apart[2])] == ["c3", "c4"] and later_files(LIBRARY, LIBRARY[2]) == []
said = answer(shelf, "she gave the coin away")
assert "1. Canto 03 III The Reeds p. 3 · these exact words · NOT READ YET\n" in said, said
assert "The reader hasn't begun Canto 03 III The Reeds. Don't quote or hint at what is marked NOT READ YET" in said, said
said = answer(shelf, "canto two", read_best=True)
assert "NOT READ YET after p. 1" in said and "has got to p. 1 of Canto 02 II The Gate." in said and "page 2/3" not in said, said
assert "READ YET" not in answer(shelf, "I keep the rope, I keep the lantern low") and "[The reader" not in read(shelf, "canto 1", 1, 3)
assert read(shelf, "canto 4", 1).startswith("[The reader hasn't begun this. Don't quote or hint at anything in it unless they ask.]")
furthest = [r | {"position": {"page": 2, "on": "2026-03-09"}} if r["id"] == "c3" else r for r in apart]
furthest = MaterialIndex(furthest, reader=True)
assert furthest.read_to == {"c1": 3, "c2": 3, "c3": 2, "c4": 0, "notes": None}, "the last place set in the book"
print("ok  a book in several files: those before the reader's place are read, those after it aren't")

said = answer(index, "TBS-20417", read_best=True)
assert said.count("=== Practice questions · page ") == 4 and "page 28/28" in said, "all of an exercise"
said = answer(index, "MCQ-1044", read_best=True)
assert "page 9/28" in said and "page 10/28" in said and "page 11/28" not in said, "a question, its answer on the next page"
on = small("Barnacles cling to", "the hull. They are hard to scrape off.", "Limpets are worse.")
said = answer(on, "barnacles", read_best=True)
assert "page 2/3" in said and "page 3/3" not in said, "to the end of the sentence that goes on over the page"
assert "page 3/3" not in answer(on, "scrape off", read_best=True), "a page that ends with its sentence is all of it"
assert "===" not in answer(index, "volcanic eruptions in the ledger", read_best=True), "not of a weak match"
long = MaterialIndex([{"id": "long", "name": "Long.txt", "pages": [f"Barnacles\n{filler(300)}", filler(300)]}])
said = answer(long, "barnacles", read_best=True)
assert 11_000 < len(said) < 13_000 and "[The page goes on: read_pages gives all of it.]" in said and said.count("===") == 2, len(said)
rows = [f"{n}.1 {'Barnacle scrapers' if n == 88 else 'Tools of the trade'}{' ' * 70}{n * 3}{' ' * 12}{n * 7}" for n in range(1, 90)]
laid = MaterialIndex([{"id": "laid", "name": "Classes.pdf", "pages": ["\n".join(map(" ".join, map(str.split, rows)))], "tables": {"1": "\n".join(rows)}}])
said = answer(laid, "barnacle scrapers", read_best=True)
assert 8_500 < len(said) and rows[-1] in said and "The page goes on" not in said, f"a page with a table comes whole: {said[-300:]}"
print("ok  asked for, the best page's text comes along, with the pages it runs on to, within 12,000 characters")

# --- Reading pages ------------------------------------------------------------------------------------------
said = read(index, "basics", 12)
assert said.startswith(f"=== Bookkeeping Basics · page 12/24 (printed 9) · {SECTION} ===\n2.2 Suspense"), said
assert said.endswith("[Next page: 13]") and all(read(index, "basics", page) == said for page in ("printed 9", "p. 12", "12"))
assert read(index, "basics", "printed iii").splitlines()[0].startswith("=== Bookkeeping Basics · page 3/24 (printed iii)")
assert read(index, "basics", "printed 8", "printed 9").count(" ===\n") == 2
assert read(index, "basics", 24).endswith("[That was the last page.]")
for page, why in ((99, '"Bookkeeping Basics" has pages 1 to 24; "99" isn\'t one of them.'),
                  ("printed 77", 'The printed page number 77 of "Bookkeeping Basics" isn\'t there.')):
    assert refused(lambda: read(index, "basics", page)) == why, refused(lambda: read(index, "basics", page))
assert "aren't known. Its pages are counted from 1 to 28." in refused(lambda: read(index, "bank", "printed 3"))
twice = MaterialIndex([{"id": "t", "name": "T.pdf", "pages": ["a", "b", "c"], "printed": ["1", "2", "1"]}])
assert "is on p. 1 and p. 3 as the file counts them: say which" in refused(lambda: read(twice, "t", "printed 1"))
assert read(index, "ferryman", 5, 7).startswith("[The reader has got to p. 6. Don't quote or hint at anything after it")
assert "The reader" not in read(index, "ferryman", 5)

scan = MaterialIndex([{"id": "scan", "name": "Scan.pdf", "pages": ["Tides", "", "Rate  5  6"], "text": "garbled", "odd": [3],
                       "outline": [{"t": "Harbour map", "p": 2, "l": 1}],
                       "tables": {"3": "Rate    5     6\nTime    10    20"}}])
PICTURE = "(There is no text on this page: it may be a picture or a scan. view_page shows it.)"
said = read(scan, "scan", 1, 3)
assert PICTURE in said and "\nTime    10    20" in said and "came out garbled: view_page shows" in said, said
assert said.count("[Some letters on this page look wrong: view_page shows it as it is.]") == 1, said
assert answer(scan, "harbour map") == f"1. Scan p. 2 · Harbour map\n{PICTURE}", answer(scan, "harbour map")
torn = MaterialIndex([{"id": "torn", "name": "Torn.pdf", "pages": ["Tides", "", ""], "empty": [2, 3], "damaged": [3]}])
said = read(torn, "torn", 2, 3)
assert said.count(PICTURE) == 1 and "page 3/3 ===\n(This page is damaged and couldn't be read. view_page may still" in said, said
print("ok  pages are read by either number, with their tables in columns, and one that is a picture, or damaged, says so")

many = MaterialIndex([{"id": "many", "name": "Many.txt", "pages": [filler(60) for _ in range(20)] + [filler(1100)]}])
said, seen, start = read(many, "many", 1, 21), [], 1
for _ in range(20):
    assert len(said) <= 24_000, len(said)
    seen += [line for line in said.splitlines() if line.startswith("=== ")]
    if "Go on with start_page" not in said:
        break
    start = said.rsplit("start_page ", 1)[1].rstrip(".]").strip('"')
    said = read(many, "many", start, 21)
assert len(seen) == 21 and "[That was the last page.]" in said and " part " in start, (len(seen), start)
print("ok  one reading stops at 24,000 characters and says how to go on, also inside a very long page")

# --- A file's contents --------------------------------------------------------------------------------------
said = contents(index, "basics")
assert said.startswith("Bookkeeping Basics: textbook, 24 pages.\np. 4 Chapter 1: Keeping a journal\n  p. 5 1.1 Debits"), said


def contents_of(outline: list[dict]) -> str:
    return contents(MaterialIndex([{"id": "x", "name": "X.pdf", "pages": [""] * 900, "outline": outline}]), "x")


# Ninety chapters, each with nine sections: the chapters fit. Then nine hundred letters, all on one level: some of them.
said = contents_of([{"t": f"{'Chapter' if n % 10 == 0 else 'Section'} {n} on something with a long name", "p": n + 1,
                     "l": 1 if n % 10 == 0 else 2} for n in range(900)])
assert 3_000 < len(said) <= 6_000 and "p. 1 Chapter 0" in said and "p. 891 Chapter 890" in said, said[-300:]
assert "Section" not in said and "(+ 810 more headings." in said, said[-200:]
said = contents_of([{"t": f"Letter number {n}", "p": n + 1, "l": 1} for n in range(900)])
assert 5_500 < len(said) <= 6_000 and "\np. 1 Letter number 0\n" in said, len(said)
assert int(re.findall(r"^p\. (\d+)", said, re.MULTILINE)[-1]) > 890, "from the first to the last, with gaps between them"
assert "more headings" in said, said[-200:]
old = {"id": "old", "name": "Old.pdf", "pages": ["a"] * 9,
       "sections": [{"label": "", "start": 1, "end": 2}, {"label": "Tides", "start": 3, "end": 9}]}
assert contents(MaterialIndex([old]), "old") == "Old: 9 pages.\np. 3 Tides"
said = contents(MaterialIndex([old | {"contents": "Contents\nTides, page 1\n" + "Winds, page 5\n" * 900}]), "old")
assert said.startswith("Old: 9 pages.\np. 3 Tides\nIts own page of contents, with the page numbers as printed:\nContents\n")
assert 3_000 < len(said) <= 6_000, len(said)
assert "no headings that could be made out" in contents(index, "bank")
print("ok  a file's headings come with their pages, the deepest left out first when there are too many")

# --- What the tutor's instructions say of the files ---------------------------------------------------------
summaries = [{k: v for k, v in r.items() if k != "pages"} for r in LIBRARY]
assert "No materials have been uploaded yet" in block([]) and "No files have been added yet" in block([], reader=True)
said = block(summaries)
assert said.startswith("# Study materials\n\nThe learner has added these files."), said
assert block(summaries, reader=True).startswith("# The reader's materials\n\nThe reader has added these files.")
assert '- "Bookkeeping Basics": textbook, 24 pages. Contents: p. 4 Chapter 1: Keeping a journal; p. 5 1.1 ' in said, said
assert "; p. 24 Answers.\n" in said and "\n\nmaterial_contents lists the headings left out here." in said, said
assert '- "Practice questions": questions with their answers, 28 pages.\n' in said and '- "Week 5 notes": 1 page.\n' in said
assert "Don't say or show an answer from a file with answers before the learner has answered." in said
assert '- "The Ferryman": a book being read, 12 pages. The reader has got to p. 6.\n' in said, said
assert "Don't quote or hint at anything the reader hasn't got to yet, unless they ask." in said
assert "view_page" not in said and "set_reading_position" not in said, "a rule that goes for none of the files isn't given"
said = block([{"id": "a", "name": "A.pdf", "title": "The atlas", "page_count": 9, "role": "reading", "empty": [4, 7, 8],
               "damaged": [8], "text": "check"}])
assert ('- "The atlas" (A.pdf): a book being read, 9 pages. Pages 4 and 7 have no text. Page 8 is damaged and couldn\'t be read. '
        "Some of its text may") in said, said
assert "view_page shows a page that has no text or whose text looks wrong." in said
assert 'How far the reader has got in "The atlas" isn\'t known: ask, note it with set_reading_position' in said, said
cantos = [{"id": f"c{n}", "name": f"Canto {n:02}.txt", "page_count": 4, "role": "reading"} for n in range(1, 35)]
assert block(cantos, reader=True).count("set_reading_position") == 1, "a rule is given once, however many files it goes for"
said = block([{k: v for k, v in r.items() if k != "pages"} for r in apart], reader=True)
for line in ('"Canto 01 I The Rope": 3 pages. The reader has read it.', '"Canto 02 II The Gate": 3 pages. The reader has got to p. 1.',
             '"Canto 03 III The Reeds": 3 pages. The reader hasn\'t begun it.', '"Canto 03 notes": notes, 1 page.\n'):
    assert f"- {line}" in said, (line, said)
said = block([dict(summaries[0], position={"page": 5})])
assert " They have read to p. 5." in said and "Don't quote" not in said, "a textbook"
for count in (1, 5, 12, 15, 40, 200):
    files = [{"id": f"f{n}", "name": f"Handout {n}.pdf", "page_count": 30, "role": "answers" if n % 5 == 3 else None,
              "outline": [{"t": f"Topic {k} of handout {n}", "p": k + 1, "l": 1} for k in range(30)]} for n in range(count)]
    files[-1] |= {"role": "reading", "position": {"page": 8}}
    said = block(files)
    lines = [line for line in said.splitlines() if line.startswith('- "')]
    assert len(said) <= 6_000 and f'- "Handout {count - 1}"' in said, "the book being read is never the one left out"
    assert len(lines) == count or f"and {count - len(lines)} more files that don't fit" in said
    assert count > 12 or min(map(len, lines)) >= 400, (count, min(map(len, lines)))
    assert "The reader has got to p. 8." in said and "Don't quote or hint" in said, said
    assert count < 5 or "Don't say or show an answer" in said, said
files = [{"id": f"f{n}", "name": f"Book {n}.pdf", "page_count": 400, "outline": [
    {"t": f"Topic {k} of book {n}", "p": k + 1, "l": 1} for k in range(count)]} for n, count in enumerate((300, 2))]
first, second = (line for line in block(files).splitlines() if line.startswith("- "))
assert len(first) > 4_500 and "Topic 1 of book 1." in second, "what one file leaves over goes to the other"
# What is in each part of a file is said too while there is room for all of it, and the parts themselves in any case.
for parts, count in ((4, 6), (20, 6)):
    files = [{"id": f"f{n}", "name": f"Unit {n}.pdf", "page_count": 1000, "outline": [
        {"t": t, "p": 50 * part + at + 1, "l": 1 + bool(at)} for part in range(parts)
        for at, t in enumerate((f"Module {part + 1} of unit {n}", "Guide", "Questions with answers"))]} for n in range(count)]
    said = block(files)
    assert all(f"Module {part + 1} of unit {n}" in said for n in range(count) for part in range(parts)), said
    whole = [line for line in said.splitlines() if line.startswith("- ") and "more)" not in line]
    assert len(said) <= 6_000 and "p. 53 Questions with answers" in said and (len(whole) == count) == (parts == 4), said
    assert parts == 4 or f"p. 951 Module 20 of unit {count - 1} (+ 40 more).\n" in said, said
print("ok  the instructions name every file with what it is, share their room out fairly, and stay under 6,000 characters")

# --- Speed --------------------------------------------------------------------------------------------------
big = [dict(textbook(), id=f"b{i}", name=f"Book {i}.pdf") for i in range(27)]  # 648 pages
took = time.process_time()
indexed = [FileIndex(r).build() for r in big]
took = time.process_time() - took
library = MaterialIndex(indexed)
asked = time.process_time()
for query in ("suspense account", "The cost less the scrap value is spread evenly", "chapter three", "volcanic rocks") * 10:
    library.find(query)
asked = (time.process_time() - asked) / 40
assert took < 3 and asked < 0.1, (took, asked)  # far more than it takes, for a computer that is busy
print(f"ok  {library.page_count} pages are indexed in {took:.2f} s of processor time, a query takes {asked * 1000:.0f} ms")

print("Search tests passed.")
