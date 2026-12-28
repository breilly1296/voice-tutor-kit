"""Offline checks for the course map as something to edit: what is wrong with it and where, codes filled in, fields the
planner doesn't know kept, and units and modules out of a pasted table or a book's contents page.

    .venv\\Scripts\\python tests\\coursemap_test.py
"""

import copy
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
os.environ["TUTOR_DATA_DIR"] = tempfile.mkdtemp()
sys.path.insert(0, str(ROOT))

from tutor import coursemap as C  # noqa: E402
from tutor import store  # noqa: E402
from tutor.maptable import read_table  # noqa: E402


def ok(what: str) -> None:
    print(f"ok  {what}", flush=True)


def refused(kind, call, *args) -> str:
    try:
        call(*args)
    except kind as e:
        return str(e)
    raise AssertionError(f"{call.__name__} should have refused {args}")


COURSE = {"provider": "Bookkeeping Basics", "version": "V1", "teacher": "Thayer Co.", "units": [
    {"code": "U1", "title": "The books", "room": "2B", "modules": [
        {"code": "U1-M1", "title": "Ledgers", "videos": 3, "video_min": 45, "mcqs": 20, "colour": "green"},
        {"code": "U1-M2", "title": "Payables", "video_min": 30, "mcqs": 12, "tbss": 1}]},
    {"code": "U2", "title": "The year end", "modules": [{"code": "U2-M1", "title": "Accruals", "video_min": 50, "mcqs": 25}]}],
    "exams": [{"code": "ME1", "title": "Mini Exam 1", "covers": ["U1", "U2"], "after": "U2", "minutes": 75},
              {"code": "SE1", "title": "Simulated Exam 1", "minutes": 240}]}


def problems(change) -> list[dict]:
    course = copy.deepcopy(COURSE)
    change(course)
    return C.problems(course)


def one(change) -> dict:
    found = problems(change)
    assert len(found) == 1, found
    return found[0]


def m0(course: dict) -> dict:
    return course["units"][0]["modules"][0]


# --- What is wrong, and where ------------------------------------------------------------------------------------------------
assert C.problems(COURSE) == [], "a field of the learner's own is nothing to complain about"
assert C.check_course(json.loads((ROOT / "tests" / "fixtures" / "course.json").read_text(encoding="utf-8"))) == ([], [])

p = one(lambda c: m0(c).update(video_mins=m0(c).pop("video_min")))
assert (p["level"], p["path"], p["suggestion"], p["fix"]) == ("warning", ["units", 0, "modules", 0, "video_mins"],
                                                             'Did you mean "video_min"?', {"rename": "video_min"}), p
assert "module U1-M1" in p["message"] and "nothing" in p["message"]
for wrong, right in (("Video Min", "video_min"), ("minutes", "video_min"), ("MCQ", "mcqs"), ("simulations", "tbss"), ("name", "title"),
                     ("status", "state"), ("score", "first_attempt")):
    course = copy.deepcopy(COURSE)
    m = m0(course)
    m.pop(right, None)
    m[wrong] = 5
    assert any(x["path"][-1] == wrong and x["fix"] == {"rename": right} for x in C.problems(course) if x.get("fix")), (wrong, C.problems(course))
assert one(lambda c: c.update(name=c.pop("provider")))["fix"] == {"rename": "provider"}
assert {"rename": "minutes"} in [x.get("fix") for x in problems(lambda c: c["exams"][0].update(length=c["exams"][0].pop("minutes")))]

p = one(lambda c: m0(c).update(mcqs="20"))
assert (p["level"], p["path"], p["fix"]) == ("error", ["units", 0, "modules", 0, "mcqs"], {"value": 20}), p
assert p["message"] == 'module U1-M1: "mcqs" must be a number, 0 or more' and p["suggestion"] == "Write 20 without the quotes."
assert "fix" not in one(lambda c: m0(c).update(mcqs="twenty")) and one(lambda c: m0(c).update(mcqs=-1))["level"] == "error"
p = one(lambda c: m0(c).update(video_min=4500))
assert p["level"] == "warning" and p["suggestion"] == "If that is in seconds, it is 75 minutes." and p["fix"] == {"value": 75}
for said, meant in (("finished", "done"), ("Done", "done"), ("in progress", "partial")):
    assert one(lambda c: m0(c).update(state=said))["fix"] == {"value": meant}
