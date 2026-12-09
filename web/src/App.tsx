import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  Bluetooth,
  Calendar,
  ChevronRight,
  FileText,
  HardDrive,
  LayoutGrid,
  Loader2,
  Upload,
  UploadCloud,
  Wifi,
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
type TableFilter = "all" | "compliant" | "noncompliant" | "largeleak";
type SortKey = "sleep_date" | "usage_seconds" | "ahi" | "pressure_p95" | "leak_unintentional_p95";

function fmtClockShort(ms: number): string {
  const d = new Date(ms);
  const hh = String(d.getHours()).padStart(2, "0");
  const mm = String(d.getMinutes()).padStart(2, "0");
  return `${hh}:${mm}`;
}

function sourceLabel(src: string): string {
  switch (src) {
    case "sd_card":
      return "SD Card";
    case "ezshare":
      return "ez Share";
    case "access_lite":
      return "Access Lite";
    case "ble":
      return "Bluetooth";
    default:
      return src || "Local";
  }
}

function ahiSeverity(ahi: number): { label: string; pillClass: string } {
  if (ahi < 5.0) return { label: "Normal (<5)", pillClass: "pill-ok" };
  if (ahi < 15.0) return { label: "Mild (5–15)", pillClass: "pill-warn" };
  if (ahi < 30.0) return { label: "Moderate (15–30)", pillClass: "pill-warn" };
  return { label: "Severe (≥30)", pillClass: "pill-bad" };
}

