"""How a module or topic the tutor names is found in the tracker: in every alphabet, by codes like "Ch. 4", and never
otherwise than before where the old rules found one. And what the tracker remembers of a topic.

    .venv\\Scripts\\python tests\\names_test.py
"""

import os
import random
import re
import sys
import tempfile
import unicodedata
from pathlib import Path

os.environ.update(TUTOR_DATA_DIR=tempfile.mkdtemp(), ANTHROPIC_API_KEY="", ELEVENLABS_API_KEY="")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tutor import store  # noqa: E402


# The rules as they were, for the letters a to z only.
def old_norm(text):
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def old_code(module):
    m = re.match(r"\s*([A-Za-z]*\d+(?:[-–. ]+[A-Za-z]*\d+)*)", module or "")
    return old_norm(m.group(1)) if m else ""


def old_module(progress, module):
    names = list(dict.fromkeys(t["module"] for t in progress["topics"]))
    target, code = old_norm(module), old_code(module)
    for n in names:
        if old_norm(n) == target:
            return n
    hits = [n for n in names if code and old_code(n) == code]
    if len(hits) == 1:
        return hits[0]
    hits = [n for n in names if target and target in old_norm(n)]
    return hits[0] if len(hits) == 1 else None


def old_topic(progress, module, topic):
    for t in progress["topics"]:
        if (module is None or t["module"] == module) and old_norm(t["topic"]) == old_norm(topic):
            return t
    return None


CODES = ["F1-M1", "F1-M2", "F1-M10", "F2-M3", "F2 M3", "F2–M3", "M1", "M10", "4.1", "4.10", "4", "12", "Ch04", "Ch. 4",
         "Ch. 1", "Ch. 10", "Chapter 4", "Part 2", "Unit A", "Week 3", "1-2", "", ""]
WORDS = ["Cash", "Leases", "Journal", "Entries", "Bad", "debts", "Revenue", "Inventory", "Heat", "costs", "Notes on", "&",
         "(part 1)", "10", "of", "A"]
OTHERS = ["Café", "Économie", "Öl", "Κόστος", "naïve", "Прибыль"]


def test_nothing_is_lost():
    pick = random.Random(24)

    def name(words):
        code = pick.choice(CODES)
        rest = " ".join(pick.choice(words) for _ in range(pick.randint(0, 3)))
        return (code + pick.choice([" ", ": ", " - ", ". "]) + rest).strip(" :-.") or "X"

    def as_said(n):
        return pick.choice([str.upper, str.lower, lambda s: re.sub(r"[ :.-]+", " ", s), lambda s: s.split(" ")[0],
                            lambda s: " ".join(s.split(" ")[:2]), lambda s: s + ".", lambda s: s, lambda s: s + " Cash",
                            lambda s: "".join(c if c.isascii() else "?" for c in s)])(n)

    def plain_letters(n):  # the old rules couldn't tell other names apart: see below
        return old_norm(n) and not any(c.isalpha() and not c.isascii() for c in n)

    found = more = 0
    for i in range(20_000):
        words = WORDS + OTHERS if i % 3 == 0 else WORDS
        modules = [name(words) for _ in range(pick.randint(1, 6))]
        prog = {"topics": [{"module": m, "topic": name(words)} for m in modules for _ in range(pick.randint(1, 3))]}
        asked = as_said(pick.choice(modules + [name(words)]))
        if not plain_letters(asked):
            continue
        was, now = old_module(prog, asked), store.find_module(prog, asked)
        found, more = found + (was is not None), more + (was is None and now is not None)
        assert was is None or now == was or store._norm(now) == store._norm(asked), (asked, modules, was, now)
        topic, module = as_said(pick.choice(prog["topics"])["topic"]), pick.choice([None, *modules])
        if not plain_letters(topic):
            continue
        was, now = old_topic(prog, module, topic), store.find_topic(prog, module, topic)
        assert was is None or now is was or store._norm(now["topic"]) == store._norm(topic), (topic, was, now)
    assert found > 10_000 and more > 100, (found, more)
    print(f"ok  on made-up trackers the {found:,} modules that were found still are, and {more} more")


def check(prog, wanted):
    for asked, module in wanted.items():
        assert store.find_module(prog, asked) == module, (asked, store.find_module(prog, asked))


