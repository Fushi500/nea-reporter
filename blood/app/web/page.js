// What Blood can't do from inside a page: change the night without a reload, open the dialog, save
// the note as it is written, and take the files dropped here. Everything shown arrives drawn.
"use strict";
const $ = (what, from = document) => from.querySelector(what);
const $$ = (what, from = document) => [...from.querySelectorAll(what)];
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => `&#${c.charCodeAt(0)};`);
const isSample = !!document.body.dataset.sample;
const list = $(".nights nav");

// ---- from night to night ----

let turn = 0;
async function show(href, isBack) {
  const mine = ++turn;
  const at = new URL(href, location.href);
  let text;
  try {
    const answer = await fetch("/night" + at.search);
    text = await answer.text();
    if (!answer.ok) return location.assign(href);
  } catch { return say("Néa is not running. Start it again."); }
  if (mine !== turn) return;
  await saveNote();
  if (!isBack) history.pushState(null, "", at);
  window.closeSignals();
  const label = document.activeElement?.closest("#night .steps") && document.activeElement.getAttribute("aria-label");
  $("#night").outerHTML = text;
  ready();
  if (label) $(`#night [aria-label="${label}"]:not(:disabled)`)?.focus();
}
addEventListener("popstate", () => show(location.href, true));

function ready() {
  const night = $("#night").dataset.night;
  for (const a of $$('[aria-current]', list)) if (a.dataset.night !== night) a.removeAttribute("aria-current");
  const row = night && $(`[data-night="${night}"]`, list);
  if (row) { row.setAttribute("aria-current", "true"); row.scrollIntoView({ block: "nearest" }); }
  document.title = night ? `${$("#night h1").textContent} · Néa` : "Néa";
  if ($("#signals")) window.openSignals($("#signals"), JSON.parse($("#recording").textContent), isSample);
}

// Older nights come in when the list is scrolled to its end.
const more = new IntersectionObserver(async ([e]) => {
  if (!e.isIntersecting) return;
  more.unobserve(e.target);
  const answer = await fetch(e.target.href);
  if (!answer.ok) return;
  e.target.outerHTML = await answer.text();
  watchEnd();
}, { rootMargin: "600px" });
const watchEnd = () => { const end = $("[data-more]"); if (end) more.observe(end); };

document.addEventListener("click", (e) => {
  const a = e.target.closest("a[data-night]");
  if (a && !(e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey)) {
    e.preventDefault();
    show(a.href);
    if (a.closest(".nights") && matchMedia("(max-width: 860px)").matches) scrollTo({ top: 0 });
    return;
  }
  const b = e.target.closest("button");
  if (!b) return;
  if (b.dataset.open) $(`#${b.dataset.open}`).showModal();
  else if ("sync" in b.dataset) sync();
  else if (b.dataset.pick) $(`#add [name="${b.dataset.pick}"]`).click();
  else if ("done" in b.dataset) location.assign("/");
});
// Up and down walk the nights from anywhere that doesn't use the keys itself.
document.addEventListener("keydown", (e) => {
  if ((e.key !== "ArrowDown" && e.key !== "ArrowUp") || e.target.closest("textarea, input, select, dialog, [role=slider]") || e.metaKey || e.ctrlKey || e.altKey) return;
  const rows = $$("a[data-night]", list);
  const next = rows[rows.findIndex((a) => a.hasAttribute("aria-current")) + (e.key === "ArrowDown" ? 1 : -1)];
  if (!next) return;
  e.preventDefault();
  for (const a of rows) a.removeAttribute("aria-current");
  next.setAttribute("aria-current", "true");
  next.scrollIntoView({ block: "nearest" });
  if (list.contains(document.activeElement)) next.focus({ preventScroll: true });
  show(next.href);
});

// ---- the note ----

let wait = 0;
async function saveNote(isLeaving) {
  clearTimeout(wait);
  const note = $("[data-note]");
  if (!note || note.value.trim() === note.defaultValue.trim()) return;
  const say = $("[role=status]", note.closest("label"));
  const sent = note.value;
  try {
    await ask(`/api/notes/${note.dataset.note}`, { method: "PUT", keepalive: !!isLeaving, headers: { "Content-Type": "application/json" }, body: JSON.stringify({ note: sent }) });
    const now = note.value;
    note.defaultValue = sent;
    note.value = now;
    say.textContent = "Saved";
  } catch (e) { say.textContent = `Not saved. ${e.message}`; }
}
document.addEventListener("input", (e) => {
  if (!e.target.dataset.note) return;
  $("[role=status]", e.target.closest("label")).textContent = "";
  clearTimeout(wait);
  wait = setTimeout(saveNote, 700);
});
addEventListener("pagehide", () => saveNote(true));

async function ask(url, init) {
  let answer;
  try { answer = await fetch(url, init); } catch { throw new Error("Néa is not running. Start it again."); }
  const body = await answer.json().catch(() => ({}));
  if (!answer.ok) throw new Error(typeof body.detail === "string" ? body.detail : `Error ${answer.status}`);
  return body;
}

// ---- bringing nights in ----

let busy = false;
const dialog = $("#add");
function say(text) { const t = $(".toast"); t.textContent = text; t.hidden = false; }

