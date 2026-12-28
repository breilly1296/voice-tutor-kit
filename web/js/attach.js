"use strict";

// ---------------------------------------------------------------------------
// Attachments: screenshots, photos and files that go with the next message
// ---------------------------------------------------------------------------

const attach = { items: [] }; // { key, name, kind, status: uploading | ready | error, id, pages, preview, error, done }
const MAX_FILES = 10;         // with one message, as the server has it
const UPLOAD_MS = 180000;     // a file that hasn't arrived by then stays behind: what is said after it waits for it
const MAX_IMAGE_EDGE = 2576;  // Claude reads images up to this long edge; bigger ones are only scaled down

const fileUrl = (id, session = state.sessionId) => `/api/sessions/${session}/files/${id}`;
const pagesOf = (f) => (f.pages ? ` (${f.pages} page${f.pages === 1 ? "" : "s"})` : "");

function fileView(f, session = state.sessionId) {
  const coming = f.status === "uploading"; // the message is on show already, its file still on its way
  if (f.kind === "image") {
    const img = el("img", { src: coming ? f.preview : fileUrl(f.id, session), alt: f.name, onload: () => grew() });
    return coming ? el("span", { class: "coming" }, img) : el("a", { href: fileUrl(f.id, session), target: "_blank", rel: "noopener", title: f.name }, img);
  }
  if (coming) return el("span", { class: "file-chip coming" }, f.name);
  return el("span", { class: "file-sent" }, el("a", { class: "file-chip", href: fileUrl(f.id, session), target: "_blank", rel: "noopener" },
    f.kind === "pdf" ? `PDF · ${f.name}${pagesOf(f)}` : f.name), keepButton(f, session));
}

// What goes with a message belongs to this session only, and is read again with every reply. A file they will want again can
// go into the materials, where it stays and is searched.
function keepButton(f, session) {
  const button = el("button", { type: "button", class: "link small", "aria-label": `Keep ${f.name} in the materials`,
    onclick: () => act(button, async () => {
      const job = await api(`${fileUrl(f.id, session)}/keep`, { method: "POST" }).catch((err) => {
        throw err.status === 404 ? new Error(`${f.name} isn't here any more.`) : err; // (that conversation was deleted meanwhile)
      });
      if (job.state === "asking") notify(`${job.error} The Materials tab asks which of the two to keep.`);
      else notify(job.code === "same_content" ? `${f.name} is in your materials already.` : `${f.name} goes into your materials.`);
      const said = el("span", { class: "muted small", tabindex: "-1" }, job.state === "asking" ? "Waits on the Materials tab" : "In the materials");
      button.replaceWith(said);
      if (document.activeElement === document.body) said.focus({ preventScroll: true }); // on to the next file from here
      await loadLibrary(); // (it asks from there on until the file has been read)
    }) }, "Keep in materials");
  return button;
}

function showFiles(bubble, files) {
  bubble.querySelector(".bubble-files")?.remove();
  if (files.length) bubble.append(el("div", { class: "bubble-files" }, ...files.map((f) => fileView(f))));
}

// Big photos and screenshots are scaled down before upload: same detail for Claude, a fraction of the bytes.
async function shrinkImage(file) {
  if (file.type === "image/gif") return file;
  let bmp;
  try { bmp = await createImageBitmap(file); } catch { return file; }
  const scale = Math.min(1, MAX_IMAGE_EDGE / Math.max(bmp.width, bmp.height));
  if (scale === 1 && file.size <= 4 * 1024 * 1024) { bmp.close(); return file; }
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(bmp.width * scale);
  canvas.height = Math.round(bmp.height * scale);
  canvas.getContext("2d").drawImage(bmp, 0, 0, canvas.width, canvas.height);
  bmp.close();
  const toBlob = (type, q) => new Promise((res) => canvas.toBlob(res, type, q));
  let blob = file.type === "image/png" ? await toBlob("image/png") : null;
  if (!blob || blob.size > 4 * 1024 * 1024) blob = await toBlob("image/jpeg", 0.9);
  return blob || file;
}

function addAttachments(fileList) {
  const files = [...fileList];
  if (!files.length) return;
  if (!sessionOpen()) { notify("Start a session first, then add your files."); return; }
  for (const f of files) {
    if (attach.items.length >= MAX_FILES) { notify(`Up to ${MAX_FILES} files can go with one message.`); break; }
    const image = f.type.startsWith("image/");
    // (Every screenshot that is pasted is called image.png.)
    const name = f.name && f.name !== "image.png" ? f.name : `screenshot ${new Date().toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}.png`;
    const item = { key: newId(), name, kind: image ? "image" : "file", status: "uploading", preview: image ? URL.createObjectURL(f) : "", file: f };
    attach.items.push(item);
    item.done = upload(item, f, image);
  }
  renderTray();
  if (!touchScreen()) $("#textInput").focus({ preventScroll: true }); // to say what it is about, or to send it with Enter
}

