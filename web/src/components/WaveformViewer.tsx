import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Activity, ChevronLeft, ChevronRight, RotateCcw } from "lucide-react";
import { fetchSessionDetail, fetchWaveforms, formatHours, formatNum } from "../api";
import type {
  SessionDetailResponse,
  SessionRecord,
  SessionSlice,
  WaveformResponse,
  WaveformTrack,
} from "../types";
import { dateLabel, sourceLabel } from "../therapy";
import "./WaveformViewer.css";

interface WaveformViewerProps {
  sessions: SessionRecord[];
  selectedSessionId: number | null;
  onSelectSession: (id: number) => void;
  demo?: boolean;
}

interface WindowRange {
  start: number;
  end: number;
}

interface Marker extends WindowRange {
  id: number;
  type: string;
  ahi: boolean;
  count: number;
  duration: number | null;
}

interface Series {
  name: string;
  color: string;
  track?: WaveformTrack;
}

const MINUTE = 60_000;
const LEFT = 40;
const RIGHT = 12;
const ZOOM_PRESETS = [
  ["10s", 10_000], ["15s", 15_000], ["1m", MINUTE], ["5m", 5 * MINUTE],
  ["15m", 15 * MINUTE], ["30m", 30 * MINUTE], ["2h", 120 * MINUTE],
] as const;
const EVENTS = new Map([
  ["OA", { name: "Obstructive apnea", color: "#b53952" }],
  ["CA", { name: "Central apnea", color: "#4754be" }],
  ["OH", { name: "Obstructive hypopnea", color: "#a65b09" }],
  ["CH", { name: "Central hypopnea", color: "#087a78" }],
  ["SNORE", { name: "Snore", color: "#7143aa" }],
  ["FL", { name: "Flow limitation", color: "#117254" }],
  ["RERA", { name: "Respiratory effort-related arousal", color: "#12658c" }],
]);

function eventInfo(type: string) {
  return EVENTS.get(type) ?? { name: type, color: "#53627b" };
}

function clock(ms: number, seconds = false): string {
  // Both importers store the wall clock in the local timezone of the importing computer.
  const d = new Date(ms);
  const parts = [d.getHours(), d.getMinutes()];
  if (seconds) parts.push(d.getSeconds());
  return parts.map((p) => String(p).padStart(2, "0")).join(":");
}

function minuteStart(ms: number, start: number) {
  return start + Math.floor((ms - start) / MINUTE) * MINUTE;
}