assert "fix" not in one(lambda c: m0(c).update(state="purple"))
assert one(lambda c: c.update(kind="Book"))["fix"] == {"value": "book"}
p = one(lambda c: c["units"][0]["modules"][1].update(code="U1-M1"))
assert p["path"] == ["units", 0, "modules", 1, "code"] and p["fix"] == {"value": "U1-M2"}, p
p = one(lambda c: c["units"][1]["modules"].append({"code": "U1-M1", "title": "Copied", "mcqs": 5}))
assert p["path"][:3] == ["units", 1, "modules"] and p["fix"] == {"value": "U2-M2"}, ("a code that goes with its own unit", p)
p = one(lambda c: c["exams"][0].update(after="u2 "))
assert (p["level"], p["path"], p["fix"]) == ("warning", ["exams", 0, "after"], {"value": "U2"}), p
assert "The units are U1, U2." in one(lambda c: c["exams"][0].update(covers=["U7"]))["suggestion"]
p = one(lambda c: m0(c).update(title=" "))
assert (p["level"], p["path"]) == ("warning", ["units", 0, "modules", 0, "title"]) and "module U1-M1 has no name yet" in p["message"], p
for change, path in ((lambda c: c["units"][1].update(url="see tab 2"), ["units", 1, "url"]),
                     (lambda c: c["exams"][0].update(url=5), ["exams", 0, "url"]),
                     (lambda c: c.update(links={"home": "javascript:x()", "practice": "www.x.example"}), ["links", "home"])):
    p = one(change)
    assert (p["level"], p["path"]) == ("warning", path) and "isn't a web address" in p["message"], p
for change, message in ((lambda c: m0(c).pop("title"), 'module U1-M1 needs a "title"'),
                        (lambda c: c["units"][1].pop("code"), 'unit 2 needs a "code"'),
                        (lambda c: c["exams"][0].pop("minutes"), 'exam ME1 needs "minutes" (how long it takes)'),
                        (lambda c: c.update(units=[]), 'it needs a "units" list with at least one unit')):
    assert message in [x["message"] for x in problems(change) if x["level"] == "error"], message
assert C.problems([1])[0]["path"] == [] and C.check_course({"units": 5})[0]


def as_book(c):
    for u in c["units"]:
        u["modules"] = [{"code": m["code"], "title": m["title"], "pages": 20} for m in u["modules"]]


assert any(x["path"] == ["kind"] and x["fix"] == {"value": "book"} for x in problems(as_book))
for strange in ([1], {}, "U1", 10**400, float("nan")):  # nothing that can be in a file may get past the checks or trip them
    for change in (lambda c: c["exams"][0].update(after=strange), lambda c: m0(c).update(video_min=strange),
                   lambda c: c["units"][1].update(modules=strange), lambda c: c.update(exams=strange), lambda c: c.update(links=strange)):
        problems(change)
    assert any(x["level"] == "error" for x in problems(lambda c: m0(c).update(mcqs=strange))), strange
assert C.read_text('{"units": [], "x": NaN}')[0] == {"units": [], "x": None}, "or an answer with it couldn't be sent"
assert "far too long" in C.read_text('{"units": ' + "9" * 5000 + "}")[1][0]["message"]
ok("what is wrong with a map says where, and what was probably meant")

# --- Text that isn't JSON --------------------------------------------------------------------------------------------------------
text = C.to_text(COURSE)
assert C.read_text(text) == (COURSE, []) and C.read_text("\ufeff" + text)[0] == COURSE
lines = text.split("\n")
for broken, line, words in (
        (text.replace('"mcqs": 20, "colour"', '"mcqs": 20 "colour"'), 7, "a comma is missing in line 7"),
        (text.replace("\"tbss\": 1}\n", "\"tbss\": 1},\n"), 8, "line 8 ends with a comma, and nothing follows it"),
        (text[:-1].rstrip()[:-1], None, "before everything that was opened is closed"),
        (text.replace('"title": "Ledgers"', "'title': 'Ledgers'"), 7, "straight double quote"),
        (text + "\nThat is all", len(lines) + 1, "there is more after the map's end"),
        (text.replace('"Ledgers"', '"Ledgers'), 7, "line 7"), ("", 1, "there is nothing in it")):
    course, (p,) = C.read_text(broken)
    assert course is None and p["level"] == "error" and p["message"].startswith("This isn't valid JSON yet: "), p
    assert words in p["message"] and (line is None or p["line"] == line), (p, words, line)
ok("a text that isn't JSON yet says which line to look at")

# --- Edited as data ----------------------------------------------------------------------------------------------------------------
edited = copy.deepcopy(COURSE)
edited["units"][0]["modules"].insert(1, {"title": " Receivables ", "video_min": "40", "mcqs": "", "tbss": None, "state": "new"})
edited["units"].append({"title": "Payroll", "modules": [{"title": "Wages", "mcqs": 12.0}, {"code": "", "title": "Taxes"}]})
edited["exams"].append({"title": "Mini Exam 2", "minutes": "60", "after": "U3"})
edited["exams"].append({"title": "Another", "minutes": 240, "simulated": True})
done = C.tidy(edited)
assert done["units"][0]["modules"][1] == {"code": "U1-M3", "title": "Receivables", "video_min": 40, "state": "new"}
assert [m["code"] for m in done["units"][2]["modules"]] == ["U3-M1", "U3-M2"] and done["units"][2]["code"] == "U3"
assert done["units"][2]["modules"][0]["mcqs"] == 12 and isinstance(done["units"][2]["modules"][0]["mcqs"], int)
assert [e["code"] for e in done["exams"]] == ["ME1", "SE1", "ME2", "SE2"] and done["exams"][2]["minutes"] == 60
assert done["teacher"] == "Thayer Co." and done["units"][0]["room"] == "2B" and m0(done)["colour"] == "green", "their own fields stay"
assert [m["code"] for m in done["units"][0]["modules"]] == ["U1-M1", "U1-M3", "U1-M2"], "nobody's code changes"
assert [x["path"] for x in C.problems(done)] == [["units", 2, "modules", 1, "video_min"]], "only that Taxes has nothing in it yet"
assert C.tidy(done) == done and C.tidy(COURSE) == COURSE
assert "code" not in edited["units"][2], "what was sent stays as it was"
assert C.tidy({"units": [{"code": 1, "title": 2, "modules": []}]})["units"][0] == {"code": "1", "title": "2", "modules": []}
book = C.tidy({"kind": "book", "title": "Keeping the Books", "units": [
    {"code": "Part I", "title": "One", "modules": [{"title": "Ledgers", "pages": 20}, {"title": "Payables", "pages": 10}]},
    {"title": "Two", "modules": [{"title": "Payroll", "pages": 10}]}]})
