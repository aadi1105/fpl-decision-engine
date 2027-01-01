import * as React from 'react';
import {
  AlertTriangle,
  ArrowRight,
  Check,
  ChevronRight,
  Crown,
  ShieldCheck,
} from 'lucide-react';
import { ErrorState, LoadingState } from '@/components/ui/StateFeedback';
import { cn } from '@/lib/cn';
import type {
  ApplyDraftLineupRequest,
  LineupIntelligenceResponse,
} from '@/types/domain';
import { LineupIntelligenceDrawer } from './LineupIntelligenceDrawer';

function formatSigned(val: number | null | undefined): string {
  const num = Number(val ?? 0);
  if (Math.abs(num) < 0.005) return '0.00';
  return `${num > 0 ? '+' : ''}${num.toFixed(2)}`;
}

function riskTextClass(risk: string | null | undefined): string {
  if (risk === 'Low') return 'text-[#3fd697]';
  if (risk === 'Moderate') return 'text-[#ebc274]';
  return 'text-[#f39aa4]';
}

export interface LineupIntelligenceSectionProps {
  readonly data?: LineupIntelligenceResponse | null;
  readonly isLoading: boolean;
  readonly isError: boolean;
  readonly errorMessage?: string;
  readonly onRetry: () => void;
  readonly isOfficialSnapshotView: boolean;
  readonly isApplying: boolean;
  readonly applyError?: string | null;
  readonly applySuccessMessage?: string | null;
  readonly onApplyLineup?: (payload: ApplyDraftLineupRequest) => void;
  readonly onSwitchToEditableDraft?: () => void;
}

