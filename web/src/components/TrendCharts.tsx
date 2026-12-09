import { useState } from "react";
import { formatHours, formatNum } from "../api";
import type { DailySummary } from "../types";

interface TrendChartsProps {
  daily: DailySummary[];
  onSelectDate?: (sleepDate: string) => void;
  summaryPressure?: { median: number | null; p95: number | null } | null;
  summaryLeak?: { unintentional_p95: number | null } | null;
  summaryAhiCounts?: { oa: number; oh: number; ca: number; ch: number } | null;
}

interface TooltipState {
  x: number;
  y: number;
  title: string;
  rows: [string, string][];
  hint?: string;
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

function shortDateLabel(iso: string): string {
  const parts = iso.split("-");
  if (parts.length !== 3) return iso.slice(5);
  const m = Number(parts[1]) - 1;
  const d = Number(parts[2]);
  return `${MONTHS[m] ?? parts[1]} ${d}`;
}

function niceTicks(minVal: number, maxVal: number, desiredCount = 5): number[] {
  const range = Math.max(1, maxVal - minVal);
  const roughStep = range / Math.max(1, desiredCount - 1);
  const mag = Math.pow(10, Math.floor(Math.log10(roughStep)));
  const norm = roughStep / mag;
  const step = norm <= 1.2 ? mag : norm <= 2.5 ? 2 * mag : norm <= 5 ? 5 * mag : 10 * mag;
  const start = Math.ceil(minVal / step) * step;
  const ticks: number[] = [];
  for (let v = start; v <= maxVal + 1e-6; v += step) {
    ticks.push(Number(v.toFixed(2)));
  }
  return ticks;
}

export function TrendCharts({
  daily,
  onSelectDate,
  summaryPressure,
  summaryLeak,
  summaryAhiCounts,
}: TrendChartsProps) {
  const [ahiMode, setAhiMode] = useState<"total" | "no_ch">("total");
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);
  const [tooltip, setTooltip] = useState<TooltipState | null>(null);

  if (daily.length === 0) return null;

  const n = daily.length;
  const includeCh = ahiMode === "total";

  const showTip = (e: React.MouseEvent, title: string, rows: [string, string][]) => {
    setTooltip({
      x: e.clientX,
      y: e.clientY,
      title,
      rows,
      hint: onSelectDate ? "Click to open Breath Waveforms" : undefined,
    });
  };

  const hideTip = () => {
    setHoverIdx(null);
    setTooltip(null);
  };

  // Aggregate counts for AHI legend
  const oaTotal = summaryAhiCounts?.oa ?? daily.reduce((a, d) => a + d.oa_count, 0);
  const ohTotal = summaryAhiCounts?.oh ?? daily.reduce((a, d) => a + d.oh_count, 0);
  const caTotal = summaryAhiCounts?.ca ?? daily.reduce((a, d) => a + d.ca_count, 0);
  const chTotal = summaryAhiCounts?.ch ?? daily.reduce((a, d) => a + d.ch_count, 0);

  // ── Chart A: Daily AHI & Event Breakdown ──
  const ahiW = 620;
  const ahiH = 228;
  const ahiPad = { top: 20, right: 16, bottom: 34, left: 36 };
  const ahiCw = ahiW - ahiPad.left - ahiPad.right;
  const ahiCh = ahiH - ahiPad.top - ahiPad.bottom;
  const maxAhiRaw = Math.max(...daily.map((d) => (includeCh ? d.ahi : d.ahi_no_ch)));
  const ahiMax = Math.max(6.0, maxAhiRaw * 1.18);
  const ahiTicks =
    ahiMax <= 6.5
      ? [0, 2, 4, 5, 6]
      : Array.from(new Set([...niceTicks(0, ahiMax, 5), 5])).sort((a, b) => a - b);
  const ahiY = (v: number) => ahiPad.top + ahiCh - (v / ahiMax) * ahiCh;
  const ahiStep = ahiCw / Math.max(1, n);
  const ahiBarW = Math.min(28, Math.max(6, ahiStep * 0.56));
  const ahiLabelStep = n <= 10 ? 1 : Math.max(2, Math.ceil(n / 7));