function sessionMarkers({ events, session }: SessionDetailResponse): Marker[] {
  const ble = session.source_type === "ble";
  const grouped = new Map<string, Marker>();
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

function sampleAt(track: WaveformTrack | undefined, ms: number) {
  if (!track || track.mode === "empty") return null;
  const offset = (ms - track.start_ms) / track.step_ms;
  if (offset < 0 || offset >= track.count) return null;
  // Envelopes and BLE minutes describe intervals. Never advance to the next interval early.
  if (track.mode === "envelope") return track.avg[Math.floor(offset)] ?? null;
  const idx = track.step_ms >= MINUTE ? Math.floor(offset) : Math.min(Math.round(offset), track.count - 1);
  return track.values[idx] ?? null;
}

function resolution(track: WaveformTrack | undefined) {
  if (!track || track.mode === "empty") return "No samples";
  if (track.mode === "envelope") return `${track.step_ms / 1000}s min / max / mean`;
  return track.step_ms === MINUTE ? "1 min" : `${track.sample_rate_hz} Hz`;
}

function clamp(value: number, min: number, max: number) {
  return Math.min(max, Math.max(min, value));
}

function visibleIndices(track: Exclude<WaveformTrack, { mode: "empty" }>, view: WindowRange) {
  return [
    Math.max(0, Math.floor((view.start - track.start_ms) / track.step_ms)),
    Math.min(track.count - 1, Math.ceil((view.end - track.start_ms) / track.step_ms)),
  ];
}

function scaleFor(series: Series[], view: WindowRange, kind: string) {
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

function contextFor(canvas: HTMLCanvasElement) {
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
  ctx: CanvasRenderingContext2D,
  { track, color }: Series,
  view: WindowRange,
  x: (ms: number) => number,
  y: (value: number) => number,
) {
  if (!track || track.mode === "empty") return;
  const [first, last] = visibleIndices(track, view);
  const step = x(track.start_ms + track.step_ms) - x(track.start_ms);
  ctx.fillStyle = ctx.strokeStyle = color;
  ctx.lineWidth = 1.65;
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

interface Plot {
  kind: "flow" | "pressure" | "leak";
  title: string;
  unit: string;
  series: Series[];
}

interface Overlay {
  markers: Marker[];
  selected: number | null;
  gaps: SessionSlice[];
  ble: boolean;
}

function paintOverlay(
  ctx: CanvasRenderingContext2D, overlay: Overlay, view: WindowRange, x: (ms: number) => number,
  top: number, bottom: number, labels: boolean,
) {
  const { gaps, markers, selected, ble } = overlay;
  const left = x(view.start);
  const right = x(view.end);
  ctx.save();
  ctx.beginPath();
  ctx.rect(left, 0, right - left, bottom);
  ctx.clip();
  ctx.fillStyle = "#627d7528";
  for (const gap of gaps) {
    ctx.fillRect(x(gap.start_ms), top, x(gap.end_ms) - x(gap.start_ms), bottom - top);
  }
  let badgeRight = -Infinity;
  const current = selected == null ? undefined : markers.find((m) => m.id === selected);
  ctx.font = "600 11px system-ui, sans-serif";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  for (const event of markers) {
    const active = event.id === selected;
    if (!event.ahi && !active) continue;
    if (event.end < view.start || event.start > view.end || (ble && (event.end === view.start || event.start === view.end))) continue;
    const { color } = eventInfo(event.type);
    const x1 = x(event.start);
    const x2 = x(event.end);
    ctx.strokeStyle = ctx.fillStyle = color;
    if (x2 > x1) {
      ctx.globalAlpha = active ? 0.21 : 0.10;
      ctx.fillRect(x1, top, x2 - x1, bottom - top);
      ctx.globalAlpha = 1;
    }
    ctx.lineWidth = active ? 2.5 : 1.4;
    ctx.setLineDash(!ble && !event.duration ? [3, 3] : []);
    ctx.beginPath();
    ctx.moveTo(x1, top);
    ctx.lineTo(x1, bottom);
    ctx.stroke();
    if (!labels && !(active && top > 16)) continue;
    const label = event.count > 1 ? `${event.type} ×${event.count}` : event.type;
    const width = ctx.measureText(label).width + 10;
    const bx = clamp(x1 - width / 2, left, right - width);
    if (bx < badgeRight + 3) continue;
    if (!active && current && current.start >= view.start && current.start < view.end
      && Math.abs(x(current.start) - (bx + width / 2)) < width / 2 + 32) continue;
    ctx.beginPath();
    ctx.roundRect(bx, 1, width, 16, 4);
    ctx.fill();
    ctx.fillStyle = "#fff";
    ctx.fillText(label, bx + width / 2, 9);
    badgeRight = bx + width;
  }
  ctx.restore();
}

function paintTrack(
  canvas: HTMLCanvasElement, plot: Plot, overlay: Overlay, view: WindowRange, cursor: number | null, labels: boolean,
) {
  const surface = contextFor(canvas);
  if (!surface) return;
  const { ctx, width, height } = surface;
  const top = 23;
  const bottom = height - 23;
  const right = width - RIGHT;
  const span = view.end - view.start;
  const x = (ms: number) => LEFT + ((ms - view.start) / span) * (right - LEFT);
  const scale = scaleFor(plot.series, view, plot.kind);
  ctx.font = "11px ui-monospace, monospace";
  ctx.fillStyle = "#536e70";
  const seconds = !overlay.ble && span < 10 * MINUTE;
  const maxTicks = overlay.ble ? clamp(Math.floor(span / MINUTE), 1, 7) : 7;
  const count = clamp(Math.floor((right - LEFT) / (seconds ? 105 : 76)), 1, maxTicks);
  for (let i = 0; i <= count; i++) {
    const t = view.start + (span * i) / count;
    ctx.fillStyle = "#e6eeea";
    ctx.fillRect(Math.round(x(t)), top, 1, bottom - top);
    ctx.fillStyle = "#536e70";
    ctx.textAlign = i === 0 ? "left" : i === count ? "right" : "center";
    ctx.fillText(clock(t, seconds), x(t), bottom + 16);
  }

  if (scale) {
    const { min, max, step } = scale;
    const y = (v: number) => bottom - ((v - min) / (max - min)) * (bottom - top);
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    for (let v = min; v < max + step / 2; v += step) {
      ctx.fillStyle = Math.abs(v) < 0.001 ? "#b2c7c1" : "#dfe9e5";
      ctx.fillRect(LEFT, Math.round(y(v)), right - LEFT, 1);
      ctx.fillStyle = "#536e70";
      ctx.fillText(String(Number(v.toFixed(2))), LEFT - 7, y(v));
    }
    ctx.save();
    ctx.beginPath();
    ctx.rect(LEFT, top - 1, right - LEFT, bottom - top + 2);
    ctx.clip();
    for (const series of plot.series) plotSeries(ctx, series, view, x, y);
    ctx.restore();

    if (cursor != null) {
      ctx.fillStyle = "#113e3f99";
      ctx.fillRect(x(cursor), top, 1, bottom - top);
      for (const { track, color } of plot.series) {
        const value = sampleAt(track, cursor);
        if (value == null) continue;
        ctx.fillStyle = color;
        ctx.strokeStyle = "white";
        ctx.lineWidth = 1.25;
        ctx.beginPath();
        ctx.arc(x(cursor), y(value), 3.75, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
      }
    }
  }
  paintOverlay(ctx, overlay, view, x, top, bottom, labels);
  if (!scale && plot.series.some((s) => s.track)) {
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillStyle = "#536e70";
    ctx.fillText("No samples in this interval", width / 2, height / 2, width - 18);
  }
}

function paintTimeline(canvas: HTMLCanvasElement, overlay: Overlay, bounds: WindowRange, view: WindowRange) {
  const surface = contextFor(canvas);
  if (!surface) return;
  const { ctx, width, height } = surface;
  const x = (ms: number) => ((ms - bounds.start) / (bounds.end - bounds.start)) * width;
  paintOverlay(ctx, overlay, bounds, x, 6, height - 6, false);
  const boxWidth = Math.max(6, x(view.end) - x(view.start));
  const left = clamp((x(view.start) + x(view.end) - boxWidth) / 2, 0, width - boxWidth);
  ctx.fillStyle = "#0a756b1a";
  ctx.fillRect(left, 0, boxWidth, height);
  ctx.strokeStyle = "#076c75";
  ctx.lineWidth = 1.5;
  ctx.strokeRect(left + 1, 1, boxWidth - 2, height - 2);
}

function createPlots(channels: string[], data: WaveformResponse | null, ble: boolean, totalLeak: boolean) {
  const plots: Plot[] = [];
  const series = (name: string, key: string, color: string): Series => ({ name, color, track: data?.tracks[key] });
  if (!ble && channels.includes("flow")) {
    plots.push({ kind: "flow", title: "Airflow", unit: "L/min", series: [series("Flow", "flow", "#076c75")] });
  }
  const pressure: Series[] = [];
  if (!ble && channels.includes("mask_pressure")) pressure.push(series("Mask", "mask_pressure", "#234667"));
  if (channels.includes("therapy_pressure")) {
    pressure.push(series(ble ? "Pressure" : "Smoothed", "therapy_pressure", "#0d7766"));
  } else if (ble && channels.includes("mask_pressure")) {
    pressure.push(series("Pressure", "mask_pressure", "#0d7766"));
  }
  if (pressure.length) plots.push({ kind: "pressure", title: "Pressure", unit: "cmH₂O", series: pressure });
  const leakChannel = totalLeak ? "leak_total" : "leak_unintentional";
  if (channels.includes(leakChannel)) {
    plots.push({
      kind: "leak", title: totalLeak ? "Total leak" : "Unintentional leak", unit: "L/min",
      series: [series("Leak", leakChannel, "#a44b19")],
    });
  }
  return plots;
}

function useSamples(id: number, start: number, end: number, width: number, demo: boolean, ble: boolean) {
  const [data, setData] = useState<WaveformResponse | null>(null);
  const [error, setError] = useState(false);
  const [busy, setBusy] = useState(true);
  const [retry, setRetry] = useState(0);
  const points = ble ? 12000 : clamp(width * 2, 1600, 12000);

  useEffect(() => {
    const controller = new AbortController();
    setBusy(true);
    setError(false);
    const timer = window.setTimeout(async () => {
      try {
        const next = await fetchWaveforms(id, start, end, points, controller.signal, demo);
        if (next.session_id !== id) throw new Error("Session changed");
        if (!controller.signal.aborted) setData(next);
      } catch {
        if (!controller.signal.aborted) {
          setData(null);
          setError(true);
        }
      } finally {
        if (!controller.signal.aborted) setBusy(false);
      }
    }, 60);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [demo, id, start, end, points, retry]);

  return { data, busy, error, retry: () => setRetry((n) => n + 1) };
}

interface EventListProps {
  markers: Marker[];
  selected: number | null;
  ble: boolean;
  start: number;
  onJump: (marker: Marker) => void;
  hasAhi: boolean;
}

const EventList = memo(function EventList({ markers, selected, ble, start, onJump, hasAhi }: EventListProps) {
  const [filter, setFilter] = useState(markers.some((m) => m.ahi) ? "AHI" : "Other");
  const groups = useMemo(() => {
    const counts = new Map([["AHI", 0], ["OA", 0], ["CA", 0], ["OH", 0], ["CH", 0], ["Other", 0]]);
    for (const event of markers) {
      const group = event.ahi ? "AHI" : "Other";
      counts.set(group, (counts.get(group) ?? 0) + event.count);
      if (event.ahi && counts.has(event.type)) counts.set(event.type, (counts.get(event.type) ?? 0) + event.count);
    }
    return counts;
  }, [markers]);
  const filtered = markers.filter((m) =>
    filter === "AHI" ? m.ahi : filter === "Other" ? !m.ahi : m.type === filter,
  );
  const current = markers.find((m) => m.id === selected);
  const title = ble ? "Event minutes" : "Events";
  return (
    <aside className="wf-panel wf-events" aria-label="Respiratory events">
      <h2>{title}</h2>
      <p>{ble ? "Select a minute to inspect its readings. Exact event times and durations are unavailable." :
        "Select an event to center the charts on it."}</p>
      {!hasAhi && <p>AHI is unavailable for this recording.</p>}
      {markers.length ? (
        <>
          <div className="wf-filters" role="group" aria-label="Filter events">
            {[...groups].map(([group, count]) => (
              <button
                key={group} type="button" aria-pressed={group === filter}
                disabled={!count && group !== filter}
                title={EVENTS.get(group)?.name ?? (group === "AHI" ? "Events counted in AHI" : "Other markers")}
                onClick={() => setFilter(group)}
              >
                {group === "AHI" ? "AHI events" : group} <span>{count}</span>
              </button>
            ))}
          </div>
          {current && (
            <div className="wf-selected" role="status">
              <strong>{eventInfo(current.type).name}</strong>
              {ble
                ? <span>Minute {1 + Math.floor((current.start - start) / MINUTE)} · {current.ahi ? `${current.count} recorded` : "Detected"}</span>
                : current.duration != null
                  ? <span>{clock(current.start, true)} – {clock(current.end, true)} · {current.duration.toFixed(1)} s</span>
                  : <span>Marker at {clock(current.end, true)} · Duration unavailable</span>}
            </div>
          )}
          <div className="wf-event-list" key={filter}>
            {!filtered.length && <p>No events in this group.</p>}
            {filtered.map((event) => {
              const { color, name } = eventInfo(event.type);
              const minute = 1 + Math.floor((event.start - start) / MINUTE);
              const label = ble
                ? (event.ahi ? `×${event.count}` : "Detected")
                : event.duration != null ? `${event.duration.toFixed(1)} s` : "Marker";
              return (
                <button
                  type="button" key={event.id} aria-current={event.id === selected}
                  onClick={() => onJump(event)}
                >
                  <span className="wf-event-type" style={{ color }} title={name}>
                    <span aria-hidden="true">{event.type}</span>
                    <span className="wf-sr">{name}</span>
                  </span>
                  <span>{clock(event.start, !ble)}{ble && <small> · Min {minute}</small>}</span>
                  <small>{label}</small>
                </button>
              );
            })}
          </div>
        </>
      ) : <p>No markers recorded for this session.</p>}
    </aside>
  );
});

function SessionPlots({ detail, demo }: { detail: SessionDetailResponse; demo: boolean }) {
  const { session, available_channels: channels } = detail;
  const ble = session.source_type === "ble";
  const bounds = useMemo(() => ({ start: session.start_time_ms, end: session.end_time_ms }), [session]);
  const full = bounds.end - bounds.start;
  const minimum = Math.min(full, ble ? 5 * MINUTE : 10_000);
  const [view, setView] = useState(bounds);
  const span = view.end - view.start;
  const [cursor, setCursor] = useState<number | null>(null);
  const [selected, setSelected] = useState<number | null>(null);
  const [width, setWidth] = useState(0);
  const [totalLeak, setTotalLeak] = useState(!channels.includes("leak_unintentional"));
  const viewer = useRef<HTMLDivElement>(null);
  const timeline = useRef<HTMLCanvasElement>(null);
  const tracks = useRef<HTMLDivElement>(null);
  const drag = useRef<{ startX: number; view: WindowRange } | null>(null);
  const markers = useMemo(() => sessionMarkers(detail), [detail]);
  const gaps = useMemo(() => detail.slices.filter((slice) => slice.status !== 1), [detail]);
  const overlay = useMemo(() => ({ markers, gaps, ble, selected }), [markers, gaps, ble, selected]);

  // One minute per sample fits an entire Bluetooth session. SD zoom levels need fresh envelopes.
  const pad = span * 0.3;
  const samples = useSamples(
    session.id, ble ? bounds.start : Math.max(bounds.start, Math.floor(view.start - pad)),
    ble ? bounds.end : Math.min(bounds.end, Math.ceil(view.end + pad)), width, demo, ble,
  );
  const data = samples.data && samples.data.start_ms <= view.start && samples.data.end_ms >= view.end
    ? samples.data : null;
  const plots = useMemo(() => createPlots(channels, data, ble, totalLeak), [channels, data, ble, totalLeak]);

  const setWindow = useCallback((center: number, duration: number, anchor = 0.5) => {
    const length = clamp(Math.round(duration), minimum, full);
    const start = clamp(Math.round(center - length * anchor), bounds.start, bounds.end - length);
    setCursor(null);
    setView((old) => old.start === start && old.end === start + length ? old : { start, end: start + length });
  }, [bounds, full, minimum]);

  const jump = useCallback((event: Marker) => {
    setSelected(event.id);
    const duration = ble ? 15 * MINUTE : Math.max(MINUTE, event.end - event.start + 20_000);
    setWindow((event.start + event.end) / 2, duration);
    const element = viewer.current;
    if (element && element.getBoundingClientRect().top < -120) element.scrollIntoView({ block: "start" });
  }, [ble, setWindow]);

  useLayoutEffect(() => {
    const panel = viewer.current;
    if (!panel) return;
    const observer = new ResizeObserver(() => setWidth(panel.clientWidth));
    observer.observe(panel);
    return () => observer.disconnect();
  }, []);

  useLayoutEffect(() => {
    const canvases = tracks.current?.querySelectorAll("canvas");
    if (!canvases || !width) return;
    const frame = requestAnimationFrame(() => {
      if (timeline.current) paintTimeline(timeline.current, overlay, bounds, view);
      plots.forEach((plot, i) => {
        if (canvases[i]) paintTrack(canvases[i], plot, overlay, view, cursor, i === 0);
      });
    });
    return () => cancelAnimationFrame(frame);
  }, [bounds, view, plots, overlay, cursor, width]);

  useEffect(() => {
    const area = tracks.current;
    if (!area) return;
    function wheel(event: WheelEvent) {
      if (!(event.target instanceof HTMLCanvasElement)) return;
      const rect = event.target.getBoundingClientRect();
      const plotWidth = Math.max(1, rect.width - LEFT - RIGHT);
      if (event.ctrlKey || event.metaKey) {
        event.preventDefault();
        const ratio = clamp((event.clientX - rect.left - LEFT) / plotWidth, 0, 1);
        setWindow(view.start + span * ratio, span * Math.exp(event.deltaY * 0.0025), ratio);
      } else if (span < full && Math.abs(event.deltaX) > Math.abs(event.deltaY)) {
        event.preventDefault();
        setWindow(view.start + (event.deltaX / plotWidth) * span, span, 0);
      }
    }
    area.addEventListener("wheel", wheel, { passive: false });
    return () => area.removeEventListener("wheel", wheel);
  }, [setWindow, view, span, full]);

  const mid = (view.start + view.end) / 2;
  const timeRange = `${clock(view.start, !ble)} – ${clock(view.end, !ble)}`;
  const selectedMarker = markers.find((m) => m.id === selected);
  const eventTime = selectedMarker ? (selectedMarker.start + selectedMarker.end) / 2 : null;
  const selectedVisible = eventTime != null && eventTime >= view.start && eventTime < view.end;
  const readAt = cursor ?? (selectedVisible ? eventTime : mid);
  const canSwitchLeak = channels.includes("leak_total") && channels.includes("leak_unintentional");
  const fullView = span === full;

  function scrub(event: React.PointerEvent<HTMLCanvasElement>) {
    const rect = event.currentTarget.getBoundingClientRect();
    const relative = clamp((event.clientX - rect.left) / rect.width, 0, 1);
    setWindow(bounds.start + relative * full, fullView ? Math.min(full, 30 * MINUTE) : span);
  }

  function onTrackMove(event: React.PointerEvent<HTMLCanvasElement>) {
    const rect = event.currentTarget.getBoundingClientRect();
    const plotWidth = Math.max(1, rect.width - LEFT - RIGHT);
    if (drag.current && event.currentTarget.hasPointerCapture(event.pointerId)) {
      const { startX, view: original } = drag.current;
      const shift = ((startX - event.clientX) / plotWidth) * span;
      if (Math.abs(event.clientX - startX) >= 3 && !fullView) {
        setWindow(original.start + shift, span, 0);
        return;
      }
    }
    const ratio = clamp((event.clientX - rect.left - LEFT) / plotWidth, 0, 1);
    setCursor(Math.min(view.end - 1, view.start + span * ratio));
  }

  function moveTimeline(e: React.KeyboardEvent<HTMLCanvasElement>) {
    const duration = fullView ? Math.min(full, 30 * MINUTE) : span;
    switch (e.key) {
      case "ArrowLeft":
      case "ArrowDown": setWindow(mid - duration / 2, duration); break;
      case "ArrowRight":
      case "ArrowUp": setWindow(mid + duration / 2, duration); break;
      case "Home": setWindow(bounds.start, duration); break;
      case "End": setWindow(bounds.end, duration); break;
      case "+":
      case "=": setWindow(mid, span / 2); break;
      case "-": setWindow(mid, span * 2); break;
      case "Escape": setWindow(mid, full); break;
      default: return;
    }
    e.preventDefault();
  }

  return (
    <div className="wf-grid">
      <div className="wf-panel wf-main" ref={viewer}>
        <div className="wf-controls">
          <div className="wf-zoom" role="group" aria-label="Waveform zoom presets">
            <button type="button" aria-pressed={fullView} onClick={() => setWindow(mid, full)}>Full session</button>
            {ZOOM_PRESETS.filter(([, ms]) => ms >= minimum && ms < full).map(([label, ms]) => (
              <button type="button" key={label} aria-pressed={span === ms} onClick={() => setWindow(mid, ms)}>
                {label}
              </button>
            ))}
          </div>
          <div className="wf-pan">
            <button type="button" title="Pan earlier" aria-label="Pan earlier" disabled={view.start === bounds.start}
              onClick={() => setWindow(mid - span / 2, span)}><ChevronLeft /></button>
            <button type="button" title="Pan later" aria-label="Pan later" disabled={view.end === bounds.end}
              onClick={() => setWindow(mid + span / 2, span)}><ChevronRight /></button>
            <button type="button" title="Reset zoom" aria-label="Reset zoom" disabled={fullView}
              onClick={() => setWindow(mid, full)}><RotateCcw /></button>
          </div>
        </div>

        <div className="wf-range">
          <strong>{sourceLabel(session.source_type)} · {timeRange}</strong>
          {ble ? <span>One reading per minute. Airflow requires an SD card.</span> :
            <span>Drag to pan <span className="wf-desktop-hint">· Ctrl + scroll to zoom · Double-click to reset</span></span>}
        </div>
        <canvas
          ref={timeline} className="wf-timeline" role="slider" tabIndex={0}
          aria-label="Session timeline" aria-valuetext={timeRange}
          aria-valuemin={0} aria-valuemax={Math.ceil(full / 1000)} aria-valuenow={Math.round((mid - bounds.start) / 1000)}
          aria-describedby="wf-timeline-keys" onKeyDown={moveTimeline}
          onPointerDown={(e) => {
            e.currentTarget.setPointerCapture(e.pointerId);
            scrub(e);
          }}
          onPointerMove={(e) => { if (e.currentTarget.hasPointerCapture(e.pointerId)) scrub(e); }}
        />
        <span className="wf-sr" id="wf-timeline-keys">Use arrows to pan, plus and minus to zoom, Home or End to jump and Escape to reset.</span>
        <div className="wf-range wf-overview-range">
          <span>{clock(bounds.start)}</span>
          <span>{gaps.length > 0 && "Gray marks gaps · "}Select a time to zoom or move</span>
          <span>{clock(bounds.end)}</span>
        </div>

        <div className="wf-readout">
          <strong>{ble ? `Minute ${1 + Math.floor((readAt - bounds.start) / MINUTE)}` : cursor != null ? "Cursor" : selectedVisible ? "Event" : "Center"} · {clock(ble ? minuteStart(readAt, bounds.start) : readAt, !ble)}</strong>
          {samples.busy && <span role="status">Loading readings…</span>}
          {selectedMarker && (
            <button type="button" onClick={() => jump(selectedMarker)}>
              {selectedVisible && cursor == null ? eventInfo(selectedMarker.type).name : `Return to ${selectedMarker.type}`}
            </button>
          )}
        </div>
        {samples.error && (
          <div role="alert" className="wf-message">Unable to load these readings.
            <button type="button" onClick={samples.retry}>Retry</button>
          </div>
        )}
        <div ref={tracks} className="wf-tracks" aria-busy={samples.busy}>
          {plots.length === 0 && <p>No signal channels are available for this recording.</p>}
          {plots.map((plot) => (
            <div key={plot.kind}>
              <div className="wf-track-head">
                <div>
                  <strong>{plot.title}</strong>
                  <span>{data && resolution(plot.series[0].track)}</span>
                  {plot.kind === "leak" && canSwitchLeak && (
                    <button type="button" onClick={() => setTotalLeak(!totalLeak)}>
                      {totalLeak ? "Show unintentional" : "Show total"}
                    </button>
                  )}
                </div>
                <div className="wf-values">
                  {plot.series.map((s) => (
                    <span key={s.name} className="wf-series" style={{ color: s.color }}>
                      {plot.kind === "pressure" && !ble && `${s.name} `}
                      {s.track?.mode === "envelope" && "Avg "}
                      {formatNum(sampleAt(s.track, readAt))}
                    </span>
                  ))}
                  <span>{plot.unit}</span>
                </div>
              </div>
              <canvas
                className={plot.kind === "flow" ? "wf-flow" : ""} role="img"
                aria-label={`${plot.title} in ${plot.unit}, ${timeRange}. ${resolution(plot.series[0].track)}`}
                onPointerDown={(e) => {
                  drag.current = { startX: e.clientX, view };
                  e.currentTarget.setPointerCapture(e.pointerId);
                  onTrackMove(e);
                }}
                onPointerMove={onTrackMove}
                onPointerLeave={(e) => { if (e.pointerType === "mouse") setCursor(null); }}
                onPointerCancel={() => { drag.current = null; setCursor(null); }}
                onLostPointerCapture={() => { drag.current = null; }}
                onDoubleClick={() => setWindow(mid, full)}
              />
            </div>
          ))}
        </div>

        {!ble && (session.resp_rate_median != null || session.tidal_volume_median != null || session.minute_vent_median != null) && (
          <div className="wf-ventilation">
            <strong>Session medians</strong>
            <span>Respiratory rate {formatNum(session.resp_rate_median)} breaths/min</span>
            <span>Tidal volume {formatNum(session.tidal_volume_median, 0)} mL</span>
            <span>Minute ventilation {formatNum(session.minute_vent_median)} L/min</span>
          </div>
        )}
      </div>
      <EventList markers={markers} selected={selected} start={bounds.start} hasAhi={session.has_ahi !== false} ble={ble} onJump={jump} />
    </div>
  );
}

function SessionContent({ id, demo }: { id: number; demo: boolean }) {
  const [detail, setDetail] = useState<SessionDetailResponse | null>(null);
  const [failed, setFailed] = useState(false);
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    let current = true;
    setFailed(false);
    fetchSessionDetail(id, demo).then((response) => {
      if (!current) return;
      if (response.session.id !== id || response.session.end_time_ms <= response.session.start_time_ms) {
        setFailed(true);
        return;
      }
      setDetail(response);
    }).catch(() => { if (current) setFailed(true); });
    return () => { current = false; };
  }, [id, demo, retry]);

  if (failed) {
    return <div role="alert" className="wf-panel wf-message">
      Unable to open this session.
      <button type="button" onClick={() => setRetry((n) => n + 1)}>Retry</button>
    </div>;
  }
  if (!detail) return <div role="status" className="wf-panel wf-message">Loading session…</div>;
  return <SessionPlots detail={detail} demo={demo} />;
}

export function WaveformViewer({ sessions, selectedSessionId, onSelectSession, demo = false }: WaveformViewerProps) {
  const available = useMemo(() => sessions.filter((s) => s.has_waveforms === 1), [sessions]);
  const index = Math.max(0, available.findIndex((s) => s.id === selectedSessionId));
  const session = available[index];

  if (!session) {
    return <div className="wf-panel wf-empty">
      <Activity aria-hidden="true" />
      <h2>No waveforms in this period</h2>
      <p>Choose another period, sync Bluetooth for minute readings or import an SD card for airflow.</p>
    </div>;
  }

  return (
    <div className="wf">
      <div className="wf-panel wf-picker">
        <div className="wf-navigation">
          <button type="button" disabled={index >= available.length - 1} aria-label="Older session"
            onClick={() => onSelectSession(available[index + 1].id)}><ChevronLeft /></button>
          <select aria-label="Select therapy session by night and start time" value={session.id} onChange={(e) => onSelectSession(Number(e.target.value))}>
            {available.map((s) => (
              <option key={s.id} value={s.id}>
                {dateLabel(s.sleep_date, { month: "short", day: "numeric", year: "numeric" })} · {clock(s.start_time_ms)}
              </option>
            ))}
          </select>
          <button type="button" disabled={index === 0} aria-label="Newer session"
            onClick={() => onSelectSession(available[index - 1].id)}><ChevronRight /></button>
        </div>
        <dl>
          <div><dt>Usage</dt><dd>{formatHours(session.usage_seconds / 3600)}</dd></div>
          <div><dt>Total AHI</dt><dd>{session.has_ahi === false ? "—" : `${formatNum(session.ahi, 2)} /h`}</dd></div>
          <div><dt>Pressure P95</dt><dd>{formatNum(session.pressure_p95)} cmH₂O</dd></div>
          <div><dt>Unintentional leak P95</dt><dd>{formatNum(session.leak_unintentional_p95)} L/min</dd></div>
        </dl>
      </div>
      <SessionContent key={`${demo}-${session.id}`} id={session.id} demo={demo} />
    </div>
  );
}
