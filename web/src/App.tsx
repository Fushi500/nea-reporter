import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  BarChart3,
  Bluetooth,
  Calendar,
  Droplets,
  FileText,
  Gauge,
  HeartPulse,
  Loader2,
  Settings2,
  UploadCloud,
  Wind,
} from "lucide-react";
import {
  extractDroppedItems,
  fetchReport,
  fetchSessions,
  formatHours,
  formatNum,
  triggerBleSync,
  uploadDroppedFiles,
} from "./api";
import { ImportModal } from "./components/ImportModal";
import { PhysicianReport } from "./components/PhysicianReport";
import { TrendCharts } from "./components/TrendCharts";
import { WaveformViewer } from "./components/WaveformViewer";
import type { ReportPayload, SessionRecord } from "./types";

type ActiveTab = "overview" | "waveforms" | "physician";
type RangePreset = "7" | "30" | "90" | "all" | "custom";

function sourceBadge(src: string): { label: string; cls: string } {
  switch (src) {
    case "sd_card":
      return { label: "SD Card", cls: "bg-sky-100 text-sky-800" };
    case "ezshare":
      return { label: "ez Share Wi-Fi", cls: "bg-indigo-100 text-indigo-800" };
    case "access_lite":
      return { label: "Access Lite", cls: "bg-amber-100 text-amber-800" };
    case "ble":
      return { label: "Bluetooth (1-min)", cls: "bg-violet-100 text-violet-800" };
    default:
      return { label: src, cls: "bg-slate-100 text-slate-700" };
  }
}

function ahiSeverityBadge(ahi: number): { label: string; cls: string } {
  if (ahi < 5.0) return { label: "Normal (<5)", cls: "bg-emerald-100 text-emerald-800" };
  if (ahi < 15.0) return { label: "Mild (5–15)", cls: "bg-amber-100 text-amber-800" };
  if (ahi < 30.0) return { label: "Moderate (15–30)", cls: "bg-orange-100 text-orange-800" };
  return { label: "Severe (≥30)", cls: "bg-rose-100 text-rose-800" };
}

