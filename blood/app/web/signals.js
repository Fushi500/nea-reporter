// The signals of the chosen night, on canvases that share the hours of the events above them.
// Blood can't draw in a browser or follow the pointer there. The readings are chosen and averaged
// by the program; this only puts them on the screen.
"use strict";
(() => {
const MINUTE = 60_000;
const ZOOMS = [["1 h", 60 * MINUTE], ["10 min", 10 * MINUTE], ["1 min", MINUTE]];
const EVENTS = {
  OA: ["Obstructive apnea", "#d9432a"], OH: ["Obstructive hypopnea", "#d9432a"], CA: ["Central apnea", "#2f62d9"], CH: ["Central hypopnea", "#2f62d9"],
  RERA: ["Effort arousal", "#77748a"], FL: ["Flow limitation", "#77748a"], SNORE: ["Snoring", "#77748a"],
};
const nameOf = (type) => EVENTS[type]?.[0] ?? type;
const colorOf = (type) => EVENTS[type]?.[1] ?? "#77748a";
const number = (x) => x == null || Number.isNaN(x) ? "–" : x.toLocaleString("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
const html = (text) => Object.assign(document.createElement("template"), { innerHTML: text }).content.firstElementChild;

function clock(ms, seconds = false) {
  // Both importers store the wall clock in the local timezone of the importing computer.
  const d = new Date(ms);
  const parts = [d.getHours(), d.getMinutes()];
  if (seconds) parts.push(d.getSeconds());
  return parts.map((p) => String(p).padStart(2, "0")).join(":");
}

function minuteStart(ms, start) {
  return start + Math.floor((ms - start) / MINUTE) * MINUTE;
}

function sessionMarkers({ events, session }) {
  const ble = session.source_type === "ble";
  const grouped = new Map();
  for (const event of events) {
    // BLE stores counts per minute. Older imports assigned artificial offsets and durations.
    const start = ble ? minuteStart(event.start_ms, session.start_time_ms) : event.start_ms;
    const key = ble ? `${start}-${event.event_type}` : String(event.id);
    const existing = grouped.get(key);
    if (existing) {
      existing.count++;
      continue;
    }
    grouped.set(key, {
      id: event.id,
      type: event.event_type,
      ahi: event.counts_for_ahi === 1,
      start,
      end: ble ? Math.min(start + MINUTE, session.end_time_ms) : event.end_ms,
      count: 1,
      duration: !ble && event.duration_sec > 0 ? event.duration_sec : null,
    });
  }
  return [...grouped.values()].sort((a, b) => a.start - b.start);
}

function sampleAt(track, ms) {
  if (!track || track.mode === "empty") return null;
  const offset = (ms - track.start_ms) / track.step_ms;
  if (offset < 0 || offset >= track.count) return null;
  // Envelopes and BLE minutes describe intervals. Never advance to the next interval early.
  if (track.mode === "envelope") return track.avg[Math.floor(offset)] ?? null;
  const idx = track.step_ms >= MINUTE ? Math.floor(offset) : Math.min(Math.round(offset), track.count - 1);
  return track.values[idx] ?? null;
}

function clamp(value, min, max) {
  return Math.min(max, Math.max(min, value));
}

function visibleIndices(track, view) {
  return [
    Math.max(0, Math.floor((view.start - track.start_ms) / track.step_ms)),
    Math.min(track.count - 1, Math.ceil((view.end - track.start_ms) / track.step_ms)),
  ];
}

function scaleFor(series, view, kind) {
  let lo = Infinity;
  let hi = -Infinity;
  for (const { track } of series) {
    if (!track || track.mode === "empty") continue;
    const [first, last] = visibleIndices(track, view);
    for (let i = first; i <= last; i++) {
      const min = track.mode === "raw" ? track.values[i] : track.min[i];
      const max = track.mode === "raw" ? track.values[i] : track.max[i];
      if (min != null) lo = Math.min(lo, min);
      if (max != null) hi = Math.max(hi, max);
    }
  }
  if (!Number.isFinite(lo) || !Number.isFinite(hi)) return null;
  if (kind === "flow") {
    hi = Math.max(Math.abs(lo), Math.abs(hi), 10);
    lo = -hi;
  } else if (kind === "leak") {
    lo = 0;
    hi = Math.max(hi, 4);
  } else {
    lo = Math.max(0, lo - 0.5);
    hi += 0.5;
  }
  const rough = (hi - lo) / 4;
  const magnitude = 10 ** Math.floor(Math.log10(rough));
  const step = ([1, 2, 2.5, 5, 10].find((v) => v * magnitude >= rough) ?? 10) * magnitude;
  return { min: Math.floor(lo / step) * step, max: Math.ceil(hi / step) * step, step };
}

function contextFor(canvas) {
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  const dpr = Math.min(3, window.devicePixelRatio || 1);
  if (canvas.width !== Math.round(width * dpr)) canvas.width = Math.round(width * dpr);
  if (canvas.height !== Math.round(height * dpr)) canvas.height = Math.round(height * dpr);
  const ctx = canvas.getContext("2d");
  if (!ctx || !width || !height) return null;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, width, height);
  return { ctx, width, height };
}

function plotSeries(
  ctx,
  { track, color },
  view,
  x,
  y,
) {
  if (!track || track.mode === "empty") return;
  const [first, last] = visibleIndices(track, view);
  const step = x(track.start_ms + track.step_ms) - x(track.start_ms);
  ctx.fillStyle = ctx.strokeStyle = color;
  ctx.lineWidth = 1.4;
  ctx.lineJoin = "round";
  ctx.beginPath();
  let connected = false;
  for (let i = first; i <= last; i++) {
    const value = track.mode === "raw" ? track.values[i] : track.avg[i];
    if (value == null) {
      connected = false;
      continue;
    }
    const px = x(track.start_ms + i * track.step_ms);
    const py = y(value);
    if (track.mode === "envelope") {
      const min = track.min[i];
      const max = track.max[i];
      if (min != null && max != null) {
        ctx.globalAlpha = 0.25;
        ctx.fillRect(px, y(max), Math.max(1, step), Math.max(1, y(min) - y(max)));
        ctx.globalAlpha = 1;
      }
    }
    if (connected) ctx.lineTo(px, py);
    else ctx.moveTo(px, py);
    if (track.step_ms >= MINUTE || track.mode === "envelope") {
      ctx.lineTo(px + step, py);
    } else if (step > 6 || !connected) {
      ctx.fillRect(px - 1.5, py - 1.5, 3, 3);
    }
    connected = true;
  }
  ctx.stroke();
}


// ---- one canvas ----

function paint(canvas, track, view, cursor, markers, selected, gaps, isNear) {
  const surface = contextFor(canvas);
  if (!surface) return;
  const { ctx, width, height } = surface;
  const top = 6;
  const bottom = height - 4;
  const x = (ms) => ((ms - view.start) / (view.end - view.start)) * width;
  ctx.fillStyle = "#f1f0f5";
  for (const gap of gaps) ctx.fillRect(x(gap.start_ms), 0, x(gap.end_ms) - x(gap.start_ms), height);
  for (const m of markers) {
    if (m.end < view.start || m.start > view.end || (!isNear && m.id !== selected) || (!m.ahi && m.id !== selected)) continue;
    ctx.fillStyle = colorOf(m.type) + (m.id === selected ? "33" : "1c");
    ctx.fillRect(x(m.start), 0, Math.max(2, x(m.end) - x(m.start)), height);
  }
  const scale = scaleFor(track.series, view, track.kind);
  if (!scale) {
    ctx.fillStyle = "#64616f";
    ctx.font = "12px system-ui, sans-serif";
    if (track.series.some((s) => s.track)) ctx.fillText("Nothing recorded here", 6, height / 2);
    return;
  }
  const { min, max, step } = scale;
  const y = (v) => bottom - ((v - min) / (max - min)) * (bottom - top);
  const lines = [];
  for (let v = min; v < max + step / 2; v += step) lines.push(v);
  for (const v of lines) {
    ctx.fillStyle = Math.abs(v) < 0.001 ? "#bdbac9" : "#e4e3ea";
    ctx.fillRect(0, Math.round(y(v)), width, 1);
  }
  for (const s of track.series) plotSeries(ctx, s, view, x, y);
  // The scale is written over the curve, on its own ground, so that it stays readable.
  ctx.font = "11px system-ui, sans-serif";
  ctx.textBaseline = "middle";
  for (const v of lines.length > 4 ? lines.filter((_, i) => i % 2 === 0) : lines) {
    const text = String(Number(v.toFixed(2)));
    const at = clamp(y(v), 7, height - 7);
    ctx.fillStyle = "#fcfcfde0";
    ctx.fillRect(0, at - 7, ctx.measureText(text).width + 6, 14);
    ctx.fillStyle = "#64616f";
    ctx.fillText(text, 2, at);
  }
  if (cursor != null) {
    ctx.fillStyle = "#211f2b";
    ctx.fillRect(Math.round(x(cursor)), 0, 1, height);
  }
}

function tracksOf(channels, data, ble, isTotal) {
  const series = (key, color, name = "") => ({ name, color, track: data?.tracks[key] });
  const out = [];
  if (!ble && channels.includes("flow")) out.push({ kind: "flow", title: "Airflow", unit: "L/min", series: [series("flow", "#3c3950")] });
  const pressure = [];
  if (!ble && channels.includes("mask_pressure")) pressure.push(series("mask_pressure", "#a9a6b9", "in the mask"));
  if (channels.includes("therapy_pressure")) pressure.push(series("therapy_pressure", "#0c7f72"));
  else if (ble && channels.includes("mask_pressure")) pressure.push(series("mask_pressure", "#0c7f72"));
  if (pressure.length) out.push({ kind: "pressure", title: "Pressure", unit: "cmH₂O", series: pressure });
  const leak = isTotal ? "leak_total" : "leak_unintentional";
  if (channels.includes(leak)) out.push({ kind: "leak", title: isTotal ? "Leak, vent included" : "Leak", unit: "L/min", series: [series(leak, "#a8660a")] });
  return out;
}

// ---- the night ----

function open(host, detail, isSample) {
  const { session, available_channels: channels } = detail;
  const ble = session.source_type === "ble";
  const night = { start: session.start_time_ms, end: session.end_time_ms };
  const full = night.end - night.start;
  if (full <= 0) return () => {};
  const least = Math.min(full, ble ? 5 * MINUTE : 10_000);
  const markers = sessionMarkers(detail);
  const counted = markers.filter((m) => m.ahi);
  const gaps = detail.slices.filter((slice) => slice.status !== 1);
  const canSwitch = channels.includes("leak_total") && channels.includes("leak_unintentional");
  const box = host.querySelector("[data-window]");
  const events = host.querySelector("[data-events]");
  const found = host.querySelector("[data-found]");
  const area = host.querySelector("[data-tracks]");
  const zooms = host.querySelector("[data-zooms]");
  let view = night;
  let cursor = null;
  let selected = null;
  let isTotal = !channels.includes("leak_unintentional");
  let answer = null;
  let tracks = [];
  let width = 0;

  zooms.innerHTML = [["Whole night", full], ...ZOOMS.filter(([, ms]) => ms >= least && ms < full)].map(([label, ms]) => `<button type="button" data-zoom="${ms}">${label}</button>`).join("");
  tracks = tracksOf(channels, null, ble, isTotal);
  area.replaceChildren(...tracks.map((t) => html(`<div class="track ${t.kind}"><div><h3></h3><output></output><p></p>${
    t.kind === "leak" && canSwitch ? `<button type="button" data-leak></button>` : ""}</div><canvas role="img"></canvas></div>`)));

  // ---- showing ----

  let frame = 0;
  const repaint = () => { frame ||= requestAnimationFrame(draw); };
  function draw() {
    frame = 0;
    const span = view.end - view.start;
    const marker = markers.find((m) => m.id === selected);
    const middle = (view.start + view.end) / 2;
    const at = cursor ?? (marker ? (marker.start + marker.end) / 2 : middle);
    const range = `${clock(view.start, span < 10 * MINUTE)} to ${clock(view.end, span < 10 * MINUTE)}`;
    for (const b of zooms.children) b.setAttribute("aria-pressed", span === Number(b.dataset.zoom));

    const lane = events.querySelector("svg").getBoundingClientRect();
    const from = lane.left - events.getBoundingClientRect().left;
    box.classList.toggle("all", span === full);
    box.style.left = `${from + ((view.start - night.start) / full) * lane.width}px`;
    box.style.width = `${(span / full) * lane.width}px`;
    box.setAttribute("aria-valuetext", range);

    const i = counted.indexOf(marker);
    found.innerHTML = !counted.length ? "" : `<span>${marker
      ? `<b style="color:${colorOf(marker.type)}">${nameOf(marker.type)}</b> ${clock(marker.start, !ble)}${marker.duration != null ? `, ${number(marker.duration)} s` : ""}${marker.count > 1 ? ` ×${marker.count}` : ""}`
      : ""}</span><button type="button" data-jump="-1" ${i <= 0 ? "disabled" : ""}>Previous</button><button type="button" data-jump="1" ${i === counted.length - 1 ? "disabled" : ""}>${marker ? "Next event" : "First event"}</button>`;

    const isWhole = span === full && cursor == null;
    tracks.forEach((t, n) => {
      const el = area.children[n];
      const main = t.series.at(-1);
      el.querySelector("h3").textContent = t.title;
      el.querySelector("output").innerHTML = isWhole ? "" : `${main.track?.mode === "envelope" ? "about " : ""}${number(sampleAt(main.track, at))} <small>${t.unit}</small>`;
      el.querySelector("p").textContent = isWhole ? t.unit : `at ${clock(ble ? minuteStart(at, night.start) : at, !ble)}`;
      const leak = el.querySelector("[data-leak]");
      if (leak) leak.textContent = isTotal ? "Without the vent" : "With the vent";
      const canvas = el.querySelector("canvas");
      canvas.setAttribute("aria-label", `${t.title}, ${t.unit}, ${range}`);
      paint(canvas, t, view, cursor, markers, selected, gaps, span <= 90 * MINUTE);
    });
  }

  function lay() {
    const isEnough = answer && answer.start_ms <= view.start && answer.end_ms >= view.end;
    // Until the finer readings come, the coarse ones stay.
    tracks = tracksOf(channels, isEnough || !answer ? answer : whole ?? answer, ble, isTotal);
    repaint();
  }

  // ---- readings ----

  let whole = null;
  let asking = null;
  let asked = "";
  let timer = 0;
  function read() {
    const pad = (view.end - view.start) * 0.3;
    const q = new URLSearchParams({
      channels: "flow,mask_pressure,therapy_pressure,leak_total,leak_unintentional",
      start_ms: ble ? night.start : Math.max(night.start, Math.floor(view.start - pad)),
      end_ms: ble ? night.end : Math.min(night.end, Math.ceil(view.end + pad)),
      // Close up, every reading: single breaths have a shape.
      max_points: ble || view.end - view.start <= 5 * MINUTE ? 12000 : clamp(Math.round(width * 1.5), 1000, 12000),
    });
    if (isSample) q.set("data", "sample");
    if (!width || asked === String(q)) return;
    asked = String(q);
    asking?.abort();
    asking = new AbortController();
    const { signal } = asking;
    clearTimeout(timer);
    timer = setTimeout(async () => {
      try {
        const next = await fetch(`/api/sessions/${session.id}/waveforms?${q}`, { signal });
        if (!next.ok) throw new Error();
        answer = await next.json();
        whole ??= answer;
        lay();
      } catch {
        if (signal.aborted) return;
        asked = "";
        found.textContent = "The signals could not be read.";
      }
    }, answer ? 50 : 0);
  }

  // ---- moving ----

  function look(center, duration, anchor = 0.5) {
    const length = clamp(Math.round(duration), least, full);
    const start = clamp(Math.round(center - length * anchor), night.start, night.end - length);
    cursor = null;
    if (view.start !== start || view.end !== start + length) {
      view = { start, end: start + length };
      lay();
      read();
    }
    repaint();
  }
  function jump(m) {
    selected = m.id;
    look((m.start + m.end) / 2, ble ? 15 * MINUTE : Math.max(2 * MINUTE, m.end - m.start + 60_000));
  }
  const span = () => view.end - view.start;
  const middle = () => (view.start + view.end) / 2;

  host.addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    if (b.dataset.zoom) {
      const m = markers.find((x) => x.id === selected);
      if (Number(b.dataset.zoom) === full) selected = null;
      look(m ? (m.start + m.end) / 2 : middle(), Number(b.dataset.zoom));
    } else if (b.dataset.jump) {
      const i = counted.findIndex((m) => m.id === selected);
      jump(counted[i < 0 ? 0 : clamp(i + Number(b.dataset.jump), 0, counted.length - 1)]);
      host.querySelector(`[data-jump="${b.dataset.jump}"]`)?.focus();
    } else if ("leak" in b.dataset) { isTotal = !isTotal; lay(); }
  });

  // The events: a click near one goes to it, a drag moves the window.
  let grab = null;
  const timeAt = (e) => {
    const lane = events.querySelector("svg").getBoundingClientRect();
    return night.start + clamp((e.clientX - lane.left) / lane.width, 0, 1) * full;
  };
  events.addEventListener("pointerdown", (e) => { grab = { x: e.clientX, moved: false }; events.setPointerCapture(e.pointerId); });
  events.addEventListener("pointermove", (e) => {
    if (!grab || (!grab.moved && Math.abs(e.clientX - grab.x) < 4)) return;
    grab.moved = true;
    selected = null;
    look(timeAt(e), span() === full ? Math.min(full, 60 * MINUTE) : span());
  });
  events.addEventListener("pointerup", (e) => {
    if (grab && !grab.moved) {
      const t = timeAt(e);
      const close = full / events.querySelector("svg").clientWidth * 8;
      const lane = document.elementsFromPoint(e.clientX, e.clientY).find((el) => el.classList.contains("lane"));
      const name = lane?.querySelector("span")?.firstChild?.textContent;
      const near = markers.filter((m) => nameOf(m.type) === name && Math.abs(m.start - t) < close).sort((a, b) => Math.abs(a.start - t) - Math.abs(b.start - t))[0];
      if (near) jump(near); else { selected = null; look(t, span() === full ? Math.min(full, 60 * MINUTE) : span()); }
    }
    grab = null;
  });
  box.addEventListener("keydown", (e) => {
    const some = span() === full ? Math.min(full, 60 * MINUTE) : span();
    switch (e.key) {
      case "ArrowLeft": look(middle() - some / 2, some); break;
      case "ArrowRight": look(middle() + some / 2, some); break;
      case "+": case "=": look(middle(), span() / 2); break;
      case "-": look(middle(), span() * 2); break;
      case "Escape": selected = null; look(middle(), full); break;
      default: return;
    }
    e.preventDefault();
  });

  // The signals: the pointer reads them, a drag moves them, a pinch or Ctrl and the wheel come closer.
  let drag = null;
  const share = (e) => { const r = e.target.getBoundingClientRect(); return clamp((e.clientX - r.left) / r.width, 0, 1); };
  const isCanvas = (e) => e.target instanceof HTMLCanvasElement;
  area.addEventListener("pointerdown", (e) => { if (isCanvas(e)) { drag = { x: e.clientX, view }; e.target.setPointerCapture(e.pointerId); } });
  area.addEventListener("pointermove", (e) => {
    if (!isCanvas(e)) return;
    if (drag && Math.abs(e.clientX - drag.x) >= 3 && span() !== full) return look(drag.view.start + ((drag.x - e.clientX) / e.target.clientWidth) * span(), span(), 0);
    cursor = Math.min(view.end - 1, view.start + span() * share(e));
    repaint();
  });
  area.addEventListener("pointerup", () => { drag = null; });
  area.addEventListener("pointerleave", () => { cursor = null; repaint(); });
  area.addEventListener("dblclick", (e) => { if (isCanvas(e)) look(view.start + span() * share(e), span() / 6); });
  area.addEventListener("wheel", (e) => {
    if (!isCanvas(e)) return;
    if (e.ctrlKey || e.metaKey) {
      e.preventDefault();
      look(view.start + span() * share(e), span() * Math.exp(e.deltaY * 0.0025), share(e));
    } else if (span() < full && Math.abs(e.deltaX) > Math.abs(e.deltaY)) {
      e.preventDefault();
      look(view.start + (e.deltaX / e.target.clientWidth) * span(), span(), 0);
    }
  }, { passive: false });

  lay();
  const sizes = new ResizeObserver(() => { const w = area.querySelector("canvas")?.clientWidth ?? 0; if (w !== width) { width = w; read(); } repaint(); });
  sizes.observe(host);
  return () => { sizes.disconnect(); asking?.abort(); clearTimeout(timer); cancelAnimationFrame(frame); };
}

let shut = null;
window.closeSignals = () => { shut?.(); shut = null; };
window.openSignals = (host, detail, isSample) => { window.closeSignals(); shut = open(host, detail, isSample); };
})();
