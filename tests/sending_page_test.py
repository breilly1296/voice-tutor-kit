"""Check what the page does around a message, in a real (headless) browser: files that are still on their way when it is
sent, reading back in the conversation while a reply comes in, the click when words are sent, and settings from before.
(How the app is run for it: page_app.py.) Skipped, saying so, where there is no Chrome or Edge.

    .venv\\Scripts\\python tests\\sending_page_test.py [folder for screenshots]
"""

import json

from page_app import IDLE, bubbles, open_page, say, shot

READY = f"{IDLE} && !!testMic.rec && voiceNow() === 'listening'"
ADD = "addAttachments([new File([%s], %s, { type: %s })])"
BUTTON = "!$('#newReply').classList.contains('hidden')"


def add(page, name, text, kind="text/plain"):
    page.js(ADD % (json.dumps(text), json.dumps(name), json.dumps(kind)))


def check_old_settings(page):
    kept = "JSON.parse(localStorage.getItem('tutor.settings'))"
    page.js("localStorage.setItem('tutor.settings', JSON.stringify({ silenceMs: 400, thinkMs: 6000, voiceURI: 'x' }))")
    page.reload()
    page.wait("state.subjects.length && $('#subjectSelect').value")
    now = page.js("({ ...settings })")
    assert (now["thinkMs"], now["silenceMs"], now["version"]) == (3000, 400, 2) and "voiceURI" not in now, now
    assert page.js(f"{kept}.thinkMs") == 3000, "it is settled once"
    page.js("settings.thinkMs = 6000; saveSettings()")
    page.reload()
    page.wait("state.subjects.length && $('#subjectSelect').value")
    assert page.js("settings.thinkMs") == 6000, "chosen since then, it stays"
    print("ok  the old pause for thinking aloud becomes the new one, unless it is chosen again")


def check_files_on_their_way(page):
    page.js("testNet.hold = '/files$'")
    add(page, "ledger.csv", "Account,Debit\nCash,240", "text/csv")
    page.wait("attach.items.length === 1 && attach.items[0].status === 'uploading'")
    said = len(bubbles(page, "learner"))
    say(page, "what do you make of this file")
    # On show at once, its file as one that is still coming; and nothing has gone to the tutor yet.
    assert len(bubbles(page, "learner")) == said + 1 and page.js("document.querySelectorAll('#transcript .file-chip.coming').length") == 1
    assert page.js("attach.items.length") == 0 and page.js("$('#attachTray').classList.contains('hidden')")
    assert not page.js("state.busy") and page.js("state.turn.text") != "what do you make of this file"
    shot(page, "file-on-its-way")
    page.js("testNet.hold = ''")
    page.wait("state.turn.text === 'what do you make of this file' && !state.busy")
    link = page.js("$('#transcript a.file-chip')?.href")
    assert link and "/files/" in link and page.js("document.querySelectorAll('#transcript .file-chip.coming').length") == 0, link
    page.wait(IDLE)

    # A file they will want again goes into the materials with one press, which then says so. (Sent again, it is there already.)
    page.js("$('#transcript .file-sent').scrollIntoView({ block: 'center' })")
    page.click("#transcript .file-sent button")
    page.wait("$('#transcript .file-sent .muted')?.textContent === 'In the materials'")
    page.wait("$('#notices').textContent.includes('goes into your materials')")
    page.wait("state.detail.materials.some((m) => m.name.startsWith('ledger'))")
    shot(page, "file-kept")
    # A notice covers nothing that the conversation is held with.
    assert page.js("""(() => {
      const a = $('#notices .notice').getBoundingClientRect(), b = $('.talk-panel').getBoundingClientRect();
      return a.right <= b.left || a.left >= b.right || a.bottom <= b.top || a.top >= b.bottom;
    })()""")
    page.js("keepButton({ id: state.turn.files[0], name: 'ledger.csv' }).click()")
    page.wait("$('#notices').textContent.includes('in your materials already')")
    page.js("$('#notices').replaceChildren(); $('#transcript').scrollTop = $('#transcript').scrollHeight")

    # Two messages, the first held up by its file: they are answered in the order they were said, as one.
    page.js("testNet.hold = '/files$'")
    add(page, "notes.txt", "Cash is an asset.")
    say(page, "first the notes")
    say(page, "and then this")
    page.js("testNet.hold = ''")
    page.wait("state.turn.text === 'first the notes and then this' && !state.busy")
    assert page.js("state.turn.files.length") == 1
    page.wait(IDLE)

    # One that turns out not to be of use: the message goes without it, the page says why, and it can be taken away.
    page.js("testNet.hold = '/files$'")
    add(page, "song.mp3", "la la la", "audio/mpeg")
    say(page, "and this one")
    page.js("testNet.hold = ''")
    page.wait("state.turn.text === 'and this one' && !state.busy")
    assert page.js("state.turn.files.length") == 0 and page.js("attach.items[0].status") == "error"
    assert page.js("$('#attachTray').textContent").count("song.mp3") == 1, page.js("$('#attachTray').textContent")
    assert "went without song.mp3" in page.js("$('#notices').textContent"), page.js("$('#notices').textContent")
    page.click("#attachTray .att-x")
    page.wait("!attach.items.length && $('#attachTray').classList.contains('hidden')")
    page.wait(IDLE)
    page.errors.clear()  # (the browser notes every refused request)

    # What is too long for the conversation goes into the materials with one press.
    page.js("$('#notices').replaceChildren()")
    page.js("addAttachments([new File(['Account,Debit\\n' + 'Cash and cash equivalents,1200\\n'.repeat(4000)], 'journal.csv', { type: 'text/csv' })])")
    page.wait("$('#attachTray .att-chip.error button.small')?.textContent === 'Add to materials'")
    page.click("#attachTray .att-chip.error button.small")
    page.wait("!attach.items.length && state.detail.materials.some((m) => m.name === 'journal.csv')")
    page.wait("$('#notices').textContent.includes('journal is ready')")
    page.js("$('#notices').replaceChildren()")
    page.errors.clear()

    # Let go of over the whiteboard, a picture is attached as well: the browser would open it in place of the page, or beside it.
    page.js("""(() => {
      const data = new DataTransfer(), at = $('#board').getBoundingClientRect();
      data.items.add(new File(['x'], 'notes2.txt', { type: 'text/plain' }));
      for (const type of ['dragover', 'drop']) window.dropped = !$('#board').dispatchEvent(
        new DragEvent(type, { dataTransfer: data, bubbles: true, cancelable: true, clientX: at.x + 20, clientY: at.y + 20 }));
    })()""")
    page.wait("window.dropped && attach.items.length === 1 && attach.items[0].status === 'ready'")
    page.click("#attachTray .att-x")
    print("ok  a message waits for its files, in its turn, and goes without one that can't be used")