export default function App() {
  const [tab, setTab] = useState<ActiveTab>("overview");
  const [preset, setPreset] = useState<RangePreset>("30");
  const [customStart, setCustomStart] = useState("");
  const [customEnd, setCustomEnd] = useState("");

  const [report, setReport] = useState<ReportPayload | null>(null);
  const [sessions, setSessions] = useState<SessionRecord[]>([]);
  const [selectedSessionId, setSelectedSessionId] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [importOpen, setImportOpen] = useState(false);
  const [bleSyncing, setBleSyncing] = useState(false);
  const [globalDropActive, setGlobalDropActive] = useState(false);
  const [toast, setToast] = useState<string | null>(null);

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const reportParams =
        preset === "custom" && customStart && customEnd
          ? { start: customStart, end: customEnd }
          : preset === "all"
            ? {}
            : { days: Number(preset) };

      const [rep, sessRes] = await Promise.all([
        fetchReport(reportParams),
        fetchSessions({ limit: 180 }),
      ]);
      setReport(rep);
      setSessions(sessRes.sessions);
      if (rep.range.start_date && !customStart) setCustomStart(rep.range.start_date);
      if (rep.range.end_date && !customEnd) setCustomEnd(rep.range.end_date);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load data from local API");
    } finally {
      setLoading(false);
    }
  }, [preset, customStart, customEnd]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  // Global window drag-and-drop handler so dropping an SD folder anywhere imports immediately
  useEffect(() => {
    let depth = 0;
    const onDragEnter = (e: DragEvent) => {
      if (!e.dataTransfer?.types?.includes("Files")) return;
      depth += 1;
      setGlobalDropActive(true);
    };
    const onDragOver = (e: DragEvent) => {
      if (!e.dataTransfer?.types?.includes("Files")) return;
      e.preventDefault();
    };
    const onDragLeave = () => {
      depth = Math.max(0, depth - 1);
      if (depth === 0) setGlobalDropActive(false);
    };
    const onDrop = async (e: DragEvent) => {
      e.preventDefault();
      depth = 0;
      setGlobalDropActive(false);
      if (!e.dataTransfer) return;
      const items = await extractDroppedItems(e.dataTransfer);
      if (!items.length) return;
      setToast(`Importing ${items.length} dropped file(s)...`);
      try {
        const res = await uploadDroppedFiles(items);
        setToast(
          `Imported (${res.kind}): +${res.sessions_added} added, ~${res.sessions_updated} updated, =${res.sessions_skipped} skipped`,
        );
        await loadData();
      } catch (err) {
        setToast(`Import error: ${err instanceof Error ? err.message : "unknown"}`);
      }
      window.setTimeout(() => setToast(null), 5000);
    };

    window.addEventListener("dragenter", onDragEnter);
    window.addEventListener("dragover", onDragOver);
    window.addEventListener("dragleave", onDragLeave);
    window.addEventListener("drop", onDrop);
    return () => {
      window.removeEventListener("dragenter", onDragEnter);
      window.removeEventListener("dragover", onDragOver);
      window.removeEventListener("dragleave", onDragLeave);
      window.removeEventListener("drop", onDrop);
    };
  }, [loadData]);

  async function handleQuickBleSync() {
    if (bleSyncing) return;
    setBleSyncing(true);
    setError(null);
    setToast("Connecting to SEFAM Néa Auto over Bluetooth...");
    try {
      const res = await triggerBleSync({ maxSessions: 100 });
      setToast(
        `Bluetooth synced (${res.device_serial || "Néa Auto"}): +${res.sessions_added} added, ~${res.sessions_updated} updated, =${res.sessions_skipped} skipped`,
      );
      await loadData();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Bluetooth sync failed";
      setError(msg);
      setToast(`Bluetooth sync failed: ${msg}`);
    } finally {
      setBleSyncing(false);
      window.setTimeout(() => setToast(null), 6500);
    }
  }

  function openWaveformsForDate(sleepDate: string) {
    const match = sessions.find((s) => s.sleep_date === sleepDate && s.has_waveforms === 1);
    if (match) {
      setSelectedSessionId(match.id);
      setTab("waveforms");
    }
  }

  const comp = report?.compliance;
  const ahi = report?.ahi_breakdown;
  const press = report?.pressure;
  const leak = report?.leak;
  const cfg = report?.latest_settings;
  const dev = report?.device;

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      {/* Global Drag & Drop Overlay */}
      {globalDropActive && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-sky-900/60 backdrop-blur-xs no-print">
          <div className="rounded-2xl border-2 border-dashed border-white bg-sky-950/80 px-12 py-10 text-center text-white shadow-2xl">
            <UploadCloud className="mx-auto mb-3 h-12 w-12 text-sky-300" />
            <p className="text-lg font-semibold">Drop SEFAM SD Card Folder or Access Lite Report</p>
            <p className="mt-1 text-xs text-sky-200">
              Supports `1265R/` SD folders, raw `DATA_nnn` files, `.zip`, `.pdf`, `.csv`, `.txt`
            </p>
          </div>
        </div>
      )}

      {/* Toast Notification */}
      {toast && (
        <div className="fixed right-4 bottom-4 z-50 rounded-xl bg-slate-900 px-4 py-2.5 text-xs font-medium text-white shadow-lg no-print">
          {toast}
        </div>
      )}

      {/* Top App Bar */}
      <header className="sticky top-0 z-30 border-b border-slate-200 bg-white/95 backdrop-blur-xs no-print">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-sky-600 text-white shadow-xs">
              <Wind className="h-5 w-5" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h1 className="text-sm font-bold tracking-tight text-slate-900">SEFAM Néa Auto Reporter</h1>
                <span className="rounded-md bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-slate-600">
                  REF M-117012
                </span>
              </div>
              <p className="text-[11px] text-slate-500">
                {dev?.serial ? `Serial ${dev.serial}` : "Local macOS Pipeline"} · Néa H2O (`M-217030-01`)
              </p>
            </div>
          </div>

          <nav className="flex items-center gap-1 rounded-xl bg-slate-100 p-1">
            {(
              [
                { id: "overview", label: "Clinical Overview", icon: BarChart3 },
                { id: "waveforms", label: "Breath Waveforms", icon: Activity },
                { id: "physician", label: "Physician Report", icon: FileText },
              ] as const
            ).map(({ id, label, icon: Icon }) => (
              <button
                key={id}
                type="button"
                onClick={() => setTab(id)}
                className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                  tab === id ? "bg-white text-slate-900 shadow-xs" : "text-slate-600 hover:text-slate-900"
                }`}
              >
                <Icon className="h-3.5 w-3.5" />
                {label}
              </button>
            ))}
          </nav>

          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={bleSyncing}
              onClick={() => void handleQuickBleSync()}
              className="inline-flex items-center gap-1.5 rounded-lg bg-violet-600 px-3.5 py-2 text-xs font-semibold text-white shadow-xs hover:bg-violet-700 disabled:opacity-60"
            >
              {bleSyncing ? <Loader2 className="h-4 w-4 animate-spin" /> : <Bluetooth className="h-4 w-4" />}
              {bleSyncing ? "Syncing BLE..." : "Sync Bluetooth"}
            </button>
            <button
              type="button"
              onClick={() => setImportOpen(true)}
              className="inline-flex items-center gap-1.5 rounded-lg bg-sky-600 px-3.5 py-2 text-xs font-semibold text-white shadow-xs hover:bg-sky-700"
            >
              <UploadCloud className="h-4 w-4" />
              Import Data
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-7xl px-4 py-5 sm:px-6">
        {/* Date Range Toolbar (Overview & Physician Report) */}
        {tab !== "waveforms" && (
          <div className="mb-5 flex flex-wrap items-center justify-between gap-3 no-print">
            <div className="flex flex-wrap items-center gap-1.5">
              <Calendar className="mr-1 h-4 w-4 text-slate-400" />
              {(
                [
                  ["7", "7 Days"],
                  ["30", "30 Days"],
                  ["90", "90 Days"],
                  ["all", "All Time"],
                  ["custom", "Custom"],
                ] as const
              ).map(([key, label]) => (
                <button
                  key={key}
                  type="button"
                  onClick={() => setPreset(key)}
                  className={`rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                    preset === key
                      ? "bg-slate-900 text-white"
                      : "border border-slate-200 bg-white text-slate-600 hover:bg-slate-100"
                  }`}
                >
                  {label}
                </button>
              ))}

              {preset === "custom" && (
                <div className="ml-2 flex items-center gap-1.5">
                  <input
                    type="date"
                    value={customStart}
                    onChange={(e) => setCustomStart(e.target.value)}
                    className="rounded-lg border border-slate-200 bg-white px-2 py-1 text-xs"
                  />
                  <span className="text-xs text-slate-400">→</span>
                  <input
                    type="date"
                    value={customEnd}
                    onChange={(e) => setCustomEnd(e.target.value)}
                    className="rounded-lg border border-slate-200 bg-white px-2 py-1 text-xs"
                  />
                </div>
              )}
            </div>

            {report && !report.empty && (
              <div className="text-xs text-slate-500">
                Showing <strong className="text-slate-800">{report.range.start_date}</strong> to{" "}
                <strong className="text-slate-800">{report.range.end_date}</strong> ({report.range.nights_with_data}{" "}
                nights)
              </div>
            )}
          </div>
        )}

        {error && (
          <div className="mb-4 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800">
            {error}
          </div>
        )}

        {loading && !report ? (
          <div className="py-20 text-center text-sm text-slate-500">Loading sleep therapy data...</div>
        ) : tab === "waveforms" ? (
          <WaveformViewer
            sessions={sessions}
            selectedSessionId={selectedSessionId}
            onSelectSession={setSelectedSessionId}
          />
        ) : tab === "physician" && report ? (
          <PhysicianReport report={report} />
        ) : !report || report.empty || !comp || !ahi || !press || !leak ? (
          <div className="rounded-2xl border-2 border-dashed border-slate-300 bg-white p-12 text-center">
            <UploadCloud className="mx-auto mb-3 h-12 w-12 text-sky-500" />
            <h2 className="text-lg font-semibold text-slate-900">Ready for Your SEFAM Néa Auto Data</h2>
            <p className="mx-auto mt-1 max-w-lg text-sm text-slate-500">
              Click <strong>Sync Over Bluetooth</strong> to pull all stored 1-minute nights directly from your SEFAM Néa
              Auto (no SD card required), or drag and drop an SD folder / Sefam Access Lite report.
            </p>
            <div className="mt-5 flex flex-wrap justify-center gap-3">
              <button
                type="button"
                disabled={bleSyncing}
                onClick={() => void handleQuickBleSync()}
                className="inline-flex items-center gap-2 rounded-xl bg-violet-600 px-5 py-2.5 text-sm font-semibold text-white hover:bg-violet-700 disabled:opacity-60"
              >
                {bleSyncing ? <Loader2 className="h-4 w-4 animate-spin" /> : <Bluetooth className="h-4 w-4" />}
                {bleSyncing ? "Syncing Bluetooth..." : "Sync Over Bluetooth"}
              </button>
              <button
                type="button"
                onClick={() => setImportOpen(true)}
                className="inline-flex items-center gap-2 rounded-xl bg-sky-600 px-5 py-2.5 text-sm font-semibold text-white hover:bg-sky-700"
              >
                <UploadCloud className="h-4 w-4" />
                Import SD Card or Report
              </button>
            </div>
          </div>
        ) : (
          <div className="space-y-5">
            {/* Executive KPI Row */}
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
              {/* KPI 1: AHI */}
              <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
                <div className="flex items-center justify-between">
                  <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-slate-500">
                    <HeartPulse className="h-4 w-4 text-rose-500" />
                    Total AHI
                  </span>
                  <span className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${ahiSeverityBadge(ahi.total_ahi).cls}`}>
                    {ahiSeverityBadge(ahi.total_ahi).label}
                  </span>
                </div>
                <div className="mt-2 flex items-baseline gap-2">
                  <span className="text-3xl font-bold tracking-tight text-slate-900">{ahi.total_ahi.toFixed(2)}</span>
                  <span className="text-xs text-slate-500">events / hr</span>
                </div>
                <div className="mt-2.5 flex flex-wrap gap-1.5 text-[11px]">
                  <span className="rounded-md bg-rose-50 px-1.5 py-0.5 font-medium text-rose-700">
                    OA {ahi.oa_index.toFixed(1)}
                  </span>
                  <span className="rounded-md bg-indigo-50 px-1.5 py-0.5 font-medium text-indigo-700">
                    CA {ahi.ca_index.toFixed(1)}
                  </span>
                  <span className="rounded-md bg-amber-50 px-1.5 py-0.5 font-medium text-amber-800">
                    H {ahi.h_index.toFixed(1)}
                  </span>
                  <span className="rounded-md bg-teal-50 px-1.5 py-0.5 font-medium text-teal-700">
                    RERA {ahi.rera_index.toFixed(1)}
                  </span>
                </div>
                <p className="mt-2 text-[11px] text-slate-400">
                  Excl. CH (Sefam option): {ahi.ahi_no_ch.toFixed(2)} /h · FL {ahi.fl_index.toFixed(1)} · Snore{" "}
                  {ahi.snore_index.toFixed(1)}
                </p>
              </div>

              {/* KPI 2: Compliance */}
              <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
                <div className="flex items-center justify-between">
                  <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-slate-500">
                    <Activity className="h-4 w-4 text-sky-600" />
                    Compliance &amp; Usage
                  </span>
                  <span
                    className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${
                      comp.compliance_pct_used_nights >= 70
                        ? "bg-emerald-100 text-emerald-800"
                        : "bg-amber-100 text-amber-800"
                    }`}
                  >
                    {comp.compliance_pct_used_nights.toFixed(0)}% ≥4h
                  </span>
                </div>
                <div className="mt-2 flex items-baseline gap-2">
                  <span className="text-3xl font-bold tracking-tight text-slate-900">
                    {formatHours(comp.avg_usage_hours)}
                  </span>
                  <span className="text-xs text-slate-500">/ night</span>
                </div>
                <p className="mt-2.5 text-xs text-slate-600">
                  <strong>{comp.nights_ge_4h}</strong> of {report.range.nights_with_data} recorded nights ≥ 4h
                </p>
                <p className="mt-1 text-[11px] text-slate-400">
                  Median {formatHours(comp.median_usage_hours)} · Total {comp.total_usage_hours.toFixed(1)} h
                </p>
              </div>

              {/* KPI 3: Pressure */}
              <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
                <div className="flex items-center justify-between">
                  <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-slate-500">
                    <Gauge className="h-4 w-4 text-blue-600" />
                    Pressure Titration
                  </span>
                  <span className="rounded-full bg-blue-50 px-2 py-0.5 text-[10px] font-bold text-blue-700">
                    {cfg?.therapy_mode || "APAP"}
                  </span>
                </div>
                <div className="mt-2 flex items-baseline gap-2">
                  <span className="text-3xl font-bold tracking-tight text-slate-900">{formatNum(press.p95)}</span>
                  <span className="text-xs text-slate-500">cmH₂O (95th)</span>
                </div>
                <p className="mt-2.5 text-xs text-slate-600">
                  Med <strong>{formatNum(press.median)}</strong> · Min {formatNum(press.min)} · Max{" "}
                  {formatNum(press.max)}
                </p>
                <p className="mt-1 text-[11px] text-slate-400">
                  EPAP Med {formatNum(press.epap_median)} · IPAP Med {formatNum(press.ipap_median)} cmH₂O
                </p>
              </div>

              {/* KPI 4: Leak */}
              <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
                <div className="flex items-center justify-between">
                  <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-slate-500">
                    <Droplets className="h-4 w-4 text-violet-600" />
                    Mask Leak
                  </span>
                  <span
                    className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${
                      leak.large_leak_pct < 5
                        ? "bg-emerald-100 text-emerald-800"
                        : "bg-amber-100 text-amber-800"
                    }`}
                  >
                    LL {leak.large_leak_pct.toFixed(1)}%
                  </span>
                </div>
                <div className="mt-2 flex items-baseline gap-2">
                  <span className="text-3xl font-bold tracking-tight text-slate-900">
                    {formatNum(leak.unintentional_p95)}
                  </span>
                  <span className="text-xs text-slate-500">L/min (95th unint.)</span>
                </div>
                <p className="mt-2.5 text-xs text-slate-600">
                  Unint. Med <strong>{formatNum(leak.unintentional_median)}</strong> L/min
                </p>
                <p className="mt-1 text-[11px] text-slate-400">
                  Total Leak Med {formatNum(leak.total_median)} · P95 {formatNum(leak.total_p95)} L/min
                </p>
              </div>
            </div>

            {/* Active Therapy Settings Strip */}
            {cfg && (
              <div className="flex flex-wrap items-center gap-x-6 gap-y-2 rounded-xl border border-slate-200 bg-white px-4 py-3 text-xs shadow-xs">
                <span className="inline-flex items-center gap-1.5 font-semibold text-slate-800">
                  <Settings2 className="h-4 w-4 text-slate-500" />
                  Latest Néa Settings:
                </span>
                <span>
                  Mode: <strong>{cfg.therapy_mode || "—"}</strong>{" "}
                  {cfg.therapy_mode === "CPAP"
                    ? `(${formatNum(cfg.prescribed_pressure)} cmH₂O)`
                    : cfg.min_pressure != null
                      ? `(${formatNum(cfg.min_pressure)}–${formatNum(cfg.max_pressure)} cmH₂O)`
                      : ""}
                </span>
                <span>
                  Ramp: <strong>{cfg.ramp_mode || "Ramp"} {cfg.ramp_minutes ?? "—"} min</strong>
                </span>
                <span>
                  CC+ Relief: <strong>Level {cfg.comfort_level ?? "—"}</strong>
                </span>
                <span>
                  Néa H2O: <strong>Level {cfg.humidifier_level ?? "—"}</strong>
                </span>
                <span>
                  Mask Vent Setting: <strong>{cfg.mask_leak_setting ? `${cfg.mask_leak_setting} L/min` : "—"}</strong>
                </span>
                <span>
                  Circuit: <strong>{cfg.patient_circuit_mm ? `${cfg.patient_circuit_mm} mm` : "—"}</strong>
                </span>
              </div>
            )}

            {/* 2x2 Interactive Trend Charts */}
            <TrendCharts daily={report.daily} onSelectDate={openWaveformsForDate} />

            {/* Nightly Sessions Table */}
            <div className="rounded-xl border border-slate-200 bg-white shadow-xs">
              <div className="flex items-center justify-between border-b border-slate-200 px-4 py-3">
                <div>
                  <h3 className="text-sm font-semibold text-slate-900">Nightly Sessions Log</h3>
                  <p className="text-xs text-slate-500">
                    Click any Bluetooth (1-min) or SD (10 Hz) session to inspect pressure, leak, and respiratory events
                  </p>
                </div>
                <span className="text-xs font-medium text-slate-500">{sessions.length} total session(s)</span>
              </div>
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="bg-slate-50 text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                    <tr>
                      <th className="px-4 py-2.5">Night</th>
                      <th className="px-3 py-2.5">Source</th>
                      <th className="px-3 py-2.5 text-right">Usage</th>
                      <th className="px-3 py-2.5 text-right">AHI</th>
                      <th className="px-3 py-2.5 text-right">OA / CA / H</th>
                      <th className="px-3 py-2.5 text-right">P Med / P95</th>
                      <th className="px-3 py-2.5 text-right">Leak Med / P95</th>
                      <th className="px-3 py-2.5 text-right">H2O / CC+</th>
                      <th className="px-4 py-2.5 text-right">Waveforms</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {sessions.slice(0, 45).map((s) => {
                      const badge = sourceBadge(s.source_type);
                      return (
                        <tr key={s.id} className="hover:bg-slate-50/80">
                          <td className="px-4 py-2.5 font-mono font-semibold text-slate-800">{s.sleep_date}</td>
                          <td className="px-3 py-2.5">
                            <span className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${badge.cls}`}>
                              {badge.label}
                            </span>
                          </td>
                          <td className="px-3 py-2.5 text-right font-medium">
                            {formatHours(s.usage_seconds / 3600)}
                          </td>
                          <td className="px-3 py-2.5 text-right font-bold text-slate-900">{s.ahi.toFixed(2)}</td>
                          <td className="px-3 py-2.5 text-right text-slate-600">
                            {s.oa_count} / {s.ca_count} / {s.hypopnea_count}
                          </td>
                          <td className="px-3 py-2.5 text-right text-slate-700">
                            {formatNum(s.pressure_median)} / {formatNum(s.pressure_p95)}
                          </td>
                          <td className="px-3 py-2.5 text-right text-slate-700">
                            {formatNum(s.leak_unintentional_median)} / {formatNum(s.leak_unintentional_p95)}
                          </td>
                          <td className="px-3 py-2.5 text-right text-slate-600">
                            {s.humidifier_level ?? "—"} / {s.comfort_level ?? "—"}
                          </td>
                          <td className="px-4 py-2.5 text-right">
                            {s.has_waveforms === 1 ? (
                              <button
                                type="button"
                                onClick={() => {
                                  setSelectedSessionId(s.id);
                                  setTab("waveforms");
                                }}
                                className="rounded-md bg-sky-50 px-2.5 py-1 text-[11px] font-semibold text-sky-700 hover:bg-sky-100"
                              >
                                Inspect →
                              </button>
                            ) : (
                              <span className="text-[11px] text-slate-400">Summary only</span>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        )}
      </main>

      <ImportModal
        open={importOpen}
        onClose={() => setImportOpen(false)}
        onImported={() => {
          void loadData();
        }}
      />
    </div>
  );
}