// The program does the import on its own; ask how far it is until it ends.
async function follow() {
  const line = $("[data-status] .busy");
  for (let wait = 60; ; wait = Math.min(wait * 1.5, 700)) {
    await new Promise((go) => setTimeout(go, wait));
    const r = await ask("/api/import/status");
    if (r.detail) throw new Error(r.detail);
    if (!r.state) return r;
    if (r.state === "stopped") throw new Error("The import stopped before its end. Try again.");
    const nights = r.doing.match(/\[(\d+)\] (\d{4}-\d\d-\d\d)/);
    if (nights) line.textContent = `Reading from your Néa: ${nights[1]} nights so far`;
    else if (/^\[BLE\] Connected/.test(r.doing)) line.textContent = "Connected. Reading your nights…";
    else if (/files read$/.test(r.doing)) line.textContent = `Reading the card: ${r.doing}`;
  }
}

async function run(message, work) {
  if (busy) return;
  busy = true;
  $("fieldset", dialog).disabled = true;
  for (const b of $$("[data-sync]")) b.disabled = true;
  $(".toast").hidden = true;
  if (!dialog.open) dialog.showModal();
  const box = $("[data-status]");
  box.innerHTML = `<p class="busy" role="status">${esc(message)}</p>`;
  try {
    await work();
    const r = await follow();
    const isNew = r.sessions_added || r.sessions_updated;
    box.innerHTML = `<div role="status"><h3>${isNew ? "Done" : "Nothing new"}</h3><p>${r.sessions_added} added, ${r.sessions_updated} updated, ${r.sessions_skipped} already here</p>${
      r.warnings?.length ? `<details><summary>${r.warnings.length} remark${r.warnings.length > 1 ? "s" : ""} about the files</summary><ul>${r.warnings.map((w) => `<li>${esc(w)}</li>`).join("")}</ul></details>` : ""}<button type="button" class="go" data-done>Show the nights</button></div>`;
    if (!dialog.open) say(isNew ? "New nights are in" : "Nothing new");
  } catch (e) {
    box.innerHTML = `<p class="warning" role="alert">${esc(e.message)}</p>`;
    if (!dialog.open) say("The nights could not be read");
  }
  busy = false;
  $("fieldset", dialog).disabled = false;
  for (const b of $$("[data-sync]")) b.disabled = false;
}

function sync() {
  const q = new URLSearchParams({ address: $("#add [name=address]").value.trim(), full: $("#add [name=full]").checked ? "1" : "" });
  run("Looking for your Néa…", () => ask(`/api/import/ble?${q}`, { method: "POST" }));
}
document.addEventListener("submit", (e) => {
  if (!("ezshare" in e.target.dataset)) return;
  e.preventDefault();
  run("Reading the Wi-Fi card…", () => ask("/api/import/ezshare?url=" + encodeURIComponent(e.target.elements.url.value.trim()), { method: "POST" }));
});
document.addEventListener("change", (e) => {
  if (e.target.type !== "file") return;
  const items = [...e.target.files].map((file) => ({ file, path: file.webkitRelativePath || file.name }));
  e.target.value = "";
  if (items.length) run("Reading the files…", () => upload(items));
});

// One file at a time to the program, a few on the way at once: no copy of the whole card in memory.
async function upload(items) {
  if (!items.length) throw new Error("No files found. Use Choose folder for an SD card.");
  const { batch } = await ask("/api/import/start", { method: "POST" });
  const line = $("[data-status] .busy");
  let next = 0, sent = 0;
  async function lane() {
    while (next < items.length) {
      const { file, path } = items[next++];
      await ask(`/api/import/file?${new URLSearchParams({ batch, path })}`, { method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: file });
      line.textContent = `Reading the files: ${++sent} of ${items.length}`;
    }
  }
  try { await Promise.all([lane(), lane(), lane(), lane()]); }
  catch (e) { next = items.length; throw e; }
  await ask(`/api/import/finish?batch=${batch}`, { method: "POST" });
}

async function dropped(transfer) {
  const out = [];
  async function walk(entry, before) {
    const path = before + entry.name;
    if (entry.isFile) return out.push({ file: await new Promise((yes, no) => entry.file(yes, no)), path });
    const reader = entry.createReader();
    for (;;) {
      const some = await new Promise((yes, no) => reader.readEntries(yes, no));
      if (!some.length) break;
      for (const child of some) await walk(child, path + "/");
    }
  }
  const files = [...transfer.files];
  const entries = [...transfer.items].map((i) => i.webkitGetAsEntry?.()).filter(Boolean);
  if (entries.length) for (const entry of entries) await walk(entry, "");
  else for (const file of files) out.push({ file, path: file.webkitRelativePath || file.name });
  return out;
}

let depth = 0;
const hasFiles = (e) => e.dataTransfer?.types.includes("Files");
addEventListener("dragenter", (e) => { if (hasFiles(e) && !busy) { depth++; document.body.classList.add("dropping"); if (!dialog.open) dialog.showModal(); } });
addEventListener("dragover", (e) => { if (hasFiles(e)) e.preventDefault(); });
addEventListener("dragleave", () => { depth = Math.max(0, depth - 1); if (!depth) document.body.classList.remove("dropping"); });
addEventListener("drop", (e) => {
  if (!hasFiles(e)) return;
  e.preventDefault();
  depth = 0;
  document.body.classList.remove("dropping");
  const files = dropped(e.dataTransfer);
  run("Reading the files…", async () => upload(await files));
});

if ($("#night") && list) { ready(); watchEnd(); }
// An import goes on without the page: a page opened meanwhile picks it up again.
ask("/api/import/status").then((r) => { if (r.state === "running") run("Reading your nights…", () => {}); }, () => {});
