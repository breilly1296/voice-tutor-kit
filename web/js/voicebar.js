"use strict";

// ---------------------------------------------------------------------------
// What the voice is doing, on show: beside the mic, on the mic itself, and in the header on the other tabs. Then the mic
// button and the keys, and what a phone needs during a session.
// ---------------------------------------------------------------------------

// idle: no session on this page. starting: the mic is on its way. listening. hearing: they are talking. thinking: the tutor
// is. speaking: the tutor again. muted. ready: it waits for a key, or for typing. paused.
function voiceNow() {
  const turn = state.turn, goodbye = turn?.kind === "end" && state.busy;
  if (isAloud()) return "speaking";
  if (!sessionOpen() || state.moved) return "idle";
  if (state.paused && !goodbye) return "paused";
  if (speech.held || (listen.heard && !onlyFiller(listen.heard))) return "hearing";
  // (A board still being drawn once it has said all it had to say doesn't keep anyone waiting.)
  if (isSpeaking() || (state.busy && turn.kind !== "quiet" && !(turn.reply && speech.wordsDone))) return "thinking";
  if (settings.mode === "ptt" && SR) return listen.pttHeld ? "hearing" : "ready";
  if (!SR) return "ready";
  if (!listen.on) return "muted";
  return listen.running ? "listening" : "starting";
}

// The state in words, what can be done about it (with keys, and on a touch screen), and the word for the header.
function voiceSays(now) {
  // Space presses the button that the keyboard is on, and in a field keys are letters. (Not in the empty one under the conversation.)
  const at = document.activeElement, typing = isField(at);
  const stops = onControl() || (typing && (at !== $("#textInput") || at.value)) ? "Escape" : "Space";
  const holds = settings.mode === "ptt" && SR, waiting = now === "hearing" && !holds && sendPauseMs() >= HOLD_ON_MS;
  if (state.sending && ["listening", "muted", "ready"].includes(now)) {
    return ["Sending your file…", "What you say next goes after it", "What you say next goes after it", "Sending a file"];
  }
  return {
    idle: [state.ended ? "Session ended" : "Not in a session", "", "", ""],
    starting: ["Starting the mic…", "", "", "Starting"],
    listening: heardNoWords() ? ["A voice, but no words came", "Say it again, please", "Say it again, please", "Say it again"]
      : [state.listening ? "Listening, take your time" : "Listening", "", "", "Listening"],
    hearing: [waiting ? "Taking your time" : "Hearing you", ...(holds ? ["Let go to send", "Let go to send"] : ["Enter sends it now", "Send sends it now"]), "Hearing you"],
    thinking: [state.turn?.lost ? "Reconnecting…" : "Thinking…", `${holds ? "Escape" : stops} stops it`, "", state.turn?.lost ? "Reconnecting" : "Thinking"],
    speaking: ["Tutor speaking", settings.bargeIn && listen.on ? `Talk, or press ${stops}, to cut in` : `${stops} cuts in`, "Tap Stop to cut in", "Speaking"],
    muted: ["Your mic is off", settings.mKey && !typing ? "M turns it on" : "The button turns it on", "Tap the mic to talk", "Mic off"],
    ready: ["Your turn", ...(SR ? [typing ? "Hold the mic button to talk" : "Hold Space or the mic to talk", "Hold the mic to talk"]
      : ["Type your answer", "Type your answer"]), "Your turn"],
    paused: ["Paused", "Resume to carry on", "Resume to carry on", "Paused"],
  }[now];
}

// Puts words in a node, if they aren't there already.
const shown = (node, text) => { if (node.textContent !== text) node.textContent = text; };

// A control reached with the keyboard: Space and Enter press it, and don't go to the tutor.
const onControl = () => focusedByKeyboard() && document.activeElement.matches("button, a, summary, input, [tabindex='0']");

function updateVoiceUI() {
  const now = voiceNow(), [says, keys, touch] = voiceSays(now), mic = $("#micBtn"), live = sessionOpen() && !state.moved;
  document.body.dataset.voice = now;
  shown($("#stateLabel"), says);
  shown($("#stateHint"), touchScreen() ? touch : keys);
  const on = settings.mode === "ptt" ? listen.pttHeld : listen.on;
  mic.disabled = !live || !SR || state.paused;
  mic.setAttribute("aria-pressed", String(on));
  mic.classList.toggle("live", listen.running);
  mic.title = settings.mode === "ptt" ? "Hold to talk" : `${on ? "Turn the mic off" : "Turn the mic on"}${settings.mKey && !touchScreen() ? " (M)" : ""}`;
  $("#stopSpeakBtn").classList.toggle("hidden", !(isSpeaking() || (now === "thinking" && state.turn?.kind !== "end")));
  $("#repeatBtn").disabled = !state.lastReply || state.busy || !live;
  renderChip();
  syncWakeLock(); // every change of session state (started, paused, ended, back in sight) passes through here
}

