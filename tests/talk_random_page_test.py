"""A learner who does everything in any order, in a real (headless) browser: talks, types, taps, presses Enter, Space, Pause,
M and Repeat, while the voice is quick or slow and the network comes and goes. Then hands off: everything comes to rest, every
word arrived once, and page and server have the same conversation. Three such learners at the same time: one with the mic
open, one with headphones on, one who holds a key to talk. (How the app is run for it: page_app.py.) Skipped, saying so, where
there is no Chrome or Edge.

What they do is the same for the same number; when exactly it happens to them isn't, so a rare slip may need several runs.

    .venv\\Scripts\\python tests\\talk_random_page_test.py [number [headphones|ptt] [seconds]]
"""

import json
import random
import re
import subprocess
import sys
import time

GIVEN, sys.argv[1:] = sys.argv[1:], []  # (page_app takes a word there for a folder)
SECONDS = 15

STATE = """({ voice: voiceNow(), busy: state.busy, paused: state.paused, speaking: isSpeaking(), held: speech.held, on: listen.on, rec: !!testMic.rec,
  heard: listen.heard, waiting: state.waiting?.text || '', turn: state.turn && [state.turn.kind, state.turn.text, state.turn.failure?.message || ''] })"""
# The mic is open although the tutor can be heard, and there are no headphones on.
ECHO = """window.echoes = []; window.aloudFor = 0; setInterval(() => {
  const open = !settings.bargeIn && isAloud() && testMic.rec && !testMic.rec.closingAt;
  aloudFor = open ? aloudFor + 1 : 0;
  if (aloudFor === 6) echoes.push(speech.current?.text);
}, 20)"""


