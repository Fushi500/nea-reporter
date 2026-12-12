import { Download, Printer } from "lucide-react";
import { formatHours, formatNum } from "../api";
import { downloadNights, rangeLabel, sourceLabel, valueOf } from "../therapy";
import type { ReportPayload } from "../types";

export function PeriodReports({ report }: { report: ReportPayload }) {
  if (!report.period_summaries.length) return null;
  return (
    <section className="panel period-reports">
      <h2>Imported period summaries</h2>
      <p className="helper">These Access Lite reports cover whole periods. The first pressure and leak values are reported averages or medians. Periods stay separate from nightly totals and date filters.</p>
      {report.period_summaries.map((p, index) => (
        <div className="period-row" key={index}>
          <h3>{rangeLabel(p.start_date, p.end_date)}</h3>
          <dl className="facts">
            <div><dt>Avg. usage</dt><dd>{formatHours(p.usage_hours)}</dd></div>
            <div><dt>AHI</dt><dd>{formatNum(p.ahi, 2)} /h</dd></div>
            <div><dt>Pressure · reported / P95</dt><dd>{formatNum(p.pressure_median)} / {formatNum(p.pressure_p95)} cmH₂O</dd></div>
            <div><dt>Leak · reported / P95</dt><dd>{formatNum(p.leak_unintentional_median)} / {formatNum(p.leak_unintentional_p95)} L/min</dd></div>
          </dl>
        </div>
      ))}
    </section>
  );
}

export function ReportDetails({ report }: { report: ReportPayload }) {
  const { latest_settings: cfg, ahi_breakdown: ahi, pressure: p, leak, range } = report;
  if (!ahi || !p || !leak) return null;
  const { counts } = ahi;
  return (
    <div className="report-details">
      {range.detailed_nights > 0 && (
        <section>
          <h3>Event breakdown</h3>
          <p className="helper">{range.detailed_nights} detailed {range.detailed_nights === 1 ? "night" : "nights"} · {formatHours(ahi.detailed_usage_hours)} of use</p>
          <dl className="facts">
            <div><dt>Obstructive apneas</dt><dd>{counts.oa} · {formatNum(ahi.oa_index, 2)} /h</dd></div>
            <div><dt>Central apneas</dt><dd>{counts.ca} · {formatNum(ahi.ca_index, 2)} /h</dd></div>
            <div><dt>Obstructive hypopneas</dt><dd>{counts.oh} · {formatNum(ahi.oh_index, 2)} /h</dd></div>
            <div><dt>Central hypopneas</dt><dd>{counts.ch} · {formatNum(ahi.ch_index, 2)} /h</dd></div>
            <div><dt>Obstructive AHI</dt><dd>{formatNum(ahi.oahi, 2)} /h</dd></div>
            <div><dt>Central AHI</dt><dd>{formatNum(ahi.cahi, 2)} /h</dd></div>
            <div><dt>AHI excluding central hypopneas</dt><dd>{formatNum(ahi.ahi_no_ch, 2)} /h</dd></div>
            <div><dt>Snore index</dt><dd>{formatNum(ahi.snore_index, 2)} /h</dd></div>
          </dl>
        </section>
      )}
      <section>
        <h3>Pressure and leak</h3>
        <dl className="facts">
          <div><dt>Pressure · median / P95</dt><dd>{formatNum(p.median)} / {formatNum(p.p95)} cmH₂O</dd></div>
          <div><dt>Pressure · min / max</dt><dd>{formatNum(p.min)} / {formatNum(p.max)} cmH₂O</dd></div>
          <div><dt>EPAP / IPAP · median</dt><dd>{formatNum(p.epap_median)} / {formatNum(p.ipap_median)} cmH₂O</dd></div>
          <div><dt>Unintentional leak · median / P95</dt><dd>{formatNum(leak.unintentional_median)} / {formatNum(leak.unintentional_p95)} L/min</dd></div>
          <div><dt>Total leak · median / P95</dt><dd>{formatNum(leak.total_median)} / {formatNum(leak.total_p95)} L/min</dd></div>
          <div><dt>Time in large leak</dt><dd>{leak.large_leak_pct == null ? "—" : `${formatNum(leak.large_leak_pct, 2)}%`}</dd></div>
        </dl>
      </section>
      {cfg && <section>
        <h3>Latest device settings</h3>
        <dl className="facts">
          <div><dt>Mode</dt><dd>{cfg.therapy_mode ?? "—"}</dd></div>
          <div><dt>Pressure setting</dt><dd>{cfg.therapy_mode === "CPAP" ? formatNum(cfg.prescribed_pressure) :
            `${formatNum(cfg.min_pressure)}–${formatNum(cfg.max_pressure)}`} cmH₂O</dd></div>
          <div><dt>Ramp</dt><dd>{cfg.ramp_mode} {cfg.ramp_minutes != null ? `${cfg.ramp_minutes} min` : "—"}</dd></div>
          <div><dt>Comfort / humidity</dt><dd>{cfg.comfort_level ?? "—"} / {cfg.humidifier_level ?? "—"}</dd></div>
          <div><dt>Mask vent</dt><dd>{cfg.mask_leak_setting ?? "—"} L/min</dd></div>
          <div><dt>Circuit</dt><dd>{cfg.patient_circuit_mm ?? "—"} mm</dd></div>
        </dl>
        {cfg.resp_rate_median != null && <p className="helper">
          Latest session medians · {formatNum(cfg.resp_rate_median)} breaths/min · Tidal volume {formatNum(cfg.tidal_volume_median, 0)} mL · Minute ventilation {formatNum(cfg.minute_vent_median)} L/min
        </p>}
      </section>}
      <p className="helper methodology">AHI counts apneas and hypopneas per hour of use. Pressure and leak medians and 95th percentiles (P95) are usage-weighted averages of available session statistics. {range.detailed_nights < range.nights_with_data && "Summary files may supply an average in place of a median. "}A dash means no reading. Device estimates are for review with a clinician.</p>
    </div>
  );
}

