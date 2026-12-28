"""A subject's copies, from the page through to the disk: going back to an earlier one and back again, taking the whole subject
along as a file and bringing it in, deleting it, and what helps when one of its files is damaged. In a real (headless) browser.
(What the page shows meanwhile: shell_page_test.py. What the server does with odd files: upkeep_test.py. How the app is run for
it: page_app.py.) Skipped, saying so, where there is no Chrome or Edge.

    .venv\\Scripts\\python tests\\copies_page_test.py [folder for screenshots]
"""

import io
import json
import shutil
import urllib.request
import zipfile
from datetime import timedelta

from page_app import DATA, open_page, shot

NOTICES = "[...document.querySelectorAll('#notices .say')].map((e) => e.textContent)"
SUBJECTS = "state.subjects.map((s) => s.name)"


def prepare(sid: str) -> None:
    """Two days ago there was a copy; since then they have learned something."""
    from tutor import store

    folder = store.subject_dir(sid)
    earlier = folder / "snapshots" / (store.study_date() - timedelta(days=2)).isoformat()
    earlier.mkdir(parents=True)
    for name in ("progress.json", "plan.json"):
        shutil.copyfile(folder / name, earlier / name)
    prog = store.load_progress(sid)
    topic = next(t for t in prog["topics"] if t["status"] == "Not started")
    store.set_topic(sid, topic["module"], topic["topic"], "Demonstrated", "Explained it without help")


def demonstrated(sid: str) -> int:
    from tutor import store

    return sum(t["status"] == "Demonstrated" for t in store.load_progress(sid)["topics"])


def about(page) -> None:
    """The subject's menu, About this subject, with its copies open."""
    page.click("#subjectMenuBtn")
    page.click("#subjectMenu [data-do=about]")
    page.wait("$('#aboutDlg').open")


def choose(page, path) -> None:
    """Chooses a file for "Bring in a copy", in the New subject dialog."""
    page.click("#subjectMenuBtn")
    page.click("#subjectMenu [data-do=add]")
    page.wait("$('#subjectDlg').open")
    box = page.send("Runtime.evaluate", expression="$('#importInput')")["result"]["objectId"]
    page.send("DOM.setFileInputFiles", files=[str(path)], objectId=box)


