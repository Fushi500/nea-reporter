import { Printer } from "lucide-react";
import { formatHours, formatNum } from "../api";
import type { ReportPayload } from "../types";
import { TrendCharts } from "./TrendCharts";

interface PhysicianReportProps {
  report: ReportPayload;
}

export function PhysicianReport({ report }: PhysicianReportProps) {
  if (report.empty || !report.compliance || !report.ahi_breakdown || !report.pressure || !report.leak) {
    return (
      <div className="rounded-xl border border-slate-200 bg-white p-10 text-center text-sm text-slate-500">
        No sessions in selected range to generate a clinical physician report.
      </div>
    );
  }

  const dev = report.device;
  const comp = report.compliance;
  const ahi = report.ahi_breakdown;
  const press = report.pressure;
  const leak = report.leak;
  const cfg = report.latest_settings;
  const cmsCompliant = comp.compliance_pct_period >= 70.0;

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between rounded-xl border border-slate-200 bg-white px-4 py-3 no-print">
        <div>
          <h2 className="text-sm font-semibold text-slate-900">Sleep Physician Clinical Summary</h2>
          <p className="text-xs text-slate-500">
            Print-optimized A4 / US Letter report formatted for direct clinical review or PDF export
          </p>
        </div>
        <button
          type="button"
          onClick={() => window.print()}
          className="inline-flex items-center gap-2 rounded-lg bg-slate-900 px-4 py-2 text-xs font-semibold text-white hover:bg-slate-800"
        >
          <Printer className="h-4 w-4" />
          Print / Save PDF
        </button>
      </div>

      {/* Printable Report Sheet */}
      <div className="mx-auto max-w-4xl rounded-xl border border-slate-200 bg-white p-8 shadow-xs print:border-0 print:p-0 print:shadow-none">
        {/* Header */}
        <div className="flex flex-wrap items-start justify-between border-b-2 border-slate-900 pb-4">
          <div>
            <p className="text-[11px] font-bold uppercase tracking-widest text-sky-700">
              PAP Therapy Compliance &amp; Efficacy Report
            </p>
            <h1 className="mt-0.5 text-2xl font-bold text-slate-900">
              {dev?.brand || "Sefam"} {dev?.model || "Néa Auto"}
            </h1>
            <p className="text-xs text-slate-600">
              REF M-117012 · Humidifier: Néa H2O (REF M-217030-01) · Serial: <strong>{dev?.serial || "—"}</strong>{" "}
              {dev?.firmware ? `· FW ${dev.firmware}` : ""}
            </p>
          </div>
          <div className="text-right text-xs text-slate-600">
            <div className="font-semibold text-slate-900">
              Reporting Period: {report.range.start_date} → {report.range.end_date}
            </div>
            <div>
              {report.range.nights_with_data} nights recorded / {report.range.calendar_days} calendar days
            </div>
            <div className="mt-1 text-[11px] text-slate-400">
              Generated locally on {new Date().toLocaleDateString()}
            </div>
          </div>
        </div>

        {/* Section 1: Compliance & Respiratory Efficacy Grid */}
        <div className="mt-5 grid grid-cols-1 gap-4 md:grid-cols-2 print-avoid-break">
          <div className="rounded-lg border border-slate-200 p-4">
            <div className="mb-2 flex items-center justify-between">
              <h3 className="text-xs font-bold uppercase tracking-wide text-slate-700">1. Adherence &amp; Compliance</h3>
              <span
                className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${
                  cmsCompliant ? "bg-emerald-100 text-emerald-800" : "bg-amber-100 text-amber-800"
                }`}
              >
                {cmsCompliant ? "MEETS ≥70% / 4h BENCHMARK" : "BELOW 70% / 4h BENCHMARK"}
              </span>
            </div>
            <table className="w-full text-xs">
              <tbody className="divide-y divide-slate-100">
                <tr>
                  <td className="py-1.5 text-slate-600">Nights with usage ≥ 4 hours</td>
                  <td className="py-1.5 text-right font-semibold text-slate-900">
                    {comp.nights_ge_4h} / {report.range.calendar_days} ({comp.compliance_pct_period.toFixed(1)}%)
                  </td>
                </tr>
                <tr>
                  <td className="py-1.5 text-slate-600">Compliance (% of days used)</td>
                  <td className="py-1.5 text-right font-semibold text-slate-900">
                    {comp.compliance_pct_used_nights.toFixed(1)}%
                  </td>
                </tr>
                <tr>
                  <td className="py-1.5 text-slate-600">Average usage (days used)</td>
                  <td className="py-1.5 text-right font-semibold text-slate-900">{formatHours(comp.avg_usage_hours)}</td>
                </tr>
                <tr>
                  <td className="py-1.5 text-slate-600">Average usage (all calendar days)</td>
                  <td className="py-1.5 text-right font-semibold text-slate-900">
                    {formatHours(comp.avg_usage_all_days)}
                  </td>
                </tr>
                <tr>
                  <td className="py-1.5 text-slate-600">Median nightly usage</td>
                  <td className="py-1.5 text-right font-semibold text-slate-900">
                    {formatHours(comp.median_usage_hours)}
                  </td>
                </tr>
                <tr>
                  <td className="py-1.5 text-slate-600">Total therapy hours (blower-on)</td>
                  <td className="py-1.5 text-right font-semibold text-slate-900">
                    {comp.total_usage_hours.toFixed(1)} h
                  </td>
                </tr>
              </tbody>
            </table>
          </div>

          <div className="rounded-lg border border-slate-200 p-4">
            <div className="mb-2 flex items-center justify-between">
              <h3 className="text-xs font-bold uppercase tracking-wide text-slate-700">2. Respiratory Indices (/hr)</h3>
              <span
                className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${
                  ahi.total_ahi < 5 ? "bg-emerald-100 text-emerald-800" : "bg-amber-100 text-amber-800"
                }`}
              >
                TOTAL AHI {ahi.total_ahi.toFixed(2)}
              </span>
            </div>
            <table className="w-full text-xs">
              <tbody className="divide-y divide-slate-100">
                <tr>
                  <td className="py-1.5 font-medium text-slate-800">Total AHI (OA + CA + OH + CH)</td>
                  <td className="py-1.5 text-right font-bold text-slate-900">{ahi.total_ahi.toFixed(2)} /h</td>
                </tr>
                <tr>
                  <td className="py-1.5 text-slate-600">AHI excl. Central Hypopneas (Sefam option)</td>
                  <td className="py-1.5 text-right font-medium text-slate-700">{ahi.ahi_no_ch.toFixed(2)} /h</td>
                </tr>
                <tr>
                  <td className="py-1.5 text-slate-600">Obstructive Apnea Index (OA)</td>
                  <td className="py-1.5 text-right text-slate-900">
                    {ahi.oa_index.toFixed(2)} /h ({ahi.counts.oa})
                  </td>
                </tr>
                <tr>
                  <td className="py-1.5 text-slate-600">Central Apnea Index (CA)</td>
                  <td className="py-1.5 text-right text-slate-900">
                    {ahi.ca_index.toFixed(2)} /h ({ahi.counts.ca})
                  </td>
                </tr>
                <tr>
                  <td className="py-1.5 text-slate-600">Hypopnea Index (OH {ahi.oh_index.toFixed(2)} · CH {ahi.ch_index.toFixed(2)})</td>
                  <td className="py-1.5 text-right text-slate-900">
                    {ahi.h_index.toFixed(2)} /h ({ahi.counts.hypopnea})
                  </td>
                </tr>
                <tr>
                  <td className="py-1.5 text-slate-600">RERA / Flow Limitation / Snore</td>
                  <td className="py-1.5 text-right text-slate-900">
                    {ahi.rera_index.toFixed(2)} / {ahi.fl_index.toFixed(2)} / {ahi.snore_index.toFixed(2)}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        {/* Section 2: Pressure, Leak & Device Configuration */}
        <div className="mt-4 grid grid-cols-1 gap-4 md:grid-cols-3 print-avoid-break">
          <div className="rounded-lg border border-slate-200 p-4">
            <h3 className="mb-2 text-xs font-bold uppercase tracking-wide text-slate-700">3. Pressure Titration</h3>
            <dl className="space-y-1 text-xs">
              <div className="flex justify-between">
                <dt className="text-slate-600">Min / Max Delivered</dt>
                <dd className="font-semibold">
                  {formatNum(press.min)} – {formatNum(press.max)} cmH₂O
                </dd>
              </div>
              <div className="flex justify-between">
                <dt className="text-slate-600">Median Pressure</dt>
                <dd className="font-semibold">{formatNum(press.median)} cmH₂O</dd>
              </div>
              <div className="flex justify-between">
                <dt className="text-slate-600">95th Percentile</dt>
                <dd className="font-semibold text-blue-700">{formatNum(press.p95)} cmH₂O</dd>
              </div>
              <div className="flex justify-between">
                <dt className="text-slate-600">Median EPAP / IPAP</dt>
                <dd className="font-medium">
                  {formatNum(press.epap_median)} / {formatNum(press.ipap_median)} cmH₂O
                </dd>
              </div>
            </dl>
          </div>

          <div className="rounded-lg border border-slate-200 p-4">
            <h3 className="mb-2 text-xs font-bold uppercase tracking-wide text-slate-700">4. Mask Leak</h3>
            <dl className="space-y-1 text-xs">
              <div className="flex justify-between">
                <dt className="text-slate-600">Unintentional Median</dt>
                <dd className="font-semibold">{formatNum(leak.unintentional_median)} L/min</dd>
              </div>
              <div className="flex justify-between">
                <dt className="text-slate-600">Unintentional 95th</dt>
                <dd className="font-semibold">{formatNum(leak.unintentional_p95)} L/min</dd>
              </div>
              <div className="flex justify-between">
                <dt className="text-slate-600">Total Leak Med / P95</dt>
                <dd className="font-medium">
                  {formatNum(leak.total_median)} / {formatNum(leak.total_p95)} L/min
                </dd>
              </div>
              <div className="flex justify-between">
                <dt className="text-slate-600">Large Leak (&gt;24 L/min)</dt>
                <dd className="font-semibold">{leak.large_leak_pct.toFixed(1)}% of time</dd>
              </div>
            </dl>
          </div>

          <div className="rounded-lg border border-slate-200 p-4">
            <h3 className="mb-2 text-xs font-bold uppercase tracking-wide text-slate-700">5. Device Settings</h3>
            <dl className="space-y-1 text-xs">
              <div className="flex justify-between">
                <dt className="text-slate-600">Therapy Mode</dt>
                <dd className="font-semibold">{cfg?.therapy_mode || "APAP"}</dd>
              </div>
              <div className="flex justify-between">
                <dt className="text-slate-600">Prescribed Range</dt>
                <dd className="font-semibold">
                  {cfg?.therapy_mode === "CPAP"
                    ? `${formatNum(cfg.prescribed_pressure)} cmH₂O`
                    : `${formatNum(cfg?.min_pressure)} – ${formatNum(cfg?.max_pressure)} cmH₂O`}
                </dd>
              </div>
              <div className="flex justify-between">
                <dt className="text-slate-600">Ramp / CC+ Relief</dt>
                <dd className="font-medium">
                  {cfg?.ramp_mode || "Ramp"} {cfg?.ramp_minutes ?? "—"}m · CC+ {cfg?.comfort_level ?? "—"}
                </dd>
              </div>
              <div className="flex justify-between">
                <dt className="text-slate-600">Néa H2O / Circuit</dt>
                <dd className="font-medium">
                  Lvl {cfg?.humidifier_level ?? "—"} · {cfg?.patient_circuit_mm ? `${cfg.patient_circuit_mm} mm` : "—"}
                </dd>
              </div>
            </dl>
          </div>
        </div>

        {/* Trend Charts */}
        <div className="mt-5">
          <TrendCharts daily={report.daily} />
        </div>

        {/* Nightly Summary Table */}
        <div className="mt-6 print-page-break">
          <h3 className="mb-2 text-xs font-bold uppercase tracking-wide text-slate-700">
            6. Night-by-Night Therapy Log ({report.daily.length} nights)
          </h3>
          <div className="overflow-x-auto rounded-lg border border-slate-200">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-50 text-[11px] uppercase text-slate-600">
                <tr>
                  <th className="px-2.5 py-2">Date</th>
                  <th className="px-2.5 py-2 text-right">Usage</th>
                  <th className="px-2.5 py-2 text-right">AHI</th>
                  <th className="px-2.5 py-2 text-right">OA</th>
                  <th className="px-2.5 py-2 text-right">CA</th>
                  <th className="px-2.5 py-2 text-right">Hyp</th>
                  <th className="px-2.5 py-2 text-right">P Med / P95</th>
                  <th className="px-2.5 py-2 text-right">Leak Med / P95</th>
                  <th className="px-2.5 py-2 text-right">LL %</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {report.daily.map((d) => (
                  <tr key={d.sleep_date}>
                    <td className="px-2.5 py-1.5 font-mono font-medium text-slate-800">{d.sleep_date}</td>
                    <td className="px-2.5 py-1.5 text-right">{formatHours(d.usage_hours)}</td>
                    <td className="px-2.5 py-1.5 text-right font-semibold">{d.ahi.toFixed(2)}</td>
                    <td className="px-2.5 py-1.5 text-right text-slate-600">{d.oa_index.toFixed(1)}</td>
                    <td className="px-2.5 py-1.5 text-right text-slate-600">{d.ca_index.toFixed(1)}</td>
                    <td className="px-2.5 py-1.5 text-right text-slate-600">{d.h_index.toFixed(1)}</td>
                    <td className="px-2.5 py-1.5 text-right">
                      {formatNum(d.pressure_median)} / {formatNum(d.pressure_p95)}
                    </td>
                    <td className="px-2.5 py-1.5 text-right">
                      {formatNum(d.leak_unintentional_median)} / {formatNum(d.leak_unintentional_p95)}
                    </td>
                    <td className="px-2.5 py-1.5 text-right">{d.large_leak_pct.toFixed(1)}%</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="mt-3 text-[10px] text-slate-400">
            Methodology note: SEFAM Néa Auto SD data decoded per OSCAR/oscar-sql specification (10 Hz patient flow =
            total flow − mask vent leak, 5 Hz mask pressure smoothed with 10 s centered moving average, blower-off spans
            &lt; 2.0 cmH₂O ≥ 10 s excluded from usage &amp; quantiles). Total AHI includes OA, CA, OH, and CH; AHI excl.
            CH is reported alongside for parity with Sefam Analyze optional exclusion settings.
          </p>
        </div>
      </div>
    </div>
  );
}