  // ── Chart B: Nightly Usage & Compliance ──
  const useW = 500;
  const useH = 228;
  const usePad = { top: 20, right: 44, bottom: 34, left: 36 };
  const useCw = useW - usePad.left - usePad.right;
  const useCh = useH - usePad.top - usePad.bottom;
  const useMax = Math.max(9.0, ...daily.map((d) => d.usage_hours * 1.12));
  const useTicks = [0, 2, 4, 6, 8, 10, 12].filter((t) => t <= useMax);
  const usageY = (v: number) => usePad.top + useCh - (v / useMax) * useCh;
  const useStep = useCw / Math.max(1, n);
  const useBarW = Math.min(26, Math.max(6, useStep * 0.56));
  const useLabelStep = n <= 8 ? 1 : Math.max(2, Math.ceil(n / 6));
  const compliantNights = daily.filter((d) => d.usage_hours >= 4.0 || d.is_compliant === 1).length;
  const compPct = (compliantNights / Math.max(1, n)) * 100;

  // ── Chart C: Airway Pressure Profile ──
  const pW = 560;
  const pH = 204;
  const pPad = { top: 16, right: 16, bottom: 32, left: 38 };
  const pCw = pW - pPad.left - pPad.right;
  const pCh = pH - pPad.top - pPad.bottom;
  const allP = daily
    .flatMap((d) => [d.pressure_min, d.pressure_median, d.pressure_p95, d.pressure_max])
    .filter((v): v is number => v != null);
  const pMinY = allP.length ? Math.max(2, Math.floor(Math.min(...allP) - 1)) : 3.5;
  const pMaxY = allP.length ? Math.max(13, Math.ceil(Math.max(...allP) + 1.2)) : 13;
  const pTicks = niceTicks(pMinY, pMaxY, 5).filter((t) => t >= pMinY && t <= pMaxY);
  const pY = (v: number) => pPad.top + pCh - ((v - pMinY) / Math.max(1, pMaxY - pMinY)) * pCh;
  const pX = (i: number) => (n === 1 ? pPad.left + pCw / 2 : pPad.left + (i / (n - 1)) * pCw);
  const pLabelStep = n <= 8 ? 1 : Math.max(2, Math.ceil(n / 7));

  const validPMeds = daily.map((d) => d.pressure_median).filter((v): v is number => v != null);
  const validPP95s = daily.map((d) => d.pressure_p95).filter((v): v is number => v != null);
  const badgePMed =
    summaryPressure?.median ??
    (validPMeds.length ? validPMeds.reduce((a, b) => a + b, 0) / validPMeds.length : null);
  const badgePP95 =
    summaryPressure?.p95 ??
    (validPP95s.length ? validPP95s.reduce((a, b) => a + b, 0) / validPP95s.length : null);

  // ── Chart D: Unintentional Leak & Mask Seal ──
  const lW = 560;
  const lH = 204;
  const lPad = { top: 16, right: 16, bottom: 32, left: 38 };
  const lCw = lW - lPad.left - lPad.right;
  const lCh = lH - lPad.top - lPad.bottom;
  const maxLeakVal = Math.max(
    0,
    ...daily.map((d) => d.leak_unintentional_p95 ?? d.leak_unintentional_median ?? 0),
  );
  const lMaxY = Math.max(7.0, maxLeakVal * 1.25);
  const lTicks = lMaxY <= 8 ? [0, 2, 4, 6] : niceTicks(0, lMaxY, 5);
  const lY = (v: number) => lPad.top + lCh - (v / Math.max(1, lMaxY)) * lCh;
  const lX = (i: number) => (n === 1 ? lPad.left + lCw / 2 : lPad.left + (i / (n - 1)) * lCw);
  const validLeakP95 = daily.map((d) => d.leak_unintentional_p95).filter((v): v is number => v != null);
  const badgeLeakP95 =
    summaryLeak?.unintentional_p95 ??
    (validLeakP95.length ? validLeakP95.reduce((a, b) => a + b, 0) / validLeakP95.length : null);
  const leakOk = (badgeLeakP95 ?? 0) < 24;

  // Tooltip viewport clamping
  const tipX = tooltip
    ? Math.min(typeof window !== "undefined" ? window.innerWidth - 252 : tooltip.x + 14, tooltip.x + 14)
    : 0;
  const tipY = tooltip
    ? Math.min(typeof window !== "undefined" ? window.innerHeight - 160 : tooltip.y + 14, tooltip.y + 14)
    : 0;

