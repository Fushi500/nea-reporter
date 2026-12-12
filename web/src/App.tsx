import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity, AlertCircle, CalendarDays, ChevronDown, FileText, HardDrive, LayoutDashboard,
  LoaderCircle, LockKeyhole, Settings2, Upload, X,
} from "lucide-react";
import { fetchNotes, fetchReport, fetchSessions, type DateRange } from "./api";
import logo from "./nea.svg";
import { Dialog } from "./components/Dialog";
import { History, NightDialog } from "./components/History";
import { ImportModal } from "./components/ImportModal";
import { NightReview } from "./components/NightReview";
import { blankDraft, PeriodReports, PhysicianReport, ReportDetails } from "./components/PhysicianReport";
import { TrendCharts } from "./components/TrendCharts";
import { WaveformViewer } from "./components/WaveformViewer";
import { rangeLabel, type Metric } from "./therapy";
import type { DailySummary, ReportPayload, SessionRecord } from "./types";

const tabs = [
  { id: "overview", label: "Overview", title: "Therapy overview", icon: LayoutDashboard },
  { id: "waveforms", label: "Waveforms", title: "Session waveforms", icon: Activity },
  { id: "report", label: "Report", title: "Therapy report", icon: FileText },
] as const;
type Tab = typeof tabs[number]["id"];
type DataMode = "auto" | "personal" | "demo";
interface Dashboard {
  report: ReportPayload;
  demo: boolean;
  sessions: SessionRecord[];
  notes: Record<string, string>;
}

function RangePicker({ range, report, onChange }: { range: DateRange; report: ReportPayload; onChange: (range: DateRange) => void }) {
  const [custom, setCustom] = useState<DateRange | null>(null);
  const invalid = !!custom?.start && !!custom?.end && custom.start > custom.end;
  return (
    <div className="range-picker">
      <div className="presets" role="group" aria-label="Period ending on the last recorded night">
        {[7, 30, 90, 0].map(days => (
          <button key={days} aria-pressed={!range.start && (range.days ?? 0) === days} onClick={() => onChange(days ? { days } : {})}>
            {days ? `${days}D` : "All"}
          </button>
        ))}
      </div>
      <button className="btn date-btn" aria-label="Custom date range" aria-pressed={!!range.start}
        onClick={() => setCustom({ start: report.range.start_date ?? "", end: report.range.end_date ?? "" })}>
        <CalendarDays />{range.start && "Custom"}
      </button>
      {custom && (
        <Dialog title="Custom date range" onClose={() => setCustom(null)}>
          <form className="sheet-body" onSubmit={(event) => {
            event.preventDefault();
            if (!invalid && custom.start && custom.end) { onChange(custom); setCustom(null); }
          }}>
            <p className="helper">Recorded dates · {rangeLabel(report.range.data_min_date ?? null, report.range.data_max_date ?? null)}</p>
            <div className="dates">
              <label>Start date<input type="date" required value={custom.start} onChange={e => setCustom({ ...custom, start: e.target.value })} /></label>
              <label>End date<input type="date" required value={custom.end} onChange={e => setCustom({ ...custom, end: e.target.value })} /></label>
            </div>
            {invalid && <p role="alert" className="message error">Start date must be on or before end date.</p>}
            <div className="button-row">
              <button className="btn primary" type="submit" disabled={!custom.start || !custom.end || invalid}>Apply dates</button>
              <button type="button" className="btn" onClick={() => setCustom(null)}>Cancel</button>
            </div>
          </form>
        </Dialog>
      )}
    </div>
  );
}

function useDashboard(range: DateRange, mode: DataMode, refresh: number) {
  const [data, setData] = useState<Dashboard | null>(null);
  const initialDemo = useRef<boolean | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    const signal = controller.signal;
    setError("");
    setData(null);
    async function read() {
      let demo = mode === "demo" || (mode === "auto" && initialDemo.current === true);
      let report = await fetchReport(range, demo, signal);
      // Select a dataset only on first load. A filter or a CLI import in
      // another window must never move a report draft between datasets.
      if (mode === "auto" && initialDemo.current === null && !signal.aborted) {
        demo = !report.range.data_max_date && !report.period_summaries.length;
        initialDemo.current = demo;
        if (demo) report = await fetchReport(range, true, signal);
      }
      const { start_date: start, end_date: end } = report.range;
      const [sessions, notes] = !report.empty && start && end ? await Promise.all([
        fetchSessions(start, end, demo, signal), demo ? {} : fetchNotes(start, end, signal),
      ]) : [[], {}];
      if (!signal.aborted) setData({ report, demo, sessions, notes });
    }
    void read().catch(e => {
      if (!signal.aborted) setError(e instanceof Error ? e.message : "The local reporter is unavailable.");
    });
    return () => controller.abort();
  }, [range, refresh, mode]);
  function updateNote(date: string, note: string) {
    setData(prev => prev && { ...prev, notes: { ...prev.notes, [date]: note } });
  }
  return { data, error, updateNote };
}