// The session as the header shows it on the other tabs.
function renderChip() {
  const now = voiceNow(), live = sessionOpen() && !state.moved;
  renderSessionChip(live ? voiceSays(now)[3] : "", clockSeconds(), now === "ready" ? "listening" : now);
}

// ---------------------------------------------------------------------------
// Keys and the mic button
// ---------------------------------------------------------------------------

function isField(node) {
  return (node instanceof HTMLInputElement && !["checkbox", "radio", "range", "button", "file"].includes(node.type))
    || node instanceof HTMLTextAreaElement || node instanceof HTMLSelectElement || !!node?.isContentEditable;
}
const isTyping = (e) => isField(e.target);
// Which keys the voice bar names goes by where the cursor is.
for (const type of ["focusin", "focusout", "input"]) {
  document.addEventListener(type, (e) => { if (isTyping(e) && sessionOpen()) setTimeout(updateVoiceUI); });
}

// Whether there is something to stop: the tutor is talking, or working on what to say.
const tutorActive = () => isSpeaking() || (state.busy && !state.paused && !["end", "quiet"].includes(state.turn.kind));

let spaceHolds = false; // it was Space that began the holding
// Holding to talk: Space held down, or the mic button (a phone has no Space key).
function pttStart() {
  if (settings.mode !== "ptt" || !sessionOpen() || state.paused || state.moved) return;
  listen.pttHeld = true;
  if (listen.pttSubmit) listen.pttSubmit = false; else clearHeard();
  if (isAloud()) stopTutor(); else holdReply(); // (nothing said yet: they may be going on with their last message)
  if (listen.localStatus === "unavailable") listen.localLang = ""; // a press is a click: try on-device again
  syncRecognition();
}

function pttEnd() {
  if (!listen.pttHeld) return;
  listen.pttHeld = false;
  if (listen.running && listen.rec) {
    listen.pttSubmit = true; // submit once the last words are finalised
    closeRecognition("stop");
  } else submitSpeech("hold to talk");
  updateVoiceUI();
}

document.addEventListener("keydown", (e) => {
  if (document.querySelector("dialog[open]") || e.ctrlKey || e.metaKey || e.altKey) return;
  if (!sessionOpen() && !(isAloud() && (e.key === "Escape" || e.code === "Space"))) return;
  const typing = isTyping(e), box = e.target === $("#textInput") && !e.target.value;
  if (e.key === "Escape" && tutorActive()) {
    e.preventDefault();
    stopTutor();
  } else if (e.code === "Space" && (!typing || (box && tutorActive()))) {
    // Space talks to the tutor, and doesn't press the button that was last clicked too. One reached with the keyboard it does.
    if (!typing && onControl()) return;
    const holds = settings.mode === "ptt" && !typing && sessionOpen(); // (after the end there is only the goodbye to stop)
    if (!holds && !tutorActive() && state.view !== "session") return; // on another tab it scrolls the page, as ever
    e.preventDefault();
    if (document.activeElement instanceof HTMLButtonElement) document.activeElement.blur();
    if (e.repeat) return;
    if (holds) { spaceHolds = true; pttStart(); } else if (tutorActive()) stopTutor();
  } else if (typing || e.repeat) {
    // (their words)
  } else if (e.key.toLowerCase() === "m" && settings.mode === "handsfree" && SR && !state.paused && !state.moved) {
    switchMic();
  } else if (e.key === "Enter" && settings.mode === "handsfree" && listen.heard && !onControl()) {
    e.preventDefault(); // send what has been heard so far, without waiting for the pause
    submitSpeech("Enter");
  }
});

document.addEventListener("keyup", (e) => {
  if (e.code !== "Space") return;
  if (!isTyping(e) && !onControl() && sessionOpen()) e.preventDefault();
  if (spaceHolds) pttEnd();
  spaceHolds = false;
});
window.addEventListener("blur", pttEnd); // another window in front: the key is let go of there