export function LineupIntelligenceSection({
  data,
  isLoading,
  isError,
  errorMessage,
  onRetry,
  isOfficialSnapshotView,
  isApplying,
  applyError,
  applySuccessMessage,
  onApplyLineup,
  onSwitchToEditableDraft,
}: LineupIntelligenceSectionProps) {
  const [drawerOpen, setDrawerOpen] = React.useState(false);
  const [selectedFormationKey, setSelectedFormationKey] = React.useState<string | null>(null);
  const [captainOverrideId, setCaptainOverrideId] = React.useState<number | null>(null);

  const rec = data?.recommended_lineup ?? null;
  const formations = data?.formation_options ?? [];

  React.useEffect(() => {
    setSelectedFormationKey(rec?.formation ?? null);
    setCaptainOverrideId(null);
  }, [rec?.formation, rec?.captain_id, data?.target_gameweek]);

  if (isLoading) {
    return <LoadingState compact label="Evaluating Playing XI & Captaincy…" />;
  }
  if (isError) {
    return (
      <ErrorState
        compact
        title="Lineup intelligence error"
        message={errorMessage ?? 'Unable to evaluate Playing XI & Captaincy.'}
        onRetry={onRetry}
      />
    );
  }
  if (!data || data.status === 'UNAVAILABLE_SQUAD' || !rec) {
    return (
      <div className="rounded-[7px] border border-[#dfa946]/30 bg-[#1b170e] px-3 py-2.5 text-[12.5px] font-medium text-[#ebc274]">
        {data?.message ?? 'Complete 15-player squad unavailable for Playing XI evaluation.'}
      </div>
    );
  }

  const inspectedFormation =
    formations.find((f) => f.formation === selectedFormationKey) ?? rec;
  const isInspectingBest = inspectedFormation.formation === rec.formation;
  const captaincy = rec.captaincy;

  // Ensure captain override belongs to the inspected formation's starting XI
  const activeCaptainId =
    captainOverrideId !== null && inspectedFormation.starter_ids.includes(captainOverrideId)
      ? captainOverrideId
      : inspectedFormation.captain_id;

  const activeViceId =
    activeCaptainId === inspectedFormation.vice_captain_id
      ? inspectedFormation.captain_id
      : inspectedFormation.vice_captain_id;

  const activeCaptainPlayer =
    inspectedFormation.starters.find((s) => s.id === activeCaptainId) ?? null;
  const activeVicePlayer =
    inspectedFormation.starters.find((s) => s.id === activeViceId) ?? null;

  const currentLineup = data.current_lineup;
  const lineupChanges = rec.lineup_changes ?? [];

  // Check if inspected lineup + captain + vice + bench matches current draft exactly
  const isAlreadyMatchingCurrent =
    Boolean(currentLineup) &&
    currentLineup!.formation === inspectedFormation.formation &&
    currentLineup!.captain_id === activeCaptainId &&
    currentLineup!.vice_captain_id === activeViceId &&
    JSON.stringify(currentLineup!.bench_ids) === JSON.stringify(inspectedFormation.bench_ids) &&
    inspectedFormation.promoted_to_xi_ids.length === 0;

  const handleApply = () => {
    onApplyLineup?.({
      starter_ids: inspectedFormation.starter_ids,
      bench_ids: inspectedFormation.bench_ids,
      captain_id: activeCaptainId,
      vice_captain_id: activeViceId,
    });
  };

  // Top 2 clickable captain alternatives (Lower risk / Higher upside) belonging to inspected XI
  const quickCapAlts = (captaincy?.alternatives ?? [])
    .filter((a) => inspectedFormation.starter_ids.includes(a.player_id))
    .slice(0, 2);

  return (
    <div data-testid="lineup-intelligence-panel">
      {/* Compact Verdict Surface */}
      <div
        data-testid="lineup-verdict-card"
        className={cn(
          'fpl-chamfer border border-[#f2efe9]/[0.08] border-l-[3px] p-3',
          isAlreadyMatchingCurrent
            ? 'border-l-[#29bf80] bg-[#101a15]'
            : 'border-l-[#29bf80] bg-[#101c16]',
        )}
      >
        {/* Formation & Gain Header */}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <span className="font-display text-[17.5px] font-bold tracking-[0.02em] text-[#3fd697]">
              {inspectedFormation.formation} XI
            </span>
            {currentLineup && currentLineup.formation !== inspectedFormation.formation && (
              <span className="font-mono text-[10.5px] text-[#9aa79f]">
                from {currentLineup.formation}
              </span>
            )}
          </div>

          {isInspectingBest ? (
            <span
              className={cn(
                'font-mono text-[11px] font-bold tabular-nums',
                inspectedFormation.delta_projected_xp_vs_current > 0
                  ? 'text-[#3fd697]'
                  : 'text-[#b3bfb7]',
              )}
            >
              {isAlreadyMatchingCurrent
                ? 'Optimal Set'
                : `${formatSigned(inspectedFormation.delta_projected_xp_vs_current)} xP`}
            </span>
          ) : (
            <button
              type="button"
              onClick={() => {
                setSelectedFormationKey(rec.formation);
                setCaptainOverrideId(null);
              }}
              className="rounded-[4px] border border-[#dfa946]/35 bg-[#241e11] px-2 py-0.5 font-body text-[11px] font-bold text-[#ebc274] hover:bg-[#2f2715] cursor-pointer"
            >
              Back to Best
            </button>
          )}
        </div>

        {/* Concise Lineup Change Indicators (max 3 compact lines) */}
        {isInspectingBest && lineupChanges.length > 0 ? (
          <ul className="mt-2 divide-y divide-[#f2efe9]/[0.06]">
            {lineupChanges.slice(0, 3).map((ch) => (
              <li
                key={`${ch.player_out_id}-${ch.player_in_id}`}
                className="flex items-center justify-between gap-2 py-1 text-[12.5px] font-bold"
              >
                <div className="flex min-w-0 flex-wrap items-center gap-1.5">
                  <span className="font-mono text-[9.5px] text-[#8a978f]">
                    {ch.player_in_pos}
                  </span>
                  <span className="text-[#f39aa4]">{ch.player_out_name}</span>
                  <ArrowRight className="h-3 w-3 shrink-0 text-[#6e7b73]" aria-hidden="true" />
                  <span className="text-[#3fd697]">{ch.player_in_name}</span>
                </div>
                <span className="shrink-0 font-mono text-[11px] text-[#3fd697] tabular-nums">
                  {formatSigned(ch.xp_delta)}
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="mt-1.5 text-[12px] leading-snug text-[#b3bfb7]">
            {isInspectingBest
              ? rec.headline ?? 'Current Starting XI matches the strongest legal lineup.'
              : `Inspecting ${inspectedFormation.formation} (${inspectedFormation.total_projected_xp.toFixed(2)} XI+Cap xP · ${formatSigned(inspectedFormation.delta_effective_xp_vs_current)} eff. xP vs current).`}
          </p>
        )}

        {/* Captain & Vice-Captain Compact Strip */}
        <div className="mt-2.5 border-t border-[#f2efe9]/[0.08] pt-2">
          <div className="flex items-center justify-between gap-2 text-[12.5px]">
            <div className="flex min-w-0 items-center gap-1.5">
              <Crown className="h-3.5 w-3.5 shrink-0 text-[#dfa946]" aria-hidden="true" />
              <span className="truncate font-bold text-[#f2efe9]">
                {activeCaptainPlayer?.web_name ?? inspectedFormation.captain_name}
              </span>
              <span className="font-mono text-[11px] font-bold text-[#3fd697] tabular-nums">
                {(activeCaptainPlayer?.gw_xp ?? 0).toFixed(2)} xP
              </span>
              {activeCaptainPlayer && (
                <span
                  className={cn(
                    'font-mono text-[10px] font-semibold',
                    riskTextClass(activeCaptainPlayer.minutes_risk),
                  )}
                >
                  · {activeCaptainPlayer.minutes_risk} risk
                </span>
              )}
            </div>
            {captaincy && (
              <span className="shrink-0 font-body text-[11px] font-semibold text-[#ebc274]">
                {captaincy.conviction_label}
              </span>
            )}
          </div>

          <div className="mt-1 flex flex-wrap items-center justify-between gap-1 text-[11.5px] text-[#9aa79f]">
            <span>
              Vice:{' '}
              <strong className="text-[#d2ddd6]">
                {activeVicePlayer?.web_name ?? inspectedFormation.vice_captain_name}
              </strong>{' '}
              ({(activeVicePlayer?.gw_xp ?? 0).toFixed(2)} xP)
            </span>
            {captaincy && Math.abs(captaincy.captain_gain_vs_current) >= 0.01 && (
              <span className="font-mono text-[10.5px] text-[#3fd697] tabular-nums">
                Cap {formatSigned(captaincy.captain_gain_vs_current)} xP
              </span>
            )}
          </div>

          {/* Quick Clickable Captain Alternatives */}
          {quickCapAlts.length > 0 && (
            <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                onClick={() => setCaptainOverrideId(inspectedFormation.captain_id)}
                className={cn(
                  'rounded-[4px] border px-1.5 py-0.5 font-body text-[10.5px] font-bold transition-colors cursor-pointer',
                  activeCaptainId === inspectedFormation.captain_id
                    ? 'border-[#29bf80]/45 bg-[#122b20] text-[#3fd697]'
                    : 'border-[#f2efe9]/[0.1] bg-[#0d120f] text-[#9aa79f] hover:text-[#f2efe9]',
                )}
              >
                Best xP: {inspectedFormation.captain_name}
              </button>
              {quickCapAlts.map((alt) => {
                const selected = activeCaptainId === alt.player_id;
                return (
                  <button
                    key={alt.player_id}
                    type="button"
                    onClick={() => setCaptainOverrideId(alt.player_id)}
                    className={cn(
                      'rounded-[4px] border px-1.5 py-0.5 font-body text-[10.5px] font-bold transition-colors cursor-pointer',
                      selected
                        ? 'border-[#dfa946]/50 bg-[#251f11] text-[#ebc274]'
                        : 'border-[#f2efe9]/[0.1] bg-[#0d120f] text-[#9aa79f] hover:text-[#f2efe9]',
                    )}
                  >
                    {alt.role_tag}: {alt.web_name}
                  </button>
                );
              })}
            </div>
          )}
        </div>

        {/* Compact Recommended Bench Order Strip */}
        <div
          data-testid="bench-order-strip"
          className="mt-2.5 border-t border-[#f2efe9]/[0.08] pt-2"
        >
          <div className="mb-1 flex items-center justify-between text-[10.5px] text-[#8a978f]">
            <span className="font-semibold text-[#9fb0a6]">Recommended bench order</span>
            <span className="font-mono tabular-nums">
              Sub EV +{inspectedFormation.bench_order.total_auto_sub_ev.toFixed(2)}
            </span>
          </div>
          <div className="grid grid-cols-4 gap-1 text-center">
            {inspectedFormation.bench_order.slots.map((slot) => (
              <div
                key={slot.player_id}
                className="rounded-[4px] border border-[#f2efe9]/[0.07] bg-[#0c110e] px-1 py-1"
                title={slot.reason}
              >
                <div className="font-mono text-[8.5px] font-bold text-[#7e8b83]">
                  {slot.slot_label}
                </div>
                <div className="truncate font-body text-[11px] font-bold text-[#e2e7e3]">
                  {slot.web_name}
                </div>
              </div>
            ))}
          </div>
        </div>

        {/* Action Row: Apply to Editable Draft + Breakdown Drawer */}
        <div className="mt-2.5 flex items-center gap-2 border-t border-[#f2efe9]/[0.08] pt-2.5">
          {isAlreadyMatchingCurrent ? (
            <div className="flex flex-1 items-center gap-1.5 font-body text-[12px] text-[#3fd697]">
              <ShieldCheck className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>Editable Draft matches optimal XI</span>
            </div>
          ) : isOfficialSnapshotView ? (
            <button
              type="button"
              onClick={() => onSwitchToEditableDraft?.()}
              className="flex flex-1 items-center justify-center gap-1 rounded-[6px] border border-[#dfa946]/40 bg-[#251f11] px-2.5 py-1.5 font-body text-[12px] font-bold text-[#ebc274] transition-colors hover:bg-[#312915] cursor-pointer"
            >
              <span>Switch to Draft to Apply</span>
              <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          ) : (
            <button
              type="button"
              disabled={isApplying || !onApplyLineup}
              onClick={handleApply}
              className="flex flex-1 items-center justify-center gap-1.5 rounded-[6px] border border-[#29bf80]/50 bg-[#143527] px-2.5 py-1.5 font-body text-[12px] font-bold text-[#e9fff5] transition-colors hover:bg-[#1a4634] disabled:opacity-50 cursor-pointer"
            >
              <Check className="h-3.5 w-3.5 shrink-0 text-[#3fd697]" aria-hidden="true" />
              <span>
                {isApplying ? 'Applying…' : `Apply ${inspectedFormation.formation} XI to Draft`}
              </span>
            </button>
          )}

          <button
            type="button"
            aria-haspopup="dialog"
            aria-expanded={drawerOpen}
            onClick={() => setDrawerOpen(true)}
            className="inline-flex shrink-0 items-center gap-0.5 rounded-[6px] border border-[#f2efe9]/[0.14] bg-[#18201b] px-2.5 py-1.5 font-body text-[12px] font-bold text-[#dce3de] transition-colors hover:border-[#29bf80]/50 hover:text-[#f2efe9] cursor-pointer"
          >
            <span>Breakdown</span>
            <ChevronRight className="h-3.5 w-3.5 text-[#8a978f]" aria-hidden="true" />
          </button>
        </div>

        {applyError && (
          <p
            role="alert"
            className="mt-1.5 flex items-start gap-1 text-[11.5px] font-semibold text-[#f39aa4]"
          >
            <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>{applyError}</span>
          </p>
        )}

        {applySuccessMessage && !applyError && (
          <p className="mt-1.5 text-[11.5px] font-semibold text-[#3fd697]">
            {applySuccessMessage}
          </p>
        )}
      </div>

      {/* Compact Top-4 Legal Formations Comparison Table */}
      {formations.length > 1 && (
        <div
          data-testid="formation-options-table"
          className="mt-3 border-t border-[#f2efe9]/[0.08] pt-2.5"
        >
          <div className="mb-1 flex items-center justify-between text-[11px]">
            <span className="font-body font-bold text-[#9fb0a6]">Compare formations</span>
            <span className="font-body text-[#78857d]">Top 4 of {formations.length}</span>
          </div>
          <table className="w-full border-collapse text-[12px] tabular-nums">
            <thead>
              <tr className="border-b border-[#f2efe9]/[0.08] text-left font-body text-[10.5px] font-semibold text-[#86948c]">
                <th className="py-1 pr-2">Formation</th>
                <th className="px-1.5 py-1 text-right">XI+Cap</th>
                <th className="px-1.5 py-1 text-right">Eff. xP</th>
                <th className="py-1 pl-1.5 text-right">vs Now</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#f2efe9]/[0.05]">
              {formations.slice(0, 4).map((opt) => {
                const selected = opt.formation === inspectedFormation.formation;
                return (
                  <tr
                    key={opt.formation}
                    onClick={() => {
                      setSelectedFormationKey(opt.formation);
                      setCaptainOverrideId(null);
                    }}
                    role="button"
                    tabIndex={0}
                    aria-selected={selected}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        setSelectedFormationKey(opt.formation);
                        setCaptainOverrideId(null);
                      }
                    }}
                    className={cn(
                      'transition-colors cursor-pointer',
                      selected
                        ? 'bg-[#142a20] text-[#f2efe9]'
                        : 'hover:bg-[#141c17] text-[#c2cdc6]',
                    )}
                  >
                    <td className="py-1.5 pr-2 font-mono font-bold">
                      <div className="flex items-center gap-1.5">
                        <span>{opt.formation}</span>
                        {opt.is_recommended && (
                          <span className="rounded-[3px] bg-[#163628] px-1 py-0.5 text-[8.5px] uppercase text-[#3fd697]">
                            Best
                          </span>
                        )}
                      </div>
                    </td>
                    <td className="px-1.5 py-1.5 text-right font-bold">
                      {opt.total_projected_xp.toFixed(2)}
                    </td>
                    <td className="px-1.5 py-1.5 text-right font-extrabold text-[#3fd697]">
                      {opt.effective_expected_xp.toFixed(2)}
                    </td>
                    <td
                      className={cn(
                        'py-1.5 pl-1.5 text-right font-bold',
                        opt.delta_projected_xp_vs_current > 0
                          ? 'text-[#3fd697]'
                          : opt.delta_projected_xp_vs_current < 0
                            ? 'text-[#f39aa4]'
                            : 'text-[#9aa79f]',
                      )}
                    >
                      {formatSigned(opt.delta_projected_xp_vs_current)}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {/* Portal-Mounted Accessible Breakdown Drawer — 0px layout shift */}
      <LineupIntelligenceDrawer
        open={drawerOpen}
        onOpenChange={setDrawerOpen}
        data={data}
        selectedFormation={inspectedFormation}
        selectedCaptainId={activeCaptainId}
        selectedViceCaptainId={activeViceId}
        onSelectFormation={(form) => {
          setSelectedFormationKey(form);
          setCaptainOverrideId(null);
        }}
        onSelectCaptain={(pid) => setCaptainOverrideId(pid)}
        isOfficialSnapshotView={isOfficialSnapshotView}
        isApplying={isApplying}
        applyError={applyError}
        applySuccessMessage={applySuccessMessage}
        onApplyLineup={handleApply}
        onSwitchToEditableDraft={onSwitchToEditableDraft}
      />
    </div>
  );
}