assert [(u["code"], [m["code"] for m in u["modules"]]) for u in book["units"]] == [("Part I", ["Ch01", "Ch02"]), ("Part II", ["Ch03"])]
assert C.tidy({"units": "x"}) == {"units": "x"} and C.tidy({}) == {} and C.tidy({"units": [None, {"modules": [3]}]})["units"][1]["code"] == "U1"
ok("a map edited as data gets its missing codes and plain numbers, and keeps every other field")

# --- Saved, unless it has changed meanwhile ----------------------------------------------------------------------------------------------
sid = store.create_subject("Bookkeeping")["id"]
assert C.version(C.course_text(sid)) == "" and C.load_course(sid) is None
C.save_course_text(sid, text, "")
first = C.version(C.course_text(sid))
assert first and C.load_course(sid) == COURSE
C.save_course_text(sid, C.to_text(done), first)
assert C.version(C.course_text(sid)) != first
assert "changed somewhere else" in refused(C.Stale, C.save_course_text, sid, text, first)
assert C.load_course(sid) == done, "the newer one is still there"
C.save_course_text(sid, text)  # (no version given: as asked)
assert "needs a \"title\"" in refused(ValueError, C.save_course_text, sid, '{"units": [{"code": "U1", "modules": []}]}')
accents = text.replace("Payables", "Créditors")
for encoding in ("utf-8-sig", "utf-16", "cp1252"):  # as Notepad and older Windows programs may save it
    C.course_path(sid).write_bytes(accents.replace("\n", "\r\n").encode(encoding))
    assert C.course_text(sid) == accents and C.load_course(sid)["units"][0]["modules"][1]["title"] == "Créditors", encoding
C.course_path(sid).write_text(text[:-9], encoding="utf-8")
assert "can't be used" in refused(store.DamagedFile, C.load_course, sid)
ok("a map that was changed in the meantime isn't overwritten")

# --- A pasted table -------------------------------------------------------------------------------------------------------------------------


def table(text: str, kind: str | None = None, columns: list | None = None) -> tuple[dict, str]:
    """The map a table gives, checked as the planner would, and everything that is said about it."""
    got = read_table(text, kind, columns)
    if got["course"]:
        assert C.check_course(got["course"])[0] == [], C.check_course(got["course"])
    return got, " ".join(f"{p['line'] or ''}: {p['message']} {p['suggestion']}" for p in got["problems"])


def flat(got: dict) -> list[tuple]:
    return [(m["code"], m["title"]) for u in got["course"]["units"] for m in u["modules"]]


got, said = table("Unit\tModule\tTitle\tVideos\tVideo time\tMCQs\tTBSs\tInstructor\n"
                  "A1\tM1\tDebits and credits\t6\t2:30\t24\t2\tKim\n\tM2\tAdjusting entries\t4\t1:00\t20\t1\tKim\n"
                  "A2\tM1\tBad debts\t5\t1:30\t22\tn/a\tLee\n\tM2\tStock counts\t4\tsoon\t18\t1\t\nTotal\t\t\t19\t6:10\t84\t4\t")
assert got["course"]["units"] == [
    {"code": "A1", "title": "A1", "modules": [
        {"code": "A1-M1", "title": "Debits and credits", "videos": 6, "video_min": 150, "mcqs": 24, "tbss": 2},
        {"code": "A1-M2", "title": "Adjusting entries", "videos": 4, "video_min": 60, "mcqs": 20, "tbss": 1}]},
    {"code": "A2", "title": "A2", "modules": [
        {"code": "A2-M1", "title": "Bad debts", "videos": 5, "video_min": 90, "mcqs": 22},
        {"code": "A2-M2", "title": "Stock counts", "videos": 4, "mcqs": 18, "tbss": 1}]}], got["course"]
assert [c["field"] for c in got["columns"]] == ["unit", "code", "title", "videos", "video_min", "mcqs", "tbss", None]
assert 'The column "Instructor" isn\'t used.' in said and '5: "soon" isn\'t a video time, so Stock counts was taken without it.' in said
assert "Times such as 2:30 were read as 2 h 30 min." in said and "Left out, as not a module: Total." in said

