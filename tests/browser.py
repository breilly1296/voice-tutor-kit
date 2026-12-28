"""Drive the app's page in a real browser, for page_test.py: a headless Chrome or Edge of its own, with a throwaway
profile, spoken to over the DevTools protocol. It never touches the browser you use.

    with Page("http://127.0.0.1:8792/") as page:
        page.click("#startBtn")
        page.wait("state.sessionId")
"""

import base64
import ctypes
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

from websockets.sync.client import connect

PLACES = [
    r"%ProgramFiles%\Google\Chrome\Application\chrome.exe", r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
    r"%LocalAppData%\Google\Chrome\Application\chrome.exe", r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
    r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
]
NAMES = ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge"]
# With a new profile it would fetch up to 190 MB for itself (voices, word lists, lists of bad sites), which no test needs.
QUIET = ["--disable-background-networking", "--disable-component-update",
         "--disable-features=OptimizationHints,OptimizationGuideModelDownloading"]
KEYS = {"Enter": (13, "\r"), "Escape": (27, ""), "Tab": (9, ""), " ": (32, " "), "ArrowLeft": (37, ""), "ArrowRight": (39, "")}


def find_browser() -> str | None:
    for place in PLACES:
        path = os.path.expandvars(place)
        if "%" not in path and Path(path).exists():
            return path
    return next((found for found in map(shutil.which, NAMES) if found), None)


def _end_with_this_program(process: subprocess.Popen) -> None:
    """On Windows a program goes on when the one that started it is stopped, and a browser of a test that was stopped would
    run for good. In a "job" that only this program holds open, it ends with it, however that ends."""
    if os.name != "nt":
        return
    windows = ctypes.WinDLL("kernel32")
    windows.CreateJobObjectW.restype = ctypes.c_void_p
    job = ctypes.c_void_p(windows.CreateJobObjectW(None, None))
    limits = ctypes.create_string_buffer(144)  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION, of which only LimitFlags is set
    limits[16:20] = (0x2000).to_bytes(4, "little")  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    windows.SetInformationJobObject(job, 9, limits, len(limits))
    windows.AssignProcessToJobObject(job, ctypes.c_void_p(int(process._handle)))


