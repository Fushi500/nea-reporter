import { useEffect, useState } from "react";
import { FileText, Printer } from "lucide-react";
import { formatHours, formatNum } from "../api";
import type { ReportPayload } from "../types";
import { TrendCharts } from "./TrendCharts";

interface PhysicianReportProps {
  report: ReportPayload;
}

function ahiSeverityLabel(ahi: number): { label: string; color: string } {
  if (ahi < 5) return { label: "Normal (<5)", color: "var(--tone-ok-ink)" };
  if (ahi < 15) return { label: "Mild (5–15)", color: "var(--tone-warn-ink)" };
  if (ahi < 30) return { label: "Moderate (15–30)", color: "var(--tone-warn-ink)" };
  return { label: "Severe (≥30)", color: "var(--tone-bad-ink)" };
}

function defaultClinicalNote(report: ReportPayload): string {
  if (!report.compliance || !report.ahi_breakdown || !report.pressure || !report.leak) return "";
  const ahi = report.ahi_breakdown.total_ahi;
  const comp = report.compliance;
  const press = report.pressure;
  const leak = report.leak;
  const ahiPhrase =
    ahi < 5
      ? "Residual AHI well controlled (<5.0 events/h)"
      : ahi < 15
        ? `Mild residual respiratory events (AHI ${ahi.toFixed(2)} events/h)`
        : `Elevated residual respiratory events (AHI ${ahi.toFixed(2)} events/h)`;
  const pressPhrase =
    press.p95 != null ? ` with APAP pressure delivery (p95 ${press.p95.toFixed(1)} cmH₂O)` : "";
  const leakPhrase =
    leak.unintentional_p95 != null
      ? ` and unintentional leak p95 ${leak.unintentional_p95.toFixed(1)} L/min.`
      : ".";
  const adhPhrase = ` Adherence across active therapy nights: ${comp.nights_ge_4h}/${report.range.nights_with_data} nights ≥4h (median usage ${formatHours(comp.median_usage_hours)}).`;
  return `${ahiPhrase}${pressPhrase}${leakPhrase}${adhPhrase}`;
}