got, said = table('MCQs,Module title,Video length (mm:ss),Score\n20,"Cash, receivables",45:10,15/20\n25,F1-M2 Leases,8:05,72%\n')
assert got["course"]["units"][0]["modules"] == [{"code": "U1-M1", "title": "Cash, receivables", "mcqs": 20, "video_min": 45,
                                                 "first_attempt": {"correct": 15, "total": 20}}]
assert got["course"]["units"][1]["modules"] == [{"code": "F1-M2", "title": "Leases", "mcqs": 25, "video_min": 8,
                                                 "first_attempt": {"correct": 18, "total": 25}}], "any order of columns"

got, said = table("Module\tVideos\tMinutes\tQuestions\tStatus\nUnit 1: Foundations\n1. Accounts\t3\t45\t20\tdone\n"
                  "2. Journals\t2\t30 min\t10\tin progress\nUnit 2: Reports\n3. Statements\t4\t1h 10m\t25\t\n"
                  "Mini Exam 1\t\t75\t\t\nSimulated Exam\t\t4 h\t\t\nBonus exam\t\t\t\t\n")
assert flat(got) == [("U1-M1", "Accounts"), ("U1-M2", "Journals"), ("U2-M3", "Statements")]
assert [u["title"] for u in got["course"]["units"]] == ["Foundations", "Reports"]
assert [m.get("state") for m in got["course"]["units"][0]["modules"]] == ["done", "partial"]
assert got["course"]["units"][1]["modules"][0]["video_min"] == 70
assert got["course"]["exams"] == [
    {"code": "ME1", "title": "Mini Exam 1", "minutes": 75, "after": "U2", "covers": ["U1", "U2"]},
    {"code": "SE1", "title": "Simulated Exam", "minutes": 240, "simulated": True}]

got, said = table("| Module | Video (h) | MCQ |\n|---|---|---|\n| F1-M1 Framework | 1.5 | 30 |\n| F2-M1 Leases | 0.75 | 28 |\n")
assert [(m["code"], m["video_min"]) for u in got["course"]["units"] for m in u["modules"]] == [("F1-M1", 90), ("F2-M1", 45)]
# Columns set apart by spaces, with empty cells: where the others stand says which column each is in.
got, said = table("Unit      Module       Videos  Video time  MCQs\n"
                  "Basics    Ledgers           3      1h 20m    25\n"
                  "          Payables                  45m\n"
                  "          Accruals                           18\n"
                  "More      Stock             4                 12\n"
                  "          Review\n")
assert [(u["title"], [(m["title"], m.get("videos"), m.get("video_min"), m.get("mcqs")) for m in u["modules"]])
        for u in got["course"]["units"]] == [
    ("Basics", [("Ledgers", 3, 80, 25), ("Payables", None, 45, None), ("Accruals", None, None, 18)]),
    ("More", [("Stock", 4, None, 12), ("Review", None, None, None)])], got["course"]
got, said = table("Module   Videos   MCQs\nLedgers   3   25\nLong-term liabilities   4   30\nStock   2   12\n")
assert [(m["videos"], m["mcqs"]) for m in got["course"]["units"][0]["modules"]] == [(3, 25), (4, 30), (2, 12)], "not in line"
# A list of titles, one a line. What could name a column is a title there too, and nothing before it is lost.
for text in ("Listening\nReading\nWriting\nSpeaking\n", "Cash\nProblems\nLoans\n", "Group\nRing\nField\n"):
    got, said = table(text)
    assert [title for _, title in flat(got)] == text.split(), (got["course"], said)
got, said = table("Modules\nLedgers\nPayables\n")
assert [title for _, title in flat(got)] == ["Ledgers", "Payables"]
got, said = table("Cover\nTitle Page\nCopyright\n1 Maps and scales\n2 Reading\nIndex\n", "book")
assert flat(got) == [("Ch01", "Maps and scales"), ("Ch02", "Reading")] and "Cover, Title Page, Copyright, Index" in said, said
got, said = table("Lesson;Time\nLedgers;40\nPayables;1,5 h\n")
assert [m["video_min"] for m in got["course"]["units"][0]["modules"]] == [40, 90]
# Hours and minutes as they are written: together, apart, with only the first of the two named; and a comma for thousands.
lengths = {"1h20m": 80, "1hr20min": 80, "1h 20": 80, "2h05": 125, "1 hour 20 minutes": 80, "45m30s": 46, "1,200": 1200,
           "1½ h": 90, "1 1/2 hours": 90, "1/2 hour": 30, "2 x 45 min": 90, "90 sec": 2, "12:30 min": 12, "1:20 h": 80}
