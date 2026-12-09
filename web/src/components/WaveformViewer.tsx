import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Activity, ChevronLeft, ChevronRight, RotateCcw } from "lucide-react";
import { fetchSessionDetail, fetchWaveforms, formatHours, formatNum } from "../api";
import type {
  RespiratoryEvent,
  SessionDetailResponse,
  SessionRecord,
  WaveformResponse,
  WaveformTrack,
} from "../types";

interface WaveformViewerProps {
  sessions: SessionRecord[];
  selectedSessionId: number | null;
  onSelectSession: (id: number) => void;
}

type EventFilter = "ALL" | "OA" | "CA" | "OH" | "CH" | "OTHER";

interface EventMeta {
  name: string;
  color: string;
  tagClass: string;
}

const EVENT_META: Record<string, EventMeta> = {
  OA: { name: "Obstructive Apnea", color: "#dc2626", tagClass: "ev-OA" },
  OH: { name: "Obstructive Hypopnea", color: "#d97706", tagClass: "ev-OH" },
  CA: { name: "Central Apnea", color: "#0071e3", tagClass: "ev-CA" },
  CH: { name: "Central Hypopnea", color: "#0d9488", tagClass: "ev-CH" },
  RERA: { name: "RERA", color: "#0f766e", tagClass: "ev-RERA" },
  FL: { name: "Flow Limitation", color: "#059669", tagClass: "ev-FL" },
  SNORE: { name: "Snore", color: "#7c3aed", tagClass: "ev-SNORE" },
};

const ZOOM_PRESETS = [
  { id: "10s", label: "10s", ms: 10_000 },
  { id: "15s", label: "15s", ms: 15_000 },
  { id: "1m", label: "1m", ms: 60_000 },
  { id: "5m", label: "5m", ms: 5 * 60_000 },
  { id: "30m", label: "30m", ms: 30 * 60_000 },
  { id: "2h", label: "2h", ms: 2 * 3600_000 },
  { id: "full", label: "Full Session", ms: 0 },
] as const;

const TRACK_PAD = { top: 20, right: 16, bottom: 24, left: 48 };

function fmtClock(ms: number, includeSeconds: boolean): string {
  const d = new Date(ms);
  const hh = String(d.getHours()).padStart(2, "0");
  const mm = String(d.getMinutes()).padStart(2, "0");
  if (!includeSeconds) return `${hh}:${mm}`;
  const ss = String(d.getSeconds()).padStart(2, "0");
  return `${hh}:${mm}:${ss}`;
}

function fmtOffset(offsetMs: number): string {
  const totalSec = Math.max(0, Math.round(offsetMs / 1000));
  const h = Math.floor(totalSec / 3600);
  const m = Math.floor((totalSec % 3600) / 60);
  const s = totalSec % 60;
  return `+${h}h ${String(m).padStart(2, "0")}m ${String(s).padStart(2, "0")}s`;
}

function ahiPillClass(ahi: number): string {
  if (ahi < 5) return "pill-ok";
  if (ahi < 15) return "pill-warn";
  return "pill-bad";
}

function sampleTrackAt(track: WaveformTrack | undefined, timeMs: number): number | null {
  if (!track || track.mode === "empty" || track.count === 0) return null;
  const idx = Math.round((timeMs - track.start_ms) / track.step_ms);
  if (idx < 0 || idx >= track.count) return null;
  if (track.mode === "raw") return track.values[idx] ?? null;
  return track.avg[idx] ?? null;
}

function computeTrackBounds(
  track: WaveformTrack | undefined,
  vStart: number,
  vEnd: number,
): { min: number; max: number } | null {
  if (!track || track.mode === "empty" || track.count === 0) return null;
  let mn = Infinity;
  let mx = -Infinity;
  const i0 = Math.max(0, Math.floor((vStart - track.start_ms) / track.step_ms) - 1);
  const i1 = Math.min(track.count - 1, Math.ceil((vEnd - track.start_ms) / track.step_ms) + 1);
  if (track.mode === "raw") {
    for (let i = i0; i <= i1; i++) {
      const v = track.values[i];
      if (v != null && Number.isFinite(v)) {
        if (v < mn) mn = v;
        if (v > mx) mx = v;
      }
    }
  } else {
    for (let i = i0; i <= i1; i++) {
      const lo = track.min[i];
      const hi = track.max[i];
      if (lo != null && Number.isFinite(lo) && lo < mn) mn = lo;
      if (hi != null && Number.isFinite(hi) && hi > mx) mx = hi;
    }
  }
  if (!Number.isFinite(mn) || !Number.isFinite(mx)) return null;
  return { min: mn, max: mx };
}

function niceAxisTicks(yMin: number, yMax: number, count = 5): number[] {
  const span = Math.max(0.5, yMax - yMin);
  const rough = span / Math.max(1, count - 1);
  const mag = Math.pow(10, Math.floor(Math.log10(rough)));
  const norm = rough / mag;
  const step = norm <= 1.2 ? mag : norm <= 2.5 ? 2 * mag : norm <= 5 ? 5 * mag : 10 * mag;
  const start = Math.ceil(yMin / step) * step;
  const ticks: number[] = [];
  for (let v = start; v <= yMax + 1e-6; v += step) {
    ticks.push(Number(v.toFixed(1)));
  }
  return ticks;
}

