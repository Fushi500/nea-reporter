import { useLayoutEffect, useRef, useState } from "react";
import { Activity, Clock3, Gauge, Wind } from "lucide-react";
import { dateLabel, metrics, metricValue, valueOf, type Metric } from "../therapy";
import type { DailySummary, ReportPayload, SessionRecord } from "../types";
import { Reading } from "./NightReview";
import { SessionTimes } from "./SessionTimes";

const metricKeys = Object.keys(metrics) as Metric[];
const icons = { usage: Clock3, ahi: Activity, pressure: Gauge, leak: Wind };
const descriptions = {
  usage: "Average per recorded night",
  ahi: "Apnea–hypopnea index",
  pressure: "Usage-weighted mean of recorded session pressure P95 values",
  leak: "Usage-weighted mean of recorded session unintentional leak P95 values",
};

function chartScale(max: number, metric: Metric) {
  const peak = Math.max(max, metric === "usage" ? 8 : 1);
  const step = [0.25, 0.5, 1, 2, 2.5, 3, 4, 5, 10, 20, 25, 40, 50, 100].find(s => s * 4 >= peak) ?? Math.ceil(peak / 4);
  return step * 4;
}

interface ChartProps {
  report: ReportPayload;
  selected: DailySummary;
  recordings: Map<string, SessionRecord[]>;
  metric: Metric;
  onSelect: (key: Metric) => void;
  onNight: (day: DailySummary) => void;
}