export function PhysicianReport({ report }: PhysicianReportProps) {
  const [patient, setPatient] = useState("");
  const [physician, setPhysician] = useState("");
  const [clinic, setClinic] = useState("");
  const [notes, setNotes] = useState(() => defaultClinicalNote(report));

  useEffect(() => {
    setNotes(defaultClinicalNote(report));
  }, [report]);

  if (report.empty || !report.compliance || !report.ahi_breakdown || !report.pressure || !report.leak) {
    return (
      <div className="panel-card px-6 py-14 text-center">
        <div className="mx-auto mb-3 grid h-11 w-11 place-items-center rounded-xl bg-[var(--surface)] text-[var(--muted)]">
          <FileText className="h-5 w-5" />
        </div>
        <h3 className="text-base font-semibold text-[var(--fg)]">
          No sessions available for this report period
        </h3>
        <p className="mx-auto mt-1 max-w-md text-xs text-[var(--muted)]">
          Adjust the date range above or import therapy data to generate a printable clinical summary.
        </p>
      </div>
    );
  }

  const dev = report.device;
  const comp = report.compliance;
  const ahi = report.ahi_breakdown;
  const press = report.pressure;
  const leak = report.leak;
  const cfg = report.latest_settings;
  const sev = ahiSeverityLabel(ahi.total_ahi);
  const totalAhiEvents = ahi.counts.oa + ahi.counts.ca + ahi.counts.oh + ahi.counts.ch;
  const epapP95 = press.epap_p95 ?? cfg?.epap_p95 ?? null;
  const ipapP95 = press.ipap_p95 ?? cfg?.ipap_p95 ?? null;

  return (
    <div className="space-y-4">
      {/* Non-printing Toolbar */}
      <div className="no-print mx-auto flex max-w-[960px] flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-[18px] font-semibold leading-tight text-[var(--fg)]">
            Printable Clinical Summary
          </h2>
          <p className="mt-0.5 text-xs text-[var(--muted)]">
            Formatted for clinical review and PDF / paper printing via browser Print dialog
          </p>
        </div>
        <button
          type="button"
          onClick={() => window.print()}
          className="inline-flex items-center gap-2 rounded-full bg-[var(--accent)] px-4 py-2 text-sm font-medium text-white transition hover:bg-[var(--accent-hover)] active:scale-[0.98]"
        >
          <Printer className="h-4 w-4" />
          Print / Save PDF
        </button>
      </div>

      {/* Printable Clinical Sheet */}
      <article className="mx-auto flex max-w-[960px] flex-col gap-6 rounded-[18px] border border-[var(--border)] bg-white p-6 shadow-[var(--elev-raised)] sm:p-8 print:max-w-none print:rounded-none print:border-0 print:p-0 print:shadow-none">
        {/* Report Header */}
        <div className="flex flex-wrap items-start justify-between gap-6 border-b-2 border-[var(--fg)] pb-5 print-avoid-break">
          <div>
            <p className="mb-1 text-[11px] font-semibold uppercase tracking-[0.08em] text-[var(--accent-active)]">
              {dev?.brand || "SEFAM"} {dev?.model || "Néa Auto"} · Sleep Therapy Clinical Report
            </p>
            <h1 className="text-[26px] font-semibold leading-tight text-[var(--fg)]">
              PAP Compliance &amp; Efficacy Summary
            </h1>
            <p className="mt-1 text-xs text-[var(--muted)] num">
              Period: {report.range.start_date} to {report.range.end_date} ({report.range.calendar_days} calendar days
              · {report.range.nights_with_data} nights with recorded therapy)
            </p>
          </div>
          <div className="text-left text-xs leading-relaxed text-[var(--fg-2)] sm:text-right num">
            <div>
              <strong className="text-[var(--fg)]">Device:</strong> {dev?.brand || "Sefam"}{" "}
              {dev?.model || "Néa Auto"}
            </div>
            <div>
              <strong className="text-[var(--fg)]">Serial:</strong>{" "}
              <span className="mono">{dev?.serial || "—"}</span>
            </div>
            {dev?.firmware && (
              <div>
                <strong className="text-[var(--fg)]">Firmware:</strong>{" "}
                <span className="mono">{dev.firmware}</span>
              </div>
            )}
            <div>
              <strong className="text-[var(--fg)]">Generated:</strong> {new Date().toLocaleDateString()}
            </div>
          </div>
        </div>

        {/* Editable Patient / Clinician Header Fields */}
        <div className="grid grid-cols-1 gap-4 rounded-xl border border-[var(--border-soft)] bg-[var(--surface-warm)] p-4 sm:grid-cols-3 print:grid-cols-3 print-avoid-break">
          <div>
            <label
              htmlFor="rep-patient"
              className="mb-1 block text-[11px] font-semibold uppercase tracking-wider text-[var(--muted)]"
            >
              Patient Name / ID
            </label>
            <input
              id="rep-patient"
              type="text"
              value={patient}
              onChange={(e) => setPatient(e.target.value)}
              placeholder="Optional patient identifier"
              className="report-print-input w-full rounded-lg border border-[var(--border)] bg-white px-2.5 py-1.5 text-sm text-[var(--fg)] placeholder:text-[var(--meta)] focus:border-[var(--accent)] focus:outline-none"
            />
          </div>
          <div>
            <label
              htmlFor="rep-physician"
              className="mb-1 block text-[11px] font-semibold uppercase tracking-wider text-[var(--muted)]"
            >
              Referring Physician
            </label>
            <input
              id="rep-physician"
              type="text"
              value={physician}
              onChange={(e) => setPhysician(e.target.value)}
              placeholder="Optional clinician name"
              className="report-print-input w-full rounded-lg border border-[var(--border)] bg-white px-2.5 py-1.5 text-sm text-[var(--fg)] placeholder:text-[var(--meta)] focus:border-[var(--accent)] focus:outline-none"
            />
          </div>
          <div>
            <label
              htmlFor="rep-clinic"
              className="mb-1 block text-[11px] font-semibold uppercase tracking-wider text-[var(--muted)]"
            >
              Sleep Center / Clinic
            </label>
            <input
              id="rep-clinic"
              type="text"
              value={clinic}
              onChange={(e) => setClinic(e.target.value)}
              placeholder="Optional clinic reference"
              className="report-print-input w-full rounded-lg border border-[var(--border)] bg-white px-2.5 py-1.5 text-sm text-[var(--fg)] placeholder:text-[var(--meta)] focus:border-[var(--accent)] focus:outline-none"
            />
          </div>
        </div>

        {/* Executive Clinical Summary KPIs */}
        <div className="print-avoid-break">
          <h2 className="mb-3 border-b border-[var(--border)] pb-1.5 text-[13px] font-semibold uppercase tracking-wider text-[var(--fg)]">
            Executive Clinical Summary
          </h2>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4 print:grid-cols-4 num">
            <div className="rounded-xl border border-[var(--border)] px-4 py-3">
              <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--muted)]">
                Total AHI
              </div>
              <div className="mt-1 text-2xl font-semibold leading-tight text-[var(--fg)]">
                {ahi.total_ahi.toFixed(2)}{" "}
                <span className="text-[13px] font-medium text-[var(--muted)]">/h</span>
              </div>
              <div className="mt-0.5 text-[11px]" style={{ color: sev.color }}>
                {sev.label} · Excl. CH {ahi.ahi_no_ch.toFixed(2)}
              </div>
            </div>

            <div className="rounded-xl border border-[var(--border)] px-4 py-3">
              <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--muted)]">
                Compliance (≥4h)
              </div>
              <div className="mt-1 text-2xl font-semibold leading-tight text-[var(--fg)]">
                {comp.nights_ge_4h}/{report.range.nights_with_data}{" "}
                <span className="text-[13px] font-medium text-[var(--muted)]">nights</span>
              </div>
              <div className="mt-0.5 text-[11px] text-[var(--fg-2)]">
                {comp.compliance_pct_used_nights.toFixed(1)}% used · {comp.compliance_pct_period.toFixed(1)}% period
              </div>
            </div>

            <div className="rounded-xl border border-[var(--border)] px-4 py-3">
              <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--muted)]">
                Median Usage
              </div>
              <div className="mt-1 text-2xl font-semibold leading-tight text-[var(--fg)]">
                {formatHours(comp.median_usage_hours)}
              </div>
              <div className="mt-0.5 text-[11px] text-[var(--fg-2)]">
                Avg {formatHours(comp.avg_usage_hours)} · Total {comp.total_usage_hours.toFixed(1)}h
              </div>
            </div>

            <div className="rounded-xl border border-[var(--border)] px-4 py-3">
              <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--muted)]">
                Pressure / Leak p95
              </div>
              <div className="mt-1 text-2xl font-semibold leading-tight text-[var(--fg)]">
                {formatNum(press.p95, 1)}{" "}
                <span className="text-[13px] font-medium text-[var(--muted)]">cmH₂O</span>
              </div>
              <div className="mt-0.5 text-[11px] text-[var(--fg-2)]">
                Unint. Leak p95 {formatNum(leak.unintentional_p95, 2)} L/min
              </div>
            </div>
          </div>
        </div>

        {/* Two-Column Detailed Clinical Tables */}
        <div className="grid grid-cols-1 gap-6 md:grid-cols-2 print:grid-cols-2 print-avoid-break">
          <div>
            <h2 className="mb-3 border-b border-[var(--border)] pb-1.5 text-[13px] font-semibold uppercase tracking-wider text-[var(--fg)]">
              Respiratory Event Indices
            </h2>
            <table className="w-full border-collapse text-xs num">
              <tbody className="divide-y divide-[var(--border-soft)]">
                <tr>
                  <td className="py-1.5 text-[var(--fg-2)]">Total AHI (OA + CA + OH + CH)</td>
                  <td className="py-1.5 text-right font-semibold text-[var(--fg)]">
                    {ahi.total_ahi.toFixed(2)} /h ({totalAhiEvents})
                  </td>
                </tr>
                <tr>
                  <td className="py-1.5 text-[var(--fg-2)]">AHI excluding Central Hypopnea</td>
                  <td className="py-1.5 text-right font-semibold text-[var(--fg)]">
                    {ahi.ahi_no_ch.toFixed(2)} /h
                  </td>
                </tr>
                <tr>
                  <td className="py-1.5 text-[var(--fg-2)]">Obstructive AHI (OAHI)</td>
                  <td className="py-1.5 text-right font-semibold text-[var(--fg)]">{ahi.oahi.toFixed(2)} /h</td>
                </tr>
                <tr>
                  <td className="py-1.5 text-[var(--fg-2)]">Central AHI (CAHI)</td>
                  <td className="py-1.5 text-right font-semibold text-[var(--fg)]">{ahi.cahi.toFixed(2)} /h</td>
                </tr>
                <tr>
                  <td className="py-1.5 text-[var(--fg-2)]">Obstructive Apnea (OA)</td>
                  <td className="py-1.5 text-right font-semibold text-[var(--fg)]">
                    {ahi.oa_index.toFixed(2)} /h ({ahi.counts.oa})
                  </td>
                </tr>
                <tr>
                  <td className="py-1.5 text-[var(--fg-2)]">Central Apnea (CA)</td>
                  <td className="py-1.5 text-right font-semibold text-[var(--fg)]">
                    {ahi.ca_index.toFixed(2)} /h ({ahi.counts.ca})
                  </td>
                </tr>
                <tr>
                  <td className="py-1.5 text-[var(--fg-2)]">Obstructive Hypopnea (OH)</td>
                  <td className="py-1.5 text-right font-semibold text-[var(--fg)]">
                    {ahi.oh_index.toFixed(2)} /h ({ahi.counts.oh})
                  </td>
                </tr>
                <tr>
                  <td className="py-1.5 text-[var(--fg-2)]">Central Hypopnea (CH)</td>
                  <td className="py-1.5 text-right font-semibold text-[var(--fg)]">
                    {ahi.ch_index.toFixed(2)} /h ({ahi.counts.ch})
                  </td>
                </tr>
                <tr>
                  <td className="py-1.5 text-[var(--fg-2)]">RERA Index</td>
                  <td className="py-1.5 text-right font-semibold text-[var(--fg)]">
                    {ahi.rera_index.toFixed(2)} /h ({ahi.counts.rera})
                  </td>
                </tr>
                <tr>
                  <td className="py-1.5 text-[var(--fg-2)]">Snore / Flow Limitation Index</td>
                  <td className="py-1.5 text-right font-semibold text-[var(--fg)]">
                    {ahi.snore_index.toFixed(2)} / {ahi.fl_index.toFixed(2)} /h
                  </td>
                </tr>
              </tbody>
            </table>
          </div>

          <div>
            <h2 className="mb-3 border-b border-[var(--border)] pb-1.5 text-[13px] font-semibold uppercase tracking-wider text-[var(--fg)]">
              Pressure, Leak &amp; Ventilation
            </h2>
            <table className="w-full border-collapse text-xs num">
              <tbody className="divide-y divide-[var(--border-soft)]">
                <tr>
                  <td className="py-1.5 text-[var(--fg-2)]">Pressure Min / Max</td>
                  <td className="py-1.5 text-right font-semibold text-[var(--fg)]">
                    {formatNum(press.min, 2)} / {formatNum(press.max, 2)} cmH₂O
                  </td>
                </tr>
                <tr>
                  <td className="py-1.5 text-[var(--fg-2)]">Pressure Median / p95</td>
                  <td className="py-1.5 text-right font-semibold text-[var(--fg)]">
                    {formatNum(press.median, 2)} / {formatNum(press.p95, 2)} cmH₂O
                  </td>
                </tr>
                <tr>
                  <td className="py-1.5 text-[var(--fg-2)]">EPAP Median / p95</td>
                  <td className="py-1.5 text-right font-semibold text-[var(--fg)]">
                    {formatNum(press.epap_median, 2)} / {formatNum(epapP95, 1)} cmH₂O
                  </td>
                </tr>
                <tr>
                  <td className="py-1.5 text-[var(--fg-2)]">IPAP Median / p95</td>
                  <td className="py-1.5 text-right font-semibold text-[var(--fg)]">
                    {formatNum(press.ipap_median, 2)} / {formatNum(ipapP95, 1)} cmH₂O
                  </td>
                </tr>
                <tr>
                  <td className="py-1.5 text-[var(--fg-2)]">Total Leak Median / p95</td>
                  <td className="py-1.5 text-right font-semibold text-[var(--fg)]">
                    {formatNum(leak.total_median, 1)} / {formatNum(leak.total_p95, 1)} L/min
                  </td>
                </tr>
                <tr>
                  <td className="py-1.5 text-[var(--fg-2)]">Unintentional Leak Median / p95</td>
                  <td className="py-1.5 text-right font-semibold text-[var(--fg)]">
                    {formatNum(leak.unintentional_median, 2)} / {formatNum(leak.unintentional_p95, 2)} L/min
                  </td>
                </tr>
                <tr>
                  <td className="py-1.5 text-[var(--fg-2)]">Large Leak Percentage</td>
                  <td className="py-1.5 text-right font-semibold text-[var(--fg)]">
                    {leak.large_leak_pct.toFixed(2)}%
                  </td>
                </tr>
                <tr>
                  <td className="py-1.5 text-[var(--fg-2)]">Respiratory Rate (Median)</td>
                  <td className="py-1.5 text-right font-semibold text-[var(--fg)]">
                    {cfg?.resp_rate_median != null ? `${cfg.resp_rate_median.toFixed(1)} breaths/min` : "—"}
                  </td>
                </tr>
                <tr>
                  <td className="py-1.5 text-[var(--fg-2)]">Tidal Volume (Median)</td>
                  <td className="py-1.5 text-right font-semibold text-[var(--fg)]">
                    {cfg?.tidal_volume_median != null ? `${Math.round(cfg.tidal_volume_median)} mL` : "—"}
                  </td>
                </tr>
                <tr>
                  <td className="py-1.5 text-[var(--fg-2)]">Minute Ventilation (Median)</td>
                  <td className="py-1.5 text-right font-semibold text-[var(--fg)]">
                    {cfg?.minute_vent_median != null ? `${cfg.minute_vent_median.toFixed(2)} L/min` : "—"}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        {/* Active Device & Prescription Settings */}
        {cfg && (
          <div className="print-avoid-break">
            <h2 className="mb-3 border-b border-[var(--border)] pb-1.5 text-[13px] font-semibold uppercase tracking-wider text-[var(--fg)]">
              Active Device &amp; Prescription Settings
            </h2>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3 print:grid-cols-3 num">
              <div className="setting-cell">
                <div className="mb-0.5 text-[11px] text-[var(--muted)]">Mode &amp; Range</div>
                <div className="text-sm font-semibold text-[var(--fg)]">
                  {cfg.therapy_mode || "APAP"}{" "}
                  {cfg.therapy_mode === "CPAP"
                    ? `${formatNum(cfg.prescribed_pressure, 1)} cmH₂O`
                    : cfg.min_pressure != null && cfg.max_pressure != null
                      ? `${cfg.min_pressure.toFixed(1)}–${cfg.max_pressure.toFixed(1)} cmH₂O`
                      : ""}
                </div>
              </div>
              <div className="setting-cell">
                <div className="mb-0.5 text-[11px] text-[var(--muted)]">Ramp</div>
                <div className="text-sm font-semibold text-[var(--fg)]">
                  {cfg.ramp_mode || "Ramp"} · {cfg.ramp_minutes ?? "—"} min
                  {cfg.ramp_pressure != null ? ` @ ${cfg.ramp_pressure.toFixed(1)} cmH₂O` : ""}
                </div>
              </div>
              <div className="setting-cell">
                <div className="mb-0.5 text-[11px] text-[var(--muted)]">Comfort / Humidifier</div>
                <div className="text-sm font-semibold text-[var(--fg)]">
                  CC+ Lvl {cfg.comfort_level ?? "—"} · Néa H2O Lvl {cfg.humidifier_level ?? "—"}
                </div>
              </div>
            </div>
          </div>
        )}

        {/* Trend Charts */}
        <div>
          <TrendCharts
            daily={report.daily}
            summaryPressure={press}
            summaryLeak={leak}
            summaryAhiCounts={ahi.counts}
          />
        </div>

        {/* Nightly Therapy Log */}
        <div className="print-page-break">
          <h2 className="mb-3 border-b border-[var(--border)] pb-1.5 text-[13px] font-semibold uppercase tracking-wider text-[var(--fg)]">
            Nightly Therapy Log ({report.daily.length} nights)
          </h2>
          <div className="overflow-x-auto rounded-xl border border-[var(--border-soft)] print:overflow-visible">
            <table className="w-full border-collapse text-left text-xs num">
              <thead className="bg-[var(--surface-warm)] text-[11px] font-semibold uppercase tracking-wider text-[var(--muted)]">
                <tr className="border-b border-[var(--border-soft)]">
                  <th className="px-3 py-2.5">Date</th>
                  <th className="px-3 py-2.5">Usage</th>
                  <th className="px-3 py-2.5">≥4h</th>
                  <th className="px-3 py-2.5">AHI</th>
                  <th className="px-3 py-2.5">AHI (no CH)</th>
                  <th className="px-3 py-2.5">OA / CA / OH / CH</th>
                  <th className="px-3 py-2.5">P Med / p95</th>
                  <th className="px-3 py-2.5">Unint. Leak p95</th>
                  <th className="px-3 py-2.5">Large Leak</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-soft)]">
                {[...report.daily].reverse().map((d) => (
                  <tr key={d.sleep_date} className="print-avoid-break">
                    <td className="px-3 py-2 font-semibold text-[var(--fg)]">{d.sleep_date}</td>
                    <td className="px-3 py-2 text-[var(--fg)]">{formatHours(d.usage_hours)}</td>
                    <td className="px-3 py-2 text-[var(--fg-2)]">
                      {d.usage_hours >= 4.0 || d.is_compliant === 1 ? "Yes" : "No (<4h)"}
                    </td>
                    <td className="px-3 py-2 font-semibold text-[var(--fg)]">{d.ahi.toFixed(2)}</td>
                    <td className="px-3 py-2 text-[var(--fg-2)]">{d.ahi_no_ch.toFixed(2)}</td>
                    <td className="mono px-3 py-2 text-[var(--fg-2)]">
                      {d.oa_count}/{d.ca_count}/{d.oh_count}/{d.ch_count}
                    </td>
                    <td className="px-3 py-2 text-[var(--fg)]">
                      {formatNum(d.pressure_median, 2)} / {formatNum(d.pressure_p95, 2)}
                    </td>
                    <td className="px-3 py-2 text-[var(--fg)]">
                      {formatNum(d.leak_unintentional_p95, 2)} L/min
                    </td>
                    <td className="px-3 py-2 text-[var(--fg-2)]">{d.large_leak_pct.toFixed(2)}%</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        {/* Clinical Notes & Sign-Off */}
        <div className="print-avoid-break">
          <h2 className="mb-3 border-b border-[var(--border)] pb-1.5 text-[13px] font-semibold uppercase tracking-wider text-[var(--fg)]">
            Clinical Notes &amp; Interpretation
          </h2>
          <label
            htmlFor="rep-notes"
            className="mb-1.5 block text-[11px] font-semibold uppercase tracking-wider text-[var(--muted)]"
          >
            Physician Remarks
          </label>
          <textarea
            id="rep-notes"
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
            placeholder="Enter therapy interpretation, mask-fit observations, or titration recommendations..."
            className="report-print-input min-h-[78px] w-full resize-y rounded-lg border border-[var(--border)] bg-white px-3 py-2.5 text-sm text-[var(--fg)] focus:border-[var(--accent)] focus:outline-none"
          />

          <div className="mt-6 grid grid-cols-1 gap-8 pt-4 text-xs text-[var(--muted)] sm:grid-cols-2 print:grid-cols-2">
            <div className="border-t border-[var(--border)] pt-1.5">Clinician Signature</div>
            <div className="border-t border-[var(--border)] pt-1.5">Date Reviewed</div>
          </div>

          <p className="mt-4 text-[10.5px] leading-relaxed text-[var(--meta)]">
            Methodology note: SEFAM Néa Auto SD data decoded per OSCAR/oscar-sql specification (10 Hz patient flow =
            total flow − mask vent leak, 5 Hz mask pressure smoothed with 10 s centered moving average, blower-off spans
            &lt; 2.0 cmH₂O ≥ 10 s excluded from usage &amp; quantiles). Total AHI includes OA, CA, OH, and CH; AHI excl.
            CH is reported alongside for parity with Sefam Analyze optional exclusion settings.
          </p>
        </div>
      </article>
    </div>
  );
}