async function upload(item, file, image) {
  try {
    const blob = image ? await shrinkImage(file) : file, form = new FormData();
    const name = blob.type === "image/jpeg" && !/\.jpe?g$/i.test(item.name) ? `${item.name.replace(/\.\w+$/, "")}.jpg` : item.name;
    form.append("files", blob, name);
    const r = await api(`/api/sessions/${state.sessionId}/files`, { method: "POST", body: form, signal: AbortSignal.timeout(UPLOAD_MS) });
    if (r.errors?.length) throw new Error(r.errors[0]);
    Object.assign(item, r.files[0], { status: "ready" });
  } catch (err) {
    Object.assign(item, { status: "error", error: plain(err) });
  }
  renderTray();
}

function letGo(item) {
  if (item.preview) URL.revokeObjectURL(item.preview);
  item.preview = "";
}

function removeAttachment(item) {
  letGo(item);
  attach.items = attach.items.filter((i) => i !== item);
  renderTray();
  $("#attachBtn").focus({ preventScroll: true });
}

function clearAttachments() {
  attach.items.forEach(letGo);
  attach.items = [];
  renderTray();
}

function renderTray() {
  const tray = $("#attachTray");
  tray.replaceChildren(...attach.items.map((i) => {
    const what = i.status === "error" ? (i.error.startsWith(i.name) ? i.error : `${i.name}: ${i.error}`) : i.status === "uploading" ? `Adding ${i.name}…` : `${i.name}${pagesOf(i)}`;
    return el("div", { class: `att-chip ${i.status}`, title: what }, i.preview ? el("img", { src: i.preview, alt: "" }) : null,
      el("span", { class: "att-name" }, what),
      // What the conversation can't take, the materials often can.
      i.status === "error" && library.data?.accepts.includes(endingOf(i.name)) ? el("button", { type: "button", class: "small",
        onclick: () => { removeAttachment(i); addFiles([i.file]); } }, "Add to materials") : null,
      el("button", { type: "button", class: "att-x", title: "Remove", "aria-label": `Remove ${i.name}`, onclick: () => removeAttachment(i) }, "×"));
  }));
  tray.classList.toggle("hidden", !attach.items.length);
}

// The files that go with a message, now that they have all arrived: their ids, and in its bubble the files themselves. One that
// couldn't be added goes back in the tray, which says why, and can be taken away there.
function sentWith(items, bubble) {
  if (!items.length) return [];
  const ready = items.filter((i) => i.status === "ready"), failed = items.filter((i) => i.status === "error");
  showFiles(bubble, ready);
  ready.forEach(letGo);
  if (failed.length) {
    attach.items.push(...failed);
    renderTray();
    notify(`Your message went without ${failed.map((i) => i.name).join(" and ")}. ${failed[0].error}`, { kind: "error" });
  }
  return ready.map((i) => i.id);
}

function wireAttachments() {
  $("#attachBtn").addEventListener("click", () => $("#attachInput").click());
  $("#attachInput").addEventListener("change", (e) => { addAttachments(e.target.files); e.target.value = ""; });
  document.addEventListener("paste", (e) => {
    const files = [...(e.clipboardData?.files || [])], types = e.clipboardData?.types || [];
    // Cells of a spreadsheet come as text and as a picture of it: in a text field they are text.
    if (isTyping(e) && types.includes("text/plain") && types.includes("text/html")) return;
    // (Text pastes as usual. So does all else in a dialog, and on the other tabs.)
    if (!files.length || state.view !== "session" || document.querySelector("dialog[open]")) return;
    e.preventDefault();
    addAttachments(files);
  });
  // Dropped anywhere on the tab: the browser would open it in a tab of its own.
  const talk = $(".talk-panel");
  const files = (e) => state.view === "session" && !document.querySelector("dialog[open]") && [...(e.dataTransfer?.types || [])].includes("Files");
  document.addEventListener("dragover", (e) => {
    if (!files(e)) return;
    e.preventDefault();
    talk.classList.add("dropping");
  });
  document.addEventListener("dragleave", (e) => { if (!e.relatedTarget) talk.classList.remove("dropping"); });
  document.addEventListener("drop", (e) => {
    if (!files(e)) return;
    e.preventDefault();
    talk.classList.remove("dropping");
    addAttachments(e.dataTransfer.files);
  });
}