export function TrendCharts({ report, metric, selected, onSelect, onNight, recordings }: ChartProps) {
  const { daily, compliance, pressure, leak, ahi_breakdown: ahi, range } = report;
  const [excludeCH, setExcludeCH] = useState(false);
  const multiYear = range.start_date?.slice(0, 4) !== range.end_date?.slice(0, 4);
  const [hover, setHover] = useState<{ index: number; x: number } | null>(null);
  const [focus, setFocus] = useState<number | null>(null);
  const scroll = useRef<HTMLDivElement>(null);
  const values = daily.map(day => valueOf(day, metric, excludeCH));
  const present = values.filter(v => v != null);
  const top = chartScale(Math.max(...present), metric);
  const usage = metric === "usage";
  const tickCount = Math.min(daily.length, !multiYear && daily.length > 10 ? 7 : 4);
  const intervals = usage && top === 10 ? 5 : 4;
  const ticks = Array.from({ length: intervals + 1 }, (_, i) => i / intervals);
  const focused = focus ?? daily.indexOf(selected);
  const averages = {
    usage: compliance?.avg_usage_hours ?? null,
    ahi: range.ahi_nights && ahi ? (excludeCH ? ahi.ahi_no_ch : ahi.total_ahi) : null,
    pressure: pressure?.p95 ?? null,
    leak: leak?.unintentional_p95 ?? null,
  };
  function showTip(index: number, bar: HTMLButtonElement) {
    const plot = scroll.current;
    if (plot) setHover({ index, x: bar.offsetLeft + bar.offsetWidth / 2 - plot.scrollLeft });
  }

  // Scroll within the plot only, keeping the page and its keyboard focus stable.
  useLayoutEffect(() => {
    const plot = scroll.current;
    const mark = plot?.querySelector<HTMLButtonElement>('[aria-current="date"]');
    if (!plot || !mark) return;
    const center = () => { plot.scrollLeft = mark.offsetLeft - (plot.clientWidth - mark.offsetWidth) / 2; };
    center();
    const resize = new ResizeObserver(center);
    resize.observe(plot);
    return () => resize.disconnect();
  }, [selected, metric]);

  return (
    <div className={recordings.size ? "panel trends with-times" : "panel trends"}>
      <section className="trend-plot" aria-label="Nightly trends">
        <div className="metric-options" role="group" aria-label="Period averages and trend metric">
          {metricKeys.map(key => {
            const Icon = icons[key];
            return <button key={key} aria-pressed={metric === key} title={descriptions[key]} onClick={() => onSelect(key)}>
              <span><Icon />{key === "usage" ? "Avg. usage" : key === "ahi" && excludeCH ? "AHI excl. CH" : metrics[key].label}</span>
              <strong><Reading value={averages[key]} metric={key} /></strong>
            </button>;
          })}
        </div>
        {metric === "ahi" && daily.some(d => d.has_waveforms && d.has_ahi) && (
          <label className="check"><input type="checkbox" checked={excludeCH} onChange={e => setExcludeCH(e.target.checked)} />
            Exclude central hypopneas (detailed nights only)
          </label>
        )}
        {!present.length ? <div className="chart-empty">No {metrics[metric].label} readings in this period.</div> :
          <div className={multiYear ? "chart-area multi-year" : "chart-area"}>
            <div className="y-axis">{ticks.map(tick => (
              <span key={tick} style={{ bottom: `${tick * 100}%` }}>{Number((top * tick).toFixed(2))}{usage ? "h" : ""}</span>
            ))}</div>
            <div className="plot-window">
              <div className="plot-scroll" ref={scroll} onScroll={() => {
                if (focus === null) setHover(null);
                else if (document.activeElement instanceof HTMLButtonElement) showTip(focus, document.activeElement);
              }}>
                <div className="plot" style={{ minWidth: daily.length > 31 ? daily.length * 14 : undefined }}>
                  {ticks.map(tick => <div key={tick} className="gridline" style={{ bottom: `${tick * 100}%` }} />)}
                  {usage && <div className="reference" style={{ bottom: `${400 / top}%` }} />}
                  {daily.map((day, i) => {
                    const v = values[i];
                    const text = metricValue(v, metric);
                    const isShort = usage && day.is_compliant === 0;
                    return (
                      <button
                        key={day.sleep_date} className={`bar ${isShort ? "short" : ""}`}
                        tabIndex={i === focused ? 0 : -1} aria-current={day === selected ? "date" : undefined}
                        aria-label={`${day.sleep_date}, ${text}. Night details`}
                        onPointerEnter={e => showTip(i, e.currentTarget)} onPointerLeave={() => setHover(null)}
                        onFocus={e => { setFocus(i); showTip(i, e.currentTarget); }} onBlur={() => { setHover(null); setFocus(null); }}
                        onClick={() => { setHover(null); onNight(day); }}
                        onKeyDown={e => {
                          if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
                          e.preventDefault();
                          const adjacent = e.key === "ArrowLeft" ? e.currentTarget.previousElementSibling : e.currentTarget.nextElementSibling;
                          if (adjacent instanceof HTMLButtonElement) adjacent.focus();
                        }}
                      >
                        <span className={v == null ? "missing" : ""} style={{ height: `${(v ?? 0) * 100 / top}%` }} />
                      </button>
                    );
                  })}
                  <div className="x-axis">{Array.from({ length: tickCount }, (_, pos) => {
                    const i = tickCount === 1 ? 0 : Math.round(pos * (daily.length - 1) / (tickCount - 1));
                    return <span key={i} style={{ left: `${100 * (i + .5) / daily.length}%` }}>{dateLabel(daily[i].sleep_date)}
                      {multiYear && <small>{daily[i].sleep_date.slice(0, 4)}</small>}</span>;
                  })}</div>
                </div>
              </div>
              {hover && <span className="bar-tip" style={{ left: `clamp(0px, ${hover.x}px - 75px, 100% - 150px)` }}>
                {dateLabel(daily[hover.index].sleep_date, { weekday: "short", day: "numeric", month: "short", year: multiYear ? "numeric" : undefined })}
                <strong>{metricValue(values[hover.index], metric)}</strong>
              </span>}
            </div>
          </div>}
        <div className="chart-legend">
          {usage && <span><i className="line-key" />{compliance?.nights_ge_4h} of {daily.length} nights ≥ 4h</span>}
          {!usage && <span>{metric === "leak" ? "Unintentional leak" : metric === "pressure" ? "Therapy pressure" : "Apnea–hypopnea index"}{metric !== "ahi" && " · 95th percentile"}</span>}
          {present.length !== daily.length && <span>– Unavailable</span>}
          <span className="selected-key"><i />{dateLabel(selected.sleep_date, { month: "short", day: "numeric", year: multiYear ? "numeric" : undefined })} · {metricValue(valueOf(selected, metric, excludeCH), metric)}</span>
        </div>
      </section>
      {!!recordings.size && <SessionTimes daily={daily} selected={selected} recordings={recordings} onNight={onNight} />}
    </div>
  );
}
