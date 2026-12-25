// What Blood can't do from inside a page: change the night without a reload, open the dialog, save
// the note as it is written, and take the files dropped here. Everything shown arrives drawn.
"use strict";
const $ = (what, from = document) => from.querySelector(what);
const $$ = (what, from = document) => [...from.querySelectorAll(what)];
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => `&#${c.charCodeAt(0)};`);
// The plain screen speaks Romanian, the detailed ones English.
const isPlain = document.documentElement.lang === "ro";
const t = (en, ro) => (isPlain ? ro : en);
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
  } catch { return say(t("Néa is not running. Start it again.", "Aplicația nu mai rulează. Pornește-o din nou.")); }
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
  else if ("done" in b.dataset) location.assign(isPlain ? "/" : "/details");
});
// Up and down walk the nights from anywhere that doesn't use the keys itself.
document.addEventListener("keydown", (e) => {
  if (!list || (e.key !== "ArrowDown" && e.key !== "ArrowUp") || e.target.closest("textarea, input, select, dialog, [role=slider]") || e.metaKey || e.ctrlKey || e.altKey) return;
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
  try { answer = await fetch(url, init); } catch { throw new Error(t("Néa is not running. Start it again.", "Aplicația nu mai rulează. Pornește-o din nou.")); }
  const body = await answer.json().catch(() => ({}));
  if (!answer.ok) throw new Error(typeof body.detail === "string" ? body.detail : `${t("Error", "Eroarea")} ${answer.status}`);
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
    if (r.state === "stopped") throw new Error(t("The import stopped before its end. Try again.", "Citirea s-a oprit înainte de capăt. Mai încearcă o dată."));
    const nights = r.doing.match(/\[(\d+)\] (\d{4}-\d\d-\d\d)/);
    if (nights) line.textContent = t(`Reading from your Néa: ${nights[1]} nights so far`, `Citesc din aparat: noaptea ${nights[1]}`);
    else if (/^\[BLE\] Connected/.test(r.doing)) line.textContent = t("Connected. Reading your nights…", "Conectat. Citesc nopțile…");
    else if (/files read$/.test(r.doing)) line.textContent = t(`Reading the card: ${r.doing}`, "Citesc cardul…");
  }
}

// What the program says of a failure, for someone who has only the device in front of them. What isn't
// here stays as it was said: a strange message is better than none.
function inPlainWords(why) {
  for (const [sign, words] of [
    [/permission denied/, "Mac-ul nu lasă aplicația să folosească Bluetooth. Deschide Configurări sistem, Intimitate și securitate, Bluetooth, și pornește Néa Reporter."],
    [/pairing required/, "Aparatul cere împerechere. Trezește-i ecranul, apasă din nou „Adu nopțile noi” și acceptă cererea care apare pe Mac."],
    [/Bluetooth is turned off/, "Bluetooth-ul calculatorului e oprit. Pornește-l și mai încearcă o dată."],
    [/No SEFAM Néa Auto found/, "Nu găsesc aparatul. Trezește-i ecranul, verifică în meniul lui că Bluetooth-ul e pornit și stai aproape de el."],
    [/runs on the Mac/, "Citirea prin Bluetooth merge doar de pe Mac."],
    [/Another import is still running/, "Încă citesc nopțile. Așteaptă să se termine."],
    [/Wi-Fi card|ez Share endpoint/, "Cardul Wi-Fi nu răspunde. Leagă calculatorul la rețeaua cardului și mai încearcă o dată."],
    [/too large/, "Sunt prea multe fișiere odată. Alege mai puține nopți."],
    [/password-protected/, "Arhiva ZIP are parolă. Dezarhiveaz-o și alege folderul."],
    [/^(Choose a Néa|No readable records|No files found|Could not read the SD card)/, "Nu am găsit nopți în ce ai ales. Alege folderul întreg de pe card sau un raport Access Lite."],
  ]) if (sign.test(why)) return words;
  return `Nu am putut citi nopțile. ${why}`;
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
    const title = isNew ? t("Done", "Gata") : t("Nothing new", "Nimic nou");
    const counts = t(`${r.sessions_added} added, ${r.sessions_updated} updated, ${r.sessions_skipped} already here`,
      `${r.sessions_added} adăugate, ${r.sessions_updated} completate, ${r.sessions_skipped} erau deja aici`);
    const n = r.warnings?.length;
    box.innerHTML = `<div role="status"><h3>${title}</h3><p>${counts}</p>${
      n ? `<details><summary>${t(`${n} remark${n > 1 ? "s" : ""} about the files`, "Observații despre fișiere")}</summary><ul>${r.warnings.map((w) => `<li>${esc(w)}</li>`).join("")}</ul></details>` : ""}<button type="button" class="go" data-done>${t("Show the nights", "Vezi noaptea")}</button></div>`;
    if (!dialog.open) say(isNew ? t("New nights are in", "Au venit nopți noi") : title);
  } catch (e) {
    box.innerHTML = `<p class="warning" role="alert">${esc(isPlain ? inPlainWords(e.message) : e.message)}</p>`;
    if (!dialog.open) say(t("The nights could not be read", "Nu am putut citi nopțile"));
  }
  busy = false;
  $("fieldset", dialog).disabled = false;
  for (const b of $$("[data-sync]")) b.disabled = false;
}

function sync() {
  const q = new URLSearchParams({ address: $("#add [name=address]").value.trim(), full: $("#add [name=full]").checked ? "1" : "" });
  run(t("Looking for your Néa…", "Caut aparatul…"), () => ask(`/api/import/ble?${q}`, { method: "POST" }));
}
document.addEventListener("submit", (e) => {
  if (!("ezshare" in e.target.dataset)) return;
  e.preventDefault();
  run(t("Reading the Wi-Fi card…", "Citesc cardul Wi-Fi…"), () => ask("/api/import/ezshare?url=" + encodeURIComponent(e.target.elements.url.value.trim()), { method: "POST" }));
});
document.addEventListener("change", (e) => {
  if (e.target.type !== "file") return;
  const items = [...e.target.files].map((file) => ({ file, path: file.webkitRelativePath || file.name }));
  e.target.value = "";
  if (items.length) run(t("Reading the files…", "Citesc fișierele…"), () => upload(items));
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
      line.textContent = t("Reading the files: ", "Citesc fișierele: ") + `${++sent} / ${items.length}`;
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
  run(t("Reading the files…", "Citesc fișierele…"), async () => upload(await files));
});

if ($("#night") && list) { ready(); watchEnd(); }
// An import goes on without the page: a page opened meanwhile picks it up again.
ask("/api/import/status").then((r) => { if (r.state === "running") run(t("Reading your nights…", "Citesc nopțile…"), () => {}); }, () => {});
