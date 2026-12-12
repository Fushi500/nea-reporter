import { Activity, ArrowUpRight, ChevronLeft, ChevronRight, Moon, NotebookPen } from "lucide-react";
import { formatHours, formatNum } from "../api";
import { clockTime, dateLabel, metrics, sourceLabel, valueOf, type Metric } from "../therapy";
import type { DailySummary, SessionRecord } from "../types";

export function Reading({ value, metric }: { value: number | null; metric: Metric }) {
  if (value === null) return <span aria-label="Unavailable">—</span>;
  if (metric === "usage") {
    const [hours, minutes] = formatHours(value).match(/\d+/g)!;
    return <>{hours}<small>h</small> {minutes}<small>m</small></>;
  }
  return <>{formatNum(value, metric === "ahi" ? 2 : 1)} <small>{metrics[metric].unit}</small></>;
}

interface ReviewProps {
  daily: DailySummary[];
  day: DailySummary;
  recordings: SessionRecord[];
  active: SessionRecord | null;
  onSelect: (date: string) => void;
  onDetails: () => void;
  onOpen: (id: number) => void;
  hasNote: boolean;
}

export function NightReview({ daily, day, recordings, active, onSelect, onDetails, onOpen, hasNote }: ReviewProps) {
  const index = daily.indexOf(day);
  const latest = daily.length - 1;
  const times = recordings.map(s => `${clockTime(s.start_time_ms)}–${clockTime(s.end_time_ms)}`);
  const multiYear = daily[0].sleep_date.slice(0, 4) !== daily[latest].sleep_date.slice(0, 4);
  const date = day.sleep_date;

  return (
    <section className="night-focus" aria-label="Night review">
      <div className="night-date">
        <h1 aria-live="polite" aria-atomic="true">
          <time dateTime={date} title={dateLabel(date, { dateStyle: "full" })}>
            <span className="full-date">{dateLabel(date, { weekday: "long", month: "long", day: "numeric" })}</span>
            <span className="short-date">{dateLabel(date, { weekday: "short", month: "short", day: "numeric" })}</span>
            {multiYear && <span className="year"> {date.slice(0, 4)}</span>}
          </time>
        </h1>
        <div className="night-arrows">
          <button aria-label="Previous recorded night" disabled={index === 0} onClick={() => onSelect(daily[index - 1].sleep_date)}><ChevronLeft /></button>
          <button aria-label="Next recorded night" disabled={index === latest} onClick={() => onSelect(daily[index + 1].sleep_date)}><ChevronRight /></button>
        </div>
      </div>
      <div className="night-meta">
        <Moon />
        {times.length === 1 && <span>{times[0]}</span>}
        {times.length > 1 ? <button className="all-sessions" title={times.join(", ")} onClick={onDetails}>{times.length} sessions</button>
          : <span>{times.length ? "1 session" : "Summary only"}</span>}
        <span>{sourceLabel(day.primary_source)}</span>
        {index !== latest && <button onClick={() => onSelect(daily[latest].sleep_date)}>Latest in range</button>}
      </div>
      <dl className="night-readings" key={date}>
        {(["usage", "ahi", "pressure", "leak"] as const).map(key => (
          <div key={key}>
            <dt>{metrics[key].label}</dt>
            <dd><Reading value={valueOf(day, key)} metric={key} /></dd>
          </div>
        ))}
      </dl>
      <div className="night-actions">
        {active && <button className="btn" onClick={() => onOpen(active.id)} title={recordings.length > 1 ? `Open the session starting at ${clockTime(active.start_time_ms)}` : undefined}>
          <Activity />View waveforms
        </button>}
        <button className={active ? "details-link" : "btn"} onClick={onDetails}>
          {hasNote && <NotebookPen aria-label="Has note" />}Night details<ArrowUpRight />
        </button>
      </div>
    </section>
  );
}