got, said = table("Lesson\tTime\n" + "".join(f"Topic {text}\t{text}\n" for text in lengths))
assert [m["video_min"] for m in got["course"]["units"][0]["modules"]] == [*lengths.values()], got["course"]
# A number that says which pages or exercises isn't taken for how many, or for how long.
syllabus = "Week\tTopic\tReading\tExercises\n1\tStart\tCh. 1 (pp. 3-20)\t1-10\n2\tBooks\t21-44\t11-25\n3\tCash\t45 min\t12 (1h 10m)\n"
got, said = table(syllabus)
assert [(m.get("read_min"), m.get("questions")) for m in got["course"]["units"][0]["modules"]] == [(None, 10), (None, None), (45, 12)]
assert '"21-44" isn\'t a reading time' in said and '"11-25" isn\'t a number of questions' in said
got, said = table(syllabus.replace("20)", "20, 23-24)"), columns=["code", "title", "pages", "questions"])
assert [m.get("pages") for m in got["course"]["units"][0]["modules"]] == [20, 24, None], got["course"]
# A comma or a dot in the middle between a number and its title is no part of the title.
got, said = table('Unit,Module,Time\n"Unit 1, Basics","Module 1, Ledgers",1:20\n,"Module 2 • Payables",0:45\n')
assert [(u["title"], [m["title"] for m in u["modules"]]) for u in got["course"]["units"]] == [("Basics", ["Ledgers", "Payables"])]
# A unit that is named without a code goes by its modules' codes, whether it has a row or a cell over several rows to itself.
for text in ("Module\tMCQs\tTime\nUnit 1 Reporting\t\t\nF1-M1 Framework\t30\t45\nF1-M2 Revenue\t20\t45\nMini exam 1\t\t60\n"
             "Unit 2 Assets\t\t\nF2-M1 Leases\t28\t50\nUnit 3 Bonds\t\t\n",
             "Unit\tModule\tMCQs\tTime\nUnit 1 Reporting\tF1-M1 Framework\t30\t45\n\tF1-M2 Revenue\t20\t45\n"
             "\tMini exam 1\t\t60\nUnit 2 Assets\tF2-M1 Leases\t28\t50\nUnit 3 Bonds\t\t\t\n"):
    got, said = table(text)
    assert [(u["code"], u["title"], [m["code"] for m in u["modules"]]) for u in got["course"]["units"]] == [
        ("F1", "Reporting", ["F1-M1", "F1-M2"]), ("F2", "Assets", ["F2-M1"])], got["course"]
    assert got["course"]["exams"][0]["covers"] == ["F1"] and "No title was given" not in said
    assert "Left out, as nothing is under it: Bonds." in said, said
# (Copied from a web page, the rows after the first of such a cell don't even have an empty one for it.)
got, said = table("Unit\tModule\tVideos\tMCQs\nUnit 1 Basics\tLedgers\t3\t25\nPayables\t2\t18\n"
                  "Unit 2 More\tAccruals\t4\t\nStock\t\t12\n")
assert [(u["title"], [(m["title"], m.get("videos"), m.get("mcqs")) for m in u["modules"]]) for u in got["course"]["units"]] == [
    ("Basics", [("Ledgers", 3, 25), ("Payables", 2, 18)]), ("More", [("Accruals", 4, None), ("Stock", None, 12)])], got["course"]
got, said = table("Unit\tModule\tTime\tMCQs\nBasics\tLedgers\t1h 58m\t25\nPayables\t1h20m\t18\nMore\tAccruals\t45 min\t9\nStock\t53m\t12\n")
assert [(u["title"], [(m["title"], m["video_min"], m["mcqs"]) for m in u["modules"]]) for u in got["course"]["units"]] == [
    ("Basics", [("Ledgers", 118, 25), ("Payables", 80, 18)]), ("More", [("Accruals", 45, 9), ("Stock", 53, 12)])], got["course"]
got, said = table("Unit\tModule\nUnit 1 Basics\tLedgers\nPayables\nUnit 2 More\tAccruals\nStock\nUnit 3 Bonds\n")
assert flat(got) == [("U1-M1", "Ledgers"), ("U1-M2", "Payables"), ("U2-M1", "Accruals"), ("U2-M2", "Stock")], got["course"]
got, said = table("Module\tMCQs\nF1-M1 Framework\t30\nF10-M1 Bonds\t20\nF2-M1 Leases\t28\n")
assert [u["code"] for u in got["course"]["units"]] == ["F1", "F10", "F2"], "F10 is a unit of its own, wherever it stands"
# A table for each unit, under its name: the first of the names is a unit's as well. (Over one table it is the table's.)
for first, second in (("Unit 1: Basics", "Unit 2: More"), ("Basics", "More"), ("F1 Basics", "F2 More")):
    heading = "Module\tVideos\tMCQs\n"
    got, said = table(f"{first}\n{heading}Ledgers\t3\t25\nPayables\t2\t18\n{second}\n{heading}Stock\t4\t12\n")
    assert [(u["title"], [m["title"] for m in u["modules"]]) for u in got["course"]["units"]] == [
        ("Basics", ["Ledgers", "Payables"]), ("More", ["Stock"])], (first, got["course"])