  return (
    <div className="space-y-4">
      {/* Row 1: Primary Charts (Daily AHI + Nightly Usage) */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-[1.25fr_1fr]">
        {/* Chart 1: Daily AHI & Event Breakdown */}
        <article className="panel-card p-6 print-avoid-break">
          <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
            <div>
              <h3 className="text-[18px] font-semibold leading-tight text-[var(--fg)]">
                Daily AHI &amp; Event Breakdown
              </h3>
              <p className="mt-0.5 text-xs text-[var(--muted)]">
                Stacked obstructive &amp; central events per hour · Click any night to inspect waveforms
              </p>
            </div>
            <div className="preset-shell no-print" role="group" aria-label="AHI display mode">
              <button
                type="button"
                className="preset-pill"
                aria-pressed={ahiMode === "total"}
                onClick={() => setAhiMode("total")}
              >
                Total AHI
              </button>
              <button
                type="button"
                className="preset-pill"
                aria-pressed={ahiMode === "no_ch"}
                onClick={() => setAhiMode("no_ch")}
              >
                Excl. CH
              </button>
            </div>
          </div>

          <svg
            viewBox={`0 0 ${ahiW} ${ahiH}`}
            className="block h-auto w-full select-none overflow-visible"
            role="img"
            aria-label="Daily AHI breakdown chart"
          >
            {ahiTicks.map((t) => {
              if (t > ahiMax) return null;
              const y = ahiY(t);
              const isThresh = t === 5;
              return (
                <g key={t}>
                  <line
                    x1={ahiPad.left}
                    y1={y}
                    x2={ahiW - ahiPad.right}
                    y2={y}
                    stroke={isThresh ? "var(--tone-oh)" : "var(--border-soft)"}
                    strokeWidth={isThresh ? 1.25 : 1}
                    strokeDasharray={isThresh ? "4 4" : undefined}
                  />
                  <text
                    x={ahiPad.left - 8}
                    y={y + 3.5}
                    textAnchor="end"
                    fontSize={10.5}
                    fill={isThresh ? "var(--tone-warn-ink)" : "var(--muted)"}
                    fontWeight={isThresh ? 600 : 400}
                    className="num"
                  >
                    {t}
                  </text>
                </g>
              );
            })}

            {5 <= ahiMax && (
              <text
                x={ahiW - ahiPad.right - 2}
                y={ahiY(5) - 6}
                textAnchor="end"
                fontSize={10}
                fontWeight={600}
                fill="var(--tone-warn-ink)"
              >
                5.0 clinical threshold
              </text>
            )}

            {daily.map((d, i) => {
              const cx = ahiPad.left + i * ahiStep + ahiStep / 2;
              const x = cx - ahiBarW / 2;
              const hrs = d.usage_hours > 0 ? d.usage_hours : 1;
              const oaVal = d.oa_count > 0 || d.usage_hours > 0 ? d.oa_count / hrs : d.oa_index;
              const ohVal = d.oh_count / hrs;
              const caVal = d.ca_count > 0 || d.usage_hours > 0 ? d.ca_count / hrs : d.ca_index;
              const chVal = d.ch_count / hrs;
              const displayAhi = includeCh ? d.ahi : d.ahi_no_ch;

              const parts: { key: string; val: number; fill: string }[] = [
                { key: "oa", val: oaVal, fill: "var(--tone-oa)" },
                { key: "oh", val: ohVal, fill: "var(--tone-oh)" },
                { key: "ca", val: caVal, fill: "var(--tone-ca)" },
              ];
              if (includeCh) {
                parts.push({ key: "ch", val: chVal, fill: "var(--tone-ch)" });
              }
              const sumParts = parts.reduce((acc, p) => acc + p.val, 0);
              if (sumParts < displayAhi - 0.05) {
                parts.push({ key: "other", val: displayAhi - sumParts, fill: "var(--tone-oh)" });
              }

              let acc = 0;
              const activeParts = parts.filter((p) => p.val > 0);
              const showValLabel = n <= 16;
              const showXLabel = n <= 10 || i % ahiLabelStep === 0 || i === n - 1;

              return (
                <g
                  key={d.sleep_date}
                  className={onSelectDate ? "cursor-pointer" : undefined}
                  onMouseMove={(e) => {
                    setHoverIdx(i);
                    showTip(e, `${d.sleep_date} · AHI ${d.ahi.toFixed(2)} /h`, [
                      ["AHI (excl. CH)", `${d.ahi_no_ch.toFixed(2)} /h`],
                      ["OA / OH", `${d.oa_count} / ${d.oh_count}`],
                      ["CA / CH", `${d.ca_count} / ${d.ch_count}`],
                      ["Usage", formatHours(d.usage_hours)],
                    ]);
                  }}
                  onMouseLeave={hideTip}
                  onClick={() => {
                    hideTip();
                    onSelectDate?.(d.sleep_date);
                  }}
                >
                  <rect
                    x={cx - ahiStep / 2}
                    y={ahiPad.top}
                    width={ahiStep}
                    height={ahiCh}
                    fill={hoverIdx === i ? "rgba(29,29,31,0.035)" : "transparent"}
                    rx={4}
                  />
                  {activeParts.map((p, idx) => {
                    const yTop = ahiY(acc + p.val);
                    const yBot = ahiY(acc);
                    const h = Math.max(1.5, yBot - yTop);
                    const isTop = idx === activeParts.length - 1;
                    acc += p.val;
                    return (
                      <rect
                        key={p.key}
                        x={x}
                        y={yTop}
                        width={ahiBarW}
                        height={h}
                        fill={p.fill}
                        rx={isTop ? 3 : 0}
                      />
                    );
                  })}
                  {showValLabel && (
                    <text
                      x={cx}
                      y={ahiY(Math.max(acc, displayAhi)) - 5}
                      textAnchor="middle"
                      fontSize={10}
                      fontWeight={500}
                      fill="var(--fg-2)"
                      className="num"
                    >
                      {displayAhi.toFixed(1)}
                    </text>
                  )}
                  {showXLabel && (
                    <text
                      x={cx}
                      y={ahiH - 10}
                      textAnchor="middle"
                      fontSize={10.5}
                      fill="var(--muted)"
                      className="num"
                    >
                      {shortDateLabel(d.sleep_date)}
                    </text>
                  )}
                </g>
              );
            })}
          </svg>

          <div className="mt-3 flex flex-wrap items-center gap-4 text-xs text-[var(--muted)] num">
            <span className="inline-flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 rounded-[3px]" style={{ background: "var(--tone-oa)" }} />
              OA ({oaTotal})
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 rounded-[3px]" style={{ background: "var(--tone-oh)" }} />
              OH ({ohTotal})
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 rounded-[3px]" style={{ background: "var(--tone-ca)" }} />
              CA ({caTotal})
            </span>
            {includeCh ? (
              <span className="inline-flex items-center gap-1.5">
                <span className="h-2.5 w-2.5 rounded-[3px]" style={{ background: "var(--tone-ch)" }} />
                CH ({chTotal})
              </span>
            ) : (
              <span className="text-[var(--meta)]">CH excluded from bars</span>
            )}
          </div>
        </article>

        {/* Chart 2: Nightly Usage & Compliance */}
        <article className="panel-card p-6 print-avoid-break">
          <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
            <div>
              <h3 className="text-[18px] font-semibold leading-tight text-[var(--fg)]">
                Nightly Usage &amp; Compliance
              </h3>
              <p className="mt-0.5 text-xs text-[var(--muted)]">
                Clinical compliance threshold ≥ 4.0 hours per night
              </p>
            </div>
            <span className={`pill num ${compPct >= 70 ? "pill-ok" : "pill-warn"}`}>
              {compliantNights}/{n} ≥4h
            </span>
          </div>

          <svg
            viewBox={`0 0 ${useW} ${useH}`}
            className="block h-auto w-full select-none overflow-visible"
            role="img"
            aria-label="Nightly usage hours chart"
          >
            {useTicks.map((t) => {
              const y = usageY(t);
              const isThresh = t === 4;
              return (
                <g key={t}>
                  <line
                    x1={usePad.left}
                    y1={y}
                    x2={useW - usePad.right}
                    y2={y}
                    stroke={isThresh ? "var(--success)" : "var(--border-soft)"}
                    strokeWidth={isThresh ? 1.25 : 1}
                    strokeDasharray={isThresh ? "4 4" : undefined}
                  />
                  <text
                    x={usePad.left - 8}
                    y={y + 3.5}
                    textAnchor="end"
                    fontSize={10.5}
                    fill={isThresh ? "var(--tone-ok-ink)" : "var(--muted)"}
                    fontWeight={isThresh ? 600 : 400}
                    className="num"
                  >
                    {t}h
                  </text>
                  {isThresh && (
                    <text
                      x={useW - usePad.right + 6}
                      y={y + 3.5}
                      textAnchor="start"
                      fontSize={10}
                      fontWeight={600}
                      fill="var(--tone-ok-ink)"
                      className="num"
                    >
                      4.0h
                    </text>
                  )}
                </g>
              );
            })}

            {daily.map((d, i) => {
              const cx = usePad.left + i * useStep + useStep / 2;
              const x = cx - useBarW / 2;
              const yTop = usageY(d.usage_hours);
              const h = Math.max(2, usageY(0) - yTop);
              const ok = d.usage_hours >= 4.0 || d.is_compliant === 1;
              const showXLabel = n <= 8 || i % useLabelStep === 0 || i === n - 1;
              // Keep <4h label cleanly inside bar when tall enough so it never touches the 4.0h line
              const labelInsideBar = !ok && h >= 22 && useBarW >= 18;

              return (
                <g
                  key={d.sleep_date}
                  className={onSelectDate ? "cursor-pointer" : undefined}
                  onMouseMove={(e) => {
                    setHoverIdx(i);
                    showTip(e, `${d.sleep_date} · ${formatHours(d.usage_hours)}`, [
                      ["Status", ok ? "Compliant (≥4h)" : "Sub-compliant (<4h)"],
                      ["Span", formatHours(d.span_hours)],
                      ["AHI", `${d.ahi.toFixed(2)} /h`],
                    ]);
                  }}
                  onMouseLeave={hideTip}
                  onClick={() => {
                    hideTip();
                    onSelectDate?.(d.sleep_date);
                  }}
                >
                  <rect
                    x={cx - useStep / 2}
                    y={usePad.top}
                    width={useStep}
                    height={useCh}
                    fill={hoverIdx === i ? "rgba(29,29,31,0.035)" : "transparent"}
                    rx={4}
                  />
                  <rect
                    x={x}
                    y={yTop}
                    width={useBarW}
                    height={h}
                    rx={4}
                    fill={ok ? "var(--accent)" : "var(--tone-oh)"}
                    opacity={ok ? 0.88 : 0.95}
                  />
                  {!ok && n <= 20 && (
                    <text
                      x={cx}
                      y={labelInsideBar ? yTop + 13 : yTop - 5}
                      textAnchor="middle"
                      fontSize={9}
                      fontWeight={700}
                      fill={labelInsideBar ? "#ffffff" : "var(--tone-warn-ink)"}
                      className="num"
                    >
                      &lt;4h
                    </text>
                  )}
                  {showXLabel && (
                    <text
                      x={cx}
                      y={useH - 10}
                      textAnchor="middle"
                      fontSize={10.5}
                      fill="var(--muted)"
                      className="num"
                    >
                      {shortDateLabel(d.sleep_date)}
                    </text>
                  )}
                </g>
              );
            })}
          </svg>

          <div className="mt-3 flex flex-wrap items-center gap-4 text-xs text-[var(--muted)]">
            <span className="inline-flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 rounded-[3px]" style={{ background: "var(--accent)" }} />
              Compliant (≥4h)
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 rounded-[3px]" style={{ background: "var(--tone-oh)" }} />
              Below target (&lt;4h)
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span
                className="h-0 w-3.5 border-t-2 border-dashed"
                style={{ borderColor: "var(--success)" }}
              />
              4.0h threshold
            </span>
          </div>
        </article>
      </div>

      {/* Row 2: Secondary Charts (Airway Pressure + Unintentional Leak) */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        {/* Chart 3: Airway Pressure Profile */}
        <article className="panel-card p-6 print-avoid-break">
          <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
            <div>
              <h3 className="text-[18px] font-semibold leading-tight text-[var(--fg)]">
                Airway Pressure Profile
              </h3>
              <p className="mt-0.5 text-xs text-[var(--muted)]">
                Min–Max whisker range with median and 95th-percentile trace (cmH₂O)
              </p>
            </div>
            <span className="pill pill-neutral num">
              Med {formatNum(badgePMed, 1)} · p95 {formatNum(badgePP95, 1)}
            </span>
          </div>

          <svg
            viewBox={`0 0 ${pW} ${pH}`}
            className="block h-auto w-full select-none overflow-visible"
            role="img"
            aria-label="Nightly airway pressure trend"
          >
            {pTicks.map((t) => {
              const y = pY(t);
              return (
                <g key={t}>
                  <line
                    x1={pPad.left}
                    y1={y}
                    x2={pW - pPad.right}
                    y2={y}
                    stroke="var(--border-soft)"
                    strokeWidth={1}
                  />
                  <text
                    x={pPad.left - 8}
                    y={y + 3.5}
                    textAnchor="end"
                    fontSize={10.5}
                    fill="var(--muted)"
                    className="num"
                  >
                    {t}
                  </text>
                </g>
              );
            })}

            {/* Min-Max shaded polygon */}
            {n > 1 &&
              (() => {
                const validIdx = daily
                  .map((d, i) => ({ d, i }))
                  .filter(({ d }) => d.pressure_min != null && d.pressure_max != null);
                if (validIdx.length < 2) return null;
                const upper = validIdx
                  .map(({ d, i }) => `${pX(i).toFixed(1)},${pY(d.pressure_max!).toFixed(1)}`)
                  .join(" ");
                const lower = [...validIdx]
                  .reverse()
                  .map(({ d, i }) => `${pX(i).toFixed(1)},${pY(d.pressure_min!).toFixed(1)}`)
                  .join(" ");
                return <polygon points={`${upper} ${lower}`} fill="var(--accent)" opacity={0.08} />;
              })()}

            {/* Vertical min-max whiskers */}
            {daily.map((d, i) => {
              if (d.pressure_min == null || d.pressure_max == null) return null;
              const x = pX(i);
              return (
                <line
                  key={`w-${d.sleep_date}`}
                  x1={x}
                  y1={pY(d.pressure_max)}
                  x2={x}
                  y2={pY(d.pressure_min)}
                  stroke="var(--accent)"
                  strokeOpacity={0.32}
                  strokeWidth={3}
                  strokeLinecap="round"
                />
              );
            })}

            {/* p95 & Median polylines */}
            {n > 1 &&
              (() => {
                const p95Pts = daily
                  .map((d, i) =>
                    d.pressure_p95 != null ? `${pX(i).toFixed(1)},${pY(d.pressure_p95).toFixed(1)}` : null,
                  )
                  .filter(Boolean)
                  .join(" ");
                const medPts = daily
                  .map((d, i) =>
                    d.pressure_median != null
                      ? `${pX(i).toFixed(1)},${pY(d.pressure_median).toFixed(1)}`
                      : null,
                  )
                  .filter(Boolean)
                  .join(" ");
                return (
                  <>
                    {p95Pts && (
                      <polyline
                        points={p95Pts}
                        fill="none"
                        stroke="var(--accent)"
                        strokeWidth={2}
                        strokeLinejoin="round"
                      />
                    )}
                    {medPts && (
                      <polyline
                        points={medPts}
                        fill="none"
                        stroke="var(--fg)"
                        strokeWidth={2}
                        strokeLinejoin="round"
                      />
                    )}
                  </>
                );
              })()}

            {/* Interactive columns + dots */}
            {daily.map((d, i) => {
              const x = pX(i);
              const hitW = n === 1 ? pCw : pCw / n;
              const showXLabel = n <= 8 || i % pLabelStep === 0 || i === n - 1;
              return (
                <g
                  key={d.sleep_date}
                  className={onSelectDate ? "cursor-pointer" : undefined}
                  onMouseMove={(e) => {
                    setHoverIdx(i);
                    showTip(e, `${d.sleep_date} · Pressure`, [
                      ["p95", `${formatNum(d.pressure_p95, 2)} cmH₂O`],
                      ["Median", `${formatNum(d.pressure_median, 2)} cmH₂O`],
                      ["Min – Max", `${formatNum(d.pressure_min, 2)} – ${formatNum(d.pressure_max, 2)}`],
                      ["EPAP / IPAP", `${formatNum(d.epap_median, 1)} / ${formatNum(d.ipap_median, 1)}`],
                    ]);
                  }}
                  onMouseLeave={hideTip}
                  onClick={() => {
                    hideTip();
                    onSelectDate?.(d.sleep_date);
                  }}
                >
                  <rect
                    x={x - hitW / 2}
                    y={pPad.top}
                    width={hitW}
                    height={pCh}
                    fill={hoverIdx === i ? "rgba(29,29,31,0.03)" : "transparent"}
                  />
                  {d.pressure_p95 != null && (
                    <circle
                      cx={x}
                      cy={pY(d.pressure_p95)}
                      r={3.5}
                      fill="var(--bg)"
                      stroke="var(--accent)"
                      strokeWidth={2}
                    />
                  )}
                  {d.pressure_median != null && (
                    <circle cx={x} cy={pY(d.pressure_median)} r={3.2} fill="var(--fg)" />
                  )}
                  {showXLabel && (
                    <text
                      x={x}
                      y={pH - 10}
                      textAnchor="middle"
                      fontSize={10.5}
                      fill="var(--muted)"
                      className="num"
                    >
                      {shortDateLabel(d.sleep_date)}
                    </text>
                  )}
                </g>
              );
            })}
          </svg>

          <div className="mt-3 flex flex-wrap items-center gap-4 text-xs text-[var(--muted)]">
            <span className="inline-flex items-center gap-1.5">
              <span className="h-[2px] w-3.5 rounded-full" style={{ background: "var(--accent)" }} />
              p95 Pressure
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="h-[2px] w-3.5 rounded-full" style={{ background: "var(--fg)" }} />
              Median Pressure
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span
                className="h-2.5 w-2.5 rounded-[3px]"
                style={{ background: "color-mix(in oklab, var(--accent), transparent 78%)" }}
              />
              Min–Max Span
            </span>
          </div>
        </article>

        {/* Chart 4: Unintentional Leak & Mask Seal */}
        <article className="panel-card p-6 print-avoid-break">
          <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
            <div>
              <h3 className="text-[18px] font-semibold leading-tight text-[var(--fg)]">
                Unintentional Leak &amp; Mask Seal
              </h3>
              <p className="mt-0.5 text-xs text-[var(--muted)]">
                Median &amp; p95 unintentional leak (L/min) · Amber markers flag &gt;0% large leak
              </p>
            </div>
            <span className={`pill num ${leakOk ? "pill-ok" : "pill-warn"}`}>
              p95 {formatNum(badgeLeakP95, 1)} L/min
            </span>
          </div>

          <svg
            viewBox={`0 0 ${lW} ${lH}`}
            className="block h-auto w-full select-none overflow-visible"
            role="img"
            aria-label="Nightly unintentional leak trend"
          >
            {lTicks.map((t) => {
              if (t > lMaxY) return null;
              const y = lY(t);
              return (
                <g key={t}>
                  <line
                    x1={lPad.left}
                    y1={y}
                    x2={lW - lPad.right}
                    y2={y}
                    stroke="var(--border-soft)"
                    strokeWidth={1}
                  />
                  <text
                    x={lPad.left - 8}
                    y={y + 3.5}
                    textAnchor="end"
                    fontSize={10.5}
                    fill="var(--muted)"
                    className="num"
                  >
                    {t}
                  </text>
                </g>
              );
            })}

            {24 <= lMaxY && (
              <g>
                <line
                  x1={lPad.left}
                  y1={lY(24)}
                  x2={lW - lPad.right}
                  y2={lY(24)}
                  stroke="var(--tone-oh)"
                  strokeDasharray="4 4"
                  strokeWidth={1.2}
                />
                <text
                  x={lW - lPad.right - 2}
                  y={lY(24) - 5}
                  textAnchor="end"
                  fontSize={10}
                  fontWeight={600}
                  fill="var(--tone-warn-ink)"
                >
                  24 L/min large leak
                </text>
              </g>
            )}

            {/* Area fill & curves */}
            {n > 1 &&
              (() => {
                const p95Valid = daily
                  .map((d, i) => ({ v: d.leak_unintentional_p95, i }))
                  .filter((p): p is { v: number; i: number } => p.v != null);
                const medValid = daily
                  .map((d, i) => ({ v: d.leak_unintentional_median, i }))
                  .filter((p): p is { v: number; i: number } => p.v != null);
                const p95Pts = p95Valid
                  .map(({ v, i }) => `${lX(i).toFixed(1)},${lY(v).toFixed(1)}`)
                  .join(" ");
                const medPts = medValid
                  .map(({ v, i }) => `${lX(i).toFixed(1)},${lY(v).toFixed(1)}`)
                  .join(" ");
                const areaPts =
                  p95Valid.length >= 2
                    ? `${lX(p95Valid[0].i).toFixed(1)},${lY(0).toFixed(1)} ${p95Pts} ${lX(p95Valid[p95Valid.length - 1].i).toFixed(1)},${lY(0).toFixed(1)}`
                    : "";
                return (
                  <>
                    {areaPts && <polygon points={areaPts} fill="var(--tone-ch)" opacity={0.1} />}
                    {p95Pts && (
                      <polyline
                        points={p95Pts}
                        fill="none"
                        stroke="var(--tone-ch)"
                        strokeWidth={2}
                        strokeLinejoin="round"
                      />
                    )}
                    {medPts && (
                      <polyline
                        points={medPts}
                        fill="none"
                        stroke="var(--muted)"
                        strokeWidth={1.75}
                        strokeDasharray="3 3"
                        strokeLinejoin="round"
                      />
                    )}
                  </>
                );
              })()}

            {daily.map((d, i) => {
              const x = lX(i);
              const hitW = n === 1 ? lCw : lCw / n;
              const hasLarge = d.large_leak_pct > 0;
              const showXLabel = n <= 8 || i % pLabelStep === 0 || i === n - 1;
              return (
                <g
                  key={d.sleep_date}
                  className={onSelectDate ? "cursor-pointer" : undefined}
                  onMouseMove={(e) => {
                    setHoverIdx(i);
                    showTip(e, `${d.sleep_date} · Leak`, [
                      ["Unintentional p95", `${formatNum(d.leak_unintentional_p95, 2)} L/min`],
                      ["Unintentional Med", `${formatNum(d.leak_unintentional_median, 2)} L/min`],
                      ["Total Leak p95", `${formatNum(d.leak_total_p95, 1)} L/min`],
                      ["Large Leak", `${d.large_leak_pct.toFixed(2)}%`],
                    ]);
                  }}
                  onMouseLeave={hideTip}
                  onClick={() => {
                    hideTip();
                    onSelectDate?.(d.sleep_date);
                  }}
                >
                  <rect
                    x={x - hitW / 2}
                    y={lPad.top}
                    width={hitW}
                    height={lCh}
                    fill={hoverIdx === i ? "rgba(29,29,31,0.03)" : "transparent"}
                  />
                  {d.leak_unintentional_p95 != null && (
                    <circle
                      cx={x}
                      cy={lY(d.leak_unintentional_p95)}
                      r={hasLarge ? 4.5 : 3.2}
                      fill={hasLarge ? "var(--tone-oh)" : "var(--bg)"}
                      stroke={hasLarge ? "var(--tone-oh)" : "var(--tone-ch)"}
                      strokeWidth={2}
                    />
                  )}
                  {showXLabel && (
                    <text
                      x={x}
                      y={lH - 10}
                      textAnchor="middle"
                      fontSize={10.5}
                      fill="var(--muted)"
                      className="num"
                    >
                      {shortDateLabel(d.sleep_date)}
                    </text>
                  )}
                </g>
              );
            })}
          </svg>

          <div className="mt-3 flex flex-wrap items-center gap-4 text-xs text-[var(--muted)]">
            <span className="inline-flex items-center gap-1.5">
              <span className="h-[2px] w-3.5 rounded-full" style={{ background: "var(--tone-ch)" }} />
              Unintentional p95
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span
                className="h-0 w-3.5 border-t-2 border-dashed"
                style={{ borderColor: "var(--muted)" }}
              />
              Unintentional Median
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 rounded-full" style={{ background: "var(--tone-oh)" }} />
              Large Leak &gt;0%
            </span>
          </div>
        </article>
      </div>

      {/* Floating Dark Cupertino Tooltip */}
      {tooltip && (
        <div
          className="no-print pointer-events-none fixed z-50 max-w-[240px] rounded-lg bg-[#1d1d1f] px-3 py-2.5 text-xs leading-relaxed text-white shadow-xl num"
          style={{ left: `${tipX}px`, top: `${tipY}px` }}
          role="status"
          aria-live="polite"
        >
          <div className="mb-1 font-semibold text-white">{tooltip.title}</div>
          <div className="space-y-0.5">
            {tooltip.rows.map(([k, v]) => (
              <div key={k} className="flex justify-between gap-4 text-white/85">
                <span className="text-white/70">{k}</span>
                <span className="font-medium text-white">{v}</span>
              </div>
            ))}
          </div>
          {tooltip.hint && (
            <div className="mt-1.5 border-t border-white/15 pt-1 text-[11px] text-white/65">
              {tooltip.hint}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
