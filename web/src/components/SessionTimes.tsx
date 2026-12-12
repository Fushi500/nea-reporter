import { clockTime, dateLabel } from "../therapy";
import type { DailySummary, SessionRecord } from "../types";

interface Props {
  daily: DailySummary[];
  selected: DailySummary;
  recordings: Map<string, SessionRecord[]>;
  onNight: (day: DailySummary) => void;
}

// Keep midnight in the middle of the axis. Plot local clock times, with the
// date offset retained for recordings that start after midnight or run long.
function hour(ms: number, date: string) {
  const local = new Date(ms);
  const localDay = Date.UTC(local.getFullYear(), local.getMonth(), local.getDate());
  return (localDay - Date.parse(date)) / 3600000 + local.getHours() + local.getMinutes() / 60 + local.getSeconds() / 3600;
}

export function SessionTimes({ daily, selected, recordings, onNight }: Props) {
  const multiYear = daily[0].sleep_date.slice(0, 4) !== daily[daily.length - 1].sleep_date.slice(0, 4);
  const stop = Math.max(7, daily.indexOf(selected) + 1);
  const rows = daily.slice(stop - 7, stop).map(day => {
    const times = (recordings.get(day.sleep_date) ?? []).map(session => {
      const start = hour(session.start_time_ms, day.sleep_date);
      const end = hour(session.end_time_ms, day.sleep_date);
      return {
        id: session.id, start, end,
        clockChange: new Date(session.start_time_ms).getTimezoneOffset() !== new Date(session.end_time_ms).getTimezoneOffset(),
        label: `${clockTime(session.start_time_ms)}–${clockTime(session.end_time_ms)}`,
      };
    });
    return { day, times };
  });
  const spans = rows.flatMap(row => row.times);
  const from = Math.floor(Math.min(21, ...spans.map(t => t.start)));
  const to = Math.ceil(Math.max(33, ...spans.map(t => t.end)));
  const step = Math.ceil((to - from) / 4);
  const scale = (hours: number) => `${100 * hours / (step * 4)}%`;
  const ticks = Array.from({ length: 5 }, (_, i) => String(((from + step * i) % 24 + 24) % 24).padStart(2, "0"));

  return (
    <section className={multiYear ? "timing multi-year" : "timing"} aria-label="Session times">
      <h3>Session times</h3>
      <p className="helper">{rows.length} recorded {rows.length === 1 ? "night" : "nights"} · Local time</p>
      {!spans.length ? <p className="chart-empty">Session times are unavailable for these nights.</p> : <>
        <div className="time-rows">
          {rows.map(({ day, times }) => {
            const clockChange = times.some(t => t.clockChange);
            const description = (clockChange ? "Clock change · " : "") + (times.map(t => t.label).join(", ") || "No session times");
            return <button key={day.sleep_date} onClick={() => onNight(day)} aria-current={day === selected ? "date" : undefined}
              aria-label={`Night details for ${day.sleep_date}, ${description}`} title={description}>
              <span>{dateLabel(day.sleep_date, { month: "short", day: "numeric", year: multiYear ? "2-digit" : undefined })}</span>
              {clockChange || !times.length ? <span>{clockChange ? "Clock change" : "No times"}</span> :
                <span className="time-track">
                  {times.map(t => <span key={t.id} style={{ left: scale(t.start - from), width: scale(t.end - t.start) }} />)}
                </span>}
            </button>;
          })}
        </div>
        <div className="time-axis">{ticks.map((tick, i) => <span key={i} style={{ left: `${i * 25}%` }}>{tick}</span>)}</div>
      </>}
    </section>
  );
}
