// Exercise the compiled app and the real CLI against a disposable database.
import assert from "node:assert/strict";
import { execFileSync, spawn } from "node:child_process";
import { once } from "node:events";
import { existsSync } from "node:fs";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { createInterface } from "node:readline";
import { after, before, test } from "node:test";
import { chromium } from "playwright";

const cli = resolve("../ingest/.venv/bin/nea-ingest");
const folder = await mkdtemp(join(tmpdir(), "nea-browser-"));
const errors = [];
let server, browser, page, url;
const button = name => page.getByRole("button", { name, exact: true });
const text = name => page.getByText(name, { exact: true }).waitFor();
const importInput = () => page.getByLabel("Report or archive files");
const exportCSV = async () => {
  const wait = page.waitForEvent("download");
  await button("Export all nights in date range as CSV").click();
  return readFile(await (await wait).path(), "utf8");
};

before(async () => {
  server = spawn(cli, ["--db", join(folder, "test.sqlite"), "--raw-dir", join(folder, "raw"), "serve", "--port", "0"],
    { stdio: ["ignore", "ignore", "pipe"] });
  for await (const line of createInterface({ input: server.stderr })) {
    url = line.match(/Uvicorn running on (http:\/\/127\.0\.0\.1:\d+)/)?.[1];
    if (url) break;
    if (!line.startsWith("INFO:")) console.error(line);
  }
  assert.ok(url, "The local server did not start");
  const executablePath = process.env.CHROMIUM_PATH || ["/usr/bin/chromium", "/usr/bin/google-chrome"].find(existsSync);
  browser = await chromium.launch({ executablePath });
  page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  page.setDefaultTimeout(15000);
  page.on("pageerror", err => errors.push(err.message));
  page.on("request", req => {
    if (/^https?:/.test(req.url()) && new URL(req.url()).origin !== url) errors.push(req.url());
  });
  await page.goto(url);
  await text("30 nights recorded");
}, { timeout: 35000 });

after(async () => {
  await browser?.close();
  if (server?.exitCode === null && server.signalCode === null) {
    const exit = once(server, "exit");
    server.kill();
    await exit;
  }
  await rm(folder, { recursive: true, force: true });
  assert.deepEqual(errors, []);
});

test("sample overview, keyboard navigation, date filters and waveforms", async () => {
  for (const width of [320, 390, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: 850 });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `overflow at ${width}px`);
  }
  await button("Next page").click();
  await text("11–20 of 30 nights");
  await page.getByLabel("Filter nights").selectOption("short");
  assert.equal(await page.locator(".night-table tbody tr").count(), 1);
  await button("7D").click();
  await text("7 nights recorded");
  await page.getByLabel("Trend metric").selectOption("ahi");
  await page.getByLabel(/Exclude central hypopneas/).check();
  const bars = page.locator(".bar");
  assert.equal(await bars.count(), 7);
  await bars.last().focus();
  await page.keyboard.press("ArrowLeft");
  assert.equal(await bars.nth(5).evaluate(el => el === document.activeElement), true);
  await page.keyboard.press("Enter");
  await text("Sample night · read-only");
  assert.equal(await page.getByRole("dialog").locator("textarea").count(), 0);
  await page.keyboard.press("Escape");
  await button("Custom date range").click();
  await page.getByLabel("Start date").fill("2010-01-02");
  await page.getByLabel("End date").fill("2010-01-01");
  assert.ok(await button("Apply dates").isDisabled());
  await page.getByLabel("Start date").fill("2010-01-01");
  await button("Apply dates").click();
  await button("Show all nights").click();
  await text("30 nights recorded");
  await button("View waveforms").click();
  await page.locator('canvas[aria-label^="Airflow"]').waitFor();
  const session = page.getByLabel(/Select therapy session/);
  const latest = await session.inputValue();
  await button("Older session").click();
  assert.notEqual(await session.inputValue(), latest);
  await button("Newer session").click();
  assert.equal(await session.inputValue(), latest);
  await button("1m").click();
  await button("Pan earlier").click();
  await button("Reset zoom").click();
  await button("Report").click();
  await text("Sample data · Synthetic recordings");
  assert.equal(await page.locator(".print-log tbody").count(), 30);
  await page.getByLabel("Patient").fill("Sample-only draft");
  await button("Overview").click();
});

