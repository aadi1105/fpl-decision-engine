import * as DialogPrimitive from '@radix-ui/react-dialog';
import {
  AlertTriangle,
  ArrowRight,
  Check,
  Crown,
  Shield,
  Sparkles,
  X,
} from 'lucide-react';
import { cn } from '@/lib/cn';
import type {
  LineupCaptainCard,
  LineupFormationOption,
  LineupIntelligenceResponse,
} from '@/types/domain';

function formatSigned(val: number | null | undefined): string {
  const num = Number(val ?? 0);
  if (Math.abs(num) < 0.005) return '0.00';
  return `${num > 0 ? '+' : ''}${num.toFixed(2)}`;
}

function pct(val: number | null | undefined): string {
  return `${Math.round(Number(val ?? 0) * 100)}%`;
}

function riskBadgeClass(risk: string | null | undefined): string {
  if (risk === 'Low') return 'border-[#29bf80]/35 bg-[#0f241b] text-[#3fd697]';
  if (risk === 'Moderate') return 'border-[#dfa946]/35 bg-[#251f11] text-[#ebc274]';
  return 'border-[#f39aa4]/35 bg-[#2a1518] text-[#f39aa4]';
}

export interface LineupIntelligenceDrawerProps {
  readonly open: boolean;
  readonly onOpenChange: (open: boolean) => void;
  readonly data: LineupIntelligenceResponse;
  readonly selectedFormation: LineupFormationOption;
  readonly selectedCaptainId: number;
  readonly selectedViceCaptainId: number;
  readonly onSelectFormation: (formation: string) => void;
  readonly onSelectCaptain: (playerId: number) => void;
  readonly isOfficialSnapshotView: boolean;
  readonly isApplying: boolean;
  readonly applyError?: string | null;
  readonly applySuccessMessage?: string | null;
  readonly onApplyLineup?: () => void;
  readonly onSwitchToEditableDraft?: () => void;
}

