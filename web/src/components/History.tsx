import { useState } from "react";
import {
  Activity, ArrowDown, ArrowRight, ArrowUp, ArrowUpDown, Bluetooth, ChevronDown, ChevronLeft,
  ChevronRight, Download, FileText, ListFilter, MemoryStick, NotebookPen, Wifi,
} from "lucide-react";
import { formatHours, formatNum, saveNote } from "../api";
import { clockTime, dateLabel, downloadNights, sourceLabel, valueOf, type Metric } from "../therapy";
import type { DailySummary, ReportPayload, SessionRecord } from "../types";
import { Dialog } from "./Dialog";
import { NightSky } from "./NightSky";

interface HistoryProps {
  report: ReportPayload;
  demo: boolean;
  notes: Record<string, string>;
  onNight: (night: DailySummary) => void;
}

type SortKey = "date" | Metric;
const keys: [SortKey, string][] = [
  ["date", "Night"], ["usage", "Usage"], ["ahi", "AHI"], ["pressure", "Pressure P95"], ["leak", "Leak P95"],
];

function Source({ source }: { source: string }) {
  const Icon = source === "ble" ? Bluetooth : source === "access_lite" ? FileText : source === "ezshare" ? Wifi : MemoryStick;
  return <span className="source"><Icon />{sourceLabel(source)}</span>;
}

export function History({ report, demo, notes, onNight }: HistoryProps) {
  const [sort, setSort] = useState<{ key: SortKey; desc: boolean }>({ key: "date", desc: true });
  const [filter, setFilter] = useState("all");
  const [page, setPage] = useState(0);
  const pageSize = 10;
  const rows = report.daily.filter(d => {
    switch (filter) {
      case "long": return !!d.is_compliant;
      case "short": return !d.is_compliant;
      case "leak": return d.has_large_leak && d.large_leak_pct > 0;
      case "notes": return !!notes[d.sleep_date];
      case "traces": return !!d.has_waveforms;
      default: return true;
    }
  }).sort((a, b) => {
    const dir = sort.desc ? -1 : 1;
    if (sort.key === "date") return dir * a.sleep_date.localeCompare(b.sleep_date);
    const v1 = valueOf(a, sort.key);
    const v2 = valueOf(b, sort.key);
    if (v1 == null || v2 == null) return Number(v1 == null) - Number(v2 == null);
    return dir * (v1 - v2) || b.sleep_date.localeCompare(a.sleep_date);
  });
  const pages = Math.ceil(rows.length / pageSize);
  const current = Math.max(0, Math.min(page, pages - 1));
  const first = current * pageSize;
  const multiYear = report.range.start_date?.slice(0, 4) !== report.range.end_date?.slice(0, 4);
  return (
    <section className="panel history" aria-label="Nightly history">
      <div className="section-heading">
        <h2>Nightly history <span className="count">{rows.length}</span></h2>
        <div className="button-row">
          <div className="select-wrap has-icon">
            <ListFilter />
            <select aria-label="Filter nights" value={filter} onChange={(e) => { setPage(0); setFilter(e.target.value); }}>
              <option value="all">All nights</option>
              <option value="long">4h or more</option>
              <option value="short">Under 4h</option>
              <option value="leak">Large leak</option>
              <option value="traces">Waveforms</option>
              {!demo && <option value="notes">With notes</option>}
            </select>
            <ChevronDown />
          </div>
          <button className="btn" aria-label="Export all nights in date range as CSV" title="Export all nights in the date range" onClick={() => downloadNights(report, demo)}>
            <Download /><span className="long-label">Export CSV</span>
          </button>
        </div>
      </div>
      <table className="night-table">
        <thead><tr>
          {keys.map(([key, title]) => {
            const Icon = sort.key !== key ? ArrowUpDown : sort.desc ? ArrowDown : ArrowUp;
            return (
              <th key={key} scope="col" aria-sort={sort.key !== key ? "none" : sort.desc ? "descending" : "ascending"}>
                <button onClick={() => { setPage(0); setSort({ key, desc: key !== sort.key || !sort.desc }); }}>
                  {title}<Icon />
                </button>
              </th>
            );
          })}
          <th scope="col">Source</th><th aria-label="View" />
        </tr></thead>
        <tbody>
          {rows.slice(first, first + pageSize).map(day => (
            <tr key={day.sleep_date} onClick={() => onNight(day)}>
              <td><button className="row-button" aria-label={`Night details, ${day.sleep_date}`}>
                {dateLabel(day.sleep_date, { weekday: "short", month: "short", day: "numeric", year: multiYear ? "numeric" : undefined })}
                {notes[day.sleep_date] && <NotebookPen aria-label="Has note" />}
              </button></td>
              <td><span className={day.is_compliant ? "usage-dot" : "usage-dot short"} />{formatHours(day.usage_hours)}</td>
              <td>{formatNum(valueOf(day, "ahi"), 2)}</td>
              <td>{formatNum(day.pressure_p95)}{day.pressure_p95 != null && <small> cmH₂O</small>}</td>
              <td>{formatNum(day.leak_unintentional_p95)}{day.leak_unintentional_p95 != null && <small> L/min</small>}</td>
              <td><Source source={day.primary_source} /></td>
              <td><ChevronRight size={16} /></td>
            </tr>
          ))}
        </tbody>
      </table>
      {!rows.length ? <p className="empty-rows">No nights match this filter. <button className="link" onClick={() => setFilter("all")}>Clear filter</button></p> : (
        <div className="pagination">
          <span>{first + 1}–{Math.min(first + pageSize, rows.length)} of {rows.length} nights</span>
          {pages > 1 && <div className="button-row">
            <button className="icon-btn" disabled={!current} aria-label="Previous page" onClick={() => setPage(current - 1)}><ChevronLeft /></button>
            {current + 1} / {pages}
            <button className="icon-btn" disabled={current + 1 >= pages} aria-label="Next page" onClick={() => setPage(current + 1)}><ChevronRight /></button>
          </div>}
        </div>
      )}
    </section>
  );
}

