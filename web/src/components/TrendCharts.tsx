import { useId, useLayoutEffect, useRef, useState, type CSSProperties } from "react";
import { Activity, ChevronDown, Clock3, Gauge, Wind } from "lucide-react";
import { formatHours, formatNum } from "../api";
import { dateLabel, metrics, metricValue, valueOf, type Metric } from "../therapy";
import type { DailySummary, ReportPayload } from "../types";

const metricKeys = Object.keys(metrics) as Metric[];
const icons = { usage: Clock3, ahi: Activity, pressure: Gauge, leak: Wind };
const labels = { usage: "Avg. usage", ahi: "AHI", pressure: "Pressure", leak: "Mask leak" };
const seriesLabels = { usage: "Hours of use", ahi: "Apnea–hypopnea index", pressure: "Pressure · P95", leak: "Unintentional leak · P95" };

function Sparkline({ values }: { values: (number | null)[] }) {
  const id = useId();
  const valid = values.filter((x) => x !== null);
  if (valid.length < 2) return null;
  const min = Math.min(...valid);
  const max = Math.max(...valid);
  const x = (i: number) => 2 + i * 96 / (values.length - 1);
  const y = (v: number) => max === min ? 20 : 32 - 27 * (v - min) / (max - min);
  const segments: { x: number; y: number }[][] = [];
  values.forEach((v, i) => {
    if (v == null) return;
    if (values[i - 1] == null) segments.push([]);
    segments[segments.length - 1].push({ x: x(i), y: y(v) });
  });
  return (
    <svg className="spark" viewBox="0 0 100 42" aria-hidden="true" preserveAspectRatio="none">
      <defs><linearGradient id={id} x2="0" y2="1">
        <stop stopColor="currentColor" stopOpacity=".22" /><stop offset="1" stopColor="currentColor" stopOpacity="0" />
      </linearGradient></defs>
      {segments.map((points, index) => {
        const last = points[points.length - 1];
        const d = points.map((p, i) => {
          if (!i) return `M${p.x} ${p.y}`;
          const prev = points[i - 1];
          const dx = (p.x - prev.x) / 3;
          return `C${prev.x + dx} ${prev.y} ${p.x - dx} ${p.y} ${p.x} ${p.y}`;
        }).join("");
        return <g key={index}>
          <path d={`${d}V42H${points[0].x}Z`} fill={`url(#${id})`} />
          <path d={d} fill="none" stroke="currentColor" strokeWidth="1.8" vectorEffect="non-scaling-stroke" />
          <circle cx={last.x} cy={last.y} r="2" fill="currentColor" />
        </g>;
      })}
    </svg>
  );
}

export function SummaryCards({ report, onSelect }: { report: ReportPayload; onSelect: (metric: Metric) => void }) {
  const { compliance: usage, ahi_breakdown: ahi, pressure, leak, range } = report;
  if (!usage || !ahi || !pressure || !leak) return null;
  const duration = formatHours(usage.avg_usage_hours).match(/\d+/g)!;
  const counts = ahi.counts;
  const details = {
    usage: `${usage.nights_ge_4h} of ${range.nights_with_data} nights ≥ 4h`,
    ahi: range.detailed_nights === range.nights_with_data
      ? `${(counts.oa + counts.ca + counts.hypopnea).toLocaleString()} events`
      : `${range.ahi_nights} of ${range.nights_with_data} nights with AHI`,
    pressure: pressure.p95 == null ? "P95 unavailable" : "Avg. nightly P95",
    leak: leak.unintentional_p95 == null ? "P95 unavailable" : "Unintentional · P95",
  };
  const mainValues = {
    usage: <>{duration[0]}<small>h</small> {duration[1]}<small>m</small></>,
    ahi: range.ahi_nights ? formatNum(ahi.total_ahi, 2) : "—",
    pressure: formatNum(pressure.p95),
    leak: formatNum(leak.unintentional_p95),
  };
  return (
    <div className="summary-grid">
      {metricKeys.map(key => {
        const Icon = icons[key];
        return (
          <button key={key} className="panel metric" style={{ "--tone": metrics[key].color } as CSSProperties}
            onClick={() => onSelect(key)} title={`Show ${seriesLabels[key].toLowerCase()} trend`}>
            <span className="metric-name"><span><Icon size={17} /></span>{labels[key]}</span>
            <strong>{mainValues[key]}{key !== "usage" && <small> {metrics[key].unit}</small>}</strong>
            <span className="metric-detail">{details[key]}</span>
            <Sparkline values={report.daily.map(day => valueOf(day, key))} />
          </button>
        );
      })}
    </div>
  );
}

function chartScale(max: number, metric: Metric) {
  const peak = Math.max(max, metric === "usage" ? 8 : 1);
  const step = [0.25, 0.5, 1, 2, 2.5, 3, 4, 5, 10, 20, 25, 40, 50, 100].find(s => s * 4 >= peak) ?? Math.ceil(peak / 4);
  return step * 4;
}