def check_reading_back(page):
    page.js("for (let i = 1; i <= 40; i++) addBubble('note', `Something from before, ${i}.`)")
    room = page.js("(() => { const t = $('#transcript'); return t.scrollHeight - t.clientHeight; })()")
    assert room > 200, f"the conversation is longer than its panel: {room}"
    page.js("new Promise((go) => requestAnimationFrame(() => setTimeout(go)))")  # (it has its scroll bar now)
    page.js("$('#transcript').scrollTop = 0")
    page.wait("!following")
    page.js("addBubble('note', 'Something from the app.')")
    assert page.js("$('#transcript').scrollTop") < 5, "they are left where they are reading"
    page.js("runTurn('message', 'and now', [], { via: 'typed' })")
    page.wait(BUTTON)
    assert page.js("$('#transcript').scrollTop") < 5
    shot(page, "new-reply")
    page.click("#newReply")
    page.wait(f"!({BUTTON}) && following")
    assert page.js("(() => { const t = $('#transcript'); return t.scrollHeight - t.scrollTop - t.clientHeight; })()") <= 40
    page.wait(f"state.turn.text === 'and now' && {IDLE}")
    # The window gets narrower, or a phone's keyboard comes up: the end stays in sight.
    for width, height in ((1000, 800), (760, 700), (1280, 800)):
        page.size(width, height)
        page.wait("(() => { const t = $('#transcript'); return following && t.scrollHeight - t.scrollTop - t.clientHeight < 3; })()", 5)
    # What they send themselves takes them to the end.
    page.js("new Promise((go) => requestAnimationFrame(() => setTimeout(go)))")  # (it still follows the end in this frame)
    page.js("$('#transcript').scrollTop = 0")
    page.wait("!following")
    say(page, "right")
    page.wait("following")
    page.wait(f"state.turn.text === 'right' && {IDLE}")
    print("ok  someone reading further up is left there, and a button tells of the new reply")


def check_click(page):
    page.js("window.clicks = 0; const made = audio().createOscillator.bind(audioCtx);"
            "audioCtx.createOscillator = () => { window.clicks++; return made(); }")

    def spoken(words):
        page.wait("!!testMic.rec")
        page.js(f"testMic.hear({json.dumps(words)}, true)")
        page.wait(f"state.turn.text === {json.dumps(words)} && {READY}")

    spoken("so the cash goes up by the same amount")
    assert page.js("window.clicks") == 0, "off, until it is wanted"
    page.click("#settingsBtn")
    page.wait("$('#settingsDlg').open")
    page.click("#settingsDlg details summary")
    page.wait("$('#settingsDlg details').open")
    page.click("#clickInput")
    page.wait("settings.click && JSON.parse(localStorage.getItem('tutor.settings')).click")
    page.key("Escape")
    page.wait(f"!$('#settingsDlg').open && {READY}")
    spoken("and the loan goes up as well then")
    assert page.js("window.clicks") == 1, page.js("window.clicks")
    print("ok  the click when words are sent is heard only by those who asked for it")


if __name__ == "__main__":
    with open_page() as page:
        page.send("Emulation.setFocusEmulationEnabled", enabled=True)
        check_old_settings(page)
        page.js("settings.silenceMs = 400; settings.thinkMs = 600; showView('session')")
        page.click("#startBtn")
        page.wait(READY)
        for check in (check_files_on_their_way, check_reading_back, check_click):
            check(page)
    print("All sending checks passed.")
