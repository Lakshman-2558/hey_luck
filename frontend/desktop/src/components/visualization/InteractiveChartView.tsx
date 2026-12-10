import React, { useMemo, useState } from "react";
import type { ChartSeriesItem } from "@/types/assistant";

interface InteractiveChartViewProps {
  chartType: "bar" | "line" | "area" | "pie";
  data: Array<Record<string, string | number>>;
  xKey: string;
  series: ChartSeriesItem[];
  unit?: string | null;
  zoom: number;
}

const DEFAULT_COLORS = ["#60A5FA", "#A78BFA", "#38BDF8", "#34D399", "#F472B6", "#FBBF24"];

export const InteractiveChartView: React.FC<InteractiveChartViewProps> = ({
  chartType,
  data,
  xKey,
  series,
  unit,
  zoom,
}) => {
  const [hoveredIdx, setHoveredIdx] = useState<number | null>(null);

  const activeSeries = useMemo(
    () =>
      series.length > 0
        ? series
        : [{ key: "primary", label: "Value", color: "#60A5FA" }],
    [series]
  );

  const maxValue = useMemo(() => {
    let max = 0;
    for (const row of data) {
      for (const s of activeSeries) {
        const val = Number(row[s.key] ?? 0);
        if (Number.isFinite(val) && val > max) max = val;
      }
    }
    return max > 0 ? max * 1.15 : 10;
  }, [data, activeSeries]);

  if (!data.length) {
    return (
      <div className="flex h-full items-center justify-center text-xs text-slate-400">
        No chart data points available.
      </div>
    );
  }

  const formatVal = (val: number) => {
    const formatted = Number.isInteger(val) ? String(val) : val.toFixed(1);
    return unit ? `${formatted}${unit.startsWith("%") ? "" : " "}${unit}` : formatted;
  };

  if (chartType === "pie") {
    const primaryKey = activeSeries[0].key;
    const total = data.reduce((acc, row) => acc + Math.max(0, Number(row[primaryKey] ?? 0)), 0) || 1;
    let currentAngle = -Math.PI / 2;
    const cx = 190;
    const cy = 155;
    const r = 112;
    const innerR = 54;

    const slices = data.map((row, idx) => {
      const value = Math.max(0, Number(row[primaryKey] ?? 0));
      const angle = (value / total) * Math.PI * 2;
      const start = currentAngle;
      const end = currentAngle + angle;
      currentAngle = end;

      const x1 = cx + r * Math.cos(start);
      const y1 = cy + r * Math.sin(start);
      const x2 = cx + r * Math.cos(end);
      const y2 = cy + r * Math.sin(end);

      const ix1 = cx + innerR * Math.cos(end);
      const iy1 = cy + innerR * Math.sin(end);
      const ix2 = cx + innerR * Math.cos(start);
      const iy2 = cy + innerR * Math.sin(start);

      const largeArc = angle > Math.PI ? 1 : 0;
      const path = [
        `M ${x1} ${y1}`,
        `A ${r} ${r} 0 ${largeArc} 1 ${x2} ${y2}`,
        `L ${ix1} ${iy1}`,
        `A ${innerR} ${innerR} 0 ${largeArc} 0 ${ix2} ${iy2}`,
        "Z",
      ].join(" ");

      return {
        label: String(row[xKey] ?? `Item ${idx + 1}`),
        value,
        pct: ((value / total) * 100).toFixed(1),
        color: DEFAULT_COLORS[idx % DEFAULT_COLORS.length],
        path,
      };
    });

    return (
      <div
        data-testid="interactive-chart-pie"
        className="flex h-full flex-col items-center justify-center gap-4 overflow-auto p-6"
      >
        <div
          className="flex flex-col items-center gap-6 transition-transform duration-200 md:flex-row"
          style={{ transform: `scale(${zoom})` }}
        >
          <svg width="380" height="310" viewBox="0 0 380 310" className="overflow-visible">
            {slices.map((s, idx) => (
              <path
                key={s.label + idx}
                d={s.path}
                fill={s.color}
                opacity={hoveredIdx === null || hoveredIdx === idx ? 0.92 : 0.45}
                stroke="#070b1a"
                strokeWidth="2"
                className="cursor-pointer transition-all duration-200"
                onMouseEnter={() => setHoveredIdx(idx)}
                onMouseLeave={() => setHoveredIdx(null)}
              />
            ))}
            <text x={cx} y={cy - 4} textAnchor="middle" fill="#e2e8f0" fontSize="13" fontWeight="600">
              {hoveredIdx !== null ? slices[hoveredIdx].label : "Total"}
            </text>
            <text x={cx} y={cy + 16} textAnchor="middle" fill="#93c5fd" fontSize="12">
              {hoveredIdx !== null
                ? `${formatVal(slices[hoveredIdx].value)} (${slices[hoveredIdx].pct}%)`
                : formatVal(total)}
            </text>
          </svg>

          <div className="flex min-w-[180px] flex-col gap-2">
            {slices.map((s, idx) => (
              <button
                key={s.label + idx}
                type="button"
                onMouseEnter={() => setHoveredIdx(idx)}
                onMouseLeave={() => setHoveredIdx(null)}
                className="flex items-center justify-between gap-3 rounded-lg border border-slate-800/70 bg-slate-900/50 px-3 py-1.5 text-left text-xs transition-colors hover:border-blue-500/40"
              >
                <span className="flex items-center gap-2 text-slate-200">
                  <span className="h-2.5 w-2.5 rounded-full" style={{ backgroundColor: s.color }} />
                  {s.label}
                </span>
                <span className="font-mono text-slate-400">{s.pct}%</span>
              </button>
            ))}
          </div>
        </div>
      </div>
    );
  }

  // Bar / Line / Area SVG coordinate system
  const svgW = 680;
  const svgH = 340;
  const pad = { top: 24, right: 24, bottom: 48, left: 56 };
  const plotW = svgW - pad.left - pad.right;
  const plotH = svgH - pad.top - pad.bottom;

  const yTicks = [0, 0.25, 0.5, 0.75, 1].map((t) => ({
    y: pad.top + plotH * (1 - t),
    label: formatVal(maxValue * t),
  }));

  const stepX = data.length > 1 ? plotW / (data.length - 1) : plotW / 2;
  const groupW = plotW / Math.max(1, data.length);

  return (
    <div
      data-testid="interactive-chart-cartesian"
      className="flex h-full w-full flex-col items-center justify-center gap-4 overflow-auto p-6"
    >
      <div
        className="w-full max-w-[720px] origin-center transition-transform duration-200"
        style={{ transform: `scale(${zoom})` }}
      >
        <svg viewBox={`0 0 ${svgW} ${svgH}`} className="h-auto w-full overflow-visible">
          <defs>
            {activeSeries.map((s, idx) => (
              <linearGradient
                key={s.key}
                id={`hlk-grad-${idx}`}
                x1="0"
                y1="0"
                x2="0"
                y2="1"
              >
                <stop offset="0%" stopColor={s.color} stopOpacity="0.42" />
                <stop offset="100%" stopColor={s.color} stopOpacity="0.02" />
              </linearGradient>
            ))}
          </defs>

          {/* Gridlines & Y labels */}
          {yTicks.map((tick, idx) => (
            <g key={idx}>
              <line
                x1={pad.left}
                y1={tick.y}
                x2={svgW - pad.right}
                y2={tick.y}
                stroke="rgba(148, 163, 184, 0.14)"
                strokeDasharray={idx === 0 ? undefined : "4 4"}
              />
              <text
                x={pad.left - 10}
                y={tick.y + 4}
                textAnchor="end"
                fill="#64748b"
                fontSize="11"
              >
                {tick.label}
              </text>
            </g>
          ))}

          {/* Bar Chart */}
          {chartType === "bar" &&
            data.map((row, rowIdx) => {
              const barGroupPadding = groupW * 0.22;
              const availW = Math.max(12, groupW - barGroupPadding);
              const singleBarW = Math.max(6, (availW - (activeSeries.length - 1) * 4) / activeSeries.length);
              const startX = pad.left + rowIdx * groupW + barGroupPadding / 2;

              return (
                <g
                  key={rowIdx}
                  onMouseEnter={() => setHoveredIdx(rowIdx)}
                  onMouseLeave={() => setHoveredIdx(null)}
                  className="cursor-pointer"
                >
                  {activeSeries.map((s, sIdx) => {
                    const val = Math.max(0, Number(row[s.key] ?? 0));
                    const barH = (val / maxValue) * plotH;
                    const x = startX + sIdx * (singleBarW + 4);
                    const y = pad.top + plotH - barH;
                    return (
                      <rect
                        key={s.key}
                        x={x}
                        y={y}
                        width={singleBarW}
                        height={Math.max(2, barH)}
                        rx={4}
                        fill={s.color}
                        opacity={hoveredIdx === null || hoveredIdx === rowIdx ? 0.9 : 0.45}
                      />
                    );
                  })}
                  <text
                    x={pad.left + rowIdx * groupW + groupW / 2}
                    y={svgH - 18}
                    textAnchor="middle"
                    fill="#94a3b8"
                    fontSize="11"
                  >
                    {String(row[xKey] ?? "").slice(0, 14)}
                  </text>
                </g>
              );
            })}

          {/* Line & Area Charts */}
          {(chartType === "line" || chartType === "area") && (
            <>
              {activeSeries.map((s, sIdx) => {
                const pts = data.map((row, idx) => {
                  const val = Math.max(0, Number(row[s.key] ?? 0));
                  const x = data.length === 1 ? pad.left + plotW / 2 : pad.left + idx * stepX;
                  const y = pad.top + plotH - (val / maxValue) * plotH;
                  return { x, y, val };
                });
                const linePath = pts.map((p, i) => `${i === 0 ? "M" : "L"} ${p.x} ${p.y}`).join(" ");
                const areaPath =
                  pts.length > 0
                    ? `${linePath} L ${pts[pts.length - 1].x} ${pad.top + plotH} L ${pts[0].x} ${pad.top + plotH} Z`
                    : "";

                return (
                  <g key={s.key}>
                    {chartType === "area" && areaPath && (
                      <path d={areaPath} fill={`url(#hlk-grad-${sIdx})`} />
                    )}
                    <path
                      d={linePath}
                      fill="none"
                      stroke={s.color}
                      strokeWidth="2.5"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    />
                    {pts.map((p, idx) => (
                      <circle
                        key={idx}
                        cx={p.x}
                        cy={p.y}
                        r={hoveredIdx === idx ? 5.5 : 3.8}
                        fill={s.color}
                        stroke="#070b1a"
                        strokeWidth="2"
                        className="cursor-pointer transition-all"
                        onMouseEnter={() => setHoveredIdx(idx)}
                        onMouseLeave={() => setHoveredIdx(null)}
                      />
                    ))}
                  </g>
                );
              })}
              {data.map((row, idx) => {
                const x = data.length === 1 ? pad.left + plotW / 2 : pad.left + idx * stepX;
                return (
                  <text
                    key={idx}
                    x={x}
                    y={svgH - 18}
                    textAnchor="middle"
                    fill="#94a3b8"
                    fontSize="11"
                  >
                    {String(row[xKey] ?? "").slice(0, 12)}
                  </text>
                );
              })}
            </>
          )}
        </svg>

        {/* Legend & Hovered Value Readout */}
        <div className="mt-3 flex flex-wrap items-center justify-between gap-3 px-2 text-xs">
          <div className="flex flex-wrap items-center gap-4">
            {activeSeries.map((s) => (
              <div key={s.key} className="flex items-center gap-1.5 text-slate-300">
                <span className="h-2.5 w-2.5 rounded-full" style={{ backgroundColor: s.color }} />
                <span>{s.label}</span>
              </div>
            ))}
          </div>
          {hoveredIdx !== null && data[hoveredIdx] && (
            <div className="rounded-lg border border-blue-500/30 bg-blue-950/50 px-2.5 py-1 font-mono text-[11px] text-blue-100">
              {String(data[hoveredIdx][xKey] ?? "")}:{" "}
              {activeSeries
                .map((s) => `${s.label} ${formatVal(Number(data[hoveredIdx][s.key] ?? 0))}`)
                .join(" • ")}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
