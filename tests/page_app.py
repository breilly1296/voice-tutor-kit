"""The app, running for a test of its page: on made-up data, with a stand-in for Claude (fake_claude.py), both inside the
test's own process, and the page open in a real (headless) browser. (serving: the app alone, for a test without a page.)

The microphone and the voice are stand-ins too, put into the page before its own scripts: testMic.hear("words") is the
browser recognising speech, and every sentence "spoken" is a moment of silence. testNet loses the connection.

    from page_app import open_page          # first: it blanks every real key and setting before the app is loaded
    with open_page() as page:
        page.click("#startBtn")
"""

import contextlib
import os
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for folder in (ROOT, ROOT / "tests"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
import run_all  # noqa: E402 - its CLEAN settings: every real key and setting blanked
from browser import Page, find_browser  # noqa: E402
from ports import held_port  # noqa: E402

HELD = {held.getsockname()[1]: held for held in (held_port(), held_port())}
PORT, CLAUDE = HELD
URL = f"http://127.0.0.1:{PORT}/"
DATA = Path(tempfile.mkdtemp(prefix="tutor-test-")) / "data"
os.environ.update({**run_all.CLEAN, "TUTOR_DATA_DIR": str(DATA), "TUTOR_PORT": str(PORT),
                   "ANTHROPIC_BASE_URL": f"http://127.0.0.1:{CLAUDE}"})
SHOTS = Path(sys.argv[1]) if len(sys.argv) > 1 else None  # a folder for screenshots, if one is given

STAND_INS = r"""
(() => {
  const mic = window.testMic = {
    rec: null, starts: 0,
    // What the recognizer makes of what is being said, as it goes; final once it is sure of it.
    hear(words, final = false) {
      const r = this.rec;
      if (!r) return false;
      r.results[r.at] = Object.assign([{ transcript: words }], { isFinal: final });
      r.onresult?.({ resultIndex: r.at, results: r.results });
      if (final) r.at++;
      return true;
    },
  };
  class Rec {
    constructor() { this.results = []; this.at = 0; }
    start() { mic.rec = this; mic.starts++; setTimeout(() => { this.onstart?.(); this.onaudiostart?.(); }, 5); }
    stop() { setTimeout(() => this.end(), 30); }
    abort() { setTimeout(() => this.end(), 5); }
    end() { if (mic.rec === this) mic.rec = null; this.onend?.(); }
    static async available() { return "available"; }
    static async install() { return true; }
  }
  Rec.prototype.processLocally = false;
  window.SpeechRecognition = window.webkitSpeechRecognition = Rec;
  // refuse: what the voice service answers instead of a sentence's sound: { status, detail }.
  const voice = window.testVoice = { asked: [], delay: 40, seconds: 0.3, refuse: null };
  // down: the requests that don't get through (a pattern). hold: those that wait until this is empty again. cutAfter: the
  // next reply breaks off after so many pieces, or after the one with this in it.
  const net = window.testNet = { down: "", hold: "", cutAfter: 0 };
  const real = window.fetch;
  const cut = (r, pieces) => {
    const reader = r.body.getReader(), last = typeof pieces === "string" && pieces;
    if (last) pieces = Infinity;
    return new Response(new ReadableStream({ async pull(c) {
      if (!pieces--) { reader.cancel(); c.error(new TypeError("network error")); return; }
      const { value, done } = await reader.read();
      if (last && value && new TextDecoder().decode(value).includes(last)) pieces = 0;
      if (done) c.close(); else c.enqueue(value);
    } }, { highWaterMark: 0 }), { headers: r.headers });
  };
  window.fetch = async (url, options) => {
    while (net.hold && new RegExp(net.hold).test(url)) {
      options?.signal?.throwIfAborted();
      await new Promise((r) => setTimeout(r, 20));
    }
    if (net.down && new RegExp(net.down).test(url)) throw new TypeError("Failed to fetch");
    if (net.cutAfter && String(url).endsWith("/turn")) {
      const pieces = net.cutAfter;
      net.cutAfter = 0;
      return cut(await real(url, options), pieces);
    }
    if (String(url).endsWith("/api/voice/status")) return Response.json({ available: true, default_voice: "v1",
      voices: [{ id: "v1", name: "Test voice" }], min_speed: 0.7, max_speed: 1.2 });
    if (!String(url).endsWith("/api/voice/speak")) return real(url, options);
    voice.asked.push(JSON.parse(options.body).text);
    await new Promise((r) => setTimeout(r, voice.delay));
    options.signal?.throwIfAborted();
    if (voice.refuse) return Response.json({ detail: voice.refuse.detail, status: voice.refuse.status }, { status: voice.refuse.status });
    return new Response(new Uint8Array(2 * Math.round(24000 * voice.seconds)), { headers: { "Content-Type": "audio/pcm;rate=24000" } });
  };
  if (!localStorage.getItem("tutor.settings")) localStorage.setItem("tutor.settings", JSON.stringify({ silenceMs: 400 }));
})();
"""


def _serve(app, port: int) -> None:
    import uvicorn

    threading.Thread(target=uvicorn.Server(uvicorn.Config(app, log_level="warning")).run, args=([HELD[port]],), daemon=True).start()
    until = time.monotonic() + 60
    while True:
        with contextlib.suppress(OSError):
            urllib.request.urlopen(f"http://127.0.0.1:{port}/openapi.json", timeout=3).close()
            return
        if time.monotonic() > until:
            raise RuntimeError(f"the server on port {port} didn't start")
        time.sleep(0.05)


@contextlib.contextmanager
def serving(prepare=None):
    """The app at URL, on made-up data, with the stand-in for Claude; gives the subject's id.
    prepare: called with that once the data is there, before the app starts (to add to it)."""
    DATA.mkdir(parents=True)
    import make_test_data

    sid, _ = make_test_data.make(DATA)
    if prepare:
        prepare(sid)
    import fake_claude
    from tutor import claude, server

    claude.sdk()  # (loaded late by the app, see startup_test.py: on a busy computer the first reply outwaited these tests)
    fake_claude.APP = URL.rstrip("/")
    _serve(fake_claude.app, CLAUDE)
    _serve(server.app, PORT)
    yield sid


@contextlib.contextmanager
def open_page(prepare=None, width: int = 1280, height: int = 800, touch: bool = False, patience: float = 30):
    """The page of the app (see serving), open in a browser. On a failure what the page logged is printed, and nothing it
    logged may go unnoticed at the end."""
    if not find_browser():
        print("Skipped: no Chrome or Edge here to open the page in.")
        sys.exit(0)
    with serving(prepare), Page(URL, width, height, touch, before=STAND_INS, patience=patience) as page:
        try:
            page.wait("state.subjects.length && $('#subjectSelect').value")
            yield page
        except BaseException:
            shot(page, "failed")
            print("page errors:", page.errors, "failed requests:", page.failed, file=sys.stderr)
            with contextlib.suppress(Exception):
                print("bubbles:", page.js(BUBBLES)[-8:], file=sys.stderr)
            raise
        assert not page.errors and not page.failed, (page.errors, page.failed)


def shot(page: Page, name: str) -> None:
    if SHOTS:
        SHOTS.mkdir(parents=True, exist_ok=True)
        page.shot(SHOTS / f"{name}.png")


# Who said it, and the words without what is there for a screen reader ("You:") or while a reply is on its way.
BUBBLES = "[...document.querySelectorAll('#transcript .bubble')].map(b => [b.classList[1], b.querySelector('.words').textContent])"
IDLE = "!state.busy && !isSpeaking()"


def say(page, text):
    page.type("#textInput", text)
    page.key("Enter")


def bubbles(page, kind):
    return [t for k, t in page.js(BUBBLES) if k == kind]