export function LatestNight({ day, onOpen, onDetails }: { day: DailySummary; onOpen: () => void; onDetails: () => void }) {
  return (
    <section className="latest">
      <NightSky />
      <div>
        <h2>Latest night</h2>
        <p>{dateLabel(day.sleep_date, { month: "long", weekday: "long", day: "numeric" })}</p>
      </div>
      <dl>
        <div><dt>Usage</dt><dd>{formatHours(day.usage_hours)}</dd></div>
        <div><dt>AHI</dt><dd>{formatNum(valueOf(day, "ahi"), 2)}</dd></div>
      </dl>
      <button onClick={day.has_waveforms ? onOpen : onDetails}>
        {day.has_waveforms ? "View waveforms" : "Night details"}<ArrowRight />
      </button>
    </section>
  );
}

interface NightProps {
  day: DailySummary;
  demo: boolean;
  sessions: SessionRecord[];
  note: string;
  onSaved: (text: string) => void;
  onClose: () => void;
  onSession: (id: number) => void;
}

export function NightDialog({ day, demo, sessions, note, onSaved, onClose, onSession }: NightProps) {
  const [draft, setDraft] = useState(note);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const dirty = note !== draft.trim();

  function leave(action: () => void) {
    if (saving || (dirty && !window.confirm("Discard your unsaved note?"))) return;
    action();
  }

  async function save() {
    setSaving(true);
    setError("");
    try {
      const result = await saveNote(day.sleep_date, draft);
      onSaved(result.note);
      setDraft(result.note);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not save your note.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <Dialog wide title={dateLabel(day.sleep_date, { dateStyle: "full" })} onClose={() => leave(onClose)}>
      <div className="sheet-body">
        {demo && <p className="helper">Sample night · read-only</p>}
        <dl className="facts">
          <div><dt>Usage</dt><dd>{formatHours(day.usage_hours)}</dd></div>
          <div><dt>AHI</dt><dd>{formatNum(valueOf(day, "ahi"), 2)} /h</dd></div>
          <div><dt>Pressure P95</dt><dd>{formatNum(day.pressure_p95)} cmH₂O</dd></div>
          <div><dt>Unintentional leak P95</dt><dd>{formatNum(day.leak_unintentional_p95)} L/min</dd></div>
          <div><dt>{day.has_waveforms ? "Median pressure" : "Reported pressure"}</dt><dd>{formatNum(day.pressure_median)} cmH₂O</dd></div>
          <div><dt>Time in large leak</dt><dd>{day.has_large_leak ? `${formatNum(day.large_leak_pct, 2)}%` : "—"}</dd></div>
        </dl>
        {!!day.has_waveforms && day.has_ahi && <div>
          <h3>Respiratory events</h3>
          <div className="event-list">
            <span>Obstructive apneas <b>{day.oa_count}</b></span><span>Central apneas <b>{day.ca_count}</b></span>
            <span>Obstructive hypopneas <b>{day.oh_count}</b></span><span>Central hypopneas <b>{day.ch_count}</b></span>
          </div>
        </div>}
        <div>
          <h3>{sessions.length === 1 ? "Session" : "Sessions"}</h3>
          {sessions.map(s => (
            <div className="session" key={s.id}>
              <Source source={s.source_type} />
              {s.has_waveforms ? <>
                <span>{clockTime(s.start_time_ms)}–{clockTime(s.end_time_ms)} · {formatHours(s.usage_seconds / 3600)}</span>
                <button className="btn" onClick={() => leave(() => onSession(s.id))}><Activity />Waveforms</button>
              </> : <span>Summary only · No waveform recording</span>}
            </div>
          ))}
        </div>
        {!demo && (
          <div>
            <label>Night note
              <textarea rows={3} value={draft} maxLength={2000} disabled={saving} onChange={e => setDraft(e.target.value)}
                placeholder="Mask change, awakenings, how you felt in the morning…" />
            </label>
            <div className="form-actions">
              <span className="helper" role="status">{!dirty && note ? "Saved on this device" : "Private unless included in a report"}</span>
              <button className="btn primary" disabled={!dirty || saving} onClick={save}>{saving ? "Saving…" : "Save note"}</button>
            </div>
            {error && <p role="alert" className="message error">{error}</p>}
          </div>
        )}
      </div>
    </Dialog>
  );
}
