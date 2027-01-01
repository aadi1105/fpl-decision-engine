import { ShieldCheck } from 'lucide-react';
import { ClubKit } from '@/components/squad/ClubKit';
import { Badge } from '@/components/ui/Badge';
import { ErrorState, LoadingState } from '@/components/ui/StateFeedback';
import type { BenchmarkPlayer, ProjectionBenchmarkResponse } from '../schemas';

export interface BenchmarkSanityPanelProps {
  readonly data?: ProjectionBenchmarkResponse | null;
  readonly isLoading: boolean;
  readonly isError: boolean;
  readonly errorMessage?: string;
  readonly onRetry: () => void;
  readonly onSelectPlayer: (player: BenchmarkPlayer) => void;
}

export function BenchmarkSanityPanel({
  data,
  isLoading,
  isError,
  errorMessage,
  onRetry,
  onSelectPlayer,
}: BenchmarkSanityPanelProps) {
  const players = data?.players ?? [];
  const missing = data?.missing_names ?? [];

  return (
    <section
      aria-label="Known-Player Projection Benchmark"
      className="fpl-panel rounded-2xl p-4 space-y-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="inline-flex items-center gap-1.5 font-[var(--font-display)] text-sm font-extrabold uppercase tracking-wide text-white">
              <ShieldCheck className="h-4 w-4 text-[#00ff87]" aria-hidden="true" />
              <span>Known-Player Sanity Benchmark</span>
            </h3>
            {data?.target_gw !== null && data?.target_gw !== undefined && (
              <Badge tone="cyan">GW{data.target_gw}</Badge>
            )}
          </div>
          <p className="mt-0.5 text-[11px] text-slate-400">
            Genuine ProjectionEngine outputs for key premium and budget reference anchors. Missing
            players are disclosed explicitly and never fabricated.
          </p>
        </div>

        {missing.length > 0 && (
          <Badge tone="amber">Not in DB: {missing.join(', ')}</Badge>
        )}
      </div>

      {isLoading ? (
        <LoadingState compact label="Loading projection benchmark anchors…" />
      ) : isError ? (
        <ErrorState
          compact
          title="Benchmark sanity check unavailable"
          message={errorMessage ?? 'Unable to load known-player benchmark.'}
          onRetry={onRetry}
        />
      ) : players.length === 0 ? (
        <p className="rounded-xl border border-white/10 bg-[#0d1422] px-3.5 py-3 text-xs text-slate-400">
          No benchmark anchor players matched in the current database.
        </p>
      ) : (
        <div className="overflow-x-auto rounded-xl border border-white/10 bg-[#0d1320]">
          <table className="w-full min-w-[680px] border-collapse text-left text-xs tabular-nums">
            <thead>
              <tr className="border-b border-white/10 bg-[#101828] text-[11px] font-bold text-slate-400">
                <th className="px-3 py-2">Anchor Player</th>
                <th className="px-2 py-2">Pos</th>
                <th className="px-2 py-2">Club</th>
                <th className="px-2 py-2 text-right">Price</th>
                <th className="px-2.5 py-2">Fixture</th>
                <th className="px-2.5 py-2 text-right">xMins</th>
                <th className="px-2.5 py-2 text-right">Expected xP</th>
                <th className="px-2.5 py-2 text-right">Proj xG</th>
                <th className="px-2.5 py-2 text-right">Proj xA</th>
                <th className="px-2.5 py-2 text-right">CS Prob.</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-white/[0.06]">
              {players.map((p) => (
                <tr
                  key={p.id}
                  tabIndex={0}
                  onClick={() => onSelectPlayer(p)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault();
                      onSelectPlayer(p);
                    }
                  }}
                  className="cursor-pointer transition-colors hover:bg-white/[0.045]"
                >
                  <td className="px-3 py-2 font-bold text-white whitespace-nowrap">
                    <div className="flex items-center gap-2">
                      <ClubKit
                        club={{ team_name: p.team_name }}
                        isGoalkeeper={p.position === 'GKP'}
                        size="xs"
                      />
                      <span>{p.web_name}</span>
                    </div>
                  </td>
                  <td className="px-2 py-2 font-bold text-slate-300">{p.position}</td>
                  <td className="px-2 py-2 text-slate-300">{p.team_name}</td>
                  <td className="px-2 py-2 text-right text-slate-200">{p.price_str ?? '—'}</td>
                  <td className="px-2.5 py-2 font-semibold text-slate-200">
                    {p.opponent ?? '—'}
                  </td>
                  <td className="px-2.5 py-2 text-right text-[#00d2ff] font-bold">
                    {p.expected_minutes !== null && p.expected_minutes !== undefined
                      ? `${Number(p.expected_minutes).toFixed(1)}m`
                      : 'Unavailable'}
                  </td>
                  <td className="px-2.5 py-2 text-right font-black text-[#00ff87]">
                    {p.expected_points !== null && p.expected_points !== undefined
                      ? Number(p.expected_points).toFixed(2)
                      : 'Unavailable'}
                  </td>
                  <td className="px-2.5 py-2 text-right text-slate-200">
                    {p.expected_goals !== null && p.expected_goals !== undefined
                      ? Number(p.expected_goals).toFixed(3)
                      : '—'}
                  </td>
                  <td className="px-2.5 py-2 text-right text-slate-200">
                    {p.expected_assists !== null && p.expected_assists !== undefined
                      ? Number(p.expected_assists).toFixed(3)
                      : '—'}
                  </td>
                  <td className="px-2.5 py-2 text-right text-slate-300">
                    {p.clean_sheet_probability !== null && p.clean_sheet_probability !== undefined
                      ? `${(Number(p.clean_sheet_probability) * 100).toFixed(0)}%`
                      : 'N/A'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
