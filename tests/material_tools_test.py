"""Offline checks of what the tutor can do with the study materials (no API calls): search with the page's text, page
numbers as printed, a file's headings, how far a book has been read, and names that fit several files or none.

    .venv\\Scripts\\python tests\\material_tools_test.py
"""

import asyncio
import os
import sys
import tempfile
from pathlib import Path

os.environ.update(TUTOR_DATA_DIR=tempfile.mkdtemp(), ANTHROPIC_API_KEY="test-key-not-used", ELEVENLABS_API_KEY=" ")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from tutor import intake, store  # noqa: E402
from tutor import server as web  # noqa: E402
from tutor.materials import build_record  # noqa: E402
from tutor.session import TutorSession, subject_index  # noqa: E402
from tutor.tools import LASTING_TOOLS, ToolContext  # noqa: E402

FILL = "The keeper wrote the hour in the book, trimmed the lamp and looked at the glass once more before the light went. " * 8
NOVEL = ["", *(f"Chapter {n}\n\n{FILL}\n\n{said}" for n, said in enumerate((
    "Nobody had told Marta that the lighthouse was for sale.",
    "The buyer came by boat and would not give his name.",
    "It was her own brother who had bought the lighthouse, under another name."), start=1))]
sid = store.create_subject("Night Reading")["id"]
book = {**build_record("novel", "The Keeper.epub", NOVEL), "role": "reading", "printed": ["", "1", "2", "3"]}
store.save_material_record(sid, book)
store.save_material_record(sid, {**build_record("w4", "Notes week 4.pdf", ["Week 4\n\nCash is counted twice a day."]), "role": "notes"})
store.save_material_record(sid, {**build_record("w42", "Notes week 42.pdf", ["Week 42\n\nStock is counted once a year."]), "role": "notes"})
ctx = ToolContext(subject_id=sid, session_id="s1", get_index=lambda: subject_index(sid), minutes_elapsed=lambda: 0)


def use(name, **args):
    return asyncio.run(ctx.run(name, args))


r = use("search_materials", query="who bought the lighthouse")
assert not r.is_error and "The Keeper p. " in r.content and FILL not in r.content, r.content
r = use("search_materials", query="cash counted twice a day", read=True)
assert r.content.count("Cash is counted twice a day.") == 2 and "=== Notes week 4 " in r.content, r.content
print("ok  a search says where a thing is, and gives the best page's text when it is asked for")

r = use("read_pages", file="Keeper", start_page="printed 2")
assert "page 3/4 (printed 2)" in r.content and "The buyer came by boat" in r.content and "[Next page: 4]" in r.content, r.content
assert use("read_pages", file="Keeper", start_page=3).content == r.content
r = use("read_pages", file="Keeper", start_page=9)
assert r.is_error and "pages 1 to 4" in r.content, r.content
r = use("material_contents", file="The Keeper")
assert "p. 2 Chapter 1" in r.content and "p. 4 Chapter 3" in r.content, r.content
print("ok  pages are found by the number printed on them too, and a file's headings can be asked for")

r = use("read_pages", file="notes week", start_page=1)
assert r.is_error and r.content == '"notes week" could be "Notes week 4" or "Notes week 42". Say which.', r.content
assert "Cash" in use("read_pages", file="week 4", start_page=1).content
r = use("view_page", file="Atlas", page=1)
assert r.is_error and r.content.startswith('No file is called "Atlas". The files are ') and "The Keeper" in r.content, r.content
print("ok  a name that fits several files, or none, is asked about")

# What the tutor is told of each file: what it is for, how far it has been read and what is in it; two with one name included.
twins = store.create_subject("Two of a kind")["id"]
for n, words in enumerate(("Chapter 1\n\nCash comes first.", "Chapter 2\n\nStock comes second."), start=1):
    store.save_material_record(twins, {**build_record(f"t{n}", "Handout.pdf", [words]), "role": "notes" if n == 1 else "questions"})
store.save_material_record(twins, {**book, "position": {"page": 2, "on": store.study_date().isoformat()}})
told = TutorSession(twins).system[0]["text"]
told = told[told.index("# Study materials"):told.index("# The learner's topic tracker")]
assert told.count("Handout") >= 2 and "The Keeper" in told and "p. 2" in told, told
assert not store.load_progress(store.create_subject("Unborn")["id"]).get("open")
print("ok  a session starts by knowing what each file is and how far it has been read, also when two have the same name")

