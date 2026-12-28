"use strict";

// ---------------------------------------------------------------------------
// Adding files to the materials: chosen with the button, dropped on the page or pasted. What can be known of a file here is
// said before anything is sent; the rest is up to the server (intake.py), whose jobs take over the file's row in the list.
// ---------------------------------------------------------------------------

// all: the files being sent, or that couldn't be, of every subject: { key, subject, file, name, replace, state, sent, said }.
// state is "checking", "waiting", "asking", "sending", "refused" or "failed". whole: up to this size a file is sent in one go
// (the hosted app takes at most 32 MB at a time); pauses: how long to wait before a request that got lost is sent again.
const uploads = { all: [], made: 0, whole: 16 * 2 ** 20, pauses: [2000, 5000, 10000] };
const AT_ONCE = 2;
const TAKEN = "PDF, Word, PowerPoint, Excel, EPUB, web pages, CSV, text and Markdown";

const endingOf = (name) => name.toLowerCase().match(/[^.].*(\.[^.\s]+)$/)?.[1] || "";
const underWay = (u) => u.state === "sending" || u.state === "waiting" || u.state === "checking";

// replace: the file that this one is a newer version of.
async function addFiles(files, replace = null) {
  const subject = library.subject;
  if (!subject || !files.length) return;
  const made = files.map((file) => ({ key: `u${++uploads.made}`, subject, file, replace: replace?.id || null, state: "checking",
    sent: 0, name: file.name.normalize("NFC").split(/\s+/).filter(Boolean).join(" ") }));
  uploads.all.push(...made);
  if (!library.data) await loadLibrary(); // (what it says is asked below)
  drawLibrary();
  if (reader.id) notify(made.length === 1 ? `Adding ${made[0].name}.` : `Adding ${made.length} files.`);
  for (const u of made) {
    await checkUpload(u);
    if (u.state === "checking") u.state = "waiting";
    sendNext();
  }
}

// What stands in the way of adding a file, as far as it can be told without sending it.
async function checkUpload(u) {
  const d = u.subject === library.subject && library.data, ending = endingOf(u.name), size = u.file.size;
  const refuse = (said, acts = []) => Object.assign(u, { state: "refused", said, acts });
  if (!d) return;
  if (!d.accepts.includes(ending)) {
    refuse(d.save_as[ending] ? `The app can't read ${ending} files. ${d.save_as[ending]}`
      : ending ? `The app can't read ${ending} files. It takes ${TAKEN}.`
        : "This file's name doesn't end in what kind of file it is (.pdf, say). Rename it, then add it again.");
    return;
  }
  if (!size) { refuse("This file is empty."); return; }
  if (size > d.max_bytes) {
    refuse(`This file is ${sizeOf(size)}. The app takes files of up to ${sizeOf(d.max_bytes)}.`);
    return;
  }
  try {
    await u.file.slice(0, 1).arrayBuffer();
    // Only a file of the very same size can be the same file, so it is hardly ever read twice.
    const alike = [...d.items, ...d.bin].filter((m) => m.bytes === size && m.digest);
    const digest = alike.length ? await fingerprint(u.file) : "", same = digest && alike.find((m) => m.digest === digest);
    if (same?.until && !u.replace && same.why === "removed") { await unbin(u, same); return; }
    if (same && !same.until) { haveIt(u, same); return; }
  } catch (err) {
    // (A DOMException: the browser can't get at the file. Anything else: the server didn't answer, which sending it will show.)
    if (err instanceof DOMException) refuse("This file couldn't be opened. It may have been moved or renamed. Add it again.");
    return;
  }
  const twin = !u.replace && d.items.find((m) => m.name.toLowerCase() === u.name.toLowerCase());
  if (twin) Object.assign(u, { state: "asking", twin });
}

const haveIt = (u, m) => Object.assign(u, { state: "refused", mild: true, said: "You already have this file.",
  acts: fileById(m.id) ? [{ word: `Open ${fileById(m.id).called}`, href: `#materials/${m.id}` }] : [] });

