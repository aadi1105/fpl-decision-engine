import * as React from 'react';
import { BarChart3, ScatterChart } from 'lucide-react';
import type { ConsensusAuditRow } from '../schemas';
import {
  BUCKET_META,
  classifyAuditBucket,
  type ClassificationBucket,
} from '../utils/auditAnalytics';

export interface ModelAuditChartsProps {
  readonly rows: readonly ConsensusAuditRow[];
  readonly onSelectPlayer: (row: ConsensusAuditRow) => void;
}

const POS_COLORS: Record<'GKP' | 'DEF' | 'MID' | 'FWD', string> = {
  GKP: '#f59e0b',
  DEF: '#3b82f6',
  MID: '#10b981',
  FWD: '#ef4444',
};

const BUCKET_ORDER: readonly ClassificationBucket[] = [
  'agreement',
  'model_higher',
  'fpl_higher',
  'minutes_extrapolation',
];

const W = 520;
const H = 230;
const PAD = { top: 14, right: 16, bottom: 32, left: 42 };
const plotW = W - PAD.left - PAD.right;
const plotH = H - PAD.top - PAD.bottom;

function getFloatingTooltipStyle(xPct: number, yPct: number): React.CSSProperties {
  const alignRight = xPct >= 65;
  const alignLeft = xPct <= 25;
  const placeBelow = yPct <= 35;

  const tx = alignRight
    ? 'translateX(-10px)'
    : alignLeft
      ? 'translateX(10px)'
      : 'translateX(-50%)';
  const ty = placeBelow ? 'translateY(12px)' : 'translateY(calc(-100% - 12px))';

  return {
    ...(alignRight ? { right: `${100 - xPct}%` } : { left: `${xPct}%` }),
    top: `${yPct}%`,
    transform: `${tx} ${ty}`,
  };
}

/**
 * Lightweight, zero-dependency analytical SVG charts rendered strictly from backend
 * consensus_audit evidence. Lazy-loaded inside the Model Audit chunk only.
 */