got, said = table("Course outline\nModule\tVideos\tMCQs\nLedgers\t3\t25\nPayables\t2\t18\n")
assert [u["title"] for u in got["course"]["units"]] == ["All modules"]
# What comes before Unit 1, or between two units, doesn't take the place of one of them.
rest = "Unit 1 Basics\t\nLedgers\t30\nUnit 2 More\t\nStock\t10\n"
for text, name in ((rest.replace("Unit 2", "Interlude\t\nTax\t5\nUnit 2"), "Interlude"),
                   ("Orientation\t\nWelcome\t5\n" + rest, "Orientation"), ("Welcome\t5\n" + rest, "Introduction")):
    got, said = table("Module\tMCQs\n" + text)
    units = {u["code"]: (u["title"], [m["title"] for m in u["modules"]]) for u in got["course"]["units"]}
    assert (units.pop("U1"), units.pop("U2")) == (("Basics", ["Ledgers"]), ("More", ["Stock"])), got["course"]
    assert [title for title, _ in units.values()] == [name], units
# Out of a PDF: nothing but a space between the cells, and an empty one leaves no trace (which it was can't be told).
got, said = table("Module Videos Video time MCQs\nUnit 1 Basics\nLedgers 3 1h 20m 25\nSales under Topic 606 2 0:45 18\n"
                  "Payables 4 30\nTotal 9 2:05 73\n")
(basics,) = got["course"]["units"]
assert basics["title"] == "Basics" and basics["modules"] == [
    {"code": "U1-M1", "title": "Ledgers", "videos": 3, "video_min": 80, "mcqs": 25},
    {"code": "U1-M2", "title": "Sales under Topic 606", "videos": 2, "video_min": 45, "mcqs": 18},
    {"code": "U1-M3", "title": "Payables 4 30"}], basics
for heading in ("Module Time MCQs", "Code Title Length Questions", "Topic Video min MCQs", "No. Lesson name Duration Exercises"):
    got, said = table(f"{heading}\nF1 Basics\nF1-M1 Ledgers 1h20m 25\nF1-M2 Trial balance 45m 18\n")
    (unit,) = got["course"]["units"]
    assert unit["title"] == "Basics" and [[*m.values()] for m in unit["modules"]] == [
        ["F1-M1", "Ledgers", 80, 25], ["F1-M2", "Trial balance", 45, 18]], (heading, got["course"])
for one, two in (("Unit 1", "Unit 2"), ("F1", "F2"), ("1", "2")):  # with a column for the unit, in each row or at the first
    for more in (one, ""):
        got, said = table(f"Unit Module Videos Length MCQs\n{one} Ledgers 3 1h 20m 25\n{f'{more} Payables 2 45m 18'.strip()}\n"
                          f"{one} total 5 2h 5m 43\n{two} Stock 4 30\n")
        assert [[m["title"] for m in u["modules"]] for u in got["course"]["units"]] == [["Ledgers", "Payables"], ["Stock 4 30"]]
        assert got["course"]["units"][0]["modules"][1]["video_min"] == 45, got["course"]
got, said = table("Unit Module Videos MCQs\nReporting Ledgers 3 25\nReporting Payables 2 18\n")
assert [title for _, title in flat(got)] == ["Reporting Ledgers", "Reporting Payables"], "where the unit ends isn't known"
got, said = table("Module Time\nLedgers 1:20\nPayables 0:45\nStock 2:05\n")
assert [m["video_min"] for m in got["course"]["units"][0]["modules"]] == [80, 45, 125], got["course"]
# (Numbers that go up from row to row don't make a contents page of a table that has headings.)
for gap in (" ", "    "):
    got, said = table("Module Videos Time MCQs\nLedgers 3 80 18\nPayables 2 45 25\nStock 5 30 31\n".replace(" ", gap))
    assert [[*m.values()][1:] for m in got["course"]["units"][0]["modules"]] == [
        ["Ledgers", 3, 80, 18], ["Payables", 2, 45, 25], ["Stock", 5, 30, 31]], got["course"]
got, said = table("Module\tVideo minutes\nLedgers\t40\nPayables\tsoon\n")
assert [c["field"] for c in got["columns"]] == ["title", "video_min"] and '"soon" isn\'t a video time' in said, "one word is no title"

# What adds the modules up isn't one: a total under a unit, or the unit's own row over them, by its name or by its code.
rows = ("Journals\t4\t1:20\t30\n", "Trial balance\t3\t0:45\t25\n", "Bank\t2\t0:35\t20\n", "Petty cash\t1\t0:12\t10\n")
own = [("U1-M1", "Journals"), ("U1-M2", "Trial balance"), ("U2-M1", "Bank"), ("U2-M2", "Petty cash")]
for unit1, total1, unit2, total2 in (
        ("Unit 1: Ledgers\n", "Unit 1 total\t7\t2:05\t55\n", "Unit 2: Cash\n", "Subtotal\t3\t0:47\t30\n"),
        ("Unit 1: Ledgers\t7\t2:05\t55\n", "", "Unit 2: Cash\t3\t0:47\t30\n", ""),
        ("Unit 1: Ledgers\t9\t3:00\t70\n", "", "Unit 2: Cash\t3\t0:47\t30\n", "Cash total\t3\t0:47\t30\n")):
    got, said = table("Module\tVideos\tTime\tMCQs\n" + unit1 + rows[0] + rows[1] + total1 + unit2 + rows[2] + rows[3] + total2
                      + "Grand total\t10\t2:52\t85\n")
    assert flat(got) == own and [u["title"] for u in got["course"]["units"]] == ["Ledgers", "Cash"], got["course"]
    assert "Left out, as not a module: " in said and "Grand total" in said