test("sample exports cannot enter personal data, a single drop imports once", async () => {
  const sampleCSV = await exportCSV();
  assert.match(sampleCSV, /^nea_sample_data,/);
  assert.equal(sampleCSV.trim().split("\n").length, 31);
  await button("Exit sample data").click();
  await text("Bring in your first night");
  await button("Import").click();
  await importInput().setInputFiles({ name: "sample.csv", mimeType: "text/csv", buffer: Buffer.from(sampleCSV) });
  await page.getByRole("alert").waitFor();
  assert.equal((await (await page.request.get(url + "/api/health")).json()).session_count, 0);
  const csv = "Date,Usage,AHI\n2025-01-01,6,0\n2025-01-02,8,2";
  let posts = 0;
  page.on("request", req => { if (req.url().endsWith("/api/import/upload")) posts++; });
  await page.locator(".drop-area").evaluate((drop, content) => {
    const dataTransfer = new DataTransfer();
    dataTransfer.items.add(new File([content], "nights.csv", { type: "text/csv" }));
    drop.dispatchEvent(new DragEvent("drop", { bubbles: true, cancelable: true, dataTransfer }));
  }, csv);
  await text("Import complete");
  assert.equal(posts, 1);
  await button("View overview").click();
  await text("2 nights recorded");
  assert.equal(await button("Exit sample data").count(), 0);
  await button("Import").click();
  await importInput().setInputFiles({ name: "nights.csv", mimeType: "text/csv", buffer: Buffer.from(csv) });
  await text("No new records");
  await button("View overview").click();
  await text("2 nights recorded");
  await button("Waveforms").click();
  await text("No waveforms in this period");
  await button("Report").click();
  assert.equal(await page.getByLabel("Patient").inputValue(), "");
  await button("Overview").click();
});

test("night notes persist, stay out of CSV and only print by explicit opt-in", async () => {
  const note = "Local night note";
  await button("Night details, 2025-01-02").click();
  await page.getByLabel("Night note").fill(note);
  await button("Save note").click();
  await text("Saved on this device");
  await page.keyboard.press("Escape");
  await page.reload();
  await text("2 nights recorded");
  await page.getByLabel("Filter nights").selectOption("notes");
  assert.equal(await page.locator(".night-table tbody tr").count(), 1);
  const csv = await exportCSV();
  assert.ok(!csv.includes(note) && !csv.includes("nea_sample_data"));
  assert.equal(csv.trim().split("\n").length, 3);
  await button("Report").click();
  const include = page.getByLabel("Include my night notes in the printed log");
  assert.ok(!(await include.isChecked()));
  assert.equal(await page.getByText(note).count(), 0);
  await include.check();
  await page.emulateMedia({ media: "print" });
  await text(note);
  assert.ok((await page.pdf({ format: "A4" })).length > 10000);
  await page.emulateMedia({ media: "screen" });
  await button("7D").click();
  await page.locator(".report-sheet").waitFor();
  assert.ok(!(await include.isChecked()));
  assert.equal(await page.getByText(note).count(), 0);
});

test("import a complete SD folder, inspect the real signal on a small screen", async () => {
  const card = join(folder, "card");
  execFileSync(cli, ["generate-fixtures", "--out", card, "--nights", "2"]);
  // Chromium requires a window at least 400px wide while the folder picker is open.
  await page.setViewportSize({ width: 430, height: 740 });
  await button("Import").click();
  await page.getByLabel("SD folder", { exact: true }).setInputFiles(card);
  await page.setViewportSize({ width: 375, height: 740 });
  await text("Import complete");
  await button("View overview").click();
  await button("View waveforms").click();
  await page.locator('canvas[aria-label^="Airflow"]').waitFor();
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  assert.equal((await (await page.request.get(url + "/api/health")).json()).session_count, 4);
});