changed = intake.changes.get(sid, 0)
r = use("set_reading_position", say="Then I'll say nothing of what comes next.", file="Keeper", page="printed 2")
assert not r.is_error and "read The Keeper up to p. 3" in r.content, r.content
position = store.material_summary(sid, "novel")["position"]
assert position == {"page": 3, "on": store.study_date().isoformat()} and intake.changes[sid] == changed + 1, position
r = use("search_materials", query="her own brother bought the lighthouse", read=True)
assert "NOT READ YET" in r.content and "The reader has got to p. 3 of The Keeper" in r.content, r.content
assert use("set_reading_position", file="Keeper", page=40).is_error and store.material_summary(sid, "novel")["position"] == position
assert "set_reading_position" in LASTING_TOOLS
print("ok  how far a book has been read is kept, and what comes after it is marked")

# --- A book in several files, in a book club: the reader's place is in one of them
club = store.create_subject("The Long Poem", style=store.DISCUSSION)["id"]
for n, line in enumerate(("The wood was dark and he had lost the road.", "A poet came and said he knew the way.",
                          "Above the gate the letters gave no hope.", "The first ring held the ones who came too soon."), start=1):
    store.save_material_record(club, build_record(f"c{n}", f"Canto {n:02}.txt", [f"Canto {n}\n\n{line}", f"{line} {FILL}"]))
ctx = ToolContext(subject_id=club, session_id="s2", get_index=lambda: subject_index(club), minutes_elapsed=lambda: 0)
r = use("set_reading_position", file="Canto 3", page=2)
assert "The files after it in the same book count as not begun." in r.content, r.content
assert store.material_summary(club, "c3")["role"] == "reading", "that is what the tool is for"
assert "NOT READ YET" in use("search_materials", query="the first ring held the ones who came too soon").content
assert "NOT READ YET" not in use("search_materials", query="the wood was dark and he had lost the road").content
use("set_reading_position", file="Canto 2", page=1)
places = {f"c{n}": store.material_summary(club, f"c{n}")["position"] for n in range(1, 5)}
assert places["c2"]["page"] == 1 and not any(places[c] for c in ("c1", "c3", "c4")), places
assert "NOT READ YET" in use("search_materials", query="above the gate the letters gave no hope").content, "canto 2, not 3"
ctx = ToolContext(subject_id=sid, session_id="s1", get_index=lambda: subject_index(sid), minutes_elapsed=lambda: 0)
print("ok  in a book of several files the place in one says what of the others has been read")

# --- A passage on the board is what the book says, word for word
passage = "```passage The Keeper, ch. 2\n{}\n```"
r = use("show_on_board", say="Look.", title="The buyer", content=passage.format("1 The buyer came by boat and would not give his name."))
assert (r.content, r.unfinished) == ("The board now shows it.", False), r.content
r = use("show_on_board", say="Look.", title="The buyer", content=passage.format(
    "1 The buyer came by boat but would not give a name.\nBring them all to me // not in the book"))
assert r.unfinished and 'You wrote "The buyer came by boat but would not give a name."' in r.content, r.content
assert "The Keeper, p. 3 has: " in r.content and "would not give his name" in r.content, r.content
assert 'Not found as quoted: "Bring them all to me".' in r.content and "from memory" in r.content, r.content
r = use("show_on_board", say="", mode="change", changes=[["but would not give a name", "and would not give his name"]])
assert (r.content, r.unfinished) == ("The board now shows it.", False), r.content
r = use("show_on_board", say="Fill it in.", content=passage.format("The buyer came by ? and would not give his name."))
assert not r.unfinished and "Boxes: 1 " in r.content, r.content
print("ok  a passage that isn't quite what the book says goes back to be put right")


def board(content: str, **more) -> str:
    """What the tutor is told of a board, after the sentence that it is on show ("": nothing else)."""
    r = use("show_on_board", say="Look.", content=content, **more)
    assert r.content.startswith("The board now shows it.") and r.unfinished == ("quoted" in r.content or "You wrote" in r.content), r
    return r.content.removeprefix("The board now shows it.").strip()


# --- What isn't in the materials at all is mentioned too: each line once, and of another text only the first time
said = board(passage.format("The buyer gave no name and had come by boat.\nNobody ever rowed so far for a bed and a bowl of soup."))
assert said.startswith('Not found as quoted: "The buyer gave no name and had come by boat." (the nearest: The Keeper, p. 3: "'), said
assert "came by boat and would not give his name" in said and '; "Nobody ever rowed so far for a bed and a bowl of soup.".' in said, said
assert not board(passage.format("Nobody ever rowed so far for a bed and a bowl of soup.")), "it has been told"
assert "Not found as quoted" in board(passage.format("Marta took the oars herself and rowed until it was light.")), "another line is"
for fine in ("The buyer came by ____ and would not give his name.", "The buyer ?[came|went] by boat and would not give his name.",
             "Nobody had told Marta that … the lighthouse was for sale.", "[...] trimmed the lamp and looked at the glass once more . . .",
             "He never came"):
    assert "ound as quoted" not in (said := board(passage.format(fine))) and "You wrote" not in said, (fine, said)
