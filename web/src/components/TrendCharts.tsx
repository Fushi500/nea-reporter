import { useState } from "react";
import { formatHours, formatNum } from "../api";
import type { DailySummary } from "../types";

interface TrendChartsProps {
  daily: DailySummary[];
  onSelectDate?: (sleepDate: string) => void;
}

const CHART_W = 520;
const CHART_H = 190;
const PAD = { top: 14, right: 14, bottom: 28, left: 38 };
const PLOT_W = CHART_W - PAD.left - PAD.right;
const PLOT_H = CHART_H - PAD.top - PAD.bottom;

function shortDate(d: string): string {
  return d.slice(5); // MM-DD
}

export function TrendCharts({ daily, onSelectDate }: TrendChartsProps) {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);

  if (daily.length === 0) return null;

  const n = daily.length;
  const barSlot = PLOT_W / Math.max(n, 1);
  const barW = Math.max(3, Math.min(22, barSlot * 0.68));
  const xCenter = (i: number) => PAD.left + (i + 0.5) * barSlot;
  const xLabelStep = Math.max(1, Math.ceil(n / 7));

  const maxAhi = Math.max(5, ...daily.map((d) => d.ahi + d.rera_index)) * 1.12;
  const maxHours = Math.max(8, ...daily.map((d) => d.usage_hours)) * 1.1;
  const maxPress = Math.max(16, ...daily.map((d) => d.pressure_max ?? d.pressure_p95 ?? 12)) * 1.08;
  const minPressAxis = 4;
  const maxLeak = Math.max(28, ...daily.map((d) => d.leak_unintentional_p95 ?? d.leak_total_p95 ?? 20)) * 1.12;

  const hovered = hoverIdx != null ? daily[hoverIdx] : null;

  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
      {/* 1. AHI Breakdown Stacked Bar Chart */}
      <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs print-avoid-break">
        <div className="mb-2 flex items-center justify-between">
          <div>
            <h3 className="text-sm font-semibold text-slate-900">AHI Breakdown (events / hr)</h3>
            <p className="text-xs text-slate-500">OA, CA, Hypopnea &amp; RERA · dashed line = 5.0 clinical threshold</p>
          </div>
          {hovered ? (
            <span className="rounded-md bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-700">
              {hovered.sleep_date}: AHI {formatNum(hovered.ahi, 2)}
            </span>
          ) : (
            <div className="flex items-center gap-2 text-[11px] text-slate-600">
              <span className="flex items-center gap-1"><i className="inline-block h-2 w-2 rounded-xs bg-rose-500" />OA</span>
              <span className="flex items-center gap-1"><i className="inline-block h-2 w-2 rounded-xs bg-indigo-500" />CA</span>
              <span className="flex items-center gap-1"><i className="inline-block h-2 w-2 rounded-xs bg-amber-400" />Hyp</span>
              <span className="flex items-center gap-1"><i className="inline-block h-2 w-2 rounded-xs bg-teal-500" />RERA</span>
            </div>
          )}
        </div>
        <svg viewBox={`0 0 ${CHART_W} ${CHART_H}`} className="w-full select-none">
          {[0, 0.25, 0.5, 0.75, 1].map((t) => {
            const y = PAD.top + PLOT_H * (1 - t);
            return (
              <g key={t}>
                <line x1={PAD.left} y1={y} x2={CHART_W - PAD.right} y2={y} stroke="#e2e8f0" strokeWidth={1} />
                <text x={PAD.left - 6} y={y + 3} textAnchor="end" className="fill-slate-400 text-[10px]">
                  {(maxAhi * t).toFixed(1)}
                </text>
              </g>
            );
          })}
          {/* 5.0 AHI reference line */}
          {5 <= maxAhi && (
            <line
              x1={PAD.left}
              y1={PAD.top + PLOT_H * (1 - 5 / maxAhi)}
              x2={CHART_W - PAD.right}
              y2={PAD.top + PLOT_H * (1 - 5 / maxAhi)}
              stroke="#ef4444"
              strokeDasharray="4 3"
              strokeWidth={1}
              opacity={0.65}
            />
          )}
          {daily.map((d, i) => {
            const cx = xCenter(i);
            const x = cx - barW / 2;
            const scale = (v: number) => (v / maxAhi) * PLOT_H;
            const sumComponents = d.oa_index + d.ca_index + d.h_index + d.rera_index;
            const fallbackOther = sumComponents < d.ahi ? d.ahi - sumComponents : 0;

            let yCursor = PAD.top + PLOT_H;
            const segs: { val: number; color: string }[] = [
              { val: d.oa_index, color: "#f43f5e" },
              { val: d.ca_index, color: "#6366f1" },
              { val: d.h_index + fallbackOther, color: "#fbbf24" },
              { val: d.rera_index, color: "#14b8a6" },
            ];
            return (
              <g
                key={d.sleep_date}
                className="cursor-pointer"
                onMouseEnter={() => setHoverIdx(i)}
                onMouseLeave={() => setHoverIdx(null)}
                onClick={() => onSelectDate?.(d.sleep_date)}
              >
                <rect
                  x={PAD.left + i * barSlot}
                  y={PAD.top}
                  width={barSlot}
                  height={PLOT_H}
                  fill={hoverIdx === i ? "rgba(15,23,42,0.04)" : "transparent"}
                />
                {segs.map((s, si) => {
                  const h = scale(s.val);
                  if (h <= 0.2) return null;
                  yCursor -= h;
                  return <rect key={si} x={x} y={yCursor} width={barW} height={h} rx={1} fill={s.color} />;
                })}
                {i % xLabelStep === 0 && (
                  <text x={cx} y={CHART_H - 8} textAnchor="middle" className="fill-slate-500 text-[10px]">
                    {shortDate(d.sleep_date)}
                  </text>
                )}
              </g>
            );
          })}
        </svg>
      </div>

      {/* 2. Usage & Compliance Hours */}
      <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs print-avoid-break">
        <div className="mb-2 flex items-center justify-between">
          <div>
            <h3 className="text-sm font-semibold text-slate-900">Nightly Usage &amp; Compliance (hours)</h3>
            <p className="text-xs text-slate-500">Green ≥ 4.0h compliant · Amber &lt; 4.0h · blower-off time excluded</p>
          </div>
          {hovered && (
            <span className="rounded-md bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-700">
              {hovered.sleep_date}: {formatHours(hovered.usage_hours)}
            </span>
          )}
        </div>
        <svg viewBox={`0 0 ${CHART_W} ${CHART_H}`} className="w-full select-none">
          {[0, 2, 4, 6, 8, 10]
            .filter((v) => v <= maxHours)
            .map((v) => {
              const y = PAD.top + PLOT_H * (1 - v / maxHours);
              return (
                <g key={v}>
                  <line
                    x1={PAD.left}
                    y1={y}
                    x2={CHART_W - PAD.right}
                    y2={y}
                    stroke={v === 4 ? "#10b981" : "#e2e8f0"}
                    strokeDasharray={v === 4 ? "4 3" : undefined}
                    strokeWidth={v === 4 ? 1.2 : 1}
                  />
                  <text x={PAD.left - 6} y={y + 3} textAnchor="end" className="fill-slate-400 text-[10px]">
                    {v}h
                  </text>
                </g>
              );
            })}
          {daily.map((d, i) => {
            const cx = xCenter(i);
            const h = (d.usage_hours / maxHours) * PLOT_H;
            const y = PAD.top + PLOT_H - h;
            return (
              <g
                key={d.sleep_date}
                className="cursor-pointer"
                onMouseEnter={() => setHoverIdx(i)}
                onMouseLeave={() => setHoverIdx(null)}
                onClick={() => onSelectDate?.(d.sleep_date)}
              >
                <rect
                  x={PAD.left + i * barSlot}
                  y={PAD.top}
                  width={barSlot}
                  height={PLOT_H}
                  fill={hoverIdx === i ? "rgba(15,23,42,0.04)" : "transparent"}
                />
                <rect
                  x={cx - barW / 2}
                  y={y}
                  width={barW}
                  height={Math.max(1, h)}
                  rx={2}
                  fill={d.usage_hours >= 4.0 ? "#0ea5e9" : "#f59e0b"}
                />
                {i % xLabelStep === 0 && (
                  <text x={cx} y={CHART_H - 8} textAnchor="middle" className="fill-slate-500 text-[10px]">
                    {shortDate(d.sleep_date)}
                  </text>
                )}
              </g>
            );
          })}
        </svg>
      </div>

      {/* 3. Pressure Titration Range (Min / Median / 95th / Max) */}
      <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs print-avoid-break">
        <div className="mb-2 flex items-center justify-between">
          <div>
            <h3 className="text-sm font-semibold text-slate-900">Pressure Titration (cmH₂O)</h3>
            <p className="text-xs text-slate-500">Whisker = Min–Max · Solid line = 95th percentile · Dots = Median</p>
          </div>
          {hovered && (
            <span className="rounded-md bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-700">
              Med {formatNum(hovered.pressure_median)} · P95 {formatNum(hovered.pressure_p95)}
            </span>
          )}
        </div>
        <svg viewBox={`0 0 ${CHART_W} ${CHART_H}`} className="w-full select-none">
          {[4, 8, 12, 16, 20]
            .filter((v) => v <= maxPress)
            .map((v) => {
              const y = PAD.top + PLOT_H * (1 - (v - minPressAxis) / Math.max(1, maxPress - minPressAxis));
              return (
                <g key={v}>
                  <line x1={PAD.left} y1={y} x2={CHART_W - PAD.right} y2={y} stroke="#e2e8f0" strokeWidth={1} />
                  <text x={PAD.left - 6} y={y + 3} textAnchor="end" className="fill-slate-400 text-[10px]">
                    {v}
                  </text>
                </g>
              );
            })}
          {/* P95 trend polyline */}
          {(() => {
            const pts = daily
              .map((d, i) => {
                const v = d.pressure_p95 ?? d.pressure_median;
                if (v == null) return null;
                const y = PAD.top + PLOT_H * (1 - (v - minPressAxis) / Math.max(1, maxPress - minPressAxis));
                return `${xCenter(i).toFixed(1)},${y.toFixed(1)}`;
              })
              .filter(Boolean)
              .join(" ");
            return pts ? (
              <polyline fill="none" stroke="#2563eb" strokeWidth={2} points={pts} />
            ) : null;
          })()}
          {daily.map((d, i) => {
            const cx = xCenter(i);
            const yOf = (v: number) =>
              PAD.top + PLOT_H * (1 - (Math.max(minPressAxis, v) - minPressAxis) / Math.max(1, maxPress - minPressAxis));
            const pMin = d.pressure_min;
            const pMax = d.pressure_max;
            const pMed = d.pressure_median;
            const p95 = d.pressure_p95;
            return (
              <g
                key={d.sleep_date}
                className="cursor-pointer"
                onMouseEnter={() => setHoverIdx(i)}
                onMouseLeave={() => setHoverIdx(null)}
                onClick={() => onSelectDate?.(d.sleep_date)}
              >
                <rect
                  x={PAD.left + i * barSlot}
                  y={PAD.top}
                  width={barSlot}
                  height={PLOT_H}
                  fill={hoverIdx === i ? "rgba(15,23,42,0.04)" : "transparent"}
                />
                {pMin != null && pMax != null && (
                  <line x1={cx} y1={yOf(pMin)} x2={cx} y2={yOf(pMax)} stroke="#93c5fd" strokeWidth={3} strokeLinecap="round" />
                )}
                {pMed != null && <circle cx={cx} cy={yOf(pMed)} r={3} fill="#0f172a" />}
                {p95 != null && <circle cx={cx} cy={yOf(p95)} r={3} fill="#2563eb" />}
                {i % xLabelStep === 0 && (
                  <text x={cx} y={CHART_H - 8} textAnchor="middle" className="fill-slate-500 text-[10px]">
                    {shortDate(d.sleep_date)}
                  </text>
                )}
              </g>
            );
          })}
        </svg>
      </div>

      {/* 4. Leak Rate Distribution */}
      <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs print-avoid-break">
        <div className="mb-2 flex items-center justify-between">
          <div>
            <h3 className="text-sm font-semibold text-slate-900">Unintentional Leak Rate (L/min)</h3>
            <p className="text-xs text-slate-500">Bars = Median leak · Line = 95th percentile · dashed = 24 L/min large leak</p>
          </div>
          {hovered && (
            <span className="rounded-md bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-700">
              Med {formatNum(hovered.leak_unintentional_median)} · P95 {formatNum(hovered.leak_unintentional_p95)}
            </span>
          )}
        </div>
        <svg viewBox={`0 0 ${CHART_W} ${CHART_H}`} className="w-full select-none">
          {[0, 0.25, 0.5, 0.75, 1].map((t) => {
            const y = PAD.top + PLOT_H * (1 - t);
            return (
              <g key={t}>
                <line x1={PAD.left} y1={y} x2={CHART_W - PAD.right} y2={y} stroke="#e2e8f0" strokeWidth={1} />
                <text x={PAD.left - 6} y={y + 3} textAnchor="end" className="fill-slate-400 text-[10px]">
                  {(maxLeak * t).toFixed(0)}
                </text>
              </g>
            );
          })}
          {24 <= maxLeak && (
            <line
              x1={PAD.left}
              y1={PAD.top + PLOT_H * (1 - 24 / maxLeak)}
              x2={CHART_W - PAD.right}
              y2={PAD.top + PLOT_H * (1 - 24 / maxLeak)}
              stroke="#f97316"
              strokeDasharray="4 3"
              strokeWidth={1.1}
            />
          )}
          {daily.map((d, i) => {
            const cx = xCenter(i);
            const med = d.leak_unintentional_median ?? 0;
            const h = (med / maxLeak) * PLOT_H;
            return (
              <g
                key={d.sleep_date}
                className="cursor-pointer"
                onMouseEnter={() => setHoverIdx(i)}
                onMouseLeave={() => setHoverIdx(null)}
                onClick={() => onSelectDate?.(d.sleep_date)}
              >
                <rect
                  x={PAD.left + i * barSlot}
                  y={PAD.top}
                  width={barSlot}
                  height={PLOT_H}
                  fill={hoverIdx === i ? "rgba(15,23,42,0.04)" : "transparent"}
                />
                <rect
                  x={cx - barW / 2}
                  y={PAD.top + PLOT_H - h}
                  width={barW}
                  height={Math.max(1, h)}
                  rx={1.5}
                  fill="#a78bfa"
                />
                {i % xLabelStep === 0 && (
                  <text x={cx} y={CHART_H - 8} textAnchor="middle" className="fill-slate-500 text-[10px]">
                    {shortDate(d.sleep_date)}
                  </text>
                )}
              </g>
            );
          })}
          {(() => {
            const pts = daily
              .map((d, i) => {
                const v = d.leak_unintentional_p95;
                if (v == null) return null;
                const y = PAD.top + PLOT_H * (1 - v / maxLeak);
                return `${xCenter(i).toFixed(1)},${y.toFixed(1)}`;
              })
              .filter(Boolean)
              .join(" ");
            return pts ? <polyline fill="none" stroke="#7c3aed" strokeWidth={2} points={pts} /> : null;
          })()}
        </svg>
      </div>
    </div>
  );
}