export default function App() {
  const [tab, setTab] = useState<ActiveTab>("overview");
  const [preset, setPreset] = useState<RangePreset>("30");
  const [customStart, setCustomStart] = useState("");
  const [customEnd, setCustomEnd] = useState("");
  const [customDateError, setCustomDateError] = useState<string | null>(null);

  const [report, setReport] = useState<ReportPayload | null>(null);
  const [sessions, setSessions] = useState<SessionRecord[]>([]);
  const [selectedSessionId, setSelectedSessionId] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [tableFilter, setTableFilter] = useState<TableFilter>("all");
  const [tableSort, setTableSort] = useState<{ key: SortKey; dir: "asc" | "desc" }>({
    key: "sleep_date",
    dir: "desc",
  });

  const [importOpen, setImportOpen] = useState(false);
  const [bleSyncing, setBleSyncing] = useState(false);
  const [globalDropActive, setGlobalDropActive] = useState(false);
  const [toast, setToast] = useState<{ title: string; detail?: string; spinning?: boolean } | null>(null);

  const loadData = useCallback(async () => {
    if (preset === "custom" && customStart && customEnd && customStart > customEnd) {
      setCustomDateError("Start date must be on or before end date.");
      return;
    }
    setCustomDateError(null);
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
      if (rep.range.data_min_date && !customStart) setCustomStart(rep.range.data_min_date);
      else if (rep.range.start_date && !customStart) setCustomStart(rep.range.start_date);
      if (rep.range.data_max_date && !customEnd) setCustomEnd(rep.range.data_max_date);
      else if (rep.range.end_date && !customEnd) setCustomEnd(rep.range.end_date);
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
      setToast({
        title: `Importing ${items.length} dropped file(s)...`,
        detail: "Parsing SEFAM Néa Auto headers & waveforms",
        spinning: true,
      });
      try {
        const res = await uploadDroppedFiles(items);
        setToast({
          title: `Import complete (${res.kind})`,
          detail: `+${res.sessions_added} added, ~${res.sessions_updated} updated, =${res.sessions_skipped} skipped`,
        });
        await loadData();
      } catch (err) {
        setToast({
          title: "Import error",
          detail: err instanceof Error ? err.message : "Unknown error",
        });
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
    setToast({
      title: "Syncing over Bluetooth LE...",
      detail: "Looking for SEFAM Néa Auto",
      spinning: true,
    });
    try {
      const res = await triggerBleSync({ maxSessions: 100 });
      setToast({
        title: `Bluetooth synced (${res.device_serial || "Néa Auto"})`,
        detail: `+${res.sessions_added} added, ~${res.sessions_updated} updated, =${res.sessions_skipped} skipped`,
      });
      await loadData();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Bluetooth sync failed";
      setError(msg);
      setToast({ title: "Bluetooth sync failed", detail: msg });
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

  function openWaveformsForSession(session: SessionRecord) {
    if (session.has_waveforms !== 1) return;
    setSelectedSessionId(session.id);
    setTab("waveforms");
  }

  function toggleSort(key: SortKey) {
    setTableSort((prev) =>
      prev.key === key ? { key, dir: prev.dir === "asc" ? "desc" : "asc" } : { key, dir: "desc" },
    );
  }

  // Filter & sort sessions for the Session History table
  const filteredSessions = useMemo(() => {
    let rows = [...sessions];
    if (preset !== "all" && report?.range.start_date && report?.range.end_date) {
      const sDate = report.range.start_date;
      const eDate = report.range.end_date;
      rows = rows.filter((r) => r.sleep_date >= sDate && r.sleep_date <= eDate);
    }
    if (tableFilter === "compliant") {
      rows = rows.filter((r) => r.usage_seconds >= 14_400);
    } else if (tableFilter === "noncompliant") {
      rows = rows.filter((r) => r.usage_seconds < 14_400);
    } else if (tableFilter === "largeleak") {
      rows = rows.filter((r) => r.large_leak_pct > 0);
    }

    const { key, dir } = tableSort;
    rows.sort((a, b) => {
      const va = a[key] ?? -Infinity;
      const vb = b[key] ?? -Infinity;
      const cmp = typeof va === "string" && typeof vb === "string" ? va.localeCompare(vb) : Number(va) - Number(vb);
      return dir === "asc" ? cmp : -cmp;
    });
    return rows;
  }, [sessions, preset, report, tableFilter, tableSort]);

  const comp = report?.compliance;
  const ahi = report?.ahi_breakdown;
  const press = report?.pressure;
  const leak = report?.leak;
  const cfg = report?.latest_settings;
  const dev = report?.device;

  const primarySourceName = useMemo(() => {
    const first = report?.daily[report.daily.length - 1]?.primary_source ?? sessions[0]?.source_type;
    return first ? sourceLabel(first) : "Local DB";
  }, [report, sessions]);

  const totalScoredEvents = ahi ? ahi.counts.oa + ahi.counts.oh + ahi.counts.ca + ahi.counts.ch : 0;
  const epapP95 = press?.epap_p95 ?? cfg?.epap_p95 ?? null;
  const ipapP95 = press?.ipap_p95 ?? cfg?.ipap_p95 ?? null;

  return (
    <div className="min-h-screen bg-[var(--surface)] text-[var(--fg)]">
      {/* Global Drag & Drop Overlay */}
      {globalDropActive && (
        <div className="no-print fixed inset-0 z-50 flex items-center justify-center bg-[#1d1d1f]/60 backdrop-blur-xs">
          <div className="rounded-2xl border-2 border-dashed border-white/80 bg-[#1d1d1f]/90 px-12 py-10 text-center text-white shadow-2xl">
            <UploadCloud className="mx-auto mb-3 h-11 w-11 text-[#5ac8fa]" />
            <p className="text-lg font-semibold">Drop SEFAM SD Card Folder or Access Lite Report</p>
            <p className="mt-1 text-xs text-white/75">
              Supports <span className="mono">1265R/</span> SD folders, raw <span className="mono">DATA_nnn</span>{" "}
              files, <span className="mono">.zip, .pdf, .csv, .txt</span>
            </p>
          </div>
        </div>
      )}

      {/* Floating Toast Notification */}
      {toast && (
        <div
          role="status"
          aria-live="polite"
          className="no-print fixed right-6 bottom-6 z-50 flex max-w-[380px] items-center gap-3 rounded-xl border border-[var(--border)] bg-white px-4 py-3 text-sm text-[var(--fg)] shadow-[var(--elev-raised)]"
        >
          {toast.spinning && (
            <Loader2 className="h-4 w-4 shrink-0 animate-spin text-[var(--accent)]" />
          )}
          <div className="min-w-0 flex-1">
            <div className="text-[13px] font-semibold text-[var(--fg)]">{toast.title}</div>
            {toast.detail && <div className="text-xs text-[var(--muted)]">{toast.detail}</div>}
          </div>
          <button
            type="button"
            onClick={() => setToast(null)}
            className="rounded-full border border-[var(--border-soft)] bg-[var(--surface)] px-2.5 py-1 text-[11px] font-medium text-[var(--fg-2)] hover:bg-white hover:text-[var(--fg)]"
          >
            Dismiss
          </button>
        </div>
      )}

      {/* Sticky Frosted Header */}
      <header className="app-header-frosted no-print sticky top-0 z-40">
        <div className="mx-auto flex max-w-[1320px] flex-wrap items-center justify-between gap-4 px-5 py-3">
          {/* Brand */}
          <div className="flex min-w-0 items-center gap-3">
            <div
              aria-hidden="true"
              className="grid h-[34px] w-[34px] shrink-0 place-items-center rounded-[10px] bg-[var(--fg)] text-white"
            >
              <Activity className="h-[18px] w-[18px]" strokeWidth={2.1} />
            </div>
            <div className="min-w-0">
              <div className="text-[16px] font-semibold leading-tight tracking-[-0.014em] text-[var(--fg)]">
                nea-reporter
              </div>
              <div className="mono truncate text-[12px] leading-tight text-[var(--muted)]">
                {dev?.brand || "SEFAM"} {dev?.model || "Néa Auto"}
                {dev?.firmware ? ` · ${dev.firmware}` : dev?.serial ? ` · SN ${dev.serial}` : ""}
              </div>
            </div>
          </div>

          {/* Segmented Pill Navigation */}
          <nav className="seg-shell" role="tablist" aria-label="Workspace sections">
            {(
              [
                { id: "overview", label: "Clinical Overview", icon: LayoutGrid },
                { id: "waveforms", label: "Breath Waveforms", icon: Activity },
                { id: "physician", label: "Physician Report", icon: FileText },
              ] as const
            ).map(({ id, label, icon: Icon }) => (
              <button
                key={id}
                type="button"
                role="tab"
                aria-selected={tab === id}
                onClick={() => setTab(id)}
                className="seg-btn"
              >
                <Icon className="h-[15px] w-[15px] shrink-0" strokeWidth={1.75} />
                {label}
              </button>
            ))}
          </nav>

          {/* Header Actions */}
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setImportOpen(true)}
              className="inline-flex items-center gap-1.5 rounded-full border border-[var(--border)] bg-white px-3.5 py-2 text-[13.5px] font-medium text-[var(--fg)] transition hover:border-[var(--meta)] hover:bg-[var(--surface-warm)] active:scale-[0.98]"
            >
              <Upload className="h-[15px] w-[15px]" strokeWidth={1.75} />
              Import Data
            </button>
            <button
              type="button"
              disabled={bleSyncing}
              onClick={() => void handleQuickBleSync()}
              className="inline-flex items-center gap-1.5 rounded-full bg-[var(--accent)] px-4 py-2 text-[13.5px] font-medium text-white transition hover:bg-[var(--accent-hover)] active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-55"
            >
              {bleSyncing ? (
                <Loader2 className="h-[15px] w-[15px] animate-spin" />
              ) : (
                <Bluetooth className="h-[15px] w-[15px]" strokeWidth={1.8} />
              )}
              {bleSyncing ? "Syncing..." : "Sync Bluetooth"}
            </button>
          </div>
        </div>
      </header>

      {/* Date Range Context Sub-Bar (Overview & Physician Report) */}
      {tab !== "waveforms" && (
        <div className="no-print border-b border-[var(--border-soft)] bg-[var(--surface-warm)]">
          <div className="mx-auto flex max-w-[1320px] flex-wrap items-center justify-between gap-4 px-5 py-2.5">
            <div className="flex flex-wrap items-center gap-3">
              <div className="preset-shell" role="group" aria-label="Date range presets">
                {(
                  [
                    ["7", "7d"],
                    ["30", "30d"],
                    ["90", "90d"],
                    ["all", "All"],
                    ["custom", "Custom"],
                  ] as const
                ).map(([key, label]) => (
                  <button
                    key={key}
                    type="button"
                    aria-pressed={preset === key}
                    onClick={() => setPreset(key)}
                    className="preset-pill"
                  >
                    {label}
                  </button>
                ))}
              </div>

              {preset === "custom" && (
                <div className="flex flex-wrap items-center gap-2">
                  <label className="inline-flex items-center gap-1.5 text-xs text-[var(--muted)]">
                    <span>From</span>
                    <input
                      type="date"
                      value={customStart}
                      onChange={(e) => setCustomStart(e.target.value)}
                      className="num rounded-lg border border-[var(--border)] bg-white px-2.5 py-1 text-xs text-[var(--fg)] focus:border-[var(--accent)] focus:outline-none"
                    />
                  </label>
                  <label className="inline-flex items-center gap-1.5 text-xs text-[var(--muted)]">
                    <span>To</span>
                    <input
                      type="date"
                      value={customEnd}
                      onChange={(e) => setCustomEnd(e.target.value)}
                      className="num rounded-lg border border-[var(--border)] bg-white px-2.5 py-1 text-xs text-[var(--fg)] focus:border-[var(--accent)] focus:outline-none"
                    />
                  </label>
                  {customDateError && (
                    <span className="text-xs font-medium text-[var(--tone-bad-ink)]">{customDateError}</span>
                  )}
                </div>
              )}
            </div>

            {report && !report.empty && comp && (
              <div className="num flex flex-wrap items-center gap-3 text-xs text-[var(--muted)]">
                <span>
                  {report.range.start_date} – {report.range.end_date}
                </span>
                <span className="h-3 w-px bg-[var(--border)]" aria-hidden="true" />
                <span>
                  {report.range.nights_with_data} night{report.range.nights_with_data === 1 ? "" : "s"} ·{" "}
                  {comp.total_usage_hours.toFixed(1)}h total
                </span>
                <span className="h-3 w-px bg-[var(--border)]" aria-hidden="true" />
                <span>Source: {primarySourceName}</span>
              </div>
            )}
          </div>
        </div>
      )}

      {/* Main Workspace */}
      <main className="mx-auto max-w-[1320px] px-5 pt-6 pb-12 print:max-w-none print:p-0">
        {error && (
          <div className="no-print mb-5 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-[var(--tone-bad-ink)]">
            {error}
          </div>
        )}

        {loading && !report ? (
          <div className="py-24 text-center text-sm text-[var(--muted)]">
            Loading sleep therapy data...
          </div>
        ) : tab === "waveforms" ? (
          <WaveformViewer
            sessions={sessions}
            selectedSessionId={selectedSessionId}
            onSelectSession={setSelectedSessionId}
          />
        ) : tab === "physician" && report ? (
          <PhysicianReport report={report} />
        ) : !report || report.empty || !comp || !ahi || !press || !leak ? (
          <div className="panel-card flex flex-col items-center gap-3 px-6 py-14 text-center">
            <div className="grid h-11 w-11 place-items-center rounded-xl bg-[var(--surface)] text-[var(--muted)]">
              <Calendar className="h-5 w-5" />
            </div>
            <h2 className="text-lg font-semibold text-[var(--fg)]">
              {sessions.length > 0 ? "No therapy nights in selected range" : "Ready for Your SEFAM Néa Auto Data"}
            </h2>
            <p className="max-w-md text-xs leading-relaxed text-[var(--muted)]">
              {sessions.length > 0
                ? "Adjust the date range preset above to view recorded nights, or import newer sessions."
                : "Click Sync Bluetooth to pull stored 1-minute nights directly from your SEFAM Néa Auto, or drop an SD card folder / Access Lite report."}
            </p>
            <div className="mt-2 flex flex-wrap justify-center gap-2.5">
              {sessions.length > 0 && (
                <button
                  type="button"
                  onClick={() => setPreset("all")}
                  className="inline-flex items-center gap-1.5 rounded-full bg-[var(--accent)] px-4 py-2 text-xs font-medium text-white hover:bg-[var(--accent-hover)]"
                >
                  Show All Recorded Nights
                </button>
              )}
              <button
                type="button"
                disabled={bleSyncing}
                onClick={() => void handleQuickBleSync()}
                className="inline-flex items-center gap-1.5 rounded-full bg-[var(--accent)] px-4 py-2 text-xs font-medium text-white hover:bg-[var(--accent-hover)] disabled:opacity-55"
              >
                {bleSyncing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Bluetooth className="h-3.5 w-3.5" />}
                {bleSyncing ? "Syncing..." : "Sync Bluetooth"}
              </button>
              <button
                type="button"
                onClick={() => setImportOpen(true)}
                className="inline-flex items-center gap-1.5 rounded-full border border-[var(--border)] bg-white px-4 py-2 text-xs font-medium text-[var(--fg)] hover:bg-[var(--surface-warm)]"
              >
                <Upload className="h-3.5 w-3.5" />
                Import SD Card or Report
              </button>
            </div>
          </div>
        ) : (
          <div className="space-y-5">
            {/* 4-Card Clinical KPI Strip */}
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
              {/* KPI 1: TOTAL AHI */}
              {(() => {
                const sev = ahiSeverity(ahi.total_ahi);
                return (
                  <article className="panel-card flex flex-col justify-between gap-3 p-5">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[12px] font-semibold uppercase tracking-[0.05em] text-[var(--muted)]">
                        Total AHI
                      </span>
                      <span className={`pill ${sev.pillClass}`}>
                        <span className="pill-dot" aria-hidden="true" />
                        {sev.label}
                      </span>
                    </div>
                    <div className="num flex flex-wrap items-baseline gap-1.5">
                      <span className="text-[34px] font-semibold leading-[1.08] tracking-[-0.025em] text-[var(--fg)]">
                        {ahi.total_ahi.toFixed(2)}
                      </span>
                      <span className="whitespace-nowrap text-sm font-medium text-[var(--muted)]">events/h</span>
                    </div>
                    <div className="num grid grid-cols-3 gap-2 border-t border-[var(--border-soft)] pt-3">
                      <div>
                        <div className="text-[11px] text-[var(--muted)]">OAHI</div>
                        <div className="text-xs font-semibold text-[var(--fg)]">{ahi.oahi.toFixed(2)}</div>
                      </div>
                      <div>
                        <div className="text-[11px] text-[var(--muted)]">CAHI</div>
                        <div className="text-xs font-semibold text-[var(--fg)]">{ahi.cahi.toFixed(2)}</div>
                      </div>
                      <div>
                        <div className="text-[11px] text-[var(--muted)]">Excl. CH</div>
                        <div className="text-xs font-semibold text-[var(--fg)]">{ahi.ahi_no_ch.toFixed(2)}</div>
                      </div>
                    </div>
                  </article>
                );
              })()}

              {/* KPI 2: COMPLIANCE (≥4H) */}
              {(() => {
                const compOk = comp.compliance_pct_used_nights >= 70;
                return (
                  <article className="panel-card flex flex-col justify-between gap-3 p-5">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[12px] font-semibold uppercase tracking-[0.05em] text-[var(--muted)]">
                        Compliance (≥4h)
                      </span>
                      <span className={`pill num ${compOk ? "pill-ok" : "pill-warn"}`}>
                        <span className="pill-dot" aria-hidden="true" />
                        {comp.compliance_pct_used_nights.toFixed(1)}% used
                      </span>
                    </div>
                    <div className="num flex flex-wrap items-baseline gap-1.5">
                      <span className="text-[34px] font-semibold leading-[1.08] tracking-[-0.025em] text-[var(--fg)]">
                        {comp.nights_ge_4h}
                        <span className="font-medium text-[var(--muted)]">/{report.range.nights_with_data}</span>
                      </span>
                      <span className="whitespace-nowrap text-sm font-medium text-[var(--muted)]">nights</span>
                    </div>
                    <div className="num grid grid-cols-3 gap-2 border-t border-[var(--border-soft)] pt-3">
                      <div>
                        <div className="text-[11px] text-[var(--muted)]">Median</div>
                        <div className="whitespace-nowrap text-xs font-semibold text-[var(--fg)]">
                          {formatHours(comp.median_usage_hours)}
                        </div>
                      </div>
                      <div>
                        <div className="text-[11px] text-[var(--muted)]">Average</div>
                        <div className="whitespace-nowrap text-xs font-semibold text-[var(--fg)]">
                          {formatHours(comp.avg_usage_hours)}
                        </div>
                      </div>
                      <div>
                        <div className="text-[11px] text-[var(--muted)]">Period</div>
                        <div className="text-xs font-semibold text-[var(--fg)]">
                          {comp.compliance_pct_period.toFixed(1)}%
                        </div>
                      </div>
                    </div>
                  </article>
                );
              })()}

              {/* KPI 3: PRESSURE (P95) */}
              <article className="panel-card flex flex-col justify-between gap-3 p-5">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[12px] font-semibold uppercase tracking-[0.05em] text-[var(--muted)]">
                    Pressure (p95)
                  </span>
                  <span className="pill pill-neutral num">
                    {cfg?.therapy_mode || "APAP"}{" "}
                    {cfg?.therapy_mode === "CPAP"
                      ? formatNum(cfg.prescribed_pressure, 1)
                      : cfg?.min_pressure != null && cfg?.max_pressure != null
                        ? `${cfg.min_pressure.toFixed(1)}–${cfg.max_pressure.toFixed(1)}`
                        : ""}
                  </span>
                </div>
                <div className="num flex flex-wrap items-baseline gap-1.5">
                  <span className="text-[34px] font-semibold leading-[1.08] tracking-[-0.025em] text-[var(--fg)]">
                    {formatNum(press.p95, 1)}
                  </span>
                  <span className="whitespace-nowrap text-sm font-medium text-[var(--muted)]">cmH₂O</span>
                </div>
                <div className="num grid grid-cols-3 gap-2 border-t border-[var(--border-soft)] pt-3">
                  <div>
                    <div className="text-[11px] text-[var(--muted)]">Median</div>
                    <div className="text-xs font-semibold text-[var(--fg)]">{formatNum(press.median, 2)}</div>
                  </div>
                  <div>
                    <div className="text-[11px] text-[var(--muted)]">EPAP Med</div>
                    <div className="text-xs font-semibold text-[var(--fg)]">{formatNum(press.epap_median, 1)}</div>
                  </div>
                  <div>
                    <div className="text-[11px] text-[var(--muted)]">IPAP Med</div>
                    <div className="text-xs font-semibold text-[var(--fg)]">{formatNum(press.ipap_median, 1)}</div>
                  </div>
                </div>
              </article>

              {/* KPI 4: UNINTENTIONAL LEAK */}
              {(() => {
                const leakOk = (leak.unintentional_p95 ?? 0) < 24 && leak.large_leak_pct < 5;
                return (
                  <article className="panel-card flex flex-col justify-between gap-3 p-5">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[12px] font-semibold uppercase tracking-[0.05em] text-[var(--muted)]">
                        Unintentional Leak
                      </span>
                      <span className={`pill ${leakOk ? "pill-ok" : "pill-warn"}`}>
                        <span className="pill-dot" aria-hidden="true" />
                        {leakOk ? "Good Seal" : "High Leak"}
                      </span>
                    </div>
                    <div className="num flex flex-wrap items-baseline gap-1.5">
                      <span className="text-[34px] font-semibold leading-[1.08] tracking-[-0.025em] text-[var(--fg)]">
                        {formatNum(leak.unintentional_p95, 1)}
                      </span>
                      <span className="whitespace-nowrap text-sm font-medium text-[var(--muted)]">L/min p95</span>
                    </div>
                    <div className="num grid grid-cols-3 gap-2 border-t border-[var(--border-soft)] pt-3">
                      <div>
                        <div className="text-[11px] text-[var(--muted)]">Median</div>
                        <div className="text-xs font-semibold text-[var(--fg)]">
                          {formatNum(leak.unintentional_median, 2)}
                        </div>
                      </div>
                      <div>
                        <div className="text-[11px] text-[var(--muted)]">Total p95</div>
                        <div className="text-xs font-semibold text-[var(--fg)]">{formatNum(leak.total_p95, 1)}</div>
                      </div>
                      <div>
                        <div className="text-[11px] text-[var(--muted)]">Large Leak</div>
                        <div className="text-xs font-semibold text-[var(--fg)]">
                          {leak.large_leak_pct.toFixed(2)}%
                        </div>
                      </div>
                    </div>
                  </article>
                );
              })()}
            </div>

            {/* 2x2 Interactive Trend Charts */}
            <TrendCharts
              daily={report.daily}
              onSelectDate={openWaveformsForDate}
              summaryPressure={press}
              summaryLeak={leak}
              summaryAhiCounts={ahi.counts}
            />

            {/* Side-by-Side Summary Cards: Device Configuration + Event Composition & Ventilation */}
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-[1fr_1.15fr]">
              {/* Left: Device Configuration */}
              <article className="panel-card p-5">
                <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <h2 className="text-[18px] font-semibold leading-tight text-[var(--fg)]">
                      Device Configuration
                    </h2>
                    <p className="mt-0.5 text-xs text-[var(--muted)]">
                      Latest active settings from {dev?.brand || "SEFAM"} {dev?.model || "Néa Auto"}
                    </p>
                  </div>
                  {(dev?.firmware || dev?.serial) && (
                    <span className="pill pill-neutral mono">{dev.firmware || dev.serial}</span>
                  )}
                </div>

                <div className="num grid grid-cols-2 gap-3 sm:grid-cols-3">
                  <div className="setting-cell">
                    <div className="mb-0.5 text-[11px] text-[var(--muted)]">Therapy Mode</div>
                    <div className="text-[13.5px] font-semibold leading-snug text-[var(--fg)]">
                      {cfg?.therapy_mode || "APAP"}{" "}
                      {cfg?.therapy_mode === "CPAP"
                        ? `${formatNum(cfg.prescribed_pressure, 1)} cmH₂O`
                        : cfg?.min_pressure != null && cfg?.max_pressure != null
                          ? `${cfg.min_pressure.toFixed(1)}–${cfg.max_pressure.toFixed(1)} cmH₂O`
                          : ""}
                    </div>
                  </div>
                  <div className="setting-cell">
                    <div className="mb-0.5 text-[11px] text-[var(--muted)]">Ramp</div>
                    <div className="text-[13.5px] font-semibold leading-snug text-[var(--fg)]">
                      {cfg?.ramp_mode || "Ramp"} · {cfg?.ramp_minutes != null ? `${cfg.ramp_minutes} min` : "—"}
                      {cfg?.ramp_pressure != null ? ` @ ${cfg.ramp_pressure.toFixed(1)}` : ""}
                    </div>
                  </div>
                  <div className="setting-cell">
                    <div className="mb-0.5 text-[11px] text-[var(--muted)]">Comfort (CC+)</div>
                    <div className="text-[13.5px] font-semibold leading-snug text-[var(--fg)]">
                      {cfg?.comfort_level != null ? `Level ${cfg.comfort_level}` : "—"}
                    </div>
                  </div>
                  <div className="setting-cell">
                    <div className="mb-0.5 text-[11px] text-[var(--muted)]">Néa H2O Humidifier</div>
                    <div className="text-[13.5px] font-semibold leading-snug text-[var(--fg)]">
                      {cfg?.humidifier_level != null ? `Level ${cfg.humidifier_level}` : "—"}
                    </div>
                  </div>
                  <div className="setting-cell">
                    <div className="mb-0.5 text-[11px] text-[var(--muted)]">Circuit / Mask Leak</div>
                    <div className="text-[13.5px] font-semibold leading-snug text-[var(--fg)]">
                      {cfg?.patient_circuit_mm != null ? `${cfg.patient_circuit_mm} mm` : "—"} ·{" "}
                      {cfg?.mask_leak_setting != null ? `${cfg.mask_leak_setting} L/min` : "—"}
                    </div>
                  </div>
                  <div className="setting-cell">
                    <div className="mb-0.5 text-[11px] text-[var(--muted)]">EPAP / IPAP p95</div>
                    <div className="text-[13.5px] font-semibold leading-snug text-[var(--fg)]">
                      {epapP95 != null || ipapP95 != null
                        ? `${formatNum(epapP95, 1)} / ${formatNum(ipapP95, 1)} cmH₂O`
                        : "—"}
                    </div>
                  </div>
                </div>
              </article>

              {/* Right: Event Composition & Ventilation */}
              <article className="panel-card p-5">
                <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <h2 className="text-[18px] font-semibold leading-tight text-[var(--fg)]">
                      Event Composition &amp; Ventilation
                    </h2>
                    <p className="mt-0.5 text-xs text-[var(--muted)]">
                      Respiratory event shares, snoring, flow limitation, and ventilation medians
                    </p>
                  </div>
                  <span className="pill pill-neutral num">{totalScoredEvents} scored events</span>
                </div>

                {/* Color-coded horizontal composition bar */}
                <div
                  aria-label="Event share distribution"
                  className="mb-4 flex h-2.5 gap-0.5 overflow-hidden rounded-full bg-[var(--surface)]"
                >
                  {[
                    { label: "OA", count: ahi.counts.oa, color: "var(--tone-oa)" },
                    { label: "OH", count: ahi.counts.oh, color: "var(--tone-oh)" },
                    { label: "CA", count: ahi.counts.ca, color: "var(--tone-ca)" },
                    { label: "CH", count: ahi.counts.ch, color: "var(--tone-ch)" },
                  ].map((seg) => {
                    const pct = totalScoredEvents > 0 ? (seg.count / totalScoredEvents) * 100 : 0;
                    if (pct <= 0) return null;
                    return (
                      <div
                        key={seg.label}
                        className="h-full rounded-[2px]"
                        style={{ width: `${pct.toFixed(2)}%`, background: seg.color }}
                        title={`${seg.label}: ${seg.count} (${pct.toFixed(1)}%)`}
                      />
                    );
                  })}
                </div>

                <div className="num grid grid-cols-2 gap-3 sm:grid-cols-3">
                  <div className="setting-cell">
                    <div className="mb-0.5 text-[11px] text-[var(--muted)]">OA / OH Index</div>
                    <div className="text-[13.5px] font-semibold leading-snug text-[var(--fg)]">
                      {ahi.oa_index.toFixed(2)} / {ahi.oh_index.toFixed(2)} /h
                    </div>
                  </div>
                  <div className="setting-cell">
                    <div className="mb-0.5 text-[11px] text-[var(--muted)]">CA / CH Index</div>
                    <div className="text-[13.5px] font-semibold leading-snug text-[var(--fg)]">
                      {ahi.ca_index.toFixed(2)} / {ahi.ch_index.toFixed(2)} /h
                    </div>
                  </div>
                  <div className="setting-cell">
                    <div className="mb-0.5 text-[11px] text-[var(--muted)]">Snore / FL Index</div>
                    <div className="text-[13.5px] font-semibold leading-snug text-[var(--fg)]">
                      {ahi.snore_index.toFixed(2)} / {ahi.fl_index.toFixed(2)} /h
                    </div>
                  </div>
                  <div className="setting-cell">
                    <div className="mb-0.5 text-[11px] text-[var(--muted)]">Resp. Rate (Med)</div>
                    <div className="text-[13.5px] font-semibold leading-snug text-[var(--fg)]">
                      {cfg?.resp_rate_median != null ? `${cfg.resp_rate_median.toFixed(1)} bpm` : "—"}
                    </div>
                  </div>
                  <div className="setting-cell">
                    <div className="mb-0.5 text-[11px] text-[var(--muted)]">Tidal Volume (Med)</div>
                    <div className="text-[13.5px] font-semibold leading-snug text-[var(--fg)]">
                      {cfg?.tidal_volume_median != null ? `${Math.round(cfg.tidal_volume_median)} mL` : "—"}
                    </div>
                  </div>
                  <div className="setting-cell">
                    <div className="mb-0.5 text-[11px] text-[var(--muted)]">Minute Vent. (Med)</div>
                    <div className="text-[13.5px] font-semibold leading-snug text-[var(--fg)]">
                      {cfg?.minute_vent_median != null ? `${cfg.minute_vent_median.toFixed(2)} L/min` : "—"}
                    </div>
                  </div>
                </div>
              </article>
            </div>

            {/* Filterable & Sortable Session History Table */}
            <article className="panel-card p-6">
              <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h2 className="text-[18px] font-semibold leading-tight text-[var(--fg)]">Session History</h2>
                  <p className="mt-0.5 text-xs text-[var(--muted)]">
                    Click any session row to open that night in the Breath Waveforms inspector
                  </p>
                </div>

                <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Session table filters">
                  {(
                    [
                      ["all", "All Nights"],
                      ["compliant", "Compliant ≥4h"],
                      ["noncompliant", "Below 4h"],
                      ["largeleak", "Large Leak >0%"],
                    ] as const
                  ).map(([key, label]) => (
                    <button
                      key={key}
                      type="button"
                      className="filter-chip"
                      aria-pressed={tableFilter === key}
                      onClick={() => setTableFilter(key)}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              </div>

              <div className="overflow-x-auto rounded-xl border border-[var(--border-soft)]">
                <table className="w-full border-collapse text-left text-sm num">
                  <thead className="bg-[var(--surface-warm)] text-[11px] font-semibold uppercase tracking-[0.04em] text-[var(--muted)]">
                    <tr className="border-b border-[var(--border-soft)]">
                      <th className="whitespace-nowrap px-3.5 py-2.5">
                        <button
                          type="button"
                          onClick={() => toggleSort("sleep_date")}
                          className="inline-flex items-center gap-1 uppercase hover:text-[var(--fg)]"
                        >
                          Night {tableSort.key === "sleep_date" ? (tableSort.dir === "asc" ? "↑" : "↓") : ""}
                        </button>
                      </th>
                      <th className="whitespace-nowrap px-3.5 py-2.5">
                        <button
                          type="button"
                          onClick={() => toggleSort("usage_seconds")}
                          className="inline-flex items-center gap-1 uppercase hover:text-[var(--fg)]"
                        >
                          Usage {tableSort.key === "usage_seconds" ? (tableSort.dir === "asc" ? "↑" : "↓") : ""}
                        </button>
                      </th>
                      <th className="whitespace-nowrap px-3.5 py-2.5">Compliance</th>
                      <th className="whitespace-nowrap px-3.5 py-2.5">
                        <button
                          type="button"
                          onClick={() => toggleSort("ahi")}
                          className="inline-flex items-center gap-1 uppercase hover:text-[var(--fg)]"
                        >
                          AHI {tableSort.key === "ahi" ? (tableSort.dir === "asc" ? "↑" : "↓") : ""}
                        </button>
                      </th>
                      <th className="whitespace-nowrap px-3.5 py-2.5">OA / CA / OH / CH</th>
                      <th className="whitespace-nowrap px-3.5 py-2.5">
                        <button
                          type="button"
                          onClick={() => toggleSort("pressure_p95")}
                          className="inline-flex items-center gap-1 uppercase hover:text-[var(--fg)]"
                        >
                          Pressure Med / P95{" "}
                          {tableSort.key === "pressure_p95" ? (tableSort.dir === "asc" ? "↑" : "↓") : ""}
                        </button>
                      </th>
                      <th className="whitespace-nowrap px-3.5 py-2.5">
                        <button
                          type="button"
                          onClick={() => toggleSort("leak_unintentional_p95")}
                          className="inline-flex items-center gap-1 uppercase hover:text-[var(--fg)]"
                        >
                          Leak P95{" "}
                          {tableSort.key === "leak_unintentional_p95" ? (tableSort.dir === "asc" ? "↑" : "↓") : ""}
                        </button>
                      </th>
                      <th className="whitespace-nowrap px-3.5 py-2.5">Source</th>
                      <th className="whitespace-nowrap px-3.5 py-2.5 text-right">Waveforms</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--border-soft)]">
                    {filteredSessions.length === 0 ? (
                      <tr>
                        <td colSpan={9} className="px-4 py-8 text-center text-xs text-[var(--muted)]">
                          No sessions match this filter in the active date range.
                        </td>
                      </tr>
                    ) : (
                      filteredSessions.slice(0, 60).map((s) => {
                        const isCompliant = s.usage_seconds >= 14_400;
                        const sev = ahiSeverity(s.ahi);
                        const hasWf = s.has_waveforms === 1;
                        return (
                          <tr
                            key={s.id}
                            tabIndex={hasWf ? 0 : undefined}
                            onClick={() => openWaveformsForSession(s)}
                            onKeyDown={(e) => {
                              if (hasWf && (e.key === "Enter" || e.key === " ")) {
                                e.preventDefault();
                                openWaveformsForSession(s);
                              }
                            }}
                            className={`transition-colors ${
                              hasWf ? "cursor-pointer hover:bg-[var(--surface)]" : ""
                            }`}
                          >
                            <td className="whitespace-nowrap px-3.5 py-3">
                              <div className="font-semibold text-[var(--fg)]">{s.sleep_date}</div>
                              <div className="mono text-[11px] text-[var(--muted)]">
                                {fmtClockShort(s.start_time_ms)}–{fmtClockShort(s.end_time_ms)}
                              </div>
                            </td>
                            <td className="whitespace-nowrap px-3.5 py-3 font-semibold text-[var(--fg)]">
                              {formatHours(s.usage_seconds / 3600)}
                            </td>
                            <td className="whitespace-nowrap px-3.5 py-3">
                              <span className={`pill ${isCompliant ? "pill-ok" : "pill-warn"}`}>
                                <span className="pill-dot" aria-hidden="true" />
                                {isCompliant ? "≥4h" : "<4h"}
                              </span>
                            </td>
                            <td className="whitespace-nowrap px-3.5 py-3">
                              <span className={`pill ${sev.pillClass}`}>
                                <span className="pill-dot" aria-hidden="true" />
                                {s.ahi.toFixed(2)} /h
                              </span>
                            </td>
                            <td className="mono whitespace-nowrap px-3.5 py-3 text-xs text-[var(--fg-2)]">
                              {s.oa_count} / {s.ca_count} / {s.oh_count} / {s.ch_count}
                            </td>
                            <td className="whitespace-nowrap px-3.5 py-3 text-[var(--fg)]">
                              {formatNum(s.pressure_median, 2)} /{" "}
                              <strong>{formatNum(s.pressure_p95, 2)}</strong>{" "}
                              <span className="text-xs text-[var(--muted)]">cmH₂O</span>
                            </td>
                            <td className="whitespace-nowrap px-3.5 py-3 text-[var(--fg)]">
                              <span>
                                {formatNum(s.leak_unintentional_p95, 2)}{" "}
                                <span className="text-xs text-[var(--muted)]">L/min</span>
                              </span>
                              {s.large_leak_pct > 0 && (
                                <span className="pill pill-warn ml-1.5 px-2 py-0.5 text-[11px]">
                                  {s.large_leak_pct.toFixed(2)}% LL
                                </span>
                              )}
                            </td>
                            <td className="whitespace-nowrap px-3.5 py-3">
                              <span className="pill pill-neutral">
                                {s.source_type === "ble" ? (
                                  <Bluetooth className="h-3 w-3" />
                                ) : s.source_type === "ezshare" ? (
                                  <Wifi className="h-3 w-3" />
                                ) : (
                                  <HardDrive className="h-3 w-3" />
                                )}
                                {sourceLabel(s.source_type)}
                              </span>
                            </td>
                            <td className="whitespace-nowrap px-3.5 py-3 text-right">
                              {hasWf ? (
                                <span className="inline-flex items-center gap-0.5 text-xs font-medium text-[var(--accent-active)]">
                                  Inspect
                                  <ChevronRight className="h-3.5 w-3.5" />
                                </span>
                              ) : (
                                <span className="text-xs text-[var(--meta)]">Summary only</span>
                              )}
                            </td>
                          </tr>
                        );
                      })
                    )}
                  </tbody>
                </table>
              </div>
            </article>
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
