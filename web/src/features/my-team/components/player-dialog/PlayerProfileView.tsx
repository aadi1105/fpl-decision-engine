import { AlertTriangle, Calendar, Cpu, History, TrendingUp } from 'lucide-react';
import { ClubKit } from '@/components/squad/ClubKit';
import { UpcomingFixtureRunway } from '@/components/squad/UpcomingFixtureRunway';
import { Badge } from '@/components/ui/Badge';
import { ErrorState, LoadingState } from '@/components/ui/StateFeedback';
import type { PlayerDetailResponse } from '@/types/domain';

export interface PlayerProfileViewProps {
  readonly detail?: PlayerDetailResponse | null;
  readonly isLoading: boolean;
  readonly isError: boolean;
  readonly errorMessage?: string;
  readonly onRetry: () => void;
  readonly isAnyDemo: boolean;
  readonly isPublicSnapshotDemo: boolean;
}

function formatMetric(val: number | null | undefined, decimals = 2, suffix = ''): string {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return 'Unavailable';
  return `${Number(val).toFixed(decimals)}${suffix}`;
}

function formatInt(val: number | null | undefined, suffix = ''): string {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return 'Unavailable';
  return `${Math.round(Number(val))}${suffix}`;
}

function resolveAvailabilitySummary(detail: PlayerDetailResponse): {
  readonly label: string;
  readonly tone: 'emerald' | 'amber' | 'rose' | 'neutral';
  readonly news: string | null;
} {
  const status = (detail.status ?? 'a').toLowerCase();
  const chance = detail.chance_of_playing;
  const news = detail.news?.trim() || null;

  if (status === 'i' || status === 's' || status === 'u' || status === 'n' || chance === 0) {
    const labelMap: Record<string, string> = {
      i: 'Injured (0%)',
      s: 'Suspended (0%)',
      u: 'Unavailable (0%)',
      n: 'Not Available (0%)',
    };
    return {
      label: labelMap[status] ?? 'Unavailable (0%)',
      tone: 'rose',
      news,
    };
  }
  if (status === 'd' || (typeof chance === 'number' && chance < 100)) {
    return {
      label: typeof chance === 'number' ? `Doubtful (${chance}%)` : 'Doubtful',
      tone: 'amber',
      news,
    };
  }
  return {
    label: 'Available',
    tone: 'emerald',
    news,
  };
}