export const blankDraft = { patient: "", clinician: "", clinic: "", comments: "", includeNotes: false };

export function PhysicianReport({ report, demo, notes, draft, onChange }: {
  report: ReportPayload;
  demo: boolean;
  notes: Record<string, string>;
  draft: typeof blankDraft;
  onChange: (draft: typeof blankDraft) => void;
}) {
  const { range, compliance: comp, ahi_breakdown: ahi, daily, device } = report;
  const fields = [["patient", "Patient"], ["clinician", "Clinician"], ["clinic", "Clinic"]] as const;
  const sources = [...new Set(daily.map(d => sourceLabel(d.primary_source)))];
  return (
    <div className="report-view">
      <div className="report-actions no-print">
        <p className="helper">Report fields stay in this tab until you reload.</p>
        <div className="button-row">
          {!report.empty && <button className="btn" onClick={() => downloadNights(report, demo)}><Download />Export CSV</button>}
          <button className="btn primary" onClick={() => window.print()}><Printer />Print / Save PDF</button>
        </div>
      </div>
      <article className="panel report-sheet">
        <div className="report-lead">
          <div>
            <h2>CPAP therapy summary</h2>
            {demo && <strong className="sample-warning">Sample data · Synthetic recordings</strong>}
            {!report.empty && <p>{rangeLabel(range.start_date, range.end_date)} · {range.nights_with_data} of {range.calendar_days} nights recorded</p>}
          </div>
          <div><strong>SEFAM Néa Auto</strong><p>{sources.join(" · ") || "Access Lite"}</p>
            {device && !demo && !device.serial.includes("ACCESS-LITE") && <p>SN {device.serial}</p>}
          </div>
        </div>
        <div className="report-fields">
          {fields.map(([name, label]) => (
            <label key={name}>{label}
              <input autoComplete="off" className="no-print" type="text" placeholder="Optional" value={draft[name]} onChange={e => onChange({ ...draft, [name]: e.target.value })} />
              <span className="print-only">{draft[name] || "—"}</span>
            </label>
          ))}
        </div>
        {comp && ahi && <>
          <dl className="facts report-summary">
            <div><dt>Avg. recorded use</dt><dd>{formatHours(comp.avg_usage_hours)}</dd></div>
            <div><dt>Median use</dt><dd>{formatHours(comp.median_usage_hours)}</dd></div>
            <div><dt>Total use</dt><dd>{formatHours(comp.total_usage_hours)}</dd></div>
            <div><dt>AHI · {range.ahi_nights} nights</dt><dd>{range.ahi_nights ? formatNum(ahi.total_ahi, 2) : "—"} /h</dd></div>
            <div><dt>≥ 4h · recorded nights</dt><dd>{comp.nights_ge_4h}/{range.nights_with_data} ({comp.compliance_pct_used_nights}%)</dd></div>
            <div><dt>≥ 4h · calendar nights</dt><dd>{comp.nights_ge_4h}/{range.calendar_days} ({comp.compliance_pct_period}%)</dd></div>
          </dl>
          <ReportDetails report={report} />
        </>}
        {report.empty && <PeriodReports report={report} />}
        <div className="report-comments">
          <label>Notes for review
            <textarea className="no-print" rows={3} value={draft.comments} onChange={e => onChange({ ...draft, comments: e.target.value })} placeholder="Questions or changes to discuss…" />
            <span className="print-only">{draft.comments || "—"}</span>
          </label>
          {Object.values(notes).some(Boolean) && <label className="check no-print">
            <input type="checkbox" checked={draft.includeNotes} onChange={e => onChange({ ...draft, includeNotes: e.target.checked })} />
            Include my night notes in the printed log
          </label>}
        </div>
        {!report.empty && <section className="print-log">
          <h3>Nightly log {demo && "· Sample data"}</h3>
          <p className="helper">Pressure and unintentional leak show the nightly P95. Event counts cover detailed recordings only.</p>
          <div className="table-scroll">
            <table>
              <thead><tr>{["Night", "Usage", "AHI", "OA / CA / OH / CH", "cmH₂O", "L/min", "Large leak"].map(h => <th key={h}>{h}</th>)}</tr></thead>
              {[...daily].reverse().map(d =>
                <tbody key={d.sleep_date}>
                  <tr>
                    <td>{d.sleep_date}</td><td>{formatHours(d.usage_hours)}</td><td>{formatNum(valueOf(d, "ahi"), 2)}</td>
                    <td>{d.has_ahi && d.has_waveforms ? [d.oa_count, d.ca_count, d.oh_count, d.ch_count].join(" / ") : "—"}</td>
                    <td>{formatNum(d.pressure_p95)}</td><td>{formatNum(d.leak_unintentional_p95)}</td>
                    <td>{d.has_large_leak ? `${formatNum(d.large_leak_pct, 2)}%` : "—"}</td>
                  </tr>
                  {draft.includeNotes && notes[d.sleep_date] && <tr><td className="printed-note" colSpan={7}>{notes[d.sleep_date]}</td></tr>}
                </tbody>,
              )}
            </table>
          </div>
        </section>}
      </article>
    </div>
  );
}
