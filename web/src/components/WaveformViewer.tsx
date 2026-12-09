import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Activity, Maximize2, RotateCcw, ZoomIn, ZoomOut } from "lucide-react";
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

const EVENT_COLORS: Record<string, { bg: string; stroke: string; label: string }> = {
  OA: { bg: "rgba(239,68,68,0.16)", stroke: "#dc2626", label: "Obstructive Apnea" },
  CA: { bg: "rgba(99,102,241,0.16)", stroke: "#4f46e5", label: "Central Apnea" },
  OH: { bg: "rgba(245,158,11,0.18)", stroke: "#d97706", label: "Obstructive Hypopnea" },
  CH: { bg: "rgba(6,182,212,0.18)", stroke: "#0891b2", label: "Central Hypopnea" },
  FL: { bg: "rgba(16,185,129,0.16)", stroke: "#059669", label: "Flow Limitation" },
  SNORE: { bg: "rgba(139,92,246,0.16)", stroke: "#7c3aed", label: "Snore" },
  RERA: { bg: "rgba(20,184,166,0.18)", stroke: "#0d9488", label: "RERA" },
};

const LEFT_GUTTER = 62;
const RIGHT_GUTTER = 16;
const CANVAS_HEIGHT = 508;

const TRACK_LAYOUT = {
  events: { top: 8, height: 42 },
  flow: { top: 58, height: 168 },
  pressure: { top: 236, height: 124 },
  leak: { top: 370, height: 106 },
  axisTop: 480,
};

function fmtClock(ms: number, includeSeconds: boolean): string {
  const d = new Date(ms);
  const hh = String(d.getHours()).padStart(2, "0");
  const mm = String(d.getMinutes()).padStart(2, "0");
  if (!includeSeconds) return `${hh}:${mm}`;
  const ss = String(d.getSeconds()).padStart(2, "0");
  return `${hh}:${mm}:${ss}`;
}

function fmtWindowSpan(ms: number): string {
  const secs = Math.round(ms / 1000);
  if (secs < 90) return `${secs}s`;
  const mins = secs / 60;
  if (mins < 90) return `${mins.toFixed(mins < 10 ? 1 : 0)}m`;
  return `${(mins / 60).toFixed(1)}h`;
}

function sampleTrackAt(track: WaveformTrack | undefined, timeMs: number): number | null {
  if (!track || track.mode === "empty" || track.count === 0) return null;
  const idx = Math.floor((timeMs - track.start_ms) / track.step_ms);
  if (idx < 0 || idx >= track.count) return null;
  if (track.mode === "raw") return track.values[idx] ?? null;
  return track.avg[idx] ?? null;
}