with open_page(prepare=prepare) as page:
    from tutor import plan, store

    sid = page.js("state.subjectId")
    now = demonstrated(sid)
    about(page)
    page.click("#copiesBox summary")
    page.wait("document.querySelectorAll('.copies li').length === 1")
    assert f"{now - 1} of " in page.js("$('.copies li').textContent"), page.js("$('.copies li').textContent")
    shot(page, "copies")
    page.click(".copies li button")
    page.wait(f"!$('#aboutDlg').open && {NOTICES}.some((t) => t.includes('is back to how it was'))")
    assert demonstrated(sid) == now - 1
    page.wait(f"state.detail?.progress.topics.filter((t) => t.status === 'Demonstrated').length === {now - 1}")
    page.click("#notices button")  # Undo
    page.wait(f"state.detail?.progress.topics.filter((t) => t.status === 'Demonstrated').length === {now}")
    assert demonstrated(sid) == now
    about(page)
    page.click("#copiesBox summary")
    page.wait("document.querySelectorAll('.copies li').length > 1")
    print("ok  back to how it was two days ago, and with Undo to how it is")

    link = page.js("$('#exportLink').href")
    with urllib.request.urlopen(link) as r:
        whole = r.read()
    names = zipfile.ZipFile(io.BytesIO(whole)).namelist()
    assert {"progress.json", "plan.json", "subject.json"} <= {n.rpartition("/")[2] for n in names}, names[:20]
    copy = DATA.parent / "a copy.zip"
    copy.write_bytes(whole)
    page.click("#aboutClose")
    choose(page, copy)
    page.wait("!$('#importClash').classList.contains('hidden')")
    shot(page, "which-one")
    page.click("#importClash button:first-child")  # Keep both
    page.wait("!$('#subjectDlg').open && state.subjects.length === 2")
    both, other = page.js(SUBJECTS), page.js("state.subjectId")
    assert other != sid and len(set(both)) == 2, f"they can be told apart: {both}"
    page.wait("state.detail && state.subjectId === state.detail.subject.id")
    assert demonstrated(other) == now
    assert (store.subject_dir(other) / "plan.json").read_bytes() == (store.subject_dir(sid) / "plan.json").read_bytes()
    print("ok  taken along as a file and brought in, beside the one that is there")

    # The other way: the copy takes the place of the one here, which isn't lost either.
    topic = next(t for t in store.load_progress(sid)["topics"] if t["status"] == "Not started")
    store.set_topic(sid, topic["module"], topic["topic"], "Demonstrated", "After the copy was made")
    assert demonstrated(sid) == now + 1
    choose(page, copy)
    page.wait("!$('#importClash').classList.contains('hidden')")
    page.click("#importClash button:last-child")
    page.wait(f"!$('#subjectDlg').open && {NOTICES}.some((t) => t.includes('The copy has replaced'))")
    page.wait(f"state.subjectId === {json.dumps(sid)}")
    assert demonstrated(sid) == now and page.js("state.subjects.length") == 2
    replaced = next(p for p in store.deleted_root().iterdir())
    assert "After the copy was made" in (replaced / "progress.json").read_text("utf-8"), "the one that was here is kept"
    print("ok  or in its place, with what was here kept aside")

    page.js(f"setSubject({json.dumps(other)})")
    page.wait(f"state.detail?.subject.id === {json.dumps(other)}")
    page.click("#subjectMenuBtn")
    page.click("#subjectMenu [data-do=remove]")
    page.wait("$('#deleteDlg').open")
    page.click("#deleteBtn")
    page.wait(f"!$('#deleteDlg').open && state.subjectId === {json.dumps(sid)} && {NOTICES}.some((t) => t.includes('was deleted'))")
    assert len(list(store.deleted_root().iterdir())) == 2 and len(list(store.subjects_root().iterdir())) == 1
    print("ok  a deleted one goes to a folder of its own, and the page to the one that is left")

    # One that somebody made to do harm: a thing on its list has the way to another subject for its id.
    evil = {"id": f"../../{sid}", "kind": "question", "ask": "What is gross pay?", "created": "2026-12-20", "due": "2026-12-21", "from": ""}
    copy = DATA.parent / "payroll.zip"
    with zipfile.ZipFile(copy, "w") as z:
        z.writestr("payroll/subject.json", '{"name": "Payroll"}')
        z.writestr("payroll/progress.json", json.dumps({"review": [evil]}))
    choose(page, copy)
    page.wait("state.detail?.subject.id === 'payroll'")
    page.js("showView('progress')")
    page.wait("$('#dueNow button.ghost')")
    page.click("#dueNow button.ghost")  # Take it off the list
    page.wait(f"{NOTICES}.some((t) => t.includes('gross pay') || t.includes('this app gives'))")
    assert (store.subjects_root() / sid / "progress.json").exists(), "the other subject has been deleted"
    page.js(f"setSubject({json.dumps(sid)})")
    print("ok  what is in a subject that was brought in can't reach another one")

    # The computer stopped while a file was being written, say.
    page.wait("state.detail")
    path = store.subject_dir(sid) / "progress.json"
    path.write_bytes(path.read_bytes()[:500])
    study_plan = plan.load_plan(sid)
    study_plan["tasks"][0]["done"] = store.study_date().isoformat()
    plan.save_plan(sid, study_plan)
    page.js("showView('progress')")
    page.reload()
    page.wait("$('#standIn').textContent.includes(\"couldn't be opened\")")
    shot(page, "damaged")
    page.click("#standIn button:last-child")
    page.wait("document.querySelectorAll('.copies li').length")
    page.click(".copies li button")
    page.wait("state.detail && !$('#aboutDlg').open && $('#standIn').classList.contains('hidden')")
    assert demonstrated(sid) in (now - 1, now)
    assert plan.load_plan(sid) == study_plan, "the plan could be read: what was ticked off in it today stays"
    assert "Nothing else was changed." in page.js(NOTICES)[-1], page.js(NOTICES)
    page.errors.clear()  # (the browser notes each request that fails: here the clash, twice, and the damaged subject)
    page.failed.clear()
    print("ok  a damaged file is said to be one, and an earlier copy of it opens the subject again")
print("All checks of copies passed.")