// The server's own mark of a file: the first half of its SHA-1. ("" where the page isn't allowed to work it out.)
async function fingerprint(file) {
  if (!crypto.subtle) return "";
  const bytes = new Uint8Array(await crypto.subtle.digest("SHA-1", await file.arrayBuffer()));
  return [...bytes.subarray(0, 10)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

// It is among the removed files: from there it comes back as it was, with what Claude had read of it.
async function unbin(u, entry) {
  const m = await api(`/api/subjects/${u.subject}/bin/${entry.id}/restore`, { method: "POST" });
  dropUpload(u);
  tell(`${m.called} was among the removed files, and is back.`);
  if (u.subject === library.subject) await loadLibrary();
}

function dropUpload(u) {
  uploads.all = uploads.all.filter((x) => x !== u);
  drawLibrary();
}

function sendNext() {
  const going = uploads.all.filter((u) => u.state === "sending").length;
  for (const u of uploads.all.filter((x) => x.state === "waiting").slice(0, Math.max(0, AT_ONCE - going))) sendUpload(u);
  drawLibrary();
}

async function sendUpload(u) {
  Object.assign(u, { state: "sending", sent: 0 });
  try {
    const job = await sendFile(u);
    if (job.code === "restored") { // (its mark couldn't be worked out here, or it was removed meanwhile)
      dropUpload(u);
      tell(`${u.name} was among the removed files, and is back.`);
      if (u.subject === library.subject) await loadLibrary();
    } else handOver(u, job);
  } catch (err) {
    const d = err.detail;
    if (u.off) return;
    if (d?.code === "same_name") handOver(u, d.job);
    else if (d?.code === "same_content" && u.lost) { // it had arrived: only the answer got lost
      dropUpload(u);
      if (u.subject === library.subject) await loadLibrary();
    } else if (d?.code === "same_content") haveIt(u, d.existing);
    else Object.assign(u, { state: err.status >= 400 && err.status < 500 ? "refused" : "failed", said: plain(err), acts: [] });
  } finally {
    sendNext();
  }
}

// The file has arrived, and the server's job for it takes over its row.
function handOver(u, job) {
  uploads.all = uploads.all.filter((x) => x !== u);
  if (u.subject !== library.subject || !library.data) return;
  const rowOf = (key) => [...$("#addingList").children].find((r) => r.dataset.key === key), row = rowOf(u.key);
  if (job.twin) tell(`${job.twin} is the same file as ${job.name}.`); // (that one is being read, and there is one job)
  if (row && !rowOf(job.id)) row.dataset.key = job.id;
  putJob(job);
}

function callOff(u) {
  u.off = true;
  u.request?.abort();
  // (If that fails, the pieces are thrown away in a day anyway.)
  if (u.job) api(`/api/subjects/${u.subject}/jobs/${u.job}`, { method: "DELETE" }).catch(() => {});
  if (u.job && library.data) library.data.jobs = library.data.jobs.filter((j) => j.id !== u.job);
  dropUpload(u);
  sendNext();
  if (u.sent === 1 && u.subject === library.subject) look(); // all of it had gone: the server may have it already
}

// How a file stands that the server hasn't got yet, as jobSays has it for the others.
function uploadSays(u) {
  const off = (word) => ({ word, work: async () => callOff(u) });
  const go = (more) => async () => { Object.assign(u, more, { state: "waiting" }); sendNext(); };
  switch (u.state) {
    case "checking": case "waiting": return { said: "Next in line", acts: [off("Cancel")] };
    case "sending": {
      const said = u.sent === 1 ? "Uploaded" : `Uploading, ${Math.floor(100 * u.sent)}%`;
      return { said: u.waits ? "The connection dropped. Trying again" : said, part: u.sent, acts: [off("Cancel")] };
    }
    case "asking": {
      const since = u.twin.added ? ` from ${dayOf(u.twin.added)}` : "";
      const replace = { word: "Replace it", work: go({ replace: u.twin.id }) }, both = { word: "Keep both", work: go({ both: true }) };
      return { said: `You already have a file called ${u.twin.name}${since}.`, acts: [replace, both, off("Don't add it")] };
    }
    case "refused": return { said: u.said, bad: !u.mild, acts: [...u.acts, off("Dismiss")] };
  }
  return { said: u.said, bad: true, acts: [{ word: "Try again", work: go() }, off("Dismiss")] };
}

// ---------------------------------------------------------------------------
// Sending
// ---------------------------------------------------------------------------

// Sends one file, and returns the job of reading it. A big one goes in pieces: when the connection drops, only the piece on
// its way is lost, and the same file added again goes on from there.
async function sendFile(u) {
  const at = `/api/subjects/${u.subject}/materials`, size = u.file.size;
  const sent = (bytes) => { Object.assign(u, { sent: Math.min(1, bytes / size), waits: false }); drawUpload(u); };
  if (size <= uploads.whole) {
    const form = new FormData();
    form.append("file", u.file, u.name);
    const query = u.replace ? `?replace=${u.replace}` : u.both ? "?keep_both=1" : "";
    return send(u, "POST", at + query, form, sent);
  }
  const { upload_id: id, piece_bytes: piece, pieces, have } = await api(`${at}/uploads`,
    { method: "POST", json: { name: u.name, size, replace: u.replace, keep_both: !!u.both } });
  u.job = id;
  for (let n = 0; n < pieces && !u.off; n++) {
    const from = n * piece, part = u.file.slice(from, from + piece);
    if (!have.includes(n)) await send(u, "PUT", `${at}/uploads/${id}/${n}`, part, (bytes) => sent(from + bytes));
    sent(from + piece);
  }
  if (u.off) throw new DOMException("", "AbortError");
  return api(`${at}/uploads/${id}/finish`, { method: "POST" });
}

// One request, tried again a few times when it doesn't get through. (A POST with a whole file too: the server knows a file
// that it has already.)
async function send(u, method, url, body, sent) {
  for (const pause of [...uploads.pauses, null]) {
    try {
      return await request(u, method, url, body, sent);
    } catch (err) {
      if (u.off || pause == null || (err.status && err.status < 500)) throw err;
      Object.assign(u, { lost: true, waits: true });
      drawUpload(u);
      await new Promise((done) => setTimeout(done, pause));
      if (u.off) throw err;
    }
  }
}

// With XMLHttpRequest, since fetch doesn't say how much of a request has gone. Otherwise as api and fetch do it (base.js).
function request(u, method, url, body, sent) {
  return new Promise((done, failed) => {
    if (u.off) throw new DOMException("", "AbortError"); // (called off while the sign-in was being renewed)
    const x = u.request = new XMLHttpRequest();
    x.open(method, url);
    x.setRequestHeader("X-Requested-With", "XMLHttpRequest");
    x.upload.addEventListener("progress", (e) => sent(e.loaded));
    x.addEventListener("abort", () => failed(new DOMException("", "AbortError")));
    x.addEventListener("error", () => failed(Object.assign(new TypeError("Failed to fetch"), { unreached: true })));
    x.addEventListener("load", async () => {
      if (x.status === 401) await renewSignIn().then(() => request(u, method, url, body, sent)).then(done, failed);
      else if (x.status >= 200 && x.status < 300) done(JSON.parse(x.responseText));
      else failed(await refusal(new Response(x.responseText, { status: x.status })));
    });
    x.send(body);
  });
}

// Only its own row, and at most once in a frame: this comes many times a second.
function drawUpload(u) {
  if (u.drawing) return;
  u.drawing = true;
  requestAnimationFrame(() => {
    u.drawing = false;
    const row = [...$("#addingList").children].find((r) => r.dataset.key === u.key);
    if (row) fillWork(row.work, uploadSays(u), u.name);
  });
}

// ---------------------------------------------------------------------------
// Dropping and pasting
// ---------------------------------------------------------------------------

const hasFiles = (e) => [...(e.dataTransfer?.types || [])].includes("Files");
const takesFiles = () => state.view === "materials" && !!library.subject && !document.querySelector("dialog[open]");

// What was dropped, without the folders among it: the browser gives those as files that can't be read.
function droppedFiles(data) {
  const entries = [...data.items].map((i) => i.webkitGetAsEntry?.());
  const folders = new Set(entries.filter((i) => i?.isDirectory).map((i) => i.name));
  if (folders.size) {
    const what = folders.size === 1 ? `${[...folders][0]} is a folder` : "Those are folders";
    notify(`${what}. Open ${folders.size === 1 ? "it" : "them"}, and drop the files inside.`, { kind: "error" });
  }
  return [...data.files].filter((f) => !folders.has(f.name));
}

function wireAdding() {
  for (const id of ["#addFilesBtn", "#addFirstBtn"]) $(id).addEventListener("click", () => $("#materialInput").click());
  $("#materialInput").addEventListener("change", (e) => { addFiles([...e.target.files]); e.target.value = ""; });
  $("#replaceInput").addEventListener("change", (e) => { addFiles([...e.target.files], library.about); e.target.value = ""; });
  document.addEventListener("paste", (e) => {
    const files = [...(e.clipboardData?.files || [])];
    if (!files.length || !takesFiles()) return;
    e.preventDefault();
    addFiles(files);
  });
  const over = (on) => {
    if (on) $("#dropHere p").textContent = `Drop to add to ${currentSubject().name}`;
    $("#dropHere").classList.toggle("hidden", !on);
  };
  // On the window, after everything else had its chance (the conversation takes files too, see attach.js). A file dropped where
  // nothing takes it would otherwise be opened by the browser, in place of the app.
  window.addEventListener("dragover", (e) => {
    if (!hasFiles(e) || e.defaultPrevented) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = takesFiles() ? "copy" : "none";
    over(takesFiles());
  });
  window.addEventListener("dragleave", (e) => { if (!e.relatedTarget) over(false); });
  window.addEventListener("drop", (e) => {
    over(false);
    if (!hasFiles(e) || e.defaultPrevented) return;
    e.preventDefault();
    if (takesFiles()) addFiles(droppedFiles(e.dataTransfer));
  });
  window.addEventListener("beforeunload", (e) => { if (uploads.all.some(underWay)) e.preventDefault(); });
}