other = "```passage The Ferryman, {}\n{}\n```"
assert not board(other.format("from memory", "The river has no other side, he said.")), "the tutor has said so itself"
assert "Not found as quoted" in board(other.format("lines 11 to 13", "He rowed because the river asked him to,"))
assert not board(other.format("line 14", "and what the river asks it asks but once.")), "another text: once is enough"
assert not board("```passage\nA voyage for madmen and for salesmen only.\n```"), "whichever it is"
assert not board("> A dark night for a drive to the harbour and back."), "in a course > is any remark"
ctx.said = lambda: ["Well. I think, um, she knew all along who had bought it. And she said nothing."]
assert not board(passage.format("I think she knew all along who had bought it.")), "their own words"
scan = {**build_record("scan", "Harbour log.pdf", [f"Tbe barbour 1og of tbe year {n}" for n in range(9)]), "text": "garbled"}
store.save_material_record(sid, scan)
assert not board("```passage Harbour log, p. 4\nThe harbour was closed to all boats for a week.\n```"), "who knows what stands there"
torn = ["The Ferry\n\nBy morning there were two men in the boat, and neither",
        "17\n\none could say which one had come. The lamp went out."]
store.save_material_record(sid, {**build_record("torn", "The Ferry.pdf", torn), "role": "reading"})
assert not board("```passage The Ferry\nBy morning there were two men in the boat, and neither one could say which one had come.\n```"), \
    "a line that goes on after the next page's number is word for word"
print("ok  a line that is nowhere in the materials is mentioned, once, and another text is left in peace")

# --- In a book club what stands after a > is a quotation too
DRAFT = ("My aunt kept the gate. She let nobody through before noon, not even the priest. We stood there with our coats on. "
         "Nobody asked her why, and nobody thanked her when it opened.")
ctx = ToolContext(subject_id=club, session_id="s2", get_index=lambda: subject_index(club), minutes_elapsed=lambda: 0,
                  said=lambda: ["He goes with him because being led is easier than being lost.", DRAFT])
store.save_idea(club, title="Being led", idea="An essay on why we follow. Every guide is a stranger first.",
                quotes=["I would rather be lost than led"])
for fine in ("> The wood was dark and he had lost the road.", "> *A poet came and said he knew the way.*\n> — The Long Poem, canto 2",
             '> "Above the gate the letters gave no hope." (canto 3)', "> The first ring held the ones who came too soon. — Canto 4",
             "> Being led is easier than being lost.", "> I would rather be lost than led.", "> Every guide is a stranger first.",
             "> - what he sees when he looks back at the wood", "> Why does he trust a man he has never met?",
             "> A title for it: Every guide begins as nobody", '> "A poet came and said he knew the way" - Canto 2',
             "> " + DRAFT):
    assert not board(fine), (fine, board(fine))
assert board("> The wood was dark but he had found the road.").startswith("A passage has to be word for word. You wrote ")
said = board("> A poet stood there and he told him nothing.\n> — The Long Poem, canto 2")
assert said.startswith('Not found as quoted: "A poet stood there and he told him nothing."') and "poet" in said, said
assert "Not found as quoted" in board("> Hope is the last thing that a gate will take from you."), "with no source it is the book's"
assert "Not found as quoted" in board("> Arms and the man I sing, the first to come from Troy\n> — Virgil, Aeneid 1.1")
assert not board("> Of all that breathes and crawls across the earth\n> — Homer, Odyssey 18"), "another text again"
# (Where it says that a line is from memory, it has done what it would be asked to do.)
for n, fine in enumerate(("**Canto 9** (from memory)\n> {}", "> {} (from memory)", "> {}\n\nI know this one by heart: check it."), start=5):
    assert not board(fine.format(f"Of the {n} gates he opened only the last.")), fine
assert not board("> No guide has ever told him where it ends.", title="Canto 9, from memory")
assert "Not found as quoted" in board("> No guide has ever asked him who he was."), "the next one is mentioned again"
print("ok  in a book club the lines after a > are checked as well, but not the reader's own words")
ctx = ToolContext(subject_id=sid, session_id="s1", get_index=lambda: subject_index(sid), minutes_elapsed=lambda: 0)

with TestClient(web.app, base_url="http://127.0.0.1:8765") as c:
    got = c.get(f"/api/subjects/{sid}/materials/search", params={"q": "Cash"}).json()
    hit = got["hits"][0]
    assert (hit["file"], hit["file_id"], hit["page"], got["missing"]) == ("Notes week 4", "w4", 1, []), got
    assert [hit["snippet"][a:b] for a, b in hit["marks"]] == ["Cash"], hit
    assert c.get(f"/api/subjects/{sid}/materials/search", params={"q": "zebra"}).json()["missing"] == ["zebra"]
print("ok  the page is shown the same search")