got, said = table("Code\tTitle\tTime\tMCQs\nF1\tLedgers\t2:05\t55\nF1-M1\tJournals\t1:20\t30\nF1-M2\tTrial balance\t0:45\t25\n"
                  "F2\tCash\t\t\nF2-M1\tBank\t0:35\t20\n")
assert flat(got) == [("F1-M1", "Journals"), ("F1-M2", "Trial balance"), ("F2-M1", "Bank")]
assert [(u["code"], u["title"]) for u in got["course"]["units"]] == [("F1", "Ledgers"), ("F2", "Cash")]
# A module that is only named like one of those stays one.
got, said = table("Module\tVideos\tTime\nUnit 1: Quality\t6\t2:00\nTotal quality management\t4\t1:20\nSums of squares\t2\t0:40\n"
                  "Unit 1 review\t\t0:30\nTotal\t6\t2:30\n")
assert [t for _, t in flat(got)] == ["Total quality management", "Sums of squares", "Unit 1 review"], got["course"]

# Numbers without a heading could be anything: they are left out until the learner says what they are.
bare = "F1-M1\tFramework\t80\t30\nF1-M2\tLeases\t60\t28\n"
got, said = table(bare)
assert flat(got) == [("F1-M1", "Framework"), ("F1-M2", "Leases")] and "Column 3 (80) has no heading, so it isn't used." in said
got, said = table(bare, columns=["code", "title", "video_min", "mcqs"])
assert got["course"]["units"][0]["modules"][1] == {"code": "F1-M2", "title": "Leases", "video_min": 60, "mcqs": 28}
got, said = table(bare, columns=["code", "title", None])
assert "video_min" not in got["course"]["units"][0]["modules"][0]
assert "isn't something a column can hold" in refused(ValueError, read_table, bare, None, ["colour"])
got, said = table("Ledgers\nPayables\nStock counts, and what they cost\n")
assert flat(got) == [("U1-M1", "Ledgers"), ("U1-M2", "Payables"), ("U1-M3", "Stock counts, and what they cost")]
got, said = table("Title\tMCQs\nLedgers\t99999999999999999999\nPayables\t20\n")
assert got["course"]["units"][0]["modules"][0] == {"code": "U1-M1", "title": "Ledgers"} and "isn't a number of MCQs" in said
got, said = table("Title\tMCQs\n" + "".join(f"Topic {n}\t20\n" for n in range(2500)))
assert len(flat(got)) == 1999 and "Only the first 2000 rows were looked at." in said  # (the heading is one of them)
for nothing in ("", "  \n\n", "1\t2\n3\t4\n"):
    got, said = table(nothing)
    assert got["course"] is None and "No modules were found in it. Paste one row a module" in said, (nothing, got)
ok("a pasted table becomes units and modules, and says what it couldn't make out")

# --- A book: a table, or its contents page ----------------------------------------------------------------------------------------------------
got, said = table("Part,Chapter,Title,Pages,Questions,Cases\nPart I,1,Start,12-38,15,4\n,2,Next,39-50,10,\nPart II,3,Later,51-90,12,1\n")
assert got["course"]["kind"] == "book" and got["course"]["units"][0]["modules"] == [
    {"code": "Ch01", "title": "Start", "pages": 27, "questions": 15, "scenarios": 4},
    {"code": "Ch02", "title": "Next", "pages": 12, "questions": 10}]
assert got["course"]["units"][1]["code"] == "Part II"
got, said = table("Chapter\tReading time\tQuestions\nLedgers\t45 min\t10\nPayables\t1h\t12\n")
assert got["course"]["kind"] == "book" and got["course"]["units"][0]["modules"][1] == {
    "code": "Ch02", "title": "Payables", "read_min": 60, "questions": 12}
