import { AlertTriangle, CheckCircle2, Cpu, GitCompareArrows } from 'lucide-react';
import { Badge } from '@/components/ui/Badge';
import type { AuditEvidenceSummary } from '../utils/auditAnalytics';

export interface ModelAuditSummaryStripProps {
  readonly summary: AuditEvidenceSummary;
}

export function ModelAuditSummaryStrip({ summary }: ModelAuditSummaryStripProps) {
  const { totalAudited, bucketCounts, fallbackCounts, modelVersions } = summary;
  const fallbackPct =
    totalAudited > 0 ? `${((fallbackCounts.any / totalAudited) * 100).toFixed(1)}%` : '—';
  const agreementPct =
    totalAudited > 0 ? `${((bucketCounts.agreement / totalAudited) * 100).toFixed(1)}%` : '—';

  const versionPills = [
    modelVersions.minutes,
    modelVersions.xg,
    modelVersions.xa,
    modelVersions.cs,
    modelVersions.defcon,
  ].filter((v): v is string => Boolean(v));

  return (
    <section
      aria-label="Model Audit Evidence Summary"
      className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-4"
    >
      {/* Card 1: Audited Pool & Model Stack */}
      <div className="fpl-panel rounded-2xl p-3.5 space-y-2">
        <div className="flex items-center justify-between gap-2">
          <span className="text-[10px] font-extrabold uppercase tracking-wider text-slate-400">
            Active Audited Pool
          </span>
          <Cpu className="h-4 w-4 text-[#00d2ff]" aria-hidden="true" />
        </div>
        <div className="flex items-baseline gap-2 tabular-nums">
          <span className="font-[var(--font-display)] text-2xl font-black text-white">
            {totalAudited}
          </span>
          <span className="text-xs font-semibold text-slate-400">
            players (xMins &gt; 0)
            {summary.targetGw ? ` · GW${summary.targetGw}` : ''}
          </span>
        </div>
        <div className="flex flex-wrap gap-1 pt-0.5">
          {versionPills.length > 0 ? (
            versionPills.map((ver) => (
              <span
                key={ver}
                className="rounded border border-white/10 bg-[#0d1422] px-1.5 py-0.5 text-[10px] font-mono text-slate-300"
              >
                {ver}
              </span>
            ))
          ) : (
            <span className="text-[11px] text-slate-500">Model metadata unavailable</span>
          )}
        </div>
      </div>

      {/* Card 2: Consensus Agreement vs Model Differentials */}
      <div className="fpl-panel rounded-2xl p-3.5 space-y-2">
        <div className="flex items-center justify-between gap-2">
          <span className="text-[10px] font-extrabold uppercase tracking-wider text-slate-400">
            Consensus vs Model Rank
          </span>
          <GitCompareArrows className="h-4 w-4 text-[#00ff87]" aria-hidden="true" />
        </div>
        <div className="flex items-baseline gap-2 tabular-nums">
          <span className="font-[var(--font-display)] text-2xl font-black text-[#00d2ff]">
            {agreementPct}
          </span>
          <span className="text-xs font-semibold text-slate-400">
            within ±4 rank agreement ({bucketCounts.agreement})
          </span>
        </div>
        <div className="flex flex-wrap items-center gap-1.5 text-[11px] tabular-nums">
          <Badge tone="emerald">Model ↑ {bucketCounts.model_higher}</Badge>
          <Badge tone="amber">FPL ↑ {bucketCounts.fpl_higher}</Badge>
          {bucketCounts.minutes_extrapolation > 0 && (
            <Badge tone="rose">Per-90 Flag {bucketCounts.minutes_extrapolation}</Badge>
          )}
        </div>
      </div>

      {/* Card 3: Calibration & Arithmetic Integrity */}
      <div className="fpl-panel rounded-2xl p-3.5 space-y-2">
        <div className="flex items-center justify-between gap-2">
          <span className="text-[10px] font-extrabold uppercase tracking-wider text-slate-400">
            Calibration &amp; Arithmetic
          </span>
          <CheckCircle2 className="h-4 w-4 text-emerald-400" aria-hidden="true" />
        </div>
        <div className="flex items-baseline gap-2 tabular-nums">
          <span className="font-[var(--font-display)] text-2xl font-black text-[#00ff87]">
            {summary.arithmeticCheckedCount > 0
              ? `${summary.arithmeticValidCount}/${summary.arithmeticCheckedCount}`
              : 'Unavailable'}
          </span>
          <span className="text-xs font-semibold text-slate-400">component-sum verified</span>
        </div>
        <p className="text-[11px] text-slate-400 tabular-nums">
          Calibration adjusted:{' '}
          <strong className="text-slate-200">{summary.calibrationAdjustedCount}</strong> players
          {summary.maxAbsAdjustment !== null
            ? ` (max |Δ| ${summary.maxAbsAdjustment.toFixed(2)} xP)`
            : ''}
        </p>
      </div>

      {/* Card 4: Fallback & Uncertainty Disclosure */}
      <div className="fpl-panel rounded-2xl p-3.5 space-y-2">
        <div className="flex items-center justify-between gap-2">
          <span className="text-[10px] font-extrabold uppercase tracking-wider text-slate-400">
            Fallback &amp; Uncertainty Disclosure
          </span>
          <AlertTriangle
            className={
              fallbackCounts.any > 0 ? 'h-4 w-4 text-amber-400' : 'h-4 w-4 text-slate-500'
            }
            aria-hidden="true"
          />
        </div>
        <div className="flex items-baseline gap-2 tabular-nums">
          <span
            className={
              fallbackCounts.any > 0
                ? 'font-[var(--font-display)] text-2xl font-black text-amber-300'
                : 'font-[var(--font-display)] text-2xl font-black text-white'
            }
          >
            {fallbackCounts.any}
          </span>
          <span className="text-xs font-semibold text-slate-400">
            ({fallbackPct}) used ≥1 heuristic fallback
          </span>
        </div>
        <div className="flex flex-wrap gap-x-2.5 gap-y-0.5 text-[11px] text-slate-400 tabular-nums">
          <span>xMins: {fallbackCounts.minutes}</span>
          <span>xG: {fallbackCounts.xg}</span>
          <span>xA: {fallbackCounts.xa}</span>
          <span>CS: {fallbackCounts.cs}</span>
        </div>
      </div>
    </section>
  );
}