export function WaveformViewer({ sessions, selectedSessionId, onSelectSession }: WaveformViewerProps) {
  const wfSessions = useMemo(() => sessions.filter((s) => s.has_waveforms === 1), [sessions]);
  const activeId = selectedSessionId ?? wfSessions[0]?.id ?? null;

  const [detail, setDetail] = useState<SessionDetailResponse | null>(null);
  const [wfData, setWfData] = useState<WaveformResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [eventFilter, setEventFilter] = useState<"ALL" | "AHI" | "APNEA" | "HYP" | "OTHER">("AHI");
  const [viewRange, setViewRange] = useState<[number, number] | null>(null);
  const [hoverMs, setHoverMs] = useState<number | null>(null);

  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const dragRef = useRef<{ active: boolean; startX: number; origStart: number; origEnd: number }>({
    active: false,
    startX: 0,
    origStart: 0,
    origEnd: 0,
  });
  const abortRef = useRef<AbortController | null>(null);
  const fetchTimerRef = useRef<number | null>(null);
  const [canvasWidth, setCanvasWidth] = useState(900);

  // Observe container width for crisp HiDPI resizing
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const ro = new ResizeObserver((entries) => {
      const w = Math.floor(entries[0]?.contentRect.width ?? 900);
      if (w > 200) setCanvasWidth(w);
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  // Load session metadata when activeId changes
  useEffect(() => {
    if (activeId == null) {
      setDetail(null);
      setWfData(null);
      setViewRange(null);
      return;
    }
    let cancelled = false;
    setLoading(true);
    fetchSessionDetail(activeId)
      .then((res) => {
        if (cancelled) return;
        setDetail(res);
        const s = res.session.start_time_ms;
        const e = res.session.end_time_ms;
        setViewRange([s, e]);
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
        fetchWaveforms(sid, fetchS, fetchE, Math.max(1600, canvasWidth * 2), ctrl.signal)
          .then((res) => setWfData(res))
          .catch((err) => {
            if (err instanceof DOMException && err.name === "AbortError") return;
          });
      }, 75);
    },
    [canvasWidth],
  );

  const clampAndSetView = useCallback(
    (nextS: number, nextE: number) => {
      if (!detail || activeId == null) return;
      const sessS = detail.session.start_time_ms;
      const sessE = detail.session.end_time_ms;
      const totalSpan = Math.max(10_000, sessE - sessS);
      const minSpan = 10_000; // down to 10-second breathing cycle!
      let span = Math.max(minSpan, Math.min(totalSpan, nextE - nextS));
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
      span = e - s;
      setViewRange([s, e]);
      requestRefinedData(activeId, s, e, sessS, sessE);
    },
    [activeId, detail, requestRefinedData],
  );

  // Wheel zoom centered at cursor X
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || !viewRange || !detail) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const rect = canvas.getBoundingClientRect();
      const plotW = Math.max(1, rect.width - LEFT_GUTTER - RIGHT_GUTTER);
      const relX = Math.max(0, Math.min(1, (e.clientX - rect.left - LEFT_GUTTER) / plotW));
      const [curS, curE] = viewRange;
      const curSpan = curE - curS;
      const anchorMs = curS + relX * curSpan;

      // Horizontal trackpad scroll pans; vertical wheel/pinch zooms smoothly
      if (Math.abs(e.deltaX) > Math.abs(e.deltaY) && !e.ctrlKey) {
        const shift = (e.deltaX / plotW) * curSpan * 0.8;
        clampAndSetView(curS + shift, curE + shift);
        return;
      }
      const zoomFactor = Math.exp(e.deltaY * 0.0022);
      const nextSpan = curSpan * zoomFactor;
      const nextS = anchorMs - relX * nextSpan;
      const nextE = nextS + nextSpan;
      clampAndSetView(nextS, nextE);
    };
    canvas.addEventListener("wheel", onWheel, { passive: false });
    return () => canvas.removeEventListener("wheel", onWheel);
  }, [viewRange, detail, clampAndSetView]);

  // 60fps Canvas Renderer
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || !viewRange || !detail) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const rafId = window.requestAnimationFrame(() => {
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const width = canvasWidth;
      const height = CANVAS_HEIGHT;
      if (canvas.width !== Math.floor(width * dpr) || canvas.height !== Math.floor(height * dpr)) {
        canvas.width = Math.floor(width * dpr);
        canvas.height = Math.floor(height * dpr);
      }
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

      const [vStart, vEnd] = viewRange;
      const vSpan = Math.max(1, vEnd - vStart);
      const plotW = Math.max(1, width - LEFT_GUTTER - RIGHT_GUTTER);
      const xOf = (t: number) => LEFT_GUTTER + ((t - vStart) / vSpan) * plotW;

      // Clear background
      ctx.fillStyle = "#ffffff";
      ctx.fillRect(0, 0, width, height);

      // Draw track backdrops & y-axis labels
      const drawTrackFrame = (
        top: number,
        h: number,
        title: string,
        unit: string,
        yMin: number,
        yMax: number,
        ticks: number[],
      ) => {
        ctx.fillStyle = "#f8fafc";
        ctx.fillRect(LEFT_GUTTER, top, plotW, h);
        ctx.strokeStyle = "#e2e8f0";
        ctx.lineWidth = 1;
        ctx.strokeRect(LEFT_GUTTER + 0.5, top + 0.5, plotW - 1, h - 1);

        ctx.font = "10px -apple-system, BlinkMacSystemFont, sans-serif";
        ctx.textAlign = "right";
        ctx.fillStyle = "#64748b";
        for (const tv of ticks) {
          const y = top + h - ((tv - yMin) / (yMax - yMin)) * h;
          ctx.beginPath();
          ctx.moveTo(LEFT_GUTTER, Math.round(y) + 0.5);
          ctx.lineTo(LEFT_GUTTER + plotW, Math.round(y) + 0.5);
          ctx.strokeStyle = tv === 0 ? "#94a3b8" : "#e2e8f0";
          ctx.stroke();
          ctx.fillText(String(tv), LEFT_GUTTER - 6, y + 3);
        }

        // Track title badge
        ctx.textAlign = "left";
        ctx.fillStyle = "#334155";
        ctx.font = "600 10.5px -apple-system, BlinkMacSystemFont, sans-serif";
        ctx.fillText(`${title} (${unit})`, LEFT_GUTTER + 8, top + 14);
      };

      // Events header strip
      ctx.fillStyle = "#f8fafc";
      ctx.fillRect(LEFT_GUTTER, TRACK_LAYOUT.events.top, plotW, TRACK_LAYOUT.events.height);
      ctx.strokeStyle = "#e2e8f0";
      ctx.strokeRect(LEFT_GUTTER + 0.5, TRACK_LAYOUT.events.top + 0.5, plotW - 1, TRACK_LAYOUT.events.height - 1);
      ctx.fillStyle = "#475569";
      ctx.font = "600 10px -apple-system, BlinkMacSystemFont, sans-serif";
      ctx.textAlign = "right";
      ctx.fillText("EVENTS", LEFT_GUTTER - 8, TRACK_LAYOUT.events.top + 25);

      const flowMin = -65;
      const flowMax = 65;
      drawTrackFrame(TRACK_LAYOUT.flow.top, TRACK_LAYOUT.flow.height, "Patient Flow", "L/min", flowMin, flowMax, [
        -60, -30, 0, 30, 60,
      ]);

      const pressMin = 3;
      const pressMax = 18;
      drawTrackFrame(
        TRACK_LAYOUT.pressure.top,
        TRACK_LAYOUT.pressure.height,
        "Mask & Therapy Pressure",
        "cmH₂O",
        pressMin,
        pressMax,
        [4, 8, 12, 16],
      );

      const leakMin = 0;
      const leakMax = 65;
      drawTrackFrame(TRACK_LAYOUT.leak.top, TRACK_LAYOUT.leak.height, "Total & Unintentional Leak", "L/min", leakMin, leakMax, [
        0, 20, 40, 60,
      ]);

      // Vertical time gridlines & labels
      const includeSec = vSpan <= 10 * 60 * 1000;
      const tickCount = Math.max(4, Math.min(10, Math.floor(plotW / 100)));
      ctx.font = "10px ui-monospace, SFMono-Regular, Menlo, monospace";
      ctx.textAlign = "center";
      for (let i = 0; i <= tickCount; i++) {
        const t = vStart + (i / tickCount) * vSpan;
        const x = Math.round(xOf(t)) + 0.5;
        ctx.strokeStyle = "rgba(148,163,184,0.22)";
        ctx.beginPath();
        ctx.moveTo(x, TRACK_LAYOUT.events.top);
        ctx.lineTo(x, TRACK_LAYOUT.leak.top + TRACK_LAYOUT.leak.height);
        ctx.stroke();
        ctx.fillStyle = "#475569";
        ctx.fillText(fmtClock(t, includeSec), x, TRACK_LAYOUT.axisTop + 14);
      }

      // Clip plot area for signal curves
      ctx.save();
      ctx.beginPath();
      ctx.rect(LEFT_GUTTER, 0, plotW, height);
      ctx.clip();

      // 1. Draw Blower-Off spans (subtle hatched tint)
      for (const sl of detail.slices) {
        if (sl.status === 1) continue;
        if (sl.end_ms < vStart || sl.start_ms > vEnd) continue;
        const x1 = xOf(sl.start_ms);
        const x2 = xOf(sl.end_ms);
        ctx.fillStyle = "rgba(15, 23, 42, 0.08)";
        ctx.fillRect(x1, TRACK_LAYOUT.flow.top, Math.max(2, x2 - x1), TRACK_LAYOUT.leak.top + TRACK_LAYOUT.leak.height - TRACK_LAYOUT.flow.top);
      }

      // 2. Draw Respiratory Events in top strip & subtle highlight curtains in Flow
      const visibleEvents = detail.events.filter((ev) => ev.end_ms >= vStart && ev.start_ms <= vEnd);
      for (const ev of visibleEvents) {
        const style = EVENT_COLORS[ev.event_type] ?? EVENT_COLORS.OA;
        const xStart = xOf(ev.start_ms);
        const xEnd = xOf(ev.end_ms);
        const w = Math.max(3, xEnd - xStart);

        // Curtain on flow track for AHI events
        if (ev.counts_for_ahi) {
          ctx.fillStyle = style.bg;
          ctx.fillRect(xStart, TRACK_LAYOUT.flow.top, w, TRACK_LAYOUT.flow.height);
        }

        // Badge bar in Events strip
        ctx.fillStyle = style.stroke;
        const barY = ev.counts_for_ahi ? TRACK_LAYOUT.events.top + 6 : TRACK_LAYOUT.events.top + 24;
        const barH = ev.counts_for_ahi ? 14 : 10;
        ctx.fillRect(xStart, barY, w, barH);

        if (vSpan <= 15 * 60 * 1000 && ev.counts_for_ahi) {
          ctx.fillStyle = "#ffffff";
          ctx.font = "700 9px -apple-system, sans-serif";
          ctx.textAlign = "left";
          const label = ev.duration_sec > 0 ? `${ev.event_type} ${ev.duration_sec.toFixed(0)}s` : ev.event_type;
          if (w > 22) {
            ctx.fillText(label, xStart + 3, barY + 10);
          } else {
            ctx.fillStyle = style.stroke;
            ctx.fillText(ev.event_type, xStart + w + 2, barY + 10);
          }
        }
      }

      // Helper to render either raw or envelope WaveformTrack
      const drawSignal = (
        track: WaveformTrack | undefined,
        top: number,
        h: number,
        yMin: number,
        yMax: number,
        strokeColor: string,
        fillEnvelopeColor: string,
        lineWidth = 1.4,
        fillZeroBaseline = false,
      ) => {
        if (!track || track.mode === "empty" || track.count === 0) return;
        const yOf = (val: number) => {
          const clamped = Math.max(yMin, Math.min(yMax, val));
          return top + h - ((clamped - yMin) / (yMax - yMin)) * h;
        };

        if (track.mode === "raw") {
          const zeroY = yOf(0);
          ctx.strokeStyle = strokeColor;
          ctx.lineWidth = lineWidth;
          ctx.beginPath();
          let started = false;
          for (let i = 0; i < track.count; i++) {
            const val = track.values[i];
            const t = track.start_ms + i * track.step_ms;
            if (t < vStart - track.step_ms * 2 || t > vEnd + track.step_ms * 2) continue;
            if (val == null) {
              started = false;
              continue;
            }
            const x = xOf(t);
            const y = yOf(val);
            if (!started) {
              ctx.moveTo(x, y);
              started = true;
            } else {
              ctx.lineTo(x, y);
            }
          }
          ctx.stroke();

          if (fillZeroBaseline) {
            ctx.fillStyle = fillEnvelopeColor;
            ctx.beginPath();
            let inRun = false;
            let runStartX = 0;
            let lastX = 0;
            for (let i = 0; i < track.count; i++) {
              const val = track.values[i];
              const t = track.start_ms + i * track.step_ms;
              if (t < vStart - track.step_ms * 2 || t > vEnd + track.step_ms * 2) continue;
              const x = xOf(t);
              if (val != null && val > 0) {
                if (!inRun) {
                  ctx.moveTo(x, zeroY);
                  runStartX = x;
                  inRun = true;
                }
                ctx.lineTo(x, yOf(val));
                lastX = x;
              } else if (inRun) {
                ctx.lineTo(lastX, zeroY);
                ctx.lineTo(runStartX, zeroY);
                inRun = false;
              }
            }
            if (inRun) {
              ctx.lineTo(lastX, zeroY);
              ctx.lineTo(runStartX, zeroY);
            }
            ctx.fill();
          }
          return;
        }

        // Envelope mode (overview_1s min/max vertical bars + avg polyline)
        ctx.fillStyle = fillEnvelopeColor;
        const pxW = Math.max(1.2, (track.step_ms / vSpan) * plotW);
        for (let i = 0; i < track.count; i++) {
          const mn = track.min[i];
          const mx = track.max[i];
          if (mn == null || mx == null) continue;
          const t = track.start_ms + i * track.step_ms;
          if (t < vStart - track.step_ms || t > vEnd + track.step_ms) continue;
          const x = xOf(t);
          const yTop = yOf(mx);
          const yBot = yOf(mn);
          ctx.fillRect(x, yTop, pxW, Math.max(1.2, yBot - yTop));
        }

        ctx.strokeStyle = strokeColor;
        ctx.lineWidth = lineWidth;
        ctx.beginPath();
        let started = false;
        for (let i = 0; i < track.count; i++) {
          const avg = track.avg[i];
          const t = track.start_ms + i * track.step_ms;
          if (t < vStart - track.step_ms || t > vEnd + track.step_ms) continue;
          if (avg == null) {
            started = false;
            continue;
          }
          const x = xOf(t);
          const y = yOf(avg);
          if (!started) {
            ctx.moveTo(x, y);
            started = true;
          } else {
            ctx.lineTo(x, y);
          }
        }
        ctx.stroke();
      };

      if (wfData) {
        if (wfData.tracks.flow?.mode === "empty") {
          const msg =
            "1-min Bluetooth session — Breath-by-breath Flow requires SD card or live BLE capture · Pressure, Leak & Events shown below";
          ctx.font = "500 11.5px -apple-system, BlinkMacSystemFont, sans-serif";
          const tw = ctx.measureText(msg).width;
          const cx = LEFT_GUTTER + plotW / 2;
          const cy = TRACK_LAYOUT.flow.top + TRACK_LAYOUT.flow.height / 2;
          ctx.fillStyle = "rgba(248, 250, 252, 0.92)";
          ctx.fillRect(cx - tw / 2 - 10, cy - 11, tw + 20, 22);
          ctx.fillStyle = "#475569";
          ctx.textAlign = "center";
          ctx.fillText(msg, cx, cy + 4);
        } else {
          drawSignal(
            wfData.tracks.flow,
            TRACK_LAYOUT.flow.top,
            TRACK_LAYOUT.flow.height,
            flowMin,
            flowMax,
            "#0284c7",
            "rgba(14, 165, 233, 0.22)",
            1.4,
            true,
          );
        }
        drawSignal(
          wfData.tracks.mask_pressure,
          TRACK_LAYOUT.pressure.top,
          TRACK_LAYOUT.pressure.height,
          pressMin,
          pressMax,
          "rgba(6, 182, 212, 0.72)",
          "rgba(6, 182, 212, 0.16)",
          1.0,
        );
        drawSignal(
          wfData.tracks.therapy_pressure,
          TRACK_LAYOUT.pressure.top,
          TRACK_LAYOUT.pressure.height,
          pressMin,
          pressMax,
          "#1d4ed8",
          "rgba(29, 78, 216, 0.14)",
          1.9,
        );
        drawSignal(
          wfData.tracks.leak_total,
          TRACK_LAYOUT.leak.top,
          TRACK_LAYOUT.leak.height,
          leakMin,
          leakMax,
          "#94a3b8",
          "rgba(148, 163, 184, 0.18)",
          1.1,
        );
        drawSignal(
          wfData.tracks.leak_unintentional,
          TRACK_LAYOUT.leak.top,
          TRACK_LAYOUT.leak.height,
          leakMin,
          leakMax,
          "#7c3aed",
          "rgba(124, 58, 237, 0.22)",
          1.5,
        );

        // 24 L/min large-leak reference line
        const yLL =
          TRACK_LAYOUT.leak.top +
          TRACK_LAYOUT.leak.height -
          ((24 - leakMin) / (leakMax - leakMin)) * TRACK_LAYOUT.leak.height;
        ctx.save();
        ctx.setLineDash([4, 3]);
        ctx.strokeStyle = "#f97316";
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(LEFT_GUTTER, yLL);
        ctx.lineTo(LEFT_GUTTER + plotW, yLL);
        ctx.stroke();
        ctx.restore();
      }

      // Hover crosshair
      if (hoverMs != null && hoverMs >= vStart && hoverMs <= vEnd) {
        const cx = Math.round(xOf(hoverMs)) + 0.5;
        ctx.strokeStyle = "rgba(15, 23, 42, 0.55)";
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(cx, TRACK_LAYOUT.events.top);
        ctx.lineTo(cx, TRACK_LAYOUT.leak.top + TRACK_LAYOUT.leak.height);
        ctx.stroke();
      }

      ctx.restore();
    });

    return () => window.cancelAnimationFrame(rafId);
  }, [wfData, viewRange, detail, canvasWidth, hoverMs]);

  const filteredEvents = useMemo(() => {
    if (!detail) return [];
    return detail.events.filter((ev) => {
      if (eventFilter === "ALL") return true;
      if (eventFilter === "AHI") return ev.counts_for_ahi === 1;
      if (eventFilter === "APNEA") return ev.event_type === "OA" || ev.event_type === "CA";
      if (eventFilter === "HYP") return ev.event_type === "OH" || ev.event_type === "CH";
      return ev.counts_for_ahi === 0;
    });
  }, [detail, eventFilter]);

  function zoomToDuration(durationMs: number) {
    if (!detail || !viewRange) return;
    const mid = (viewRange[0] + viewRange[1]) / 2;
    clampAndSetView(mid - durationMs / 2, mid + durationMs / 2);
  }

  function jumpToEvent(ev: RespiratoryEvent) {
    const center = (ev.start_ms + ev.end_ms) / 2;
    const halfWin = detail?.session.source_type === "ble" ? 7.5 * 60_000 : 30_000;
    clampAndSetView(center - halfWin, center + halfWin);
  }

  if (wfSessions.length === 0) {
    return (
      <div className="rounded-xl border border-slate-200 bg-white p-10 text-center">
        <Activity className="mx-auto mb-3 h-10 w-10 text-slate-300" />
        <h3 className="text-base font-semibold text-slate-800">No Session Timelines Yet</h3>
        <p className="mx-auto mt-1 max-w-md text-sm text-slate-500">
          Click <strong>Sync Bluetooth</strong> to pull 1-minute pressure, leak, and event timelines directly from your
          SEFAM Néa Auto, or drop an SD card folder (`1265R/...`) for 10 Hz breath-by-breath flow waveforms.
        </p>
      </div>
    );
  }

  const readoutFlow = hoverMs != null ? sampleTrackAt(wfData?.tracks.flow, hoverMs) : null;
  const readoutMaskP = hoverMs != null ? sampleTrackAt(wfData?.tracks.mask_pressure, hoverMs) : null;
  const readoutTherP = hoverMs != null ? sampleTrackAt(wfData?.tracks.therapy_pressure, hoverMs) : null;
  const readoutLeakU = hoverMs != null ? sampleTrackAt(wfData?.tracks.leak_unintentional, hoverMs) : null;
  const readoutLeakT = hoverMs != null ? sampleTrackAt(wfData?.tracks.leak_total, hoverMs) : null;

  return (
    <div className="space-y-4">
      {/* Controls Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white p-3 shadow-xs">
        <div className="flex flex-wrap items-center gap-2">
          <label className="text-xs font-medium text-slate-500">Session:</label>
          <select
            value={activeId ?? ""}
            onChange={(e) => onSelectSession(Number(e.target.value))}
            className="rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs font-medium text-slate-800"
          >
            {wfSessions.map((s) => (
              <option key={s.id} value={s.id}>
                {s.sleep_date} ({s.source_type === "ble" ? "BLE 1-min" : s.dir_name || "SD"}) ·{" "}
                {formatHours(s.usage_seconds / 3600)} · AHI {formatNum(s.ahi, 2)}
              </option>
            ))}
          </select>

          {viewRange && (
            <span className="rounded-md bg-sky-50 px-2 py-1 text-xs font-semibold text-sky-700">
              Window: {fmtWindowSpan(viewRange[1] - viewRange[0])}
              {wfData?.tracks.flow?.mode === "raw"
                ? " · 10 Hz Raw"
                : detail?.session.source_type === "ble" || wfData?.tracks.flow?.mode === "empty"
                  ? " · 1-min BLE"
                  : " · 1s Envelope"}
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-1">
          {[
            { label: "Full", ms: detail ? detail.session.end_time_ms - detail.session.start_time_ms : 28_800_000 },
            { label: "2h", ms: 2 * 3600 * 1000 },
            { label: "30m", ms: 30 * 60 * 1000 },
            { label: "5m", ms: 5 * 60 * 1000 },
            { label: "1m", ms: 60 * 1000 },
            { label: "15s", ms: 15 * 1000 },
            { label: "10s", ms: 10 * 1000 },
          ].map((preset) => (
            <button
              key={preset.label}
              type="button"
              onClick={() =>
                preset.label === "Full" && detail
                  ? clampAndSetView(detail.session.start_time_ms, detail.session.end_time_ms)
                  : zoomToDuration(preset.ms)
              }
              className="rounded-md border border-slate-200 bg-white px-2 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-100"
            >
              {preset.label}
            </button>
          ))}
          <button
            type="button"
            title="Zoom in"
            onClick={() => viewRange && zoomToDuration((viewRange[1] - viewRange[0]) * 0.5)}
            className="ml-1 rounded-md border border-slate-200 p-1 text-slate-600 hover:bg-slate-100"
          >
            <ZoomIn className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            title="Zoom out"
            onClick={() => viewRange && zoomToDuration((viewRange[1] - viewRange[0]) * 2)}
            className="rounded-md border border-slate-200 p-1 text-slate-600 hover:bg-slate-100"
          >
            <ZoomOut className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            title="Reset zoom"
            onClick={() => detail && clampAndSetView(detail.session.start_time_ms, detail.session.end_time_ms)}
            className="rounded-md border border-slate-200 p-1 text-slate-600 hover:bg-slate-100"
          >
            <RotateCcw className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      {/* Main Grid: Canvas + Event Navigator */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-4">
        <div className="xl:col-span-3 rounded-xl border border-slate-200 bg-white p-3 shadow-xs">
          {/* Live Crosshair Readout */}
          <div className="mb-2 flex flex-wrap items-center justify-between gap-2 rounded-lg bg-slate-50 px-3 py-1.5 text-xs">
            <div className="flex flex-wrap items-center gap-4 font-mono text-[11px]">
              <span className="font-semibold text-slate-800">
                {hoverMs != null ? fmtClock(hoverMs, true) : "Hover or scroll to zoom · drag to pan"}
              </span>
              <span className="text-sky-700">Flow: {formatNum(readoutFlow, 1)} L/m</span>
              <span className="text-blue-700">
                Press: {formatNum(readoutTherP, 1)} (mask {formatNum(readoutMaskP, 1)}) cmH₂O
              </span>
              <span className="text-violet-700">
                Leak: {formatNum(readoutLeakU, 1)} (tot {formatNum(readoutLeakT, 1)}) L/m
              </span>
            </div>
            <span className="inline-flex items-center gap-1 text-[11px] text-slate-400">
              <Maximize2 className="h-3 w-3" /> Double-click to reset
            </span>
          </div>

          <div ref={containerRef} className="relative w-full overflow-hidden rounded-lg">
            {loading && (
              <div className="absolute inset-0 z-10 flex items-center justify-center bg-white/70 text-xs font-medium text-slate-600">
                Loading session waveforms...
              </div>
            )}
            <canvas
              ref={canvasRef}
              style={{ width: `${canvasWidth}px`, height: `${CANVAS_HEIGHT}px` }}
              className="block cursor-crosshair select-none"
              onMouseDown={(e) => {
                if (!viewRange) return;
                dragRef.current = {
                  active: true,
                  startX: e.clientX,
                  origStart: viewRange[0],
                  origEnd: viewRange[1],
                };
              }}
              onMouseMove={(e) => {
                if (!viewRange || !canvasRef.current) return;
                const rect = canvasRef.current.getBoundingClientRect();
                const plotW = Math.max(1, rect.width - LEFT_GUTTER - RIGHT_GUTTER);
                if (dragRef.current.active) {
                  const dx = e.clientX - dragRef.current.startX;
                  const origSpan = dragRef.current.origEnd - dragRef.current.origStart;
                  const shiftMs = -(dx / plotW) * origSpan;
                  clampAndSetView(dragRef.current.origStart + shiftMs, dragRef.current.origEnd + shiftMs);
                  return;
                }
                const relX = (e.clientX - rect.left - LEFT_GUTTER) / plotW;
                if (relX >= 0 && relX <= 1) {
                  setHoverMs(viewRange[0] + relX * (viewRange[1] - viewRange[0]));
                } else {
                  setHoverMs(null);
                }
              }}
              onMouseUp={() => {
                dragRef.current.active = false;
              }}
              onMouseLeave={() => {
                dragRef.current.active = false;
                setHoverMs(null);
              }}
              onDoubleClick={() => {
                if (detail) clampAndSetView(detail.session.start_time_ms, detail.session.end_time_ms);
              }}
            />
          </div>

          {/* Legend */}
          <div className="mt-2 flex flex-wrap items-center gap-3 text-[11px] text-slate-500">
            {Object.entries(EVENT_COLORS).map(([k, v]) => (
              <span key={k} className="inline-flex items-center gap-1">
                <span className="inline-block h-2.5 w-2.5 rounded-xs" style={{ backgroundColor: v.stroke }} />
                {k}
              </span>
            ))}
            <span className="ml-auto">
              Resp Rate: <strong>{formatNum(detail?.session.resp_rate_median, 1)}</strong> bpm · Tidal Vol:{" "}
              <strong>{formatNum(detail?.session.tidal_volume_median, 0)}</strong> mL · Min Vent:{" "}
              <strong>{formatNum(detail?.session.minute_vent_median, 2)}</strong> L/min
            </span>
          </div>
        </div>

        {/* Event Jump Sidebar */}
        <div className="flex h-[568px] flex-col rounded-xl border border-slate-200 bg-white p-3 shadow-xs">
          <div className="mb-2 flex items-center justify-between">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-600">
              Scored Events ({filteredEvents.length})
            </h3>
          </div>
          <div className="mb-2 flex flex-wrap gap-1">
            {(
              [
                ["AHI", "AHI"],
                ["APNEA", "OA/CA"],
                ["HYP", "OH/CH"],
                ["OTHER", "FL/Snore"],
                ["ALL", "All"],
              ] as const
            ).map(([key, label]) => (
              <button
                key={key}
                type="button"
                onClick={() => setEventFilter(key)}
                className={`rounded-md px-2 py-0.5 text-[11px] font-medium ${
                  eventFilter === key ? "bg-slate-900 text-white" : "bg-slate-100 text-slate-600 hover:bg-slate-200"
                }`}
              >
                {label}
              </button>
            ))}
          </div>

          <div className="flex-1 space-y-1 overflow-y-auto pr-1">
            {filteredEvents.length === 0 ? (
              <p className="py-6 text-center text-xs text-slate-400">No events in this filter</p>
            ) : (
              filteredEvents.map((ev) => {
                const style = EVENT_COLORS[ev.event_type] ?? EVENT_COLORS.OA;
                return (
                  <button
                    key={ev.id}
                    type="button"
                    onClick={() => jumpToEvent(ev)}
                    className="flex w-full items-center justify-between rounded-lg border border-slate-100 px-2.5 py-1.5 text-left hover:border-sky-300 hover:bg-sky-50/50"
                  >
                    <div className="flex items-center gap-2">
                      <span
                        className="inline-block rounded-xs px-1.5 py-0.5 text-[10px] font-bold text-white"
                        style={{ backgroundColor: style.stroke }}
                      >
                        {ev.event_type}
                      </span>
                      <span className="font-mono text-xs text-slate-700">{fmtClock(ev.end_ms, true)}</span>
                    </div>
                    <span className="text-[11px] text-slate-500">
                      {ev.duration_sec > 0 ? `${ev.duration_sec.toFixed(1)}s` : "flag"}
                    </span>
                  </button>
                );
              })
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