export function WaveformViewer({ sessions, selectedSessionId, onSelectSession }: WaveformViewerProps) {
  const wfSessions = useMemo(() => sessions.filter((s) => s.has_waveforms === 1), [sessions]);
  const activeId = selectedSessionId ?? wfSessions[0]?.id ?? null;
  const activeIdx = useMemo(
    () => wfSessions.findIndex((s) => s.id === activeId),
    [wfSessions, activeId],
  );

  const [detail, setDetail] = useState<SessionDetailResponse | null>(null);
  const [wfData, setWfData] = useState<WaveformResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [eventFilter, setEventFilter] = useState<EventFilter>("ALL");
  const [selectedEventId, setSelectedEventId] = useState<number | null>(null);
  const [viewRange, setViewRange] = useState<[number, number] | null>(null);
  const [hoverMs, setHoverMs] = useState<number | null>(null);
  const [trackWidth, setTrackWidth] = useState(840);

  const tracksWrapRef = useRef<HTMLDivElement | null>(null);
  const minimapRef = useRef<HTMLCanvasElement | null>(null);
  const flowCanvasRef = useRef<HTMLCanvasElement | null>(null);
  const pressCanvasRef = useRef<HTMLCanvasElement | null>(null);
  const leakCanvasRef = useRef<HTMLCanvasElement | null>(null);

  const dragRef = useRef<{ active: boolean; startX: number; origStart: number; origEnd: number }>({
    active: false,
    startX: 0,
    origStart: 0,
    origEnd: 0,
  });
  const minimapDragRef = useRef(false);
  const abortRef = useRef<AbortController | null>(null);
  const fetchTimerRef = useRef<number | null>(null);

  // Keep latest viewRange & detail in refs for non-passive wheel listeners
  const viewRangeRef = useRef<[number, number] | null>(null);
  viewRangeRef.current = viewRange;

  // Observe container width for crisp HiDPI rendering
  useEffect(() => {
    const el = tracksWrapRef.current;
    if (!el) return;
    const ro = new ResizeObserver((entries) => {
      const w = Math.floor(entries[0]?.contentRect.width ?? 840);
      if (w > 220) setTrackWidth(w);
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  // Load session metadata + initial full-night waveform overview
  useEffect(() => {
    if (activeId == null) {
      setDetail(null);
      setWfData(null);
      setViewRange(null);
      setSelectedEventId(null);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setHoverMs(null);
    setEventFilter("ALL");

    fetchSessionDetail(activeId)
      .then((res) => {
        if (cancelled) return;
        setDetail(res);
        const s = res.session.start_time_ms;
        const e = res.session.end_time_ms;
        setViewRange([s, e]);
        const firstAhi = res.events.find((ev) => ev.counts_for_ahi === 1);
        setSelectedEventId(firstAhi?.id ?? res.events[0]?.id ?? null);
        return fetchWaveforms(activeId, s, e, 2200);
      })
      .then((wf) => {
        if (!cancelled && wf) setWfData(wf);
      })
      .catch(() => {
        if (!cancelled) setWfData(null);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [activeId]);

  // Debounced LOD refinement fetch when zooming/panning
  const requestRefinedData = useCallback(
    (sid: number, sMs: number, eMs: number, sessStart: number, sessEnd: number) => {
      if (fetchTimerRef.current != null) window.clearTimeout(fetchTimerRef.current);
      fetchTimerRef.current = window.setTimeout(() => {
        abortRef.current?.abort();
        const ctrl = new AbortController();
        abortRef.current = ctrl;
        const span = eMs - sMs;
        const pad = span * 0.35;
        const fetchS = Math.max(sessStart, sMs - pad);
        const fetchE = Math.min(sessEnd, eMs + pad);
        fetchWaveforms(sid, fetchS, fetchE, Math.max(1600, trackWidth * 2), ctrl.signal)
          .then((res) => setWfData(res))
          .catch((err) => {
            if (err instanceof DOMException && err.name === "AbortError") return;
          });
      }, 70);
    },
    [trackWidth],
  );

  const clampAndSetView = useCallback(
    (nextS: number, nextE: number) => {
      if (!detail || activeId == null) return;
      const sessS = detail.session.start_time_ms;
      const sessE = detail.session.end_time_ms;
      const totalSpan = Math.max(10_000, sessE - sessS);
      const minSpan = 10_000;
      const span = Math.max(minSpan, Math.min(totalSpan, nextE - nextS));
      let s = nextS;
      let e = s + span;
      if (s < sessS) {
        s = sessS;
        e = sessS + span;
      }
      if (e > sessE) {
        e = sessE;
        s = Math.max(sessS, sessE - span);
      }
      setViewRange([s, e]);
      requestRefinedData(activeId, s, e, sessS, sessE);
    },
    [activeId, detail, requestRefinedData],
  );

  // Attach non-passive wheel zoom/pan listeners to all 3 track canvases
  useEffect(() => {
    const canvases = [flowCanvasRef.current, pressCanvasRef.current, leakCanvasRef.current].filter(
      (c): c is HTMLCanvasElement => c != null,
    );
    if (!canvases.length || !detail) return;

    const onWheel = (e: WheelEvent) => {
      const vr = viewRangeRef.current;
      if (!vr) return;
      e.preventDefault();
      const target = e.currentTarget as HTMLCanvasElement;
      const rect = target.getBoundingClientRect();
      const plotW = Math.max(1, rect.width - TRACK_PAD.left - TRACK_PAD.right);
      const relX = Math.max(0, Math.min(1, (e.clientX - rect.left - TRACK_PAD.left) / plotW));
      const [curS, curE] = vr;
      const curSpan = curE - curS;
      const anchorMs = curS + relX * curSpan;

      if (Math.abs(e.deltaX) > Math.abs(e.deltaY) && !e.ctrlKey) {
        const shift = (e.deltaX / plotW) * curSpan * 0.8;
        clampAndSetView(curS + shift, curE + shift);
        return;
      }
      const zoomFactor = Math.exp(e.deltaY * 0.0022);
      const nextSpan = curSpan * zoomFactor;
      const nextS = anchorMs - relX * nextSpan;
      clampAndSetView(nextS, nextS + nextSpan);
    };

    canvases.forEach((c) => c.addEventListener("wheel", onWheel, { passive: false }));
    return () => {
      canvases.forEach((c) => c.removeEventListener("wheel", onWheel));
    };
  }, [detail, clampAndSetView]);

  // Event counts and filtered list
  const eventCounts = useMemo(() => {
    const counts = { ALL: 0, OA: 0, CA: 0, OH: 0, CH: 0, OTHER: 0 };
    if (!detail) return counts;
    for (const ev of detail.events) {
      if (ev.counts_for_ahi === 1) {
        counts.ALL += 1;
        if (ev.event_type === "OA") counts.OA += 1;
        else if (ev.event_type === "CA") counts.CA += 1;
        else if (ev.event_type === "OH") counts.OH += 1;
        else if (ev.event_type === "CH") counts.CH += 1;
      } else {
        counts.OTHER += 1;
      }
    }
    return counts;
  }, [detail]);

  const filteredEvents = useMemo(() => {
    if (!detail) return [];
    return detail.events.filter((ev) => {
      if (eventFilter === "ALL") return ev.counts_for_ahi === 1;
      if (eventFilter === "OTHER") return ev.counts_for_ahi === 0;
      return ev.event_type === eventFilter;
    });
  }, [detail, eventFilter]);

  const selectedEvent = useMemo(
    () => detail?.events.find((e) => e.id === selectedEventId) ?? null,
    [detail, selectedEventId],
  );

  // Render Minimap + 3 Synchronized Track Canvases at 60fps
  useEffect(() => {
    if (!detail || !viewRange) return;
    const rafId = window.requestAnimationFrame(() => {
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const [vStart, vEnd] = viewRange;
      const vSpan = Math.max(1, vEnd - vStart);
      const sessS = detail.session.start_time_ms;
      const sessE = detail.session.end_time_ms;
      const totalSpan = Math.max(1, sessE - sessS);

      // ── 1. Draw Scrubbable Minimap ──
      const mm = minimapRef.current;
      if (mm) {
        const mmW = Math.max(240, Math.floor(mm.parentElement?.clientWidth ?? trackWidth - 24));
        const mmH = 46;
        if (mm.width !== Math.floor(mmW * dpr) || mm.height !== Math.floor(mmH * dpr)) {
          mm.width = Math.floor(mmW * dpr);
          mm.height = Math.floor(mmH * dpr);
        }
        const mctx = mm.getContext("2d");
        if (mctx) {
          mctx.setTransform(dpr, 0, 0, dpr, 0, 0);
          mctx.fillStyle = "#f5f5f7";
          mctx.fillRect(0, 0, mmW, mmH);
          const mxOf = (t: number) => ((t - sessS) / totalSpan) * mmW;

          // Hour gridlines
          mctx.strokeStyle = "#e8e8ed";
          mctx.lineWidth = 1;
          for (let sec = 3600; sec < totalSpan / 1000; sec += 3600) {
            const x = Math.round(mxOf(sessS + sec * 1000)) + 0.5;
            mctx.beginPath();
            mctx.moveTo(x, 0);
            mctx.lineTo(x, mmH);
            mctx.stroke();
          }

          // Blower-off spans
          for (const sl of detail.slices) {
            if (sl.status === 1) continue;
            const x1 = mxOf(sl.start_ms);
            const x2 = mxOf(sl.end_ms);
            mctx.fillStyle = "rgba(29, 29, 31, 0.08)";
            mctx.fillRect(x1, 0, Math.max(2, x2 - x1), mmH);
          }

          // Scored AHI event ticks
          for (const ev of detail.events) {
            if (ev.counts_for_ahi !== 1 && ev.id !== selectedEventId) continue;
            const x = mxOf(ev.start_ms);
            const meta = EVENT_META[ev.event_type] ?? EVENT_META.OA;
            const isSel = ev.id === selectedEventId;
            mctx.fillStyle = meta.color;
            mctx.fillRect(x - (isSel ? 2 : 1), isSel ? 7 : 13, isSel ? 4 : 2, isSel ? mmH - 14 : mmH - 22);
          }

          // Active viewport box
          const vx1 = mxOf(vStart);
          const vx2 = mxOf(vEnd);
          const vw = Math.max(10, vx2 - vx1);
          const drawX = Math.min(mmW - vw, Math.max(0, vx1));
          mctx.fillStyle = "rgba(0, 113, 227, 0.14)";
          mctx.fillRect(drawX, 1, vw, mmH - 2);
          mctx.strokeStyle = "#0071e3";
          mctx.lineWidth = 1.75;
          mctx.strokeRect(drawX + 0.5, 1.5, vw - 1, mmH - 3);
        }
      }

      // ── Helper to draw any track canvas ──
      const drawTrack = (
        canvas: HTMLCanvasElement | null,
        opts: {
          height: number;
          primary: WaveformTrack | undefined;
          secondary?: WaveformTrack | undefined;
          yMin: number;
          yMax: number;
          yTicks: number[];
          zeroLine?: number | null;
          strokeColor: string;
          fillColor: string;
          secondaryStroke?: string;
          fillToZero?: boolean;
          showEventBadges?: boolean;
          thresholdValue?: number | null;
          emptyMessage?: string;
          sessionMedian?: number | null;
        },
      ) => {
        if (!canvas) return;
        const w = Math.max(260, trackWidth);
        const h = opts.height;
        if (canvas.width !== Math.floor(w * dpr) || canvas.height !== Math.floor(h * dpr)) {
          canvas.width = Math.floor(w * dpr);
          canvas.height = Math.floor(h * dpr);
        }
        const ctx = canvas.getContext("2d");
        if (!ctx) return;
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

        const cw = Math.max(1, w - TRACK_PAD.left - TRACK_PAD.right);
        const ch = Math.max(1, h - TRACK_PAD.top - TRACK_PAD.bottom);
        const xOf = (t: number) => TRACK_PAD.left + ((t - vStart) / vSpan) * cw;
        const yOf = (val: number) => {
          const clamped = Math.max(opts.yMin, Math.min(opts.yMax, val));
          return TRACK_PAD.top + ch - ((clamped - opts.yMin) / Math.max(0.1, opts.yMax - opts.yMin)) * ch;
        };

        // White background
        ctx.fillStyle = "#ffffff";
        ctx.fillRect(0, 0, w, h);

        // Horizontal Y grid + labels
        ctx.font = '11px "SF Mono", ui-monospace, Menlo, monospace';
        ctx.textAlign = "right";
        ctx.textBaseline = "middle";
        for (const tv of opts.yTicks) {
          if (tv < opts.yMin - 0.01 || tv > opts.yMax + 0.01) continue;
          const y = Math.round(yOf(tv)) + 0.5;
          const isZero = opts.zeroLine != null && tv === opts.zeroLine;
          ctx.strokeStyle = isZero ? "#d2d2d7" : "#e8e8ed";
          ctx.lineWidth = isZero ? 1.2 : 1;
          ctx.beginPath();
          ctx.moveTo(TRACK_PAD.left, y);
          ctx.lineTo(w - TRACK_PAD.right, y);
          ctx.stroke();

          ctx.fillStyle = "#6e6e73";
          ctx.fillText(String(tv), TRACK_PAD.left - 8, y);
        }

        // Optional clinical threshold line (e.g. 24 L/min large leak)
        if (opts.thresholdValue != null && opts.thresholdValue >= opts.yMin && opts.thresholdValue <= opts.yMax) {
          const ty = Math.round(yOf(opts.thresholdValue)) + 0.5;
          ctx.save();
          ctx.setLineDash([4, 4]);
          ctx.strokeStyle = "#d97706";
          ctx.lineWidth = 1.1;
          ctx.beginPath();
          ctx.moveTo(TRACK_PAD.left, ty);
          ctx.lineTo(w - TRACK_PAD.right, ty);
          ctx.stroke();
          ctx.restore();
        }

        // Vertical time ticks (5 evenly spaced)
        const includeSec = vSpan <= 10 * 60_000;
        const tickCount = Math.max(4, Math.min(6, Math.floor(cw / 120)));
        ctx.textBaseline = "top";
        for (let i = 0; i <= tickCount; i++) {
          const t = vStart + (i / tickCount) * vSpan;
          const x = Math.round(xOf(t)) + 0.5;
          ctx.strokeStyle = "#f0f0f4";
          ctx.lineWidth = 1;
          ctx.beginPath();
          ctx.moveTo(x, TRACK_PAD.top);
          ctx.lineTo(x, TRACK_PAD.top + ch);
          ctx.stroke();

          ctx.fillStyle = "#6e6e73";
          if (i === 0) ctx.textAlign = "left";
          else if (i === tickCount) ctx.textAlign = "right";
          else ctx.textAlign = "center";
          ctx.fillText(fmtClock(t, includeSec), x, TRACK_PAD.top + ch + 6);
        }

        // Blower-off shaded curtains
        for (const sl of detail.slices) {
          if (sl.status === 1) continue;
          if (sl.end_ms < vStart || sl.start_ms > vEnd) continue;
          const x1 = Math.max(TRACK_PAD.left, xOf(sl.start_ms));
          const x2 = Math.min(w - TRACK_PAD.right, xOf(sl.end_ms));
          ctx.fillStyle = "rgba(29, 29, 31, 0.05)";
          ctx.fillRect(x1, TRACK_PAD.top, Math.max(2, x2 - x1), ch);
        }

        // Scored event markers & badges
        const visibleEvents = detail.events.filter(
          (ev) =>
            (ev.counts_for_ahi === 1 || ev.id === selectedEventId) &&
            Math.max(ev.end_ms, ev.start_ms) >= vStart - 1000 &&
            ev.start_ms <= vEnd + 1000,
        );
        let lastBadgeRight = -Infinity;
        for (const ev of visibleEvents) {
          const meta = EVENT_META[ev.event_type] ?? EVENT_META.OA;
          const x1 = Math.max(TRACK_PAD.left, xOf(ev.start_ms));
          const x2 = Math.min(w - TRACK_PAD.right, xOf(Math.max(ev.end_ms, ev.start_ms)));
          const isSel = ev.id === selectedEventId;

          if (ev.duration_sec > 0 && x2 - x1 >= 2) {
            ctx.save();
            ctx.fillStyle = meta.color;
            ctx.globalAlpha = isSel ? 0.18 : 0.09;
            ctx.fillRect(x1, TRACK_PAD.top, x2 - x1, ch);
            ctx.restore();
          }

          ctx.save();
          ctx.strokeStyle = meta.color;
          ctx.lineWidth = isSel ? 2 : 1.2;
          ctx.setLineDash(ev.duration_sec > 0 ? [] : [3, 3]);
          ctx.beginPath();
          ctx.moveTo(x1, TRACK_PAD.top);
          ctx.lineTo(x1, TRACK_PAD.top + ch);
          ctx.stroke();
          ctx.restore();

          if (opts.showEventBadges && (vSpan <= 30 * 60_000 || isSel || visibleEvents.length <= 24)) {
            const label = ev.duration_sec > 0 && vSpan <= 5 * 60_000 ? `${ev.event_type} ${ev.duration_sec.toFixed(0)}s` : ev.event_type;
            ctx.font = '600 10px "SF Pro Text", -apple-system, sans-serif';
            const tw = ctx.measureText(label).width + 10;
            const bx = Math.min(w - TRACK_PAD.right - tw, Math.max(TRACK_PAD.left, x1 - tw / 2));
            if (isSel || bx > lastBadgeRight + 3) {
              ctx.fillStyle = meta.color;
              ctx.beginPath();
              ctx.roundRect(bx, 2, tw, 15, 4);
              ctx.fill();
              ctx.fillStyle = "#ffffff";
              ctx.textAlign = "center";
              ctx.textBaseline = "middle";
              ctx.fillText(label, bx + tw / 2, 9.5);
              lastBadgeRight = Math.max(lastBadgeRight, bx + tw);
            }
          }
        }

        // Plot signal helper
        const renderSeries = (
          track: WaveformTrack | undefined,
          stroke: string,
          fill: string,
          lw: number,
          fillBaseline: boolean,
        ): boolean => {
          if (!track || track.mode === "empty" || track.count === 0) return false;
          ctx.save();
          ctx.beginPath();
          ctx.rect(TRACK_PAD.left, TRACK_PAD.top, cw, ch);
          ctx.clip();

          let drewAny = false;
          if (track.mode === "raw") {
            const i0 = Math.max(0, Math.floor((vStart - track.start_ms) / track.step_ms) - 2);
            const i1 = Math.min(track.count - 1, Math.ceil((vEnd - track.start_ms) / track.step_ms) + 2);

            if (fillBaseline) {
              const baseY = yOf(opts.zeroLine ?? 0);
              ctx.fillStyle = fill;
              ctx.globalAlpha = 0.12;
              ctx.beginPath();
              let inSeg = false;
              let segStartX = 0;
              let lastX = 0;
              for (let i = i0; i <= i1; i++) {
                const val = track.values[i];
                const t = track.start_ms + i * track.step_ms;
                const x = xOf(t);
                if (val != null) {
                  if (!inSeg) {
                    ctx.moveTo(x, baseY);
                    segStartX = x;
                    inSeg = true;
                  }
                  ctx.lineTo(x, yOf(val));
                  lastX = x;
                } else if (inSeg) {
                  ctx.lineTo(lastX, baseY);
                  ctx.lineTo(segStartX, baseY);
                  ctx.closePath();
                  inSeg = false;
                }
              }
              if (inSeg) {
                ctx.lineTo(lastX, baseY);
                ctx.lineTo(segStartX, baseY);
                ctx.closePath();
              }
              ctx.fill();
              ctx.globalAlpha = 1;
            }

            ctx.strokeStyle = stroke;
            ctx.lineWidth = lw;
            ctx.lineJoin = "round";
            ctx.beginPath();
            let started = false;
            for (let i = i0; i <= i1; i++) {
              const val = track.values[i];
              if (val == null) {
                started = false;
                continue;
              }
              const x = xOf(track.start_ms + i * track.step_ms);
              const y = yOf(val);
              if (!started) {
                ctx.moveTo(x, y);
                started = true;
              } else {
                ctx.lineTo(x, y);
              }
              drewAny = true;
            }
            ctx.stroke();

            // Subtle sample dots on sparse 1 Hz signals when zoomed close
            if (track.sample_rate_hz <= 1.0 && i1 - i0 <= 45) {
              ctx.fillStyle = stroke;
              for (let i = i0; i <= i1; i++) {
                const val = track.values[i];
                if (val == null) continue;
                ctx.beginPath();
                ctx.arc(xOf(track.start_ms + i * track.step_ms), yOf(val), 2.3, 0, Math.PI * 2);
                ctx.fill();
              }
            }
          } else {
            // Envelope mode (min/max vertical bars + avg stroke)
            const i0 = Math.max(0, Math.floor((vStart - track.start_ms) / track.step_ms) - 1);
            const i1 = Math.min(track.count - 1, Math.ceil((vEnd - track.start_ms) / track.step_ms) + 1);
            const pxW = Math.max(1.2, (track.step_ms / vSpan) * cw);
            ctx.fillStyle = fill;
            ctx.globalAlpha = 0.22;
            for (let i = i0; i <= i1; i++) {
              const mn = track.min[i];
              const mx = track.max[i];
              if (mn == null || mx == null) continue;
              const x = xOf(track.start_ms + i * track.step_ms);
              const yTop = yOf(mx);
              const yBot = yOf(mn);
              ctx.fillRect(x, yTop, pxW, Math.max(1.2, yBot - yTop));
              drewAny = true;
            }
            ctx.globalAlpha = 1;

            ctx.strokeStyle = stroke;
            ctx.lineWidth = lw;
            ctx.lineJoin = "round";
            ctx.beginPath();
            let started = false;
            for (let i = i0; i <= i1; i++) {
              const avg = track.avg[i];
              if (avg == null) {
                started = false;
                continue;
              }
              const x = xOf(track.start_ms + i * track.step_ms);
              const y = yOf(avg);
              if (!started) {
                ctx.moveTo(x, y);
                started = true;
              } else {
                ctx.lineTo(x, y);
              }
              drewAny = true;
            }
            ctx.stroke();
          }

          ctx.restore();
          return drewAny;
        };

        const drewSecondary = opts.secondary
          ? renderSeries(opts.secondary, opts.secondaryStroke ?? "#0071e3", opts.secondaryStroke ?? "#0071e3", 1.35, false)
          : false;
        const drewPrimary = renderSeries(
          opts.primary,
          opts.strokeColor,
          opts.fillColor,
          1.75,
          Boolean(opts.fillToZero),
        );

        if (!drewPrimary && !drewSecondary) {
          if (opts.sessionMedian != null) {
            const ym = yOf(opts.sessionMedian);
            ctx.save();
            ctx.strokeStyle = opts.strokeColor;
            ctx.globalAlpha = 0.35;
            ctx.setLineDash([5, 5]);
            ctx.lineWidth = 1.4;
            ctx.beginPath();
            ctx.moveTo(TRACK_PAD.left, ym);
            ctx.lineTo(w - TRACK_PAD.right, ym);
            ctx.stroke();
            ctx.restore();
          }
          if (opts.emptyMessage) {
            ctx.font = '500 12px "SF Pro Text", -apple-system, sans-serif';
            ctx.fillStyle = "#86868b";
            ctx.textAlign = "center";
            ctx.textBaseline = "middle";
            ctx.fillText(opts.emptyMessage, TRACK_PAD.left + cw / 2, TRACK_PAD.top + ch / 2);
          }
        }

        // Synchronized hover crosshair + dot
        if (hoverMs != null && hoverMs >= vStart && hoverMs <= vEnd) {
          const hx = Math.round(xOf(hoverMs)) + 0.5;
          ctx.save();
          ctx.strokeStyle = "#1d1d1f";
          ctx.globalAlpha = 0.4;
          ctx.lineWidth = 1;
          ctx.beginPath();
          ctx.moveTo(hx, TRACK_PAD.top);
          ctx.lineTo(hx, TRACK_PAD.top + ch);
          ctx.stroke();
          ctx.restore();

          const val = sampleTrackAt(opts.primary, hoverMs) ?? sampleTrackAt(opts.secondary, hoverMs);
          if (val != null) {
            ctx.fillStyle = opts.strokeColor;
            ctx.beginPath();
            ctx.arc(hx, yOf(val), 4, 0, Math.PI * 2);
            ctx.fill();
            ctx.strokeStyle = "#ffffff";
            ctx.lineWidth = 1.5;
            ctx.stroke();
          }
        }
      };

      // Compute smart bounds for each track
      const flowTrack = wfData?.tracks.flow;
      const flowBounds = computeTrackBounds(flowTrack, vStart, vEnd);
      const flowAbsMax = flowBounds
        ? Math.max(28, Math.ceil(Math.max(Math.abs(flowBounds.min), Math.abs(flowBounds.max)) / 12) * 12)
        : 36;
      const flowMin = -flowAbsMax;
      const flowMax = flowAbsMax;
      const flowStep = flowAbsMax <= 36 ? 12 : flowAbsMax <= 60 ? 20 : 30;
      const flowTicks: number[] = [];
      for (let v = -flowAbsMax; v <= flowAbsMax; v += flowStep) flowTicks.push(v);

      const maskPTrack = wfData?.tracks.mask_pressure;
      const therPTrack = wfData?.tracks.therapy_pressure;
      const pBounds1 = computeTrackBounds(maskPTrack, vStart, vEnd);
      const pBounds2 = computeTrackBounds(therPTrack, vStart, vEnd);
      const pRawMin = Math.min(
        pBounds1?.min ?? Infinity,
        pBounds2?.min ?? Infinity,
        detail.session.pressure_min ?? 6,
      );
      const pRawMax = Math.max(
        pBounds1?.max ?? -Infinity,
        pBounds2?.max ?? -Infinity,
        detail.session.pressure_max ?? 12,
      );
      const pMin = Number.isFinite(pRawMin) ? Math.max(2, Math.floor(pRawMin - 1)) : 4;
      const pMax = Number.isFinite(pRawMax) ? Math.max(pMin + 4, Math.ceil(pRawMax + 1)) : 14;
      const pTicks = niceAxisTicks(pMin, pMax, 5);

      const leakUTrack = wfData?.tracks.leak_unintentional;
      const leakBounds = computeTrackBounds(leakUTrack, vStart, vEnd);
      const leakMaxRaw = Math.max(leakBounds?.max ?? 0, detail.session.leak_unintentional_p95 ?? 4);
      const leakMax = leakMaxRaw <= 6.5 ? 8 : Math.ceil((leakMaxRaw * 1.2) / 5) * 5;
      const leakTicks = leakMax <= 8 ? [0, 2, 4, 6, 8] : niceAxisTicks(0, leakMax, 5);

      drawTrack(flowCanvasRef.current, {
        height: 176,
        primary: flowTrack,
        yMin: flowMin,
        yMax: flowMax,
        yTicks: flowTicks,
        zeroLine: 0,
        strokeColor: "#0071e3",
        fillColor: "#0071e3",
        fillToZero: true,
        showEventBadges: true,
        emptyMessage:
          detail.session.source_type === "ble"
            ? "1-min Bluetooth session — breath-by-breath airflow requires SD card data"
            : "Loading airflow trace...",
      });

      drawTrack(pressCanvasRef.current, {
        height: 136,
        primary: maskPTrack && maskPTrack.mode !== "empty" ? maskPTrack : therPTrack,
        secondary:
          maskPTrack && maskPTrack.mode !== "empty" && therPTrack && therPTrack.mode !== "empty"
            ? therPTrack
            : undefined,
        yMin: pMin,
        yMax: pMax,
        yTicks: pTicks,
        zeroLine: null,
        strokeColor: "#1d1d1f",
        fillColor: "#1d1d1f",
        secondaryStroke: "#0071e3",
        sessionMedian: detail.session.pressure_median,
        emptyMessage: "No pressure samples in this window",
      });

      drawTrack(leakCanvasRef.current, {
        height: 122,
        primary: leakUTrack,
        yMin: 0,
        yMax: leakMax,
        yTicks: leakTicks,
        zeroLine: 0,
        strokeColor: "#0d9488",
        fillColor: "#0d9488",
        fillToZero: true,
        thresholdValue: leakMax >= 24 ? 24 : null,
        sessionMedian: detail.session.leak_unintentional_median,
        emptyMessage: "No unintentional leak samples in this window",
      });
    });

    return () => window.cancelAnimationFrame(rafId);
  }, [detail, wfData, viewRange, trackWidth, hoverMs, selectedEventId]);

  // Pointer handlers shared across all 3 track canvases
  const handleTrackPointerDown = (e: React.PointerEvent<HTMLCanvasElement>) => {
    if (!viewRange) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    dragRef.current = {
      active: true,
      startX: e.clientX,
      origStart: viewRange[0],
      origEnd: viewRange[1],
    };
  };

  const handleTrackPointerMove = (e: React.PointerEvent<HTMLCanvasElement>) => {
    if (!viewRange) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const plotW = Math.max(1, rect.width - TRACK_PAD.left - TRACK_PAD.right);
    const relX = Math.max(0, Math.min(1, (e.clientX - rect.left - TRACK_PAD.left) / plotW));
    setHoverMs(viewRange[0] + relX * (viewRange[1] - viewRange[0]));

    if (dragRef.current.active) {
      const dx = e.clientX - dragRef.current.startX;
      const origSpan = dragRef.current.origEnd - dragRef.current.origStart;
      const shiftMs = -(dx / plotW) * origSpan;
      clampAndSetView(dragRef.current.origStart + shiftMs, dragRef.current.origEnd + shiftMs);
    }
  };

  const handleTrackPointerUp = () => {
    dragRef.current.active = false;
  };

  const handleTrackPointerLeave = () => {
    if (!dragRef.current.active) setHoverMs(null);
  };

  const handleTrackDoubleClick = () => {
    if (detail) clampAndSetView(detail.session.start_time_ms, detail.session.end_time_ms);
  };

  // Minimap scrub handlers
  const scrubMinimap = (e: React.PointerEvent<HTMLCanvasElement>) => {
    if (!detail || !viewRange) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left) / Math.max(1, rect.width)));
    const sessS = detail.session.start_time_ms;
    const sessE = detail.session.end_time_ms;
    const targetMs = sessS + ratio * (sessE - sessS);
    const span = viewRange[1] - viewRange[0];
    clampAndSetView(targetMs - span / 2, targetMs + span / 2);
  };

  function zoomToDuration(durationMs: number) {
    if (!detail || !viewRange) return;
    const mid = (viewRange[0] + viewRange[1]) / 2;
    clampAndSetView(mid - durationMs / 2, mid + durationMs / 2);
  }

  function panBy(fraction: number) {
    if (!viewRange) return;
    const span = viewRange[1] - viewRange[0];
    clampAndSetView(viewRange[0] + span * fraction, viewRange[1] + span * fraction);
  }

  function jumpToEvent(ev: RespiratoryEvent) {
    setSelectedEventId(ev.id);
    const center = ev.duration_sec > 0 ? (ev.start_ms + ev.end_ms) / 2 : ev.start_ms;
    const halfWin = detail?.session.source_type === "ble" ? 7.5 * 60_000 : 30_000;
    clampAndSetView(center - halfWin, center + halfWin);
  }

  // Empty state
  if (wfSessions.length === 0) {
    return (
      <div className="panel-card px-6 py-14 text-center">
        <div className="mx-auto mb-3 grid h-11 w-11 place-items-center rounded-xl bg-[var(--surface)] text-[var(--muted)]">
          <Activity className="h-5 w-5" />
        </div>
        <h3 className="text-base font-semibold text-[var(--fg)]">No Session Waveforms Yet</h3>
        <p className="mx-auto mt-1.5 max-w-md text-sm text-[var(--muted)]">
          Click <strong>Sync Bluetooth</strong> to pull 1-minute pressure, leak, and event timelines directly from your
          SEFAM Néa Auto, or drop an SD card folder for 10 Hz breath-by-breath airflow waveforms.
        </p>
      </div>
    );
  }

  const sess = detail?.session ?? wfSessions[activeIdx] ?? wfSessions[0];
  const fullSpan = Math.max(1, sess.end_time_ms - sess.start_time_ms);
  const currentSpan = viewRange ? viewRange[1] - viewRange[0] : fullSpan;

  // Determine active zoom preset pill
  const activeZoomId = (() => {
    if (Math.abs(currentSpan - fullSpan) / fullSpan < 0.03) return "full";
    for (const p of ZOOM_PRESETS) {
      if (p.ms > 0 && Math.abs(currentSpan - p.ms) / p.ms < 0.08) return p.id;
    }
    return "";
  })();

  // Live cursor readout (defaults to viewport center when not hovering)
  const readoutMs = hoverMs ?? (viewRange ? (viewRange[0] + viewRange[1]) / 2 : sess.start_time_ms);
  const roFlow = sampleTrackAt(wfData?.tracks.flow, readoutMs);
  const roMaskP = sampleTrackAt(wfData?.tracks.mask_pressure, readoutMs);
  const roTherP = sampleTrackAt(wfData?.tracks.therapy_pressure, readoutMs);
  const roPress = roMaskP ?? roTherP;
  const roLeakU = sampleTrackAt(wfData?.tracks.leak_unintentional, readoutMs);

  const flowModeLabel =
    wfData?.tracks.flow?.mode === "raw"
      ? `${wfData.tracks.flow.sample_rate_hz.toFixed(1)} Hz · L/min · Zero-flow baseline`
      : detail?.session.source_type === "ble" || wfData?.tracks.flow?.mode === "empty"
        ? "1-min BLE · No breath airflow"
        : "1s Envelope · L/min · Zoom in for 10 Hz raw";

  const pressModeLabel =
    wfData?.tracks.mask_pressure?.mode === "raw"
      ? `${wfData.tracks.mask_pressure.sample_rate_hz.toFixed(1)} Hz · cmH₂O · EPAP / IPAP cycle`
      : detail?.session.source_type === "ble"
        ? "1-min BLE · cmH₂O"
        : "1s Envelope · cmH₂O · Mask & therapy pressure";

  const leakModeLabel =
    wfData?.tracks.leak_unintentional?.mode === "raw"
      ? `${wfData.tracks.leak_unintentional.sample_rate_hz.toFixed(1)} Hz · L/min`
      : detail?.session.source_type === "ble"
        ? "1-min BLE · L/min"
        : "1s Envelope · L/min";

  const compliant = sess.usage_seconds >= 14_400;
  const selMeta = selectedEvent ? (EVENT_META[selectedEvent.event_type] ?? EVENT_META.OA) : null;
  const selInView =
    selectedEvent != null &&
    viewRange != null &&
    Math.max(selectedEvent.end_ms, selectedEvent.start_ms) >= viewRange[0] &&
    selectedEvent.start_ms <= viewRange[1];

  return (
    <div className="space-y-4">
      {/* Top Session Bar */}
      <div className="panel-card flex flex-wrap items-center justify-between gap-3 px-5 py-3.5">
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={activeIdx < 0 || activeIdx >= wfSessions.length - 1}
            onClick={() => {
              const older = wfSessions[activeIdx + 1];
              if (older) onSelectSession(older.id);
            }}
            className="inline-flex items-center gap-1 rounded-lg border border-[var(--border)] bg-white px-2.5 py-1.5 text-xs font-medium text-[var(--fg)] transition hover:bg-[var(--surface-warm)] disabled:cursor-not-allowed disabled:opacity-45"
          >
            <ChevronLeft className="h-3.5 w-3.5" />
            Older
          </button>

          <select
            aria-label="Select therapy night"
            value={activeId ?? ""}
            onChange={(e) => onSelectSession(Number(e.target.value))}
            className="num min-w-[240px] rounded-lg border border-[var(--border)] bg-white px-3 py-1.5 text-[13px] font-medium text-[var(--fg)] focus:border-[var(--accent)] focus:outline-none"
          >
            {wfSessions.map((s) => (
              <option key={s.id} value={s.id}>
                {s.sleep_date} · {formatHours(s.usage_seconds / 3600)} · AHI {formatNum(s.ahi, 2)} ·{" "}
                {s.source_type === "ble" ? "BLE 1-min" : "SD 10 Hz"}
              </option>
            ))}
          </select>

          <button
            type="button"
            disabled={activeIdx <= 0}
            onClick={() => {
              const newer = wfSessions[activeIdx - 1];
              if (newer) onSelectSession(newer.id);
            }}
            className="inline-flex items-center gap-1 rounded-lg border border-[var(--border)] bg-white px-2.5 py-1.5 text-xs font-medium text-[var(--fg)] transition hover:bg-[var(--surface-warm)] disabled:cursor-not-allowed disabled:opacity-45"
          >
            Newer
            <ChevronRight className="h-3.5 w-3.5" />
          </button>
        </div>

        {/* Session Summary Pills */}
        <div className="flex flex-wrap items-center gap-2 num">
          <span className="pill pill-neutral mono">
            {fmtClock(sess.start_time_ms, false)}–{fmtClock(sess.end_time_ms, false)}
          </span>
          <span className={`pill ${compliant ? "pill-ok" : "pill-warn"}`}>
            {formatHours(sess.usage_seconds / 3600)}
          </span>
          <span className={`pill ${ahiPillClass(sess.ahi)}`}>AHI {formatNum(sess.ahi, 2)} /h</span>
          <span className="pill pill-neutral">p95 {formatNum(sess.pressure_p95, 2)} cmH₂O</span>
          <span className="pill pill-neutral">
            Leak p95 {formatNum(sess.leak_unintentional_p95, 2)} L/min
          </span>
        </div>
      </div>

      {/* Main Split: Synchronized 3-Track Canvas + Scored Events Sidebar */}
      <div className="grid grid-cols-1 items-start gap-4 xl:grid-cols-[minmax(0,1fr)_336px]">
        {/* Left Main Panel */}
        <div className="panel-card flex flex-col gap-4 p-5">
          {/* Zoom Preset Pill Bar + Pan Controls */}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2">
              <div className="preset-shell" role="group" aria-label="Waveform zoom presets">
                {ZOOM_PRESETS.map((p) => (
                  <button
                    key={p.id}
                    type="button"
                    className="preset-pill"
                    aria-pressed={activeZoomId === p.id}
                    onClick={() => {
                      if (p.id === "full" && detail) {
                        clampAndSetView(detail.session.start_time_ms, detail.session.end_time_ms);
                      } else {
                        zoomToDuration(p.ms);
                      }
                    }}
                  >
                    {p.label}
                  </button>
                ))}
              </div>

              <div className="inline-flex items-center gap-1">
                <button
                  type="button"
                  title="Pan earlier"
                  aria-label="Pan earlier"
                  onClick={() => panBy(-0.5)}
                  className="inline-flex h-7 w-7 items-center justify-center rounded-lg border border-[var(--border-soft)] bg-[var(--surface)] text-[var(--fg-2)] transition hover:border-[var(--border)] hover:bg-white hover:text-[var(--fg)]"
                >
                  <ChevronLeft className="h-3.5 w-3.5" />
                </button>
                <button
                  type="button"
                  title="Pan later"
                  aria-label="Pan later"
                  onClick={() => panBy(0.5)}
                  className="inline-flex h-7 w-7 items-center justify-center rounded-lg border border-[var(--border-soft)] bg-[var(--surface)] text-[var(--fg-2)] transition hover:border-[var(--border)] hover:bg-white hover:text-[var(--fg)]"
                >
                  <ChevronRight className="h-3.5 w-3.5" />
                </button>
                <button
                  type="button"
                  title="Reset to full session"
                  aria-label="Reset zoom"
                  onClick={handleTrackDoubleClick}
                  className="inline-flex h-7 w-7 items-center justify-center rounded-lg border border-[var(--border-soft)] bg-[var(--surface)] text-[var(--fg-2)] transition hover:border-[var(--border)] hover:bg-white hover:text-[var(--fg)]"
                >
                  <RotateCcw className="h-3.5 w-3.5" />
                </button>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              {viewRange && (
                <span className="mono text-xs text-[var(--muted)]">
                  {fmtClock(viewRange[0], true)} – {fmtClock(viewRange[1], true)}
                </span>
              )}
              <span className="pill pill-accent">
                {wfData?.tracks.flow?.mode === "raw"
                  ? "10 Hz Raw"
                  : detail?.session.source_type === "ble" || wfData?.tracks.flow?.mode === "empty"
                    ? "1-min BLE"
                    : "1s Envelope"}
              </span>
            </div>
          </div>

          {/* Live 4-Column Cursor Readout Strip */}
          <div className="grid grid-cols-2 gap-3 rounded-xl border border-[var(--border-soft)] bg-[var(--surface-warm)] px-4 py-3 sm:grid-cols-4 num">
            <div>
              <div className="text-[11px] font-medium uppercase tracking-wider text-[var(--muted)]">
                Cursor Time
              </div>
              <div className="mono mt-0.5 text-[13px] font-semibold text-[var(--fg)]">
                {fmtClock(readoutMs, true)}{" "}
                <span className="font-normal text-[var(--muted)]">
                  ({fmtOffset(readoutMs - sess.start_time_ms)})
                </span>
              </div>
            </div>
            <div>
              <div className="text-[11px] font-medium uppercase tracking-wider text-[var(--muted)]">
                Airflow
              </div>
              <div className="mt-0.5 text-[13px] font-semibold text-[var(--fg)]">
                {roFlow != null
                  ? `${roFlow >= 0 ? "+" : ""}${roFlow.toFixed(1)} L/min`
                  : detail?.session.source_type === "ble"
                    ? "BLE (no flow)"
                    : "—"}
              </div>
            </div>
            <div>
              <div className="text-[11px] font-medium uppercase tracking-wider text-[var(--muted)]">
                Mask Pressure
              </div>
              <div className="mt-0.5 text-[13px] font-semibold text-[var(--fg)]">
                {roPress != null
                  ? `${roPress.toFixed(1)} cmH₂O`
                  : sess.pressure_median != null
                    ? `Med ${sess.pressure_median.toFixed(2)} cmH₂O`
                    : "—"}
              </div>
            </div>
            <div>
              <div className="text-[11px] font-medium uppercase tracking-wider text-[var(--muted)]">
                Unintentional Leak
              </div>
              <div className="mt-0.5 text-[13px] font-semibold text-[var(--fg)]">
                {roLeakU != null
                  ? `${roLeakU.toFixed(1)} L/min`
                  : sess.leak_unintentional_median != null
                    ? `Med ${sess.leak_unintentional_median.toFixed(2)} L/min`
                    : "—"}
              </div>
            </div>
          </div>

          {/* Scrubbable Session Timeline Overview */}
          <div className="rounded-xl border border-[var(--border-soft)] bg-[var(--surface-warm)] px-3 py-2">
            <div className="mb-1.5 flex items-center justify-between gap-2 text-[11px] text-[var(--muted)] num">
              <span>Session Timeline Overview · Drag or click to scrub</span>
              <span className="mono">
                {fmtClock(sess.start_time_ms, false)} – {fmtClock(sess.end_time_ms, false)} (
                {formatHours(sess.span_seconds / 3600)})
              </span>
            </div>
            <canvas
              ref={minimapRef}
              style={{ width: "100%", height: "46px" }}
              className="block cursor-ew-resize rounded-md select-none"
              onPointerDown={(e) => {
                minimapDragRef.current = true;
                e.currentTarget.setPointerCapture(e.pointerId);
                scrubMinimap(e);
              }}
              onPointerMove={(e) => {
                if (minimapDragRef.current) scrubMinimap(e);
              }}
              onPointerUp={() => {
                minimapDragRef.current = false;
              }}
              onPointerCancel={() => {
                minimapDragRef.current = false;
              }}
            />
          </div>

          {/* Synchronized 3-Track Canvas Panels */}
          <div ref={tracksWrapRef} className="relative flex flex-col gap-3">
            {loading && (
              <div className="absolute inset-0 z-10 flex items-center justify-center rounded-xl bg-white/70 text-xs font-medium text-[var(--fg-2)] backdrop-blur-[1px]">
                Loading session waveforms...
              </div>
            )}

            {/* Track 1: Airflow */}
            <div className="overflow-hidden rounded-xl border border-[var(--border-soft)] bg-white">
              <div className="flex items-center justify-between gap-2 border-b border-[var(--border-soft)] bg-[var(--surface-warm)] px-3 py-2 text-xs">
                <span className="inline-flex items-center gap-2 font-semibold text-[var(--fg)]">
                  <span className="h-2.5 w-2.5 rounded-[3px]" style={{ background: "var(--accent)" }} />
                  Airflow
                </span>
                <span className="text-[11px] text-[var(--muted)] num">{flowModeLabel}</span>
              </div>
              <canvas
                ref={flowCanvasRef}
                style={{ width: "100%", height: "176px" }}
                className="block cursor-grab touch-pan-y select-none active:cursor-grabbing"
                onPointerDown={handleTrackPointerDown}
                onPointerMove={handleTrackPointerMove}
                onPointerUp={handleTrackPointerUp}
                onPointerCancel={handleTrackPointerUp}
                onPointerLeave={handleTrackPointerLeave}
                onDoubleClick={handleTrackDoubleClick}
              />
            </div>

            {/* Track 2: Mask Pressure */}
            <div className="overflow-hidden rounded-xl border border-[var(--border-soft)] bg-white">
              <div className="flex items-center justify-between gap-2 border-b border-[var(--border-soft)] bg-[var(--surface-warm)] px-3 py-2 text-xs">
                <span className="inline-flex items-center gap-2 font-semibold text-[var(--fg)]">
                  <span className="h-2.5 w-2.5 rounded-[3px]" style={{ background: "var(--fg)" }} />
                  Mask Pressure
                </span>
                <span className="text-[11px] text-[var(--muted)] num">{pressModeLabel}</span>
              </div>
              <canvas
                ref={pressCanvasRef}
                style={{ width: "100%", height: "136px" }}
                className="block cursor-grab touch-pan-y select-none active:cursor-grabbing"
                onPointerDown={handleTrackPointerDown}
                onPointerMove={handleTrackPointerMove}
                onPointerUp={handleTrackPointerUp}
                onPointerCancel={handleTrackPointerUp}
                onPointerLeave={handleTrackPointerLeave}
                onDoubleClick={handleTrackDoubleClick}
              />
            </div>

            {/* Track 3: Unintentional Leak */}
            <div className="overflow-hidden rounded-xl border border-[var(--border-soft)] bg-white">
              <div className="flex items-center justify-between gap-2 border-b border-[var(--border-soft)] bg-[var(--surface-warm)] px-3 py-2 text-xs">
                <span className="inline-flex items-center gap-2 font-semibold text-[var(--fg)]">
                  <span className="h-2.5 w-2.5 rounded-[3px]" style={{ background: "var(--tone-ch)" }} />
                  Unintentional Leak
                </span>
                <span className="text-[11px] text-[var(--muted)] num">{leakModeLabel}</span>
              </div>
              <canvas
                ref={leakCanvasRef}
                style={{ width: "100%", height: "122px" }}
                className="block cursor-grab touch-pan-y select-none active:cursor-grabbing"
                onPointerDown={handleTrackPointerDown}
                onPointerMove={handleTrackPointerMove}
                onPointerUp={handleTrackPointerUp}
                onPointerCancel={handleTrackPointerUp}
                onPointerLeave={handleTrackPointerLeave}
                onDoubleClick={handleTrackDoubleClick}
              />
            </div>
          </div>

          {/* Ventilation & Interaction Footer */}
          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-soft)] pt-3 text-[11px] text-[var(--muted)] num">
            <span>Scroll to zoom · Drag to pan · Double-click to reset</span>
            <span>
              Resp Rate <strong className="text-[var(--fg)]">{formatNum(sess.resp_rate_median, 1)}</strong> bpm ·
              Tidal Vol <strong className="text-[var(--fg)]">{formatNum(sess.tidal_volume_median, 0)}</strong> mL ·
              Min Vent <strong className="text-[var(--fg)]">{formatNum(sess.minute_vent_median, 2)}</strong> L/min
            </span>
          </div>
        </div>

        {/* Right Scored Events Sidebar */}
        <aside
          aria-label="Scored respiratory events"
          className="panel-card flex max-h-[820px] flex-col gap-3 p-5"
        >
          <div className="flex items-start justify-between gap-2">
            <div>
              <h2 className="text-[16px] font-semibold leading-tight text-[var(--fg)]">Scored Events</h2>
              <p className="mt-0.5 text-xs text-[var(--muted)]">Click any marker to jump &amp; center</p>
            </div>
            <span className="pill pill-neutral num">{eventCounts.ALL}</span>
          </div>

          {/* Filter Pills */}
          <div className="flex flex-wrap gap-1.5" role="group" aria-label="Filter scored events by type">
            {(
              [
                ["ALL", `All (${eventCounts.ALL})`],
                ["OA", `OA (${eventCounts.OA})`],
                ["CA", `CA (${eventCounts.CA})`],
                ["OH", `OH (${eventCounts.OH})`],
                ["CH", `CH (${eventCounts.CH})`],
                ...(eventCounts.OTHER > 0 ? ([["OTHER", `Other (${eventCounts.OTHER})`]] as const) : []),
              ] as readonly [EventFilter, string][]
            ).map(([key, label]) => (
              <button
                key={key}
                type="button"
                className="filter-chip num"
                aria-pressed={eventFilter === key}
                onClick={() => setEventFilter(key)}
              >
                {label}
              </button>
            ))}
          </div>

          {/* Expanded Selected-Event Detail Card */}
          {selectedEvent && selMeta && (
            <div className="flex flex-col gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface-warm)] p-3 num">
              <div className="flex items-center justify-between gap-2">
                <span className="inline-flex items-center gap-2">
                  <span className={`ev-tag ${selMeta.tagClass}`}>{selectedEvent.event_type}</span>
                  <strong className="text-[13px] font-semibold text-[var(--fg)]">{selMeta.name}</strong>
                </span>
                {selInView && (
                  <span className="pill pill-accent px-2 py-0.5 text-[11px]">In View</span>
                )}
              </div>
              <div className="flex items-center justify-between text-xs text-[var(--fg-2)]">
                <span className="mono">{fmtClock(selectedEvent.start_ms, true)}</span>
                <span>{fmtOffset(selectedEvent.start_ms - sess.start_time_ms)}</span>
              </div>
              <div className="text-xs text-[var(--muted)]">
                Duration:{" "}
                <strong className="text-[var(--fg)]">
                  {selectedEvent.duration_sec > 0
                    ? `${selectedEvent.duration_sec.toFixed(1)} s`
                    : "Point marker (0.0 s)"}
                </strong>
              </div>
            </div>
          )}

          {/* Clickable Event List */}
          <div className="flex min-h-[180px] flex-1 flex-col gap-1.5 overflow-y-auto pr-0.5">
            {filteredEvents.length === 0 ? (
              <div className="rounded-xl border border-[var(--border-soft)] bg-[var(--surface-warm)] px-4 py-8 text-center text-xs text-[var(--muted)]">
                No scored events match this filter for {sess.sleep_date}.
              </div>
            ) : (
              filteredEvents.map((ev) => {
                const meta = EVENT_META[ev.event_type] ?? EVENT_META.OA;
                const isSelected = ev.id === selectedEventId;
                return (
                  <button
                    key={ev.id}
                    type="button"
                    aria-current={isSelected ? "true" : undefined}
                    onClick={() => jumpToEvent(ev)}
                    className={`flex w-full items-center justify-between gap-2 rounded-lg border px-2.5 py-2 text-left transition num ${
                      isSelected
                        ? "border-[var(--accent)] bg-[#0071e3]/[0.07]"
                        : "border-[var(--border-soft)] bg-white hover:border-[var(--border)] hover:bg-[var(--surface-warm)]"
                    }`}
                  >
                    <span className="inline-flex items-center gap-2.5">
                      <span className={`ev-tag ${meta.tagClass}`}>{ev.event_type}</span>
                      <span className="flex flex-col">
                        <span className="mono text-xs font-semibold text-[var(--fg)]">
                          {fmtClock(ev.start_ms, true)}
                        </span>
                        <span className="text-[11px] text-[var(--muted)]">
                          {fmtOffset(ev.start_ms - sess.start_time_ms)}
                        </span>
                      </span>
                    </span>
                    <span className="mono text-[11px] text-[var(--muted)]">
                      {ev.duration_sec > 0 ? `${ev.duration_sec.toFixed(1)}s` : "Marker"}
                    </span>
                  </button>
                );
              })
            )}
          </div>
        </aside>
      </div>
    </div>
  );
}