interface ChartProps {
  daily: DailySummary[];
  metric: Metric;
  onSelect: (key: Metric) => void;
  onNight: (day: DailySummary) => void;
}

export function TrendCharts({ daily, metric, onSelect, onNight }: ChartProps) {
  const [excludeCH, setExcludeCH] = useState(false);
  const [hover, setHover] = useState<number | null>(null);
  const [focus, setFocus] = useState(daily.length - 1);
  const scroll = useRef<HTMLDivElement>(null);
  const values = daily.map(day => valueOf(day, metric, excludeCH));
  const present = values.filter(v => v != null);
  const top = chartScale(Math.max(...present), metric);
  const usage = metric === "usage";
  const tickCount = Math.min(daily.length, daily.length > 10 ? 7 : 4);
  const intervals = usage && top === 10 ? 5 : 4;
  const ticks = Array.from({ length: intervals + 1 }, (_, i) => i / intervals);
  const focused = Math.min(focus, daily.length - 1);
  const maxBars = 90;
  // Long periods retain every night and scroll horizontally. Keep the latest ones in view.
  useLayoutEffect(() => {
    const plot = scroll.current;
    if (plot) plot.scrollLeft = plot.scrollWidth;
  }, [daily, metric]);

  return (
    <section className="panel trends" aria-label="Nightly trends" style={{ "--tone": metrics[metric].color } as CSSProperties}>
      <div className="section-heading">
        <div><h2>Nightly trends</h2>
          <p className="helper">{seriesLabels[metric]}{!usage && ` (${metrics[metric].unit})`}</p>
        </div>
        <div className="select-wrap">
          <select aria-label="Trend metric" value={metric} onChange={(e) => onSelect(e.target.value as Metric)}>
            {metricKeys.map((key) => <option key={key} value={key}>{metrics[key].label}</option>)}
          </select><ChevronDown />
        </div>
      </div>
      {metric === "ahi" && daily.some(d => d.has_waveforms && d.has_ahi) && (
        <label className="check"><input type="checkbox" checked={excludeCH} onChange={e => setExcludeCH(e.target.checked)} />
          Exclude central hypopneas (detailed nights only)
        </label>
      )}
      {!present.length ? <div className="chart-empty">No {seriesLabels[metric].toLowerCase()} readings in this period.</div> :
        <div className="chart-area">
          <div className="y-axis">{ticks.map(tick => (
            <span key={tick} style={{ bottom: `${tick * 100}%` }}>{Number((top * tick).toFixed(2))}{usage ? "h" : ""}</span>
          ))}</div>
          <div className="plot-scroll" ref={scroll}>
            <div className="plot" style={{ minWidth: daily.length > maxBars ? daily.length * 10 : undefined }}>
              {ticks.map(tick => <div key={tick} className="gridline" style={{ bottom: `${tick * 100}%` }} />)}
              {usage && <div className="reference" style={{ bottom: `${400 / top}%` }} />}
              {daily.map((day, i) => {
                const v = values[i];
                const current = i === hover;
                const text = metricValue(v, metric);
                const isShort = usage && day.is_compliant === 0;
                return (
                  <button
                    key={day.sleep_date} className={`bar ${isShort ? "short" : ""}`}
                    tabIndex={i === focused ? 0 : -1}
                    aria-label={`${day.sleep_date}, ${text}. Night details`}
                    onPointerEnter={() => setHover(i)} onPointerLeave={() => setHover(null)}
                    onFocus={() => { setFocus(i); setHover(i); }} onBlur={() => setHover(null)}
                    onClick={() => { setHover(null); onNight(day); }}
                    onKeyDown={e => {
                      if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
                      e.preventDefault();
                      const adjacent = e.key === "ArrowLeft" ? e.currentTarget.previousElementSibling : e.currentTarget.nextElementSibling;
                      if (adjacent instanceof HTMLButtonElement) adjacent.focus();
                    }}
                  >
                    <span className={v == null ? "missing" : ""} style={{ height: `${(v ?? 0) * 100 / top}%` }} />
                    {current && <span className={`bar-tip ${i < daily.length * .23 ? "left-tip" : i > daily.length * .74 ? "right-tip" : ""}`}>
                      {dateLabel(day.sleep_date, { weekday: "short", day: "numeric", month: "short" })}<strong>{text}</strong>
                    </span>}
                  </button>
                );
              })}
              <div className="x-axis">{Array.from({ length: tickCount }, (_, pos) => {
                const i = tickCount === 1 ? 0 : Math.round(pos * (daily.length - 1) / (tickCount - 1));
                return <span key={i} style={{ left: `${100 * (i + .5) / daily.length}%` }}>{dateLabel(daily[i].sleep_date)}</span>;
              })}</div>
            </div>
          </div>
        </div>}
      <div className="chart-legend">
        <span><i />{usage ? "4h or more" : "Recorded nights"}</span>
        {usage && <span><i className="short" />Under 4h</span>}
        {present.length !== daily.length && <span>– Unavailable</span>}
        <span className="chart-hint">Select a night for details</span>
      </div>
    </section>
  );
}