function wireMic() {
  // Holding the mic button to talk: held while you speak, sent when you let go. Pointer capture keeps the release
  // coming here even if the finger slides off the button.
  const mic = $("#micBtn");
  let pressedAt = 0, cutIn = false;
  mic.addEventListener("pointerdown", (e) => {
    if (settings.mode !== "ptt" || mic.disabled || e.button !== 0) return;
    e.preventDefault();
    try { mic.setPointerCapture(e.pointerId); } catch { /* a pointer already gone: pointerup still comes here */ }
    pressedAt = Date.now();
    cutIn = isAloud();
    pttStart();
  });
  const release = () => {
    if (!pressedAt) return;
    const quick = Date.now() - pressedAt < 400;
    pressedAt = 0;
    pttEnd();
    // A quick tap that wasn't cutting the tutor off: they don't know it has to be held.
    if (quick && !cutIn) notify(`Hold the mic button${touchScreen() ? "" : " (or Space)"} while you speak, and let go to send. "Just talk" is in Settings.`);
  };
  for (const type of ["pointerup", "pointercancel", "lostpointercapture"]) mic.addEventListener(type, release);
  // (By keyboard the button is pressed, not held: one press begins, the next one sends.)
  mic.addEventListener("click", (e) => {
    if (settings.mode === "handsfree") switchMic();
    else if (!e.detail) { if (listen.pttHeld) pttEnd(); else pttStart(); }
  });
  $("#stopSpeakBtn").addEventListener("click", stopTutor);
  $("#repeatBtn").addEventListener("click", () => {
    const again = state.interruptedAfter || !state.turn?.heard ? state.turn : null; // (one heard to its end isn't cut off by a Stop now)
    if (again) again.said = again.sounded = 0;
    state.interruptedAfter = "";
    speakWhole(state.lastReply, again);
  });
}

// ---------------------------------------------------------------------------
// A phone. Keep its screen on during a session: nobody touches it while they talk, and a locked screen stops the mic and the
// voice. Let go when the session ends or is paused. The browser lets go by itself when the page is out of sight, so it's
// asked for again when the page is back.
// ---------------------------------------------------------------------------

const wake = { lock: null, asking: false };

async function syncWakeLock() {
  const want = sessionOpen() && !state.paused && !state.moved && document.visibilityState === "visible";
  if (want && !wake.lock && !wake.asking && "wakeLock" in navigator) {
    wake.asking = true;
    try {
      const lock = await navigator.wakeLock.request("screen");
      lock.addEventListener("release", () => { if (wake.lock === lock) wake.lock = null; });
      wake.lock = lock;
      syncWakeLock(); // the session may have ended or paused while it was being asked for
    } catch { /* refused (low battery, say): the screen may lock as it did before */ }
    wake.asking = false;
  } else if (!want && wake.lock) {
    const lock = wake.lock;
    wake.lock = null;
    lock.release().catch(() => {});
  }
}

// Safari on an iPhone doesn't shrink the page for the on-screen keyboard (Android does, told to by the viewport
// tag): it slides the whole page up, the header off the top, and can leave it there once the keyboard has gone.
// So while a text field has the keyboard, the page is sized to the part of the screen above it, and afterwards
// put back where it belongs. Pinch-zoom also shrinks the visible area, so that is left alone.
function fitKeyboard() {
  const vv = window.visualViewport, field = document.activeElement;
  const keyboard = !!vv && touchScreen() && vv.scale < 1.01 && vv.height < window.innerHeight - 100;
  const typing = !!field?.matches?.("input:not([type=range]):not([type=checkbox]):not([type=radio]), textarea");
  // Little is left of the screen: while they write to the tutor, the board and the conversation get all of it (session.css).
  document.body.classList.toggle("typing", touchScreen() && field?.id === "textInput" && (vv?.height || innerHeight) < 560);
  if (keyboard && typing && field.closest("dialog")) return; // a dialog floats over the page: Safari's own scrolling shows its field
  const height = keyboard && typing ? `${Math.round(vv.height)}px` : "";
  if (document.body.style.height !== height) document.body.style.height = height;
  if (!touchScreen()) return;
  if (window.scrollY || document.documentElement.scrollTop) window.scrollTo(0, 0);
  if (height) field.scrollIntoView({ block: "nearest" }); // a field low in a long view (a course map) stays in sight
}
if (window.visualViewport) {
  visualViewport.addEventListener("resize", fitKeyboard);
  // The keyboard closes after the field loses focus, and Safari settles the page after it: check once it has.
  document.addEventListener("focusout", () => setTimeout(fitKeyboard, 350));
}