def test_other_alphabets():
    sid = store.create_subject("Наука")["id"]
    rows = [("Глава 1. Тепло", "Теплота"), ("Глава 1. Тепло", "Работа"), ("Глава 2. Свет", "Линзы"),
            ("第3章 热学", "温度"), ("第3章 热学", "压力"), ("Κεφάλαιο 4", "Κόστος"), ("الفصل ٥", "الحرارة"),
            ("Économie", "Coûts fixes")]
    assert store.import_topics(sid, [{"module": m, "topic": t} for m, t in rows]) == len(rows)
    assert store.import_topics(sid, [{"module": m, "topic": t} for m, t in rows]) == 0, "nothing is taken in twice"
    for module, topic in rows:  # each has its own status: "Работа" isn't "Теплота"
        store.set_topic(sid, module, topic, "Demonstrated", topic)
    prog = store.load_progress(sid)
    assert len(prog["topics"]) == len(rows) and all(t["note"] == t["topic"] for t in prog["topics"]), prog["topics"]
    in_two_parts = unicodedata.normalize("NFD", "ÉCONOMIE")  # a letter and its accent, as some programs write it
    check(prog, {"ГЛАВА 1": "Глава 1. Тепло", "Глава 2": "Глава 2. Свет", "свет": "Глава 2. Свет", "第3章": "第3章 热学",
                 "ΚΕΦΆΛΑΙΟ 4": "Κεφάλαιο 4", "économie": "Économie", in_two_parts: "Économie", "?conomie": "Économie",
                 "Physik": None, "Θερμότητα": None})
    assert store.find_topic(prog, None, "КОШТ") is None
    assert store.find_topic(prog, None, "линзы")["module"] == "Глава 2. Свет"
    assert store.find_topic(prog, None, "Co?ts fixes")["topic"] == "Coûts fixes"  # from a list saved in another encoding
    assert [t["topic"] for t in store.similar_topics(prog, None, "Coûts")] == ["Coûts fixes"]
    print("ok  modules and topics are found, and kept apart, in every alphabet")


def test_codes():
    def tracker(*modules):
        return {"topics": [{"module": m, "topic": "x"} for m in modules]}

    book = tracker("Ch. 1 Cash", "Ch. 4 Leases", "Ch. 10 Costs", "Ch. 40 Audits")
    check(book, {"Ch. 4": "Ch. 4 Leases", "ch 4": "Ch. 4 Leases", "Ch04": "Ch. 4 Leases", "4": "Ch. 4 Leases",
                 "Ch. 4 Lease accounting": "Ch. 4 Leases", "CH. 1": "Ch. 1 Cash", "Ch. 10": "Ch. 10 Costs", "Ch. 2": None})
    check(tracker("F1-M1 Cash", "F1-M10 Costs", "F2-M1 Leases"),
          {"F1-M1": "F1-M1 Cash", "f2 m1": "F2-M1 Leases", "M1": None})  # the last fits two of them
    check(tracker("4.1 Cash", "4.10 Costs"), {"4.1": "4.1 Cash", "4.10": "4.10 Costs"})
    print("ok  'Ch. 4' is understood as a code, and finds neither chapter 40 nor two chapters at once")


def test_history():
    sid = store.create_subject("Bookkeeping Basics")["id"]
    assert store.import_topics(sid, [{"module": "Unit 1", "topic": "Accruals"}]) == 1
    assert store.import_topics(sid, [{"module": "UNIT 1:", "topic": "accruals"}, {"module": "unit 1", "topic": "Deferrals"},
                                     {"module": "Unit 10", "topic": "Accruals"}]) == 2
    prog = store.load_progress(sid)
    assert [(t["module"], t["topic"]) for t in prog["topics"]] == [
        ("Unit 1", "Accruals"), ("Unit 1", "Deferrals"), ("Unit 10", "Accruals")]
    print("ok  importing a tracker whose modules are written a little differently doesn't make them twice")

    def record(session, status, note):
        got, before, _ = store.set_topic(sid, "Unit 1", "Accruals", status, note, session)
        assert "history" not in got and (got["status"], got["note"]) == (status, note), got
        now = store.find_topic(store.load_progress(sid), "Unit 1", "Accruals")
        assert before["status"] == now.get("history", [{"status": "Not started"}])[-1]["status"]
        return now

    assert "history" not in record("s1", "In progress", "Mixed up the sides.")  # nothing had been recorded before
    assert record("s1", "Demonstrated", "Northwind's rent, alone.")["session"] == "s1"
    # Shown again as a warm-up, it is still the first session that a later check is compared with.
    now = record("s2", "Demonstrated", "Thayer Co.'s insurance, alone.")
    assert now["session"] == "s1" and [(h["note"], h["session"]) for h in now["history"]] == [
        ("Mixed up the sides.", "s1"), ("Northwind's rent, alone.", "s1")], now
    assert record("s2", "Retention confirmed", "Cold.")["session"] == "s1"
    assert record("s3", "In progress", "Lost it.")["session"] == "s3"
    assert record("s4", "Demonstrated", "Back.")["session"] == "s4", "from here on it has to last again"
    for n in range(20):
        now = record("s5", "In progress", f"Note {n}.")
    assert len(now["history"]) == store.HISTORY_KEPT and now["history"][-1]["note"] == "Note 18.", now["history"]
    store.set_topic(sid, "Unit 1", "Accruals", "In progress")  # the learner's own change of status leaves the note
    assert store.find_topic(store.load_progress(sid), "Unit 1", "Accruals")["note"] == "Note 19."
    print("ok  recording a topic again keeps what was recorded before, and the session it was first shown in")


if __name__ == "__main__":
    test_nothing_is_lost()
    test_other_alphabets()
    test_codes()
    test_history()
    print("Name tests passed.")