for contents in ("Preface ........ vii\nPart I On the Trail ........ 1\nChapter 1  Maps and scales ........ 3\n"
                 "Chapter 2  Weather ........ 25\nPart II Higher Up ....... 60\nChapter 3  Snow and ice ........ 61\n"
                 "Chapter 4  Rescue ........ 99\nIndex ........ 140\n",
                 "Contents v\nPart I On the Trail 1\n1 Maps and scales 3\n2 Weather 25\nPart II Higher Up 60\n3 Snow and ice 61\n"
                 "4 Rescue 99\nIndex 140\n",
                 "Contents\nPreface vii\nPart I On the Trail 1\n1 Maps and scales 3\n1.1 Contours 5\n1.2 Bearings 14\n1.2.1 By night 20\n"
                 "2 Weather 25\n2.1 Clouds 26\nPart II Higher Up 60\n3 Snow and ice 61\n4 Rescue 99\n4.1 Calling for help 101\n"
                 "Index 140\n"):
    got, said = table(contents)
    assert got["course"]["kind"] == "book" and [u["title"] for u in got["course"]["units"]] == ["On the Trail", "Higher Up"]
    assert [(m["code"], m["title"], m["pages"]) for u in got["course"]["units"] for m in u["modules"]] == [
        ("Ch01", "Maps and scales", 22), ("Ch02", "Weather", 35), ("Ch03", "Snow and ice", 38), ("Ch04", "Rescue", 41)], got["course"]
    assert "Index" in said
assert [m.get("sections") for u in got["course"]["units"] for m in u["modules"]] == [
    ["1.1 Contours", "1.2 Bearings"], ["2.1 Clouds"], None, ["4.1 Calling for help"]]  # (the last of them has sections)
assert 'Lines such as "1.1 Contours" were taken for the sections of a chapter.' in said
# Copied over several pages, with what stands at the head and the foot of each.
got, said = table("vi Contents\n1 Maps and scales 3\n2 Weather 25\nvii\nviii Contents\n3 Snow and ice 61\n4 Rescue 99\nPage 9\nIndex 140\n")
assert [(u["title"], [(m["title"], m["pages"]) for m in u["modules"]]) for u in got["course"]["units"]] == [
    ("All chapters", [("Maps and scales", 22), ("Weather", 36), ("Snow and ice", 38), ("Rescue", 41)])], got["course"]
# A title that goes on in the next line, and a chapter's number with a line to itself.
for contents in ("1 Maps and\nscales 3\n1.1 Contours and what they\nsay 5\n2 Weather 25\n3 Snow,\nice and\nthaw 61\nIndex 99\n",
                 "Chapter 1\nMaps and scales ... 3\n1.1 Contours and what they say ... 5\nChapter 2:\nWeather ... 25\nChapter 3\n"
                 "Snow, ice and thaw ... 61\nIndex ... 99\n",
                 "1\nMaps and scales 3\n1.1 Contours and what they say 5\n2\nWeather 25\n3\nSnow, ice and thaw 61\nIndex 99\n"):
    got, said = table(contents)
    assert [(m["code"], m["title"], m["pages"], m.get("sections")) for m in got["course"]["units"][0]["modules"]] == [
        ("Ch01", "Maps and scales", 22, ["1.1 Contours and what they say"]), ("Ch02", "Weather", 36, None),
        ("Ch03", "Snow, ice and thaw", 38, None)], got["course"]
heading = "Module\tVideos\tMCQs\n"
got, said = table(f"{heading}Ledgers\t3\t25\nPayables\t2\t18\nPage 1 of 2\n{heading}Stock\t4\t12\nCash\t1\t5\nPage 2 of 2\n")
assert [title for _, title in flat(got)] == ["Ledgers", "Payables", "Stock", "Cash"] and not got["problems"]
# A part and its first chapter begin on the same page in many books, and so do a chapter and its first section.
for gap in (" ", " ..... ", "\t"):
    got, said = table("".join(f"{title}{gap}{page}\n" for title, page in (
        ("Part I On the Trail", 1), ("1 Maps and scales", 1), ("1.1 Contours", 1), ("1.2 Bearings", 14), ("2 Weather", 25),
        ("2.1 Clouds", 25), ("2.2 Wind", 25), ("3 Rescue", 60), ("Index", 81))))
    assert got["course"]["kind"] == "book" and [(m["title"], m["pages"], m.get("sections"))
                                                for m in got["course"]["units"][0]["modules"]] == [
        ("Maps and scales", 24, ["1.1 Contours", "1.2 Bearings"]), ("Weather", 35, ["2.1 Clouds", "2.2 Wind"]),
        ("Rescue", 21, None)], (gap, got["course"])
got, said = table("Foreword iii\nMaps and scales 3\n1.1 Contours 5\n1.2 Bearings 14\nWeather 25\n2.1 Clouds 26\n")
assert [(m["title"], m.get("pages"), m["sections"]) for m in got["course"]["units"][0]["modules"]] == [
    ("Maps and scales", 22, ["1.1 Contours", "1.2 Bearings"]), ("Weather", None, ["2.1 Clouds"])], "chapters without a number"
got, said = table("Section\tTitle\tQuestions\n4.1\tSlopes\t12\n4.2\tRates\t9\n", "book", ["code", "title", "questions"])
assert flat(got) == [("4.1", "Slopes"), ("4.2", "Rates")], "sections with work of their own, and no chapter over them"
got, said = table("Title\tPages\tVideos\nLedgers\t20\t3\n", "book")
assert got["course"]["units"][0]["modules"] == [{"code": "Ch01", "title": "Ledgers", "pages": 20}]
assert "belongs to a course, and this is a book" in said
ok("a book's chapters come out of a table or its contents page, with their pages")
