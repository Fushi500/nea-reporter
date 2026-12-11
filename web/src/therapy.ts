import { formatHours, formatNum } from "./api";
import type { DailySummary, ReportPayload } from "./types";

export type Metric = "usage" | "ahi" | "pressure" | "leak";

export const metrics = {
  usage: { label: "Usage", unit: "hours", color: "#6254de" },
  ahi: { label: "AHI", unit: "events/h", color: "#e46374" },
  pressure: { label: "Pressure", unit: "cmH₂O", color: "#098f87" },
  leak: { label: "Leak", unit: "L/min", color: "#d78428" },
};

export function valueOf(day: DailySummary, metric: Metric, excludeCH = false) {
  switch (metric) {
    case "usage": return day.usage_hours;
    case "ahi": return !day.has_ahi ? null : excludeCH ? (day.has_waveforms ? day.ahi_no_ch : null) : day.ahi;
    case "pressure": return day.pressure_p95;
    case "leak": return day.leak_unintentional_p95;
  }
}

export function metricValue(value: number | null, metric: Metric) {
  if (value == null) return "Unavailable";
  return metric === "usage" ? formatHours(value) : `${formatNum(value, metric === "ahi" ? 2 : 1)} ${metrics[metric].unit}`;
}

export function sourceLabel(source: string) {
  return ({ sd_card: "SD card", ezshare: "ez Share", ble: "Bluetooth", access_lite: "Access Lite" } as Record<string, string>)[source] ?? source;
}

// Sleep dates are calendar labels, never UTC instants to convert to the browser's day.
export function dateLabel(iso: string, options: Intl.DateTimeFormatOptions = { month: "short", day: "numeric" }) {
  return new Date(`${iso}T12:00:00`).toLocaleDateString("en-US", options);
}

export function rangeLabel(start: string | null, end: string | null) {
  const full = { month: "short", day: "numeric", year: "numeric" } as const;
  if (!start || !end || start === end) return start || end ? dateLabel((start || end)!, full) : "Undated period";
  return `${dateLabel(start, start.slice(0, 4) === end.slice(0, 4) ? undefined : full)} – ${dateLabel(end, full)}`;
}

export function clockTime(ms: number) {
  return new Date(ms).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
}

export function downloadNights(report: ReportPayload, demo: boolean) {
  // Export only the displayed night-level rollups, without identifiers or free text.
  const columns = [
    ...(demo ? ["nea_sample_data"] : []), "Date", "Source", "Sessions", "Usage hours", "AHI", "AHI excluding CH", "OA count", "CA count",
    "OH count", "CH count", "Pressure median (cmH2O)", "Pressure 95 (cmH2O)",
    "Unintentional leak median (L/min)", "Unintentional leak 95 (L/min)", "Large leak (%)",
  ];
  const rows = report.daily.map((d) => {
    const detailed = d.has_ahi && d.has_waveforms;
    return [
      ...(demo ? ["synthetic"] : []), d.sleep_date, sourceLabel(d.primary_source), d.session_count, d.usage_hours, valueOf(d, "ahi"),
      valueOf(d, "ahi", true), ...(detailed ? [d.oa_count, d.ca_count, d.oh_count, d.ch_count] : [null, null, null, null]),
      d.pressure_median, d.pressure_p95, d.leak_unintentional_median, d.leak_unintentional_p95,
      d.has_large_leak ? d.large_leak_pct : null,
    ].join(",");
  });
  const href = URL.createObjectURL(new Blob([[columns.join(","), ...rows, ""].join("\r\n")], { type: "text/csv;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = href;
  link.download = `nea-${demo ? "sample-" : ""}${report.range.start_date}-${report.range.end_date}.csv`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(href), 1000);
}