export function PlayerProfileView({
  detail,
  isLoading,
  isError,
  errorMessage,
  onRetry,
  isAnyDemo,
  isPublicSnapshotDemo,
}: PlayerProfileViewProps) {
  if (isLoading) {
    return (
      <LoadingState
        compact
        label="Fetching detailed player profile…"
        detail="Loading upcoming fixture runway, model projections, and season stats."
      />
    );
  }

  if (isError || !detail) {
    return (
      <ErrorState
        compact
        title="Player details unavailable"
        message={errorMessage ?? 'Unable to load player profile.'}
        onRetry={onRetry}
      />
    );
  }

  const mp = detail.model_projections;
  const obs = detail.observed_season_stats;
  const outlook = (detail.upcoming_gw_outlook ?? detail.upcoming_fixtures ?? []).slice(0, 4);
  const hist = detail.historical_points ?? [];
  const availability = resolveAvailabilitySummary(detail);

  const csStatus = mp?.clean_sheet_status ?? detail.clean_sheet_status;
  const csProb =
    mp?.clean_sheet_probability !== null && mp?.clean_sheet_probability !== undefined
      ? `${(Number(mp.clean_sheet_probability) * 100).toFixed(0)}%`
      : csStatus === 'NOT_APPLICABLE'
        ? 'N/A (Outfield Attacker)'
        : csStatus === 'UNAVAILABLE_BLANK_GW'
          ? 'N/A (Blank GW)'
          : csStatus === 'UNAVAILABLE_PLAYER'
            ? 'Unavailable (Out)'
            : 'N/A';

  const hasGab =
    obs?.goals_scored !== undefined || obs?.assists !== undefined || obs?.bonus !== undefined;
  const gabText = hasGab
    ? `${obs?.goals_scored ?? '—'}G · ${obs?.assists ?? '—'}A · ${obs?.bonus ?? '—'}B`
    : 'Unavailable';

  return (
    <div className="space-y-4">
      {/* Identity & Availability Strip */}
      <div className="flex items-center gap-4 rounded-[8px] border border-[#f2efe9]/[0.1] bg-[#0e1310] p-3.5">
        <ClubKit club={detail} isGoalkeeper={detail.position === 'GKP'} size="lg" />
        <div className="min-w-0 flex-1">
          <div className="truncate font-display text-[19px] font-bold text-[#f2efe9]">
            {detail.full_name ?? detail.web_name}
          </div>
          <div className="text-[13.5px] font-medium text-[#a6b3ab]">
            {detail.team_full_name ?? detail.team_name} · {detail.position} ·{' '}
            {detail.price_str ?? (detail.now_cost ? `£${(detail.now_cost / 10).toFixed(1)}m` : '')}
            {detail.selected_by_percent !== null && detail.selected_by_percent !== undefined
              ? ` · Owned ${detail.selected_by_percent}%`
              : ''}
          </div>
          <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
            <Badge tone={availability.tone}>{availability.label}</Badge>
            {isAnyDemo && (
              <Badge tone="amber">
                {isPublicSnapshotDemo
                  ? 'PUBLIC FPL DATA · MODEL PROJECTIONS'
                  : 'OFFLINE DEMO DATA · MODEL PROJECTIONS'}
              </Badge>
            )}
          </div>
          {availability.news && (
            <div className="mt-1.5 flex items-start gap-1.5 text-[12px] text-[#ebc274]">
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#dfa946]" aria-hidden="true" />
              <span>{availability.news}</span>
            </div>
          )}
        </div>
      </div>

      {/* Upcoming 4-GW Runway */}
      {outlook.length > 0 && (
        <div>
          <h4 className="mb-2 inline-flex items-center gap-1.5 font-mono text-[11px] font-bold uppercase tracking-[0.08em] text-[#b3beb7]">
            <Calendar className="h-3.5 w-3.5 text-[#3fd697]" aria-hidden="true" />
            <span>Upcoming Fixture Run (Next {outlook.length} GWs)</span>
          </h4>
          <UpcomingFixtureRunway outlook={outlook} maxGws={4} />
        </div>
      )}

      {/* Model Projections & Observed Season Stats Side by Side */}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div className="rounded-[8px] border border-[#f2efe9]/[0.1] bg-[#0e1310] p-3.5">
          <h4 className="mb-2 inline-flex items-center gap-1.5 font-mono text-[11px] font-bold uppercase tracking-[0.08em] text-[#3fd697]">
            <Cpu className="h-3.5 w-3.5" aria-hidden="true" />
            <span>
              Next-GW Projections{mp?.target_gw ? ` (GW${mp.target_gw})` : ''}
            </span>
          </h4>
          <dl className="divide-y divide-[#f2efe9]/[0.07] text-[13.5px] tabular-nums">
            <div className="flex justify-between py-1.5">
              <dt className="text-[#9aa79f]">Expected Points (xP)</dt>
              <dd className="font-extrabold text-[#3fd697]">
                {formatMetric(mp?.expected_points ?? detail.next_gw_xp, 2, ' pts')}
              </dd>
            </div>
            <div className="flex justify-between py-1.5">
              <dt className="text-[#9aa79f]">Expected Minutes</dt>
              <dd className="font-bold text-[#f2efe9]">
                {formatMetric(mp?.expected_minutes ?? detail.next_gw_xmins, 1, ' mins')}
              </dd>
            </div>
            <div className="flex justify-between py-1.5">
              <dt className="text-[#9aa79f]">Projected xG / xA</dt>
              <dd className="font-bold text-[#f2efe9]">
                {formatMetric(mp?.expected_goals, 2)} · {formatMetric(mp?.expected_assists, 2)}
              </dd>
            </div>
            <div className="flex justify-between py-1.5">
              <dt className="text-[#9aa79f]">Clean Sheet Prob.</dt>
              <dd className="font-bold text-[#f2efe9]">{csProb}</dd>
            </div>
            <div className="flex justify-between py-1.5">
              <dt className="text-[#9aa79f]">Projected DEFCON xP</dt>
              <dd className="font-bold text-[#f2efe9]">
                {formatMetric(mp?.defcon_expected_points, 2, ' pts')}
              </dd>
            </div>
          </dl>
        </div>

        <div className="rounded-[8px] border border-[#f2efe9]/[0.1] bg-[#0e1310] p-3.5">
          <h4 className="mb-2 inline-flex items-center gap-1.5 font-mono text-[11px] font-bold uppercase tracking-[0.08em] text-[#ebc274]">
            <TrendingUp className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Observed Season Stats</span>
          </h4>
          <dl className="divide-y divide-[#f2efe9]/[0.07] text-[13.5px] tabular-nums">
            <div className="flex justify-between py-1.5">
              <dt className="text-[#9aa79f]">Season Total Points</dt>
              <dd className="font-extrabold text-[#f2efe9]">
                {formatInt(obs?.season_total_points ?? detail.total_points, ' pts')}
              </dd>
            </div>
            <div className="flex justify-between py-1.5">
              <dt className="text-[#9aa79f]">Minutes Played</dt>
              <dd className="font-bold text-[#f2efe9]">{formatInt(obs?.minutes, ' mins')}</dd>
            </div>
            <div className="flex justify-between py-1.5">
              <dt className="text-[#9aa79f]">G / A / Bonus</dt>
              <dd className="font-bold text-[#f2efe9]">{gabText}</dd>
            </div>
            <div className="flex justify-between py-1.5">
              <dt className="text-[#9aa79f]">Season xG / xA</dt>
              <dd className="font-bold text-[#f2efe9]">
                {formatMetric(obs?.expected_goals ?? detail.expected_goals, 2)} ·{' '}
                {formatMetric(obs?.expected_assists ?? detail.expected_assists, 2)}
              </dd>
            </div>
            <div className="flex justify-between py-1.5">
              <dt className="text-[#9aa79f]">Form · DEFCON</dt>
              <dd className="font-bold text-[#f2efe9]">
                {obs?.form ?? detail.form ?? '—'} ·{' '}
                {formatInt(obs?.defensive_contributions ?? detail.defensive_contributions, ' CBIT')}
              </dd>
            </div>
          </dl>
        </div>
      </div>

      {/* Recent Actual Gameweeks */}
      <div>
        <h4 className="mb-2 inline-flex items-center gap-1.5 font-mono text-[11px] font-bold uppercase tracking-[0.08em] text-[#3fd697]">
          <History className="h-3.5 w-3.5" aria-hidden="true" />
          <span>Recent Actual Gameweeks</span>
        </h4>
        {hist.length === 0 ? (
          <p className="rounded-[8px] border border-[#f2efe9]/[0.1] bg-[#0e1310] px-3.5 py-2.5 text-[12.5px] text-[#9aa79f]">
            No completed gameweek records available yet.
          </p>
        ) : (
          <div className="space-y-1.5">
            {hist.slice(0, 5).map((h) => {
              const parts: string[] = [];
              if (h.minutes !== null && h.minutes !== undefined) parts.push(`${h.minutes} mins`);
              if (h.goals !== null && h.goals !== undefined) parts.push(`${h.goals}G`);
              if (h.assists !== null && h.assists !== undefined) parts.push(`${h.assists}A`);
              if (h.bonus !== null && h.bonus !== undefined) parts.push(`${h.bonus}B`);
              return (
                <div
                  key={`${h.gw}-${h.opponent ?? ''}`}
                  className="flex items-center justify-between gap-2 rounded-[6px] border border-[#29bf80]/28 bg-[#112a1f]/70 px-3 py-2 text-[13.5px] tabular-nums"
                >
                  <div>
                    <span className="font-extrabold text-[#3fd697]">
                      GW{h.gw}
                      {h.opponent ? ` vs ${h.opponent}` : ''}:{' '}
                      {h.actual_points !== null && h.actual_points !== undefined
                        ? `${h.actual_points} PTS`
                        : 'N/A'}
                    </span>
                    {parts.length > 0 && (
                      <span className="ml-2 text-[11.5px] text-[#b3beb7]">({parts.join(' · ')})</span>
                    )}
                  </div>
                  <Badge tone="emerald">{isAnyDemo ? 'DEMO ACTUAL' : 'ACTUAL FPL'}</Badge>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