export function LineupIntelligenceDrawer({
  open,
  onOpenChange,
  data,
  selectedFormation,
  selectedCaptainId,
  selectedViceCaptainId,
  onSelectFormation,
  onSelectCaptain,
  isOfficialSnapshotView,
  isApplying,
  applyError,
  applySuccessMessage,
  onApplyLineup,
  onSwitchToEditableDraft,
}: LineupIntelligenceDrawerProps) {
  const recLineup = data.recommended_lineup;
  const captaincy = recLineup?.captaincy;
  const lineupChanges = recLineup?.lineup_changes ?? [];
  const isRecommendedFormation = selectedFormation.formation === recLineup?.formation;
  const gw = data.target_gameweek ?? 0;

  // Build captain comparison rows (Recommended + Alternatives)
  const captainCards: LineupCaptainCard[] = [];
  if (captaincy) {
    captainCards.push(captaincy.recommended_captain);
    for (const alt of captaincy.alternatives) {
      if (!captainCards.some((c) => c.player_id === alt.player_id)) {
        captainCards.push(alt);
      }
    }
  }

  return (
    <DialogPrimitive.Root open={open} onOpenChange={onOpenChange}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="fixed inset-0 z-50 bg-[#050806]/75 backdrop-blur-[2px]" />
        <DialogPrimitive.Content
          data-testid="lineup-intelligence-drawer"
          className={cn(
            'fixed inset-y-0 right-0 z-50 flex w-full max-w-[520px] flex-col',
            'border-l border-[#f2efe9]/[0.14] border-l-[#29bf80]/45 bg-[#101512] text-[#f2efe9]',
            'shadow-[-24px_0_64px_rgba(0,0,0,0.75)] focus:outline-none',
          )}
        >
          {/* Sticky Header */}
          <div className="shrink-0 border-b border-[#f2efe9]/[0.09] bg-[#0c110e] px-5 pt-4 pb-3.5">
            <div className="flex items-start justify-between gap-3">
              <div className="min-w-0">
                <DialogPrimitive.Title className="inline-flex items-center gap-2 font-display text-[20px] font-bold uppercase tracking-[0.02em] text-[#f2efe9]">
                  <span>{selectedFormation.formation} Playing XI</span>
                  {isRecommendedFormation && (
                    <span className="inline-flex items-center gap-1 rounded-[4px] border border-[#29bf80]/35 bg-[#0f241b] px-1.5 py-0.5 font-mono text-[10px] font-bold text-[#3fd697]">
                      <Sparkles className="h-2.5 w-2.5" aria-hidden="true" />
                      Best
                    </span>
                  )}
                </DialogPrimitive.Title>
                <DialogPrimitive.Description className="mt-1 font-body text-[12.5px] text-[#9aa79f]">
                  GW{gw} Starting XI, Captaincy, Bench Order &amp; Risk Breakdown
                </DialogPrimitive.Description>
              </div>

              <DialogPrimitive.Close
                aria-label="Close lineup breakdown"
                className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-[6px] border border-[#f2efe9]/[0.12] bg-[#18201b] text-[#b3beb7] transition-colors hover:border-[#29bf80]/60 hover:text-[#f2efe9] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#29bf80]/70 cursor-pointer"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </DialogPrimitive.Close>
            </div>

            <dl className="mt-3 grid grid-cols-4 gap-2 border-t border-[#f2efe9]/[0.08] pt-3 tabular-nums">
              <div>
                <dt className="font-body text-[11px] font-medium text-[#8e9b93]">XI + Cap</dt>
                <dd className="mt-0.5 font-display text-[15.5px] font-bold text-[#f2efe9]">
                  {selectedFormation.total_projected_xp.toFixed(2)}
                </dd>
              </div>
              <div>
                <dt className="font-body text-[11px] font-medium text-[#8e9b93]">Auto-sub EV</dt>
                <dd className="mt-0.5 font-body text-[14px] font-extrabold text-[#d2ddd6]">
                  +{selectedFormation.auto_sub_ev.toFixed(2)}
                </dd>
              </div>
              <div>
                <dt className="font-body text-[11px] font-medium text-[#8e9b93]">Effective xP</dt>
                <dd className="mt-0.5 font-display text-[15.5px] font-bold text-[#3fd697]">
                  {selectedFormation.effective_expected_xp.toFixed(2)}
                </dd>
              </div>
              <div>
                <dt className="font-body text-[11px] font-medium text-[#8e9b93]">vs Current</dt>
                <dd
                  className={cn(
                    'mt-0.5 font-body text-[14px] font-extrabold',
                    selectedFormation.delta_projected_xp_vs_current > 0
                      ? 'text-[#3fd697]'
                      : selectedFormation.delta_projected_xp_vs_current < 0
                        ? 'text-[#f39aa4]'
                        : 'text-[#b3beb7]',
                  )}
                >
                  {formatSigned(selectedFormation.delta_projected_xp_vs_current)} xP
                </dd>
              </div>
            </dl>
          </div>

          {/* Scrollable Body */}
          <div className="flex-1 space-y-5 overflow-y-auto px-5 py-4">
            {/* 1. Lineup Changes Rationale */}
            {isRecommendedFormation && lineupChanges.length > 0 && (
              <section aria-label="Lineup changes">
                <h3 className="font-body text-[12px] font-bold text-[#9fb0a6]">
                  Recommended XI changes
                </h3>
                <div className="mt-2 divide-y divide-[#f2efe9]/[0.07] rounded-[8px] border border-[#f2efe9]/[0.08] bg-[#0b100d]">
                  {lineupChanges.map((ch) => (
                    <div key={`${ch.player_out_id}-${ch.player_in_id}`} className="p-3 space-y-1">
                      <div className="flex items-center justify-between gap-2 text-[13px] font-bold">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="text-[#f39aa4]">Bench {ch.player_out_name}</span>
                          <ArrowRight className="h-3.5 w-3.5 text-[#7e8b83]" aria-hidden="true" />
                          <span className="text-[#3fd697]">Start {ch.player_in_name}</span>
                        </div>
                        <span className="font-mono text-[11.5px] text-[#3fd697] tabular-nums">
                          {formatSigned(ch.xp_delta)} xP
                        </span>
                      </div>
                      <p className="text-[12px] leading-relaxed text-[#b8c4bc]">{ch.reason}</p>
                    </div>
                  ))}
                </div>
              </section>
            )}

            {/* 2. Captain & Vice-Captain Risk Comparison */}
            {captaincy && (
              <section aria-label="Captaincy analysis" className="space-y-2.5">
                <div className="flex items-center justify-between">
                  <h3 className="font-body text-[12px] font-bold text-[#9fb0a6]">
                    Captaincy &amp; risk profiles
                  </h3>
                  <span className="font-mono text-[10.5px] text-[#ebc274]">
                    {captaincy.conviction_label} (+{captaincy.margin_over_runner_up.toFixed(2)} xP)
                  </span>
                </div>

                <div className="divide-y divide-[#f2efe9]/[0.07] rounded-[8px] border border-[#f2efe9]/[0.08] bg-[#0b100d]">
                  {captainCards.map((card) => {
                    const isPicked = card.player_id === selectedCaptainId;
                    const inSelectedXi = selectedFormation.starter_ids.includes(card.player_id);
                    return (
                      <div
                        key={card.player_id}
                        className={cn(
                          'p-3 transition-colors',
                          isPicked && 'bg-[#12241b]/80',
                        )}
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex items-center gap-1.5">
                            <Crown
                              className={cn(
                                'h-3.5 w-3.5',
                                isPicked ? 'text-[#dfa946]' : 'text-[#6e7b73]',
                              )}
                              aria-hidden="true"
                            />
                            <span className="font-body text-[13.5px] font-bold text-[#f2efe9]">
                              {card.web_name}
                            </span>
                            <span className="font-mono text-[10.5px] text-[#8a978f]">
                              {card.fixture_display}
                            </span>
                            <span className="rounded-[3px] border border-[#f2efe9]/[0.1] bg-[#161e19] px-1.5 py-0.5 font-mono text-[9.5px] font-bold text-[#d2ddd6]">
                              {card.role_tag}
                            </span>
                          </div>

                          <div className="flex items-center gap-2">
                            <span className="font-display text-[14.5px] font-bold text-[#3fd697] tabular-nums">
                              {card.gw_xp.toFixed(2)} xP
                            </span>
                            {inSelectedXi && !isPicked && (
                              <button
                                type="button"
                                onClick={() => onSelectCaptain(card.player_id)}
                                className="rounded-[4px] border border-[#29bf80]/40 bg-[#122a20] px-2 py-0.5 font-body text-[11px] font-bold text-[#3fd697] hover:bg-[#193b2d] cursor-pointer"
                              >
                                Pick C
                              </button>
                            )}
                            {isPicked && (
                              <span className="rounded-[4px] bg-[#241e11] px-1.5 py-0.5 font-mono text-[10px] font-bold text-[#ebc274]">
                                Selected C
                              </span>
                            )}
                          </div>
                        </div>

                        <div className="mt-1.5 flex flex-wrap items-center gap-2 text-[11px] text-[#9aa79f] tabular-nums">
                          <span
                            className={cn(
                              'rounded-[3px] border px-1.5 py-0.5 font-mono text-[9.5px] font-bold',
                              riskBadgeClass(card.minutes_risk),
                            )}
                          >
                            {card.minutes_risk} risk
                          </span>
                          <span>Start {pct(card.p_start)}</span>
                          <span>· {card.gw_xmins.toFixed(0)} xMins</span>
                          <span>
                            · Floor {card.floor_xp.toFixed(1)} / Up {card.upside_xp.toFixed(1)}
                          </span>
                          <span>· Return {pct(card.p_attacking_return)}</span>
                        </div>

                        <p className="mt-1.5 text-[12px] leading-relaxed text-[#b8c4bc]">
                          {card.rationale}
                        </p>
                      </div>
                    );
                  })}
                </div>

                {/* Vice-Captain Insurance Box */}
                <div className="rounded-[8px] border border-[#f2efe9]/[0.08] bg-[#0b100d] p-3">
                  <div className="flex items-center justify-between gap-2 text-[12.5px]">
                    <span className="inline-flex items-center gap-1.5 font-bold text-[#e2e7e3]">
                      <Shield className="h-3.5 w-3.5 text-[#3fd697]" aria-hidden="true" />
                      Vice-Captain:{' '}
                      <span className="text-[#3fd697]">
                        {captaincy.recommended_vice_captain.web_name}
                      </span>
                    </span>
                    <span className="font-mono text-[11.5px] font-bold text-[#d2ddd6] tabular-nums">
                      {captaincy.recommended_vice_captain.gw_xp.toFixed(2)} xP ·{' '}
                      {pct(captaincy.recommended_vice_captain.p_start)} start
                    </span>
                  </div>
                  <p className="mt-1 text-[12px] leading-relaxed text-[#a8b5ad]">
                    {captaincy.recommended_vice_captain.rationale}
                  </p>
                </div>
              </section>
            )}

            {/* 3. Bench Order & FPL Auto-Sub Rules */}
            <section aria-label="Bench order breakdown" className="space-y-2">
              <div className="flex items-center justify-between">
                <h3 className="font-body text-[12px] font-bold text-[#9fb0a6]">
                  Optimal bench order (FPL auto-sub rules)
                </h3>
                <span className="font-mono text-[10.5px] text-[#8e9b93] tabular-nums">
                  Auto-sub EV +{selectedFormation.bench_order.total_auto_sub_ev.toFixed(2)} xP
                </span>
              </div>
              <div className="divide-y divide-[#f2efe9]/[0.07] rounded-[8px] border border-[#f2efe9]/[0.08] bg-[#0b100d]">
                {selectedFormation.bench_order.slots.map((slot) => (
                  <div key={slot.player_id} className="p-2.5 space-y-1">
                    <div className="flex items-center justify-between gap-2 text-[12.5px]">
                      <div className="flex items-center gap-2">
                        <span className="w-11 rounded-[3px] bg-[#19211d] py-0.5 text-center font-mono text-[10px] font-bold text-[#d2ddd6]">
                          {slot.slot_label}
                        </span>
                        <span className="font-bold text-[#f2efe9]">{slot.web_name}</span>
                        <span className="font-mono text-[10.5px] text-[#8a978f]">
                          {slot.position} · {slot.fixture_display}
                        </span>
                      </div>
                      <span className="font-mono text-[11.5px] font-bold text-[#3fd697] tabular-nums">
                        {slot.gw_xp.toFixed(2)} xP
                      </span>
                    </div>
                    <p className="pl-[52px] text-[11.5px] leading-snug text-[#a6b3ab]">
                      {slot.reason}
                    </p>
                  </div>
                ))}
              </div>
            </section>

            {/* 4. All Legal Formations Comparison */}
            <section aria-label="All legal formations" className="space-y-2">
              <h3 className="font-body text-[12px] font-bold text-[#9fb0a6]">
                All legal formations ({data.formation_options.length})
              </h3>
              <div className="overflow-x-auto rounded-[8px] border border-[#f2efe9]/[0.08] bg-[#0b100d]">
                <table className="w-full border-collapse text-[12px] tabular-nums">
                  <thead>
                    <tr className="border-b border-[#f2efe9]/[0.08] text-left text-[10.5px] font-semibold text-[#86948c]">
                      <th className="px-3 py-1.5">Formation</th>
                      <th className="px-2 py-1.5 text-right">XI + Cap</th>
                      <th className="px-2 py-1.5 text-right">Auto-Sub</th>
                      <th className="px-2 py-1.5 text-right">Eff. xP</th>
                      <th className="px-3 py-1.5 text-right">vs Now</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#f2efe9]/[0.05]">
                    {data.formation_options.map((opt) => {
                      const active = opt.formation === selectedFormation.formation;
                      return (
                        <tr
                          key={opt.formation}
                          onClick={() => onSelectFormation(opt.formation)}
                          role="button"
                          tabIndex={0}
                          onKeyDown={(e) => {
                            if (e.key === 'Enter' || e.key === ' ') {
                              e.preventDefault();
                              onSelectFormation(opt.formation);
                            }
                          }}
                          className={cn(
                            'cursor-pointer transition-colors',
                            active
                              ? 'bg-[#142a20] text-[#f2efe9]'
                              : 'hover:bg-[#141c17] text-[#c2cdc6]',
                          )}
                        >
                          <td className="px-3 py-1.5 font-mono font-bold">
                            {opt.formation}
                            {opt.is_recommended && (
                              <span className="ml-1.5 rounded-[3px] bg-[#163628] px-1 py-0.5 text-[8.5px] uppercase text-[#3fd697]">
                                Best
                              </span>
                            )}
                          </td>
                          <td className="px-2 py-1.5 text-right font-bold">
                            {opt.total_projected_xp.toFixed(2)}
                          </td>
                          <td className="px-2 py-1.5 text-right text-[#9aa79f]">
                            +{opt.auto_sub_ev.toFixed(2)}
                          </td>
                          <td className="px-2 py-1.5 text-right font-extrabold text-[#3fd697]">
                            {opt.effective_expected_xp.toFixed(2)}
                          </td>
                          <td
                            className={cn(
                              'px-3 py-1.5 text-right font-bold',
                              opt.delta_effective_xp_vs_current > 0
                                ? 'text-[#3fd697]'
                                : opt.delta_effective_xp_vs_current < 0
                                  ? 'text-[#f39aa4]'
                                  : 'text-[#9aa79f]',
                            )}
                          >
                            {formatSigned(opt.delta_effective_xp_vs_current)}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </section>

            {/* 5. Squad Risk & Minutes Uncertainty Table */}
            {data.squad_risk_profiles.length > 0 && (
              <section aria-label="Squad minutes and risk profile" className="space-y-2">
                <h3 className="font-body text-[12px] font-bold text-[#9fb0a6]">
                  Squad minutes &amp; uncertainty profile
                </h3>
                <div className="overflow-x-auto rounded-[8px] border border-[#f2efe9]/[0.08] bg-[#0b100d]">
                  <table className="w-full border-collapse text-[11.5px] tabular-nums">
                    <thead>
                      <tr className="border-b border-[#f2efe9]/[0.08] text-left text-[10px] font-semibold text-[#86948c]">
                        <th className="px-2.5 py-1.5">Player</th>
                        <th className="px-1.5 py-1.5 text-right">xP</th>
                        <th className="px-1.5 py-1.5 text-right">Start</th>
                        <th className="px-1.5 py-1.5 text-right">0m</th>
                        <th className="px-1.5 py-1.5 text-right">Flr/Up</th>
                        <th className="px-2.5 py-1.5 text-right">Risk</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#f2efe9]/[0.05]">
                      {data.squad_risk_profiles.map((p) => {
                        const isStarter = selectedFormation.starter_ids.includes(p.id);
                        return (
                          <tr key={p.id} className={isStarter ? 'text-[#e2e7e3]' : 'text-[#8e9b93]'}>
                            <td className="px-2.5 py-1.5 font-bold">
                              <span>{p.web_name}</span>
                              {p.id === selectedCaptainId && (
                                <span className="ml-1 font-mono text-[9.5px] text-[#ebc274]">(C)</span>
                              )}
                              {p.id === selectedViceCaptainId && (
                                <span className="ml-1 font-mono text-[9.5px] text-[#3fd697]">(V)</span>
                              )}
                              {!isStarter && (
                                <span className="ml-1 font-mono text-[9px] text-[#78857d]">BN</span>
                              )}
                            </td>
                            <td className="px-1.5 py-1.5 text-right font-bold">
                              {p.gw_xp.toFixed(2)}
                            </td>
                            <td className="px-1.5 py-1.5 text-right">{pct(p.p_start)}</td>
                            <td className="px-1.5 py-1.5 text-right">{pct(p.p_zero)}</td>
                            <td className="px-1.5 py-1.5 text-right">
                              {p.floor_xp.toFixed(1)}/{p.upside_xp.toFixed(1)}
                            </td>
                            <td className="px-2.5 py-1.5 text-right">
                              <span
                                className={cn(
                                  'rounded-[3px] border px-1 py-0.5 font-mono text-[9px] font-bold',
                                  riskBadgeClass(p.minutes_risk),
                                )}
                              >
                                {p.minutes_risk}
                              </span>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </section>
            )}

            {/* Honest Uncertainty Disclosure */}
            {data.uncertainty_disclosure && (
              <p className="border-t border-[#f2efe9]/[0.08] pt-3 text-[11px] leading-relaxed text-[#88958d]">
                <span className="font-semibold text-[#adb9b1]">Uncertainty basis: </span>
                {data.uncertainty_disclosure}
              </p>
            )}
          </div>

          {/* Sticky Drawer Footer */}
          <div className="shrink-0 border-t border-[#f2efe9]/[0.09] bg-[#0c110e] px-5 py-3.5">
            {applyError && (
              <p
                role="alert"
                className="mb-2 flex items-start gap-1.5 text-[12px] font-semibold text-[#f39aa4]"
              >
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>{applyError}</span>
              </p>
            )}
            {applySuccessMessage && !applyError && (
              <p className="mb-2 text-[12px] font-semibold text-[#3fd697]">
                {applySuccessMessage}
              </p>
            )}

            <div className="flex items-center gap-2.5">
              {isOfficialSnapshotView ? (
                <button
                  type="button"
                  onClick={() => {
                    onOpenChange(false);
                    onSwitchToEditableDraft?.();
                  }}
                  className="flex flex-1 items-center justify-center gap-1.5 rounded-[6px] border border-[#dfa946]/40 bg-[#251f11] px-3.5 py-2 font-body text-[13px] font-bold text-[#ebc274] transition-colors hover:bg-[#312915] cursor-pointer"
                >
                  <span>Switch to Editable Draft to Apply</span>
                  <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              ) : (
                <button
                  type="button"
                  disabled={isApplying || !onApplyLineup}
                  onClick={() => onApplyLineup?.()}
                  className="flex flex-1 items-center justify-center gap-1.5 rounded-[6px] border border-[#29bf80]/50 bg-[#143527] px-3.5 py-2 font-body text-[13px] font-bold text-[#e9fff5] transition-colors hover:bg-[#1a4634] disabled:opacity-50 cursor-pointer"
                >
                  <Check className="h-4 w-4 text-[#3fd697]" aria-hidden="true" />
                  <span>
                    {isApplying
                      ? 'Applying to Draft…'
                      : `Apply ${selectedFormation.formation} XI, Cap & Bench`}
                  </span>
                </button>
              )}

              <DialogPrimitive.Close className="rounded-[6px] border border-[#f2efe9]/[0.14] bg-[#18201b] px-3.5 py-2 font-body text-[13px] font-bold text-[#d2ddd6] transition-colors hover:border-[#f2efe9]/28 hover:text-[#f2efe9] cursor-pointer">
                Close
              </DialogPrimitive.Close>
            </div>
          </div>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}