class Page:
    def __init__(self, url: str, width: int = 1280, height: int = 800, touch: bool = False, before: str = "",
                 patience: float = 30):
        """before: a script to run in the page ahead of its own (stand-ins for the mic and the voice, say).
        patience: how long to wait for anything, in seconds: a busy computer can be slow."""
        exe = find_browser()
        if not exe:
            raise RuntimeError("no Chrome or Edge found")
        self.patience = patience
        self.errors: list[str] = []   # exceptions and errors the page logged
        self.failed: list[str] = []   # requests answered with an error
        self._profile = tempfile.mkdtemp(prefix="tutor-page-")
        self._process = subprocess.Popen(
            [exe, "--headless=new", "--remote-debugging-port=0", f"--user-data-dir={self._profile}", "--no-first-run",
             "--no-default-browser-check", "--disable-extensions", "--mute-audio",
             "--autoplay-policy=no-user-gesture-required", f"--window-size={width},{height}", *QUIET, "about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        _end_with_this_program(self._process)
        try:
            self._connect()
            for domain in ("Page", "Runtime", "Log", "Network"):
                self.send(f"{domain}.enable")
            self.size(width, height, touch)
            if touch:
                self.send("Emulation.setTouchEmulationEnabled", enabled=True)
            if before:
                self.send("Page.addScriptToEvaluateOnNewDocument", source=before)
            self.goto(url)
        except BaseException:
            self.close()
            raise

    def _connect(self) -> None:
        port_file, until = Path(self._profile) / "DevToolsActivePort", time.monotonic() + self.patience
        while True:
            try:
                port = port_file.read_text().split("\n")[0].strip()
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=5) as r:
                    target = next(t for t in json.load(r) if t["type"] == "page")
                break
            except (OSError, ValueError, StopIteration):
                if time.monotonic() > until:
                    raise RuntimeError("the browser didn't start") from None
                time.sleep(0.1)
        self._ws = connect(target["webSocketDebuggerUrl"], max_size=None)
        self._answers: dict[int, dict] = {}
        self._arrived = threading.Condition()
        self._n = 0
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        try:
            for raw in self._ws:
                m = json.loads(raw)
                if "id" in m:
                    with self._arrived:
                        self._answers[m["id"]] = m
                        self._arrived.notify_all()
                elif m["method"] == "Runtime.exceptionThrown":
                    d = m["params"]["exceptionDetails"]
                    self.errors.append((d.get("exception") or {}).get("description") or d["text"])
                elif m["method"] == "Log.entryAdded" and m["params"]["entry"]["level"] == "error":
                    self.errors.append(f"{m['params']['entry']['text']} {m['params']['entry'].get('url', '')}")
                elif m["method"] == "Network.responseReceived" and m["params"]["response"]["status"] >= 400:
                    self.failed.append(f"{m['params']['response']['status']} {m['params']['response']['url']}")
        except Exception:  # noqa: BLE001 - the browser was closed
            pass

    def send(self, method: str, **params) -> dict:
        self._n += 1
        n = self._n
        self._ws.send(json.dumps({"id": n, "method": method, "params": params}))
        with self._arrived:
            if not self._arrived.wait_for(lambda: n in self._answers, self.patience):
                raise TimeoutError(f"the browser didn't answer {method}")
            answer = self._answers.pop(n)
        if "error" in answer:
            raise RuntimeError(f"{method}: {answer['error']}")
        return answer["result"]

    def js(self, expression: str):
        """The value of an expression in the page (a promise's, once it is settled)."""
        r = self.send("Runtime.evaluate", expression=expression, awaitPromise=True, returnByValue=True, userGesture=True)
        if "exceptionDetails" in r:
            d = r["exceptionDetails"]
            raise RuntimeError((d.get("exception") or {}).get("description") or d["text"])
        return r["result"].get("value")

    def wait(self, condition: str, seconds: float | None = None):
        """Until an expression in the page is true (in the page's own terms: an element that is there counts). Returns it."""
        until = time.monotonic() + (seconds or self.patience)
        while True:
            try:
                found = self.js(f"(async () => {{ const v = await ({condition}); return v ? {{ v }} : null; }})()")
            except RuntimeError:
                found = None  # the page is still loading
            if found:
                return found["v"]
            if time.monotonic() > until:
                raise AssertionError(f"waited in vain for: {condition}")
            time.sleep(0.04)

    def goto(self, url: str) -> None:
        self.send("Page.navigate", url=url)
        time.sleep(0.1)
        self.wait("document.readyState === 'complete'")

    def reload(self) -> None:
        self.js("window.beforeReload = true")
        self.send("Page.reload")
        self.wait("!window.beforeReload && document.readyState === 'complete'")

    def size(self, width: int, height: int, touch: bool = False) -> None:
        self.send("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1, mobile=touch)

    def click(self, selector: str) -> None:
        """A real click in the middle of the element, once it is there and nothing covers it."""
        spot = self.wait(f"""(() => {{
            const e = document.querySelector({json.dumps(selector)});
            if (!e || e.disabled) return null;
            e.scrollIntoView({{ block: "nearest" }});
            const r = e.getBoundingClientRect(), x = r.x + r.width / 2, y = r.y + r.height / 2;
            const top = document.elementFromPoint(x, y);
            return r.width && top && (e === top || e.contains(top)) ? {{ x, y }} : null; }})()""")
        for kind in ("mouseMoved", "mousePressed", "mouseReleased"):
            self.send("Input.dispatchMouseEvent", type=kind, x=spot["x"], y=spot["y"],
                      button="none" if kind == "mouseMoved" else "left", clickCount=0 if kind == "mouseMoved" else 1)

    def type(self, selector: str, text: str) -> None:
        self.wait(f"document.querySelector({json.dumps(selector)})")
        self.js(f"document.querySelector({json.dumps(selector)}).focus()")
        self.send("Input.insertText", text=text)

    def key(self, key: str) -> None:
        code, text = KEYS[key] if key in KEYS else (ord(key.upper()), key)
        for kind in ("keyDown", "keyUp"):
            self.send("Input.dispatchKeyEvent", type=kind, key=key, code="Space" if key == " " else key,
                      windowsVirtualKeyCode=code, **({"text": text} if text and kind == "keyDown" else {}))

    def shot(self, path) -> None:
        Path(path).write_bytes(base64.b64decode(self.send("Page.captureScreenshot", format="png")["data"]))

    def close(self) -> None:
        try:
            self.send("Browser.close")
        except Exception:  # noqa: BLE001 - it may be gone already
            pass
        try:
            self._process.wait(10)
        except subprocess.TimeoutExpired:
            self._process.kill()
        for _ in range(50):  # (the programs it is made of let go of their files a moment later)
            shutil.rmtree(self._profile, ignore_errors=True)
            if not os.path.exists(self._profile):
                break
            time.sleep(0.1)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