export function ModelAuditCharts({ rows, onSelectPlayer }: ModelAuditChartsProps) {
  const [hoveredId, setHoveredId] = React.useState<number | null>(null);

  const scatterPoints = React.useMemo(() => {
    const valid = rows.filter(
      (r) =>
        typeof r.total_xp === 'number' &&
        !Number.isNaN(r.total_xp) &&
        typeof r.ownership_pct === 'number' &&
        !Number.isNaN(r.ownership_pct),
    );
    const maxXp = Math.ceil(Math.max(6, ...valid.map((r) => Number(r.total_xp ?? 0))));
    const maxOwn = Math.ceil(Math.max(25, ...valid.map((r) => Number(r.ownership_pct ?? 0))) / 5) * 5;
    const points = valid.map((row) => {
      const own = Number(row.ownership_pct ?? 0);
      const xp = Number(row.total_xp ?? 0);
      const cx = PAD.left + Math.min(1, Math.max(0, own / maxOwn)) * plotW;
      const cy = PAD.top + plotH * (1 - Math.min(1, Math.max(0, xp / maxXp)));
      const bucket = classifyAuditBucket(row.classification);
      const color = BUCKET_META[bucket].color;
      return {
        row,
        own,
        xp,
        cx,
        cy,
        xPct: (cx / W) * 100,
        yPct: (cy / H) * 100,
        color,
      };
    });
    return { valid, points, maxXp, maxOwn };
  }, [rows]);

  const hoveredPoint = React.useMemo(
    () => (hoveredId === null ? null : scatterPoints.points.find((p) => p.row.id === hoveredId) ?? null),
    [hoveredId, scatterPoints.points],
  );

  const breakdownBars = React.useMemo(() => {
    const byBucket = new Map<
      ClassificationBucket,
      { total: number; GKP: number; DEF: number; MID: number; FWD: number }
    >();
    for (const bucket of BUCKET_ORDER) {
      byBucket.set(bucket, { total: 0, GKP: 0, DEF: 0, MID: 0, FWD: 0 });
    }
    for (const r of rows) {
      const b = classifyAuditBucket(r.classification);
      const entry = byBucket.get(b) ?? { total: 0, GKP: 0, DEF: 0, MID: 0, FWD: 0 };
      entry.total += 1;
      if (r.position === 'GKP' || r.position === 'DEF' || r.position === 'MID' || r.position === 'FWD') {
        entry[r.position] += 1;
      }
      byBucket.set(b, entry);
    }
    const maxCount = Math.max(1, ...Array.from(byBucket.values()).map((v) => v.total));
    return { byBucket, maxCount };
  }, [rows]);

  return (
    <section
      aria-label="Model Audit Analytical Charts"
      className="grid grid-cols-1 gap-4 lg:grid-cols-12"
    >
      {/* Chart 1: Model xP vs FPL Consensus Ownership Scatter */}
      <div
        data-testid="scatter-chart-card"
        className="fpl-panel rounded-2xl p-4 lg:col-span-7 flex flex-col justify-between gap-2.5"
      >
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div>
            <h3 className="inline-flex items-center gap-1.5 font-[var(--font-display)] text-sm font-extrabold uppercase tracking-wide text-white">
              <ScatterChart className="h-4 w-4 text-[#00d2ff]" aria-hidden="true" />
              <span>Model xP vs FPL Ownership Consensus</span>
            </h3>
            <p className="mt-0.5 text-[11px] text-slate-400">
              Visualises where model projections align with or diverge from template ownership.
              Click any point to inspect full player profile.
            </p>
          </div>
          <span className="text-[11px] text-slate-500">
            Hover or focus a point for rank-gap details
          </span>
        </div>

        {scatterPoints.valid.length === 0 ? (
          <div className="flex h-[210px] items-center justify-center rounded-xl border border-dashed border-white/10 bg-[#0d1422] text-xs text-slate-400">
            No matching players to plot for the current audit filters.
          </div>
        ) : (
          <div className="w-full rounded-xl border border-white/[0.07] bg-[#0b101b] p-2">
            <div className="relative w-full">
              <svg
                data-testid="scatter-plot-svg"
                role="img"
                aria-label="Scatter plot comparing Model Expected Points against FPL Ownership percentage"
                viewBox={`0 0 ${W} ${H}`}
                className="block h-auto w-full select-none"
                onMouseLeave={() => setHoveredId(null)}
              >
                {/* Horizontal Y-axis gridlines */}
                {[0, 0.25, 0.5, 0.75, 1].map((t) => {
                  const y = PAD.top + plotH * (1 - t);
                  const val = (scatterPoints.maxXp * t).toFixed(1);
                  return (
                    <g key={`y-${t}`}>
                      <line
                        x1={PAD.left}
                        y1={y}
                        x2={W - PAD.right}
                        y2={y}
                        stroke="rgba(255,255,255,0.07)"
                        strokeDasharray={t === 0 ? undefined : '3 3'}
                      />
                      <text
                        x={PAD.left - 6}
                        y={y + 3}
                        textAnchor="end"
                        fill="#94a3b8"
                        fontSize="9.5"
                      >
                        {val}
                      </text>
                    </g>
                  );
                })}

                {/* Vertical X-axis gridlines */}
                {[0, 0.25, 0.5, 0.75, 1].map((t) => {
                  const x = PAD.left + plotW * t;
                  const val = Math.round(scatterPoints.maxOwn * t);
                  return (
                    <g key={`x-${t}`}>
                      <line
                        x1={x}
                        y1={PAD.top}
                        x2={x}
                        y2={PAD.top + plotH}
                        stroke="rgba(255,255,255,0.06)"
                        strokeDasharray={t === 0 ? undefined : '3 3'}
                      />
                      <text
                        x={x}
                        y={H - 14}
                        textAnchor="middle"
                        fill="#94a3b8"
                        fontSize="9.5"
                      >
                        {val}%
                      </text>
                    </g>
                  );
                })}

                {/* Axis captions */}
                <text
                  x={PAD.left + plotW / 2}
                  y={H - 2}
                  textAnchor="middle"
                  fill="#64748b"
                  fontSize="9.5"
                  fontWeight="700"
                >
                  FPL Ownership (Selected By %)
                </text>
                <text
                  x={12}
                  y={PAD.top + plotH / 2}
                  textAnchor="middle"
                  fill="#64748b"
                  fontSize="9.5"
                  fontWeight="700"
                  transform={`rotate(-90 12 ${PAD.top + plotH / 2})`}
                >
                  Model xP
                </text>

                {/* Data Points */}
                {scatterPoints.points.map(({ row, own, xp, cx, cy, color }) => {
                  const isHovered = hoveredPoint?.row.id === row.id;

                  return (
                    <circle
                      key={row.id}
                      cx={cx}
                      cy={cy}
                      r={isHovered ? 5.5 : 3.4}
                      fill={color}
                      fillOpacity={isHovered ? 0.98 : 0.72}
                      stroke={isHovered ? '#ffffff' : 'rgba(11,14,20,0.65)'}
                      strokeWidth={isHovered ? 1.5 : 0.7}
                      className="cursor-pointer transition-all"
                      tabIndex={0}
                      role="button"
                      aria-label={`${row.web_name} (${row.team_name}): ${xp.toFixed(2)} xP, ${own.toFixed(1)}% ownership`}
                      aria-describedby={isHovered ? 'model-audit-scatter-tooltip' : undefined}
                      onMouseEnter={() => setHoveredId(row.id)}
                      onMouseLeave={() => setHoveredId((prev) => (prev === row.id ? null : prev))}
                      onFocus={() => setHoveredId(row.id)}
                      onBlur={() => setHoveredId((prev) => (prev === row.id ? null : prev))}
                      onClick={() => onSelectPlayer(row)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault();
                          onSelectPlayer(row);
                        }
                      }}
                    />
                  );
                })}
              </svg>

              {/* Floating, layout-independent hover/focus tooltip overlay */}
              {hoveredPoint && (
                <div
                  id="model-audit-scatter-tooltip"
                  role="tooltip"
                  data-testid="scatter-hover-tooltip"
                  style={getFloatingTooltipStyle(hoveredPoint.xPct, hoveredPoint.yPct)}
                  className="pointer-events-none absolute z-30 w-max max-w-[260px] rounded-lg border border-white/15 bg-[#0d1422]/95 px-2.5 py-1.5 text-[11px] tabular-nums shadow-[0_8px_24px_rgba(0,0,0,0.6)] backdrop-blur-md"
                >
                  <div className="flex items-center gap-1.5">
                    <span
                      className="h-2 w-2 shrink-0 rounded-full"
                      style={{ backgroundColor: hoveredPoint.color }}
                      aria-hidden="true"
                    />
                    <span className="font-extrabold text-white">{hoveredPoint.row.web_name}</span>
                    <span className="text-slate-400">({hoveredPoint.row.team_name})</span>
                  </div>
                  <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-[10.5px]">
                    <span className="font-bold text-[#00ff87]">
                      {hoveredPoint.xp.toFixed(2)} xP
                    </span>
                    <span className="text-slate-600">·</span>
                    <span className="text-[#00d2ff]">{hoveredPoint.own.toFixed(1)}% TSB</span>
                    <span className="text-slate-600">·</span>
                    <span className="text-slate-300">
                      M#{hoveredPoint.row.model_rank ?? '—'} vs C#{hoveredPoint.row.consensus_rank ?? '—'}
                    </span>
                  </div>
                </div>
              )}
            </div>
          </div>
        )}

        {/* Legend */}
        <div className="flex flex-wrap items-center gap-3 text-[11px] text-slate-300">
          {BUCKET_ORDER.map((bucket) => (
            <span key={bucket} className="inline-flex items-center gap-1.5">
              <span
                className="h-2.5 w-2.5 rounded-full"
                style={{ backgroundColor: BUCKET_META[bucket].color }}
                aria-hidden="true"
              />
              <span>{BUCKET_META[bucket].shortLabel}</span>
            </span>
          ))}
        </div>
      </div>

      {/* Chart 2: Classification & Positional Breakdown */}
      <div className="fpl-panel rounded-2xl p-4 lg:col-span-5 flex flex-col justify-between gap-3">
        <div>
          <h3 className="inline-flex items-center gap-1.5 font-[var(--font-display)] text-sm font-extrabold uppercase tracking-wide text-white">
            <BarChart3 className="h-4 w-4 text-[#00ff87]" aria-hidden="true" />
            <span>Audit Classification by Position</span>
          </h3>
          <p className="mt-0.5 text-[11px] text-slate-400">
            Distribution of backend audit classifications segmented across GKP, DEF, MID, and FWD.
          </p>
        </div>

        {rows.length === 0 ? (
          <div className="flex h-[210px] items-center justify-center rounded-xl border border-dashed border-white/10 bg-[#0d1422] text-xs text-slate-400">
            No audit records available for positional breakdown.
          </div>
        ) : (
          <div className="space-y-3.5" role="img" aria-label="Positional breakdown across audit classifications">
            {BUCKET_ORDER.map((bucket) => {
              const counts = breakdownBars.byBucket.get(bucket) ?? {
                total: 0,
                GKP: 0,
                DEF: 0,
                MID: 0,
                FWD: 0,
              };
              const pctOfTotal = rows.length > 0 ? ((counts.total / rows.length) * 100).toFixed(1) : '0.0';
              const barWidthPct = (counts.total / breakdownBars.maxCount) * 100;

              return (
                <div key={bucket} className="space-y-1">
                  <div className="flex items-center justify-between gap-2 text-xs">
                    <span className="font-bold text-slate-200">
                      {BUCKET_META[bucket].shortLabel}
                    </span>
                    <span className="font-extrabold text-slate-300 tabular-nums">
                      {counts.total}{' '}
                      <span className="font-normal text-slate-500">({pctOfTotal}%)</span>
                    </span>
                  </div>

                  <div className="h-3.5 w-full overflow-hidden rounded-md bg-[#0b101b] border border-white/[0.06]">
                    {counts.total > 0 && (
                      <div
                        className="flex h-full overflow-hidden rounded-md transition-all"
                        style={{ width: `${Math.max(2, barWidthPct)}%` }}
                      >
                        {(['GKP', 'DEF', 'MID', 'FWD'] as const).map((pos) => {
                          const seg = counts[pos];
                          if (seg === 0) return null;
                          return (
                            <div
                              key={pos}
                              style={{
                                width: `${(seg / counts.total) * 100}%`,
                                backgroundColor: POS_COLORS[pos],
                              }}
                              title={`${pos}: ${seg}`}
                            />
                          );
                        })}
                      </div>
                    )}
                  </div>

                  <div className="flex flex-wrap gap-2.5 text-[10px] text-slate-400 tabular-nums">
                    <span>GKP: {counts.GKP}</span>
                    <span>DEF: {counts.DEF}</span>
                    <span>MID: {counts.MID}</span>
                    <span>FWD: {counts.FWD}</span>
                  </div>
                </div>
              );
            })}
          </div>
        )}

        {/* Position Color Legend */}
        <div className="flex flex-wrap items-center gap-3 border-t border-white/[0.07] pt-2.5 text-[11px] text-slate-300">
          {(['GKP', 'DEF', 'MID', 'FWD'] as const).map((pos) => (
            <span key={pos} className="inline-flex items-center gap-1.5">
              <span
                className="h-2.5 w-2.5 rounded-sm"
                style={{ backgroundColor: POS_COLORS[pos] }}
                aria-hidden="true"
              />
              <span>{pos}</span>
            </span>
          ))}
        </div>
      </div>
    </section>
  );
}