def learner(number: int, way: str, seconds: float) -> None:
    import fake_claude as fake
    from page_app import IDLE, open_page, say

    rnd = random.Random(number)
    began = time.monotonic()
    trail, given, open_words, holding, k = [], {}, None, False, 0

    def note(what):
        trail.append(f"{time.monotonic() - began:6.2f} {what}")

    def answer(said, n):
        time.sleep(rnd.choice([0.05, 0.3, 0.9]))
        kind = rnd.choice(["say", "say", "say", "slowly", "listen", "ask"])
        if kind == "listen":
            return [fake.THINKING, fake.tool("keep_listening", {}, f"toolu_{n}")], "tool_use", 0
        if kind == "ask":
            on_board = f"Question {n}?\n\n```choices\nA. One\nB. Two\nC. Three\n```"
            return [fake.THINKING, fake.tool("show_on_board", {"say": f"Which is it in {n}?", "title": f"Question {n}", "content": on_board},
                                             f"toolu_{n}", chunk=12)], "tool_use", 0.05
        return [fake.THINKING, fake.text(f"Reply {n}. It has a second sentence. And what do you think?", chunk=6)], "end_turn", \
            0.06 if kind == "slowly" else 0

    fake.script.update({"zed": answer, "go with": answer, "seconds of silence": answer})  # (each thing they say has a "zed" in it)

    def space(kind):
        page.send("Input.dispatchKeyEvent", type=kind, key=" ", code="Space", windowsVirtualKeyCode=32, **({"text": " "} if kind == "keyDown" else {}))

    with open_page() as page:
        page.send("Emulation.setFocusEmulationEnabled", enabled=True)
        page.js(f"Object.assign(settings, {{ silenceMs: 500, thinkMs: 700, bargeIn: {json.dumps(way == 'headphones')}, "
                f"mode: {json.dumps('ptt' if way == 'ptt' else 'handsfree')} }}); LOST_S.splice(0, LOST_S.length, ...Array(14).fill(0.3)); "
                f"showView('session'); {ECHO}")
        page.click("#startBtn")
        page.wait(f"state.turn?.over && {IDLE}")
        page.js("document.activeElement.blur()")
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            what = rnd.choices(["hear", "final", "type", "stop", "enter", "pause", "mic", "tap", "wait", "repeat", "voice", "net", "nothing", "send"],
                               [14, 14, 6, 3, 4, 3, 2, 4, 14, 1, 4, 3, 2, 2])[0]
            if way == "ptt" and what in ("hear", "final") and not holding and page.js("sessionOpen() && !state.paused"):
                space("keyDown")
                holding = True
                note("holds the key")
                time.sleep(0.08)
            if what == "hear" and not open_words and page.js("!!testMic.rec && !testMic.rec.closingAt"):
                k += 1
                open_words = f"zed{k}a mid{k}b end{k}c"
                page.js(f"window.heardBy = testMic.rec; testMic.hear('zed{k}a', false)")
                note(f"begins to say {k}")
            elif what == "final" and open_words:
                heard = page.js(f"window.heardBy && testMic.rec === heardBy && !heardBy.closingAt && testMic.hear({json.dumps(open_words)}, true)")
                note(f"has said {k}" + ("" if heard else ", but nothing was listening any more"))
                if heard:
                    given[k] = "said"
                open_words = None
                if holding and rnd.random() < 0.8:
                    time.sleep(0.05)
                    space("keyUp")
                    holding = False
                    note("lets go")
            elif what == "type":
                k += 1
                say(page, f"zed{k}a mid{k}b end{k}c")
                page.js("document.activeElement.blur()")
                given[k] = "typed"
                note(f"types {k}")
            elif what in ("stop", "enter"):
                key = "Enter" if what == "enter" else "Escape" if way == "ptt" else " "
                page.key(key)
                note(f"presses {key.replace(' ', 'Space')}")
            elif what in ("send", "pause"):
                page.click("#pauseBtn" if what == "pause" else "#textForm button[type=submit]")
                page.js("document.activeElement.blur()")
                note(f"presses {what}")
            elif what == "mic" and way != "ptt":
                page.key("m")
                note("presses M")
            elif what == "tap":
                if page.js(f"(() => {{ const c = document.querySelectorAll('#board .choice:not(:disabled)')[{rnd.randrange(3)}]; c?.click(); return !!c; }})()"):
                    note("taps an answer")
            elif what == "repeat":
                page.js("$('#repeatBtn').disabled || $('#repeatBtn').click()")
                note("Repeat")
            elif what == "voice":
                page.js(f"testVoice.delay = {rnd.choice([40, 300, 1200])}; testVoice.seconds = {rnd.choice([0.1, 0.4, 1])}")
            elif what == "net":
                page.js(f"testNet.down = '/turn$'; setTimeout(() => {{ testNet.down = ''; }}, {rnd.choice([300, 900, 2000])})")
                if rnd.random() < 0.5:
                    page.js("state.turn?.ctrl?.abort()")
                note("the network goes for a moment")
            time.sleep(rnd.choice([0.03, 0.1, 0.25, 0.6]))
        if holding:
            space("keyUp")
        # Hands off. (What a pause has kept in the text box is theirs to send: they do.)
        page.js("testNet.down = ''; testVoice.delay = 40; testVoice.seconds = 0.1")
        time.sleep(1)
        page.js("state.paused && setPaused(false); $('#textInput').value.trim() && sendTyped()")
        until, still = time.monotonic() + 25, 0
        while time.monotonic() < until and still < 6:
            s = page.js(STATE)
            still = 0 if s["busy"] or s["speaking"] or s["held"] or s["heard"] or s["waiting"] else still + 1
            time.sleep(0.2)
        s, wrong = page.js(STATE), []
        if still < 6:
            wrong.append(f"it never comes to rest: {s}")
        if way != "ptt" and s["on"] and not s["paused"] and not s["rec"]:
            wrong.append(f"the mic is on, but nothing listens: {s}")
        if page.js("echoes.length"):
            wrong.append(f"the mic was open while the tutor could be heard: {page.js('echoes')}")
        if page.js("!!$('.doing')"):
            wrong.append("a bubble still says that the tutor is busy")
        history = page.js("api(`/api/sessions/${state.sessionId}?page=${PAGE}`).then((s) => s.history.map((h) => [h.kind, h.text || h.title]))")
        on_page = page.js("[...document.querySelectorAll('#transcript .bubble:not(.draft)')].map((b) => [b.classList[1], b.querySelector('.words').textContent])")
        for i, how in given.items():
            for word in (f"zed{i}a", f"mid{i}b", f"end{i}c"):
                here, there = (sum(len(re.findall(rf"\b{word}\b", t)) for kind, t in side if kind == "learner") for side in (on_page, history))
                if (here, there) != (1, 1):
                    wrong.append(f"{word} ({how}): {here} times on the page, {there} at the server")
        here, there = ([" ".join(t.split()).rstrip("…") for kind, t in side if kind == "tutor"] for side in (on_page, history))
        if here != there:
            wrong.append(f"the tutor's words differ. Only here: {[t for t in here if t not in there]}. Only there: {[t for t in there if t not in here]}")
        page.errors.clear()  # (the browser notes every request that fails)
        page.failed.clear()
    print(f"{'NOT OK' if wrong else 'ok'}  learner {number}{f' ({way})' if way else ''}: {len(given)} things said in {len(trail)} steps", flush=True)
    if wrong:
        print("\n".join(["  * " + w[:900] for w in wrong] + ["      " + t for t in trail] + [f"  page: {on_page}", f"  server: {history}"]))
        sys.exit(1)


def main() -> None:
    if GIVEN:
        way = next((a for a in GIVEN[1:] if not a.isdigit()), "")
        learner(int(GIVEN[0]), way, float(next((a for a in GIVEN[1:] if a.isdigit()), SECONDS)))
        return
    runs = [subprocess.Popen([sys.executable, "-X", "utf8", __file__, *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                             encoding="utf-8") for args in (["3"], ["4", "headphones"], ["5", "ptt"])]
    outs = [r.communicate()[0] for r in runs]
    failed = [r.returncode for r in runs if r.returncode]
    for out in outs:
        print(out if failed else "".join(line for line in out.splitlines(True) if line.startswith(("ok", "Skipped"))), end="")
    if failed:
        sys.exit("A learner found something wrong.")
    print("All three came through.")


if __name__ == "__main__":
    main()