export default function App() {
  const [tab, setTab] = useState<Tab>("overview");
  const [mode, setMode] = useState<DataMode>("auto");
  const [range, setRange] = useState<DateRange>({ days: 30 });
  const [refresh, setRefresh] = useState(0);
  const { data, error, updateNote } = useDashboard(range, mode, refresh);
  const [sessionId, setSessionId] = useState<number | null>(null);
  const [night, setNight] = useState<DailySummary | null>(null);
  const [metric, setMetric] = useState<Metric>("usage");
  const [importOpen, setImportOpen] = useState(false);
  const [draft, setDraft] = useState(blankDraft);
  const [selectedDate, setSelectedDate] = useState<string | null>(null);
  const report = data?.report;
  const demo = data?.demo ?? false;
  const sessionList = data?.sessions ?? [];
  const selected = report?.daily.find(d => d.sleep_date === selectedDate) ?? report?.daily.at(-1);
  const recordings = useMemo(() => {
    const groups = new Map<string, SessionRecord[]>();
    for (const session of data?.sessions ?? []) {
      if (!session.has_waveforms) continue;
      const group = groups.get(session.sleep_date) ?? [];
      group.push(session);
      groups.set(session.sleep_date, group);
    }
    for (const group of groups.values()) group.sort((a, b) => a.start_time_ms - b.start_time_ms);
    return groups;
  }, [data?.sessions]);
  const nightSessions = selected ? recordings.get(selected.sleep_date) ?? [] : [];
  const activeRecording = nightSessions.find(s => s.id === sessionId)
    ?? nightSessions.reduce<SessionRecord | null>((a, s) => !a || a.usage_seconds < s.usage_seconds ? s : a, null);
  const current = tabs.find(item => item.id === tab)!;
  const hasNights = !!report?.range.data_max_date;
  const periodsOnly = !!report?.period_summaries.length && !hasNights;

  function navigate(next: Tab) {
    setTab(next);
    setNight(null);
    window.scrollTo(0, 0);
  }
  function changeRange(next: DateRange) {
    setRange(next);
    setSessionId(null);
    setSelectedDate(null);
    setNight(null);
    setDraft(old => ({ ...old, includeNotes: false }));
  }
  function switchData(next: DataMode) {
    setMode(next);
    setDraft(blankDraft);
    changeRange({ days: 30 });
    navigate("overview");
  }

  const imported = useCallback(() => {
    setDraft(old => demo ? blankDraft : { ...old, includeNotes: false });
    setMode("personal");
    setNight(null);
    setSessionId(null);
    setSelectedDate(null);
    setRange({ days: 30 });
    setTab("overview");
    setRefresh(n => n + 1);
    window.scrollTo(0, 0);
  }, [demo]);

  function selectNight(date: string) {
    setSelectedDate(date);
    if (date !== selected?.sleep_date) setSessionId(null);
  }
  function showDetails(day: DailySummary) {
    selectNight(day.sleep_date);
    setNight(day);
  }
  function openSession(id: number) {
    setSessionId(id);
    setSelectedDate(sessionList.find(s => s.id === id)?.sleep_date ?? null);
    navigate("waveforms");
  }
  const inReview = tab === "overview" && !!selected;
  const period = report && hasNights && (
    <div className="period-info">
      {rangeLabel(report.range.start_date, report.range.end_date)}
      <span>{report.daily.length} {report.daily.length === 1 ? "night" : "nights"} recorded</span>
    </div>
  );
  const picker = report && hasNights && <RangePicker range={range} report={report} onChange={changeRange} />;
  const sample = demo && <button className="sample" onClick={() => switchData("personal")} title="Leave sample data" aria-label="Exit sample data">
    Sample data <X />
  </button>;

  return (
    <>
      <header className="top no-print">
        <div className="frame header-inner">
          <button className="brand" onClick={() => navigate("overview")} aria-label="Néa Reporter home">
            <img src={logo} alt="" />Néa Reporter
          </button>
          <nav aria-label="Main navigation">
            {tabs.map(({ id, label, icon: Icon }) => (
              <button key={id} aria-current={tab === id ? "page" : undefined} onClick={() => navigate(id)}><Icon />{label}</button>
            ))}
          </nav>
          <ImportModal open={importOpen} onOpen={() => setImportOpen(true)} onClose={() => setImportOpen(false)} onImported={imported} demo={demo} />
        </div>
      </header>
      <main className={tab === "report" ? "frame report-frame" : "frame"}>
        {error ? (
          <div className="empty panel" role="alert">
            <AlertCircle /><h2>Couldn’t load your data</h2><p>{error}</p>
            <button className="btn" onClick={() => setRefresh(r => r + 1)}>Try again</button>
          </div>
        ) : !data || !report ? (
          <div className="loading" role="status"><LoaderCircle className="spin" />Opening local data…</div>
        ) : (
          <>
            {!inReview && <div className="page-heading no-print">
              <div>
                <div className="page-title"><h1>{current.title}</h1>{sample}</div>
                {period}
              </div>
              {picker}
            </div>}
            {report.warnings?.map(w => <p role="alert" key={w} className="data-warning"><AlertCircle />{w}</p>)}
            {!hasNights && !periodsOnly ? (
              <section className="welcome">
                <div>
                  <h2>Bring in your first night</h2>
                  <p>Sync your SEFAM Néa Auto over Bluetooth, drop an SD card folder or import an Access Lite report.</p>
                  <div className="button-row">
                    <button className="btn" onClick={() => setImportOpen(true)}><Upload />Import data</button>
                    <button className="btn sample-btn" onClick={() => switchData("demo")}>Explore sample data</button>
                  </div>
                </div>
              </section>
            ) : report.empty && hasNights ? (
              <section className="empty panel">
                <CalendarDays /><h2>No recorded nights in this range</h2>
                <p>Available dates · {rangeLabel(report.range.data_min_date ?? null, report.range.data_max_date ?? null)}</p>
                <button className="btn" onClick={() => changeRange({})}>Show all nights</button>
              </section>
            ) : tab === "report" ? (
              <PhysicianReport report={report} demo={demo} draft={draft} onChange={setDraft} notes={data.notes} />
            ) : tab === "waveforms" ? (
              <WaveformViewer key={demo ? "sample" : "local"} sessions={sessionList} demo={demo} selectedSessionId={activeRecording?.id ?? null} onSelectSession={openSession} />
            ) : selected ? (
              <div className="overview">
                <div className="review-scene">
                  <NightReview day={selected} daily={report.daily} recordings={nightSessions} active={activeRecording}
                    onSelect={selectNight} onDetails={() => showDetails(selected)} onOpen={openSession} hasNote={!!data.notes[selected.sleep_date]} />
                  {sample}
                </div>
                <div className="trend-heading">
                  <div><h2>Nightly trends</h2>{period}</div>
                  {picker}
                </div>
                <TrendCharts key={`${report.range.start_date}/${report.range.end_date}`} report={report}
                  metric={metric} onSelect={setMetric} selected={selected} onNight={showDetails} recordings={recordings} />
                <History report={report} demo={demo} notes={data.notes} onNight={showDetails} />
                <details className="panel device">
                  <summary><Settings2 />Device settings and event breakdown<ChevronDown /></summary>
                  <ReportDetails report={report} />
                </details>
              </div>
            ) : null}
            {tab === "overview" && <PeriodReports report={report} />}
            {night && <NightDialog day={night} demo={demo} note={data.notes[night.sleep_date] ?? ""}
              sessions={sessionList.filter(s => s.sleep_date === night.sleep_date)} onClose={() => setNight(null)}
              onSaved={(text) => updateNote(night.sleep_date, text)} onSession={openSession} />}
            <footer className="no-print">
              <span><HardDrive />SEFAM Néa Auto {demo && "· Sample data"}</span>
              <span><LockKeyhole />Stored locally</span>
            </footer>
          </>
        )}
      </main>
    </>
  );
}
