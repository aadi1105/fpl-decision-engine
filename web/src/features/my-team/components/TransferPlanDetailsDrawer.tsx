import * as DialogPrimitive from '@radix-ui/react-dialog';
import {
  AlertTriangle,
  ArrowRight,
  Check,
  Layers,
  Pause,
  Repeat,
  ShieldCheck,
  Sparkles,
  X,
} from 'lucide-react';
import { cn } from '@/lib/cn';
import type {
  TransferFlexibilityValuation,
  TransferPlanStrategy,
} from '@/types/domain';

function formatSignedXp(value: number | null | undefined): string {
  const num = Number(value ?? 0);
  if (Math.abs(num) < 0.005) return '0.00';
  return `${num > 0 ? '+' : ''}${num.toFixed(2)}`;
}

function fdrPillClass(difficulty: number, isBlank: boolean, isDouble: boolean): string {
  if (isBlank) return 'border-[#f39aa4]/35 bg-[#31171b] text-[#f39aa4]';
  if (isDouble) return 'border-[#29bf80]/45 bg-[#10291f] text-[#3fd697]';
  if (difficulty <= 2) return 'border-[#29bf80]/30 bg-[#10241b] text-[#7ae4b6]';
  if (difficulty >= 4) return 'border-[#f39aa4]/30 bg-[#281619] text-[#f3a6af]';
  return 'border-[#f2efe9]/[0.12] bg-[#161d19] text-[#c2cdc6]';
}

function convictionBadgeClass(conviction: string | null | undefined): string {
  if (conviction === 'CLEAR') {
    return 'border-[#29bf80]/40 bg-[#10281e] text-[#3fd697]';
  }
  if (conviction === 'MODERATE') {
    return 'border-[#dfa946]/40 bg-[#272011] text-[#ebc274]';
  }
  return 'border-[#f2efe9]/20 bg-[#1c231f] text-[#c0cbc4]';
}

export interface TransferPlanDetailsDrawerProps {
  readonly open: boolean;
  readonly onOpenChange: (open: boolean) => void;
  readonly plan: TransferPlanStrategy | null;
  readonly isRecommended: boolean;
  readonly recGw: number;
  readonly horizonRange: string;
  readonly conviction?: string | null;
  readonly convictionLabel?: string | null;
  readonly reasons: readonly string[];
  readonly whyFewerOrRoll?: string | null;
  readonly flexValuation?: TransferFlexibilityValuation | null;
  readonly solverSummary?: string | null;
  readonly isOfficialSnapshotView: boolean;
  readonly isApplyingPlan: boolean;
  readonly applyPlanError?: string | null;
  readonly applyPlanSuccessMessage?: string | null;
  readonly onApplyPlan?: (plan: TransferPlanStrategy) => void;
  readonly onSwitchToEditableDraft?: () => void;
}

export function TransferPlanDetailsDrawer({
  open,
  onOpenChange,
  plan,
  isRecommended,
  recGw,
  horizonRange,
  conviction,
  convictionLabel,
  reasons,
  whyFewerOrRoll,
  flexValuation,
  solverSummary,
  isOfficialSnapshotView,
  isApplyingPlan,
  applyPlanError,
  applyPlanSuccessMessage,
  onApplyPlan,
  onSwitchToEditableDraft,
}: TransferPlanDetailsDrawerProps) {
  if (!plan) return null;

  const isRollPlan = plan.num_transfers === 0;

  return (
    <DialogPrimitive.Root open={open} onOpenChange={onOpenChange}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="fixed inset-0 z-50 bg-[#050806]/75 backdrop-blur-[2px]" />
        <DialogPrimitive.Content
          data-testid="transfer-plan-details-drawer"
          className={cn(
            'fixed inset-y-0 right-0 z-50 flex w-full max-w-[492px] flex-col',
            'border-l border-[#f2efe9]/[0.14] border-l-[#29bf80]/45 bg-[#101512] text-[#f2efe9]',
            'shadow-[-24px_0_64px_rgba(0,0,0,0.75)] focus:outline-none',
          )}
        >
          {/* Sticky Drawer Header */}
          <div className="shrink-0 border-b border-[#f2efe9]/[0.09] bg-[#0c110e] px-5 pt-4 pb-3.5">
            <div className="flex items-start justify-between gap-3">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <DialogPrimitive.Title className="inline-flex items-center gap-1.5 font-display text-[20px] font-bold uppercase tracking-[0.02em] text-[#f2efe9]">
                    {isRollPlan ? (
                      <Pause className="h-4 w-4 text-[#dfa946]" aria-hidden="true" />
                    ) : (
                      <Repeat
                        className={cn(
                          'h-4 w-4',
                          plan.transfer_hit_cost_pts > 0 ? 'text-[#f39aa4]' : 'text-[#3fd697]',
                        )}
                        aria-hidden="true"
                      />
                    )}
                    {plan.strategy_label}
                  </DialogPrimitive.Title>
                </div>

                <DialogPrimitive.Description className="mt-1 flex flex-wrap items-center gap-1.5 font-body text-[12.5px] text-[#9aa79f]">
                  <span>{horizonRange} breakdown</span>
                  {isRecommended && (
                    <span className="inline-flex items-center gap-1 rounded-[4px] border border-[#29bf80]/35 bg-[#0f241b] px-1.5 py-0.5 font-mono text-[10px] font-bold text-[#3fd697]">
                      <Sparkles className="h-2.5 w-2.5" aria-hidden="true" />
                      Recommended
                    </span>
                  )}
                  {isRecommended && convictionLabel && (
                    <span
                      className={cn(
                        'rounded-[4px] border px-1.5 py-0.5 font-mono text-[10px] font-bold',
                        convictionBadgeClass(conviction),
                      )}
                    >
                      {convictionLabel}
                    </span>
                  )}
                </DialogPrimitive.Description>
              </div>

              <DialogPrimitive.Close
                aria-label="Close transfer breakdown"
                className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-[6px] border border-[#f2efe9]/[0.12] bg-[#18201b] text-[#b3beb7] transition-colors hover:border-[#29bf80]/60 hover:text-[#f2efe9] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#29bf80]/70 cursor-pointer"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </DialogPrimitive.Close>
            </div>

            {/* Key Quantitative Summary Strip */}
            <dl className="mt-3 grid grid-cols-4 gap-2 border-t border-[#f2efe9]/[0.08] pt-3">
              <div>
                <dt className="font-body text-[11px] font-medium text-[#8e9b93]">Gross gain</dt>
                <dd className="mt-0.5 font-body text-[14px] font-extrabold text-[#e2e7e3] tabular-nums">
                  {formatSignedXp(plan.gross_xp_gain)} xP
                </dd>
              </div>
              <div>
                <dt className="font-body text-[11px] font-medium text-[#8e9b93]">Hit cost</dt>
                <dd
                  className={cn(
                    'mt-0.5 font-body text-[14px] font-extrabold tabular-nums',
                    plan.transfer_hit_cost_pts > 0 ? 'text-[#f39aa4]' : 'text-[#d2ddd6]',
                  )}
                >
                  {plan.transfer_hit_cost_pts > 0 ? `-${plan.transfer_hit_cost_pts} pts` : '0 pts'}
                </dd>
              </div>
              <div>
                <dt className="font-body text-[11px] font-medium text-[#8e9b93]">Net gain</dt>
                <dd
                  className={cn(
                    'mt-0.5 font-display text-[15.5px] font-bold tabular-nums',
                    plan.net_xp_gain > 0
                      ? 'text-[#3fd697]'
                      : plan.net_xp_gain < 0
                        ? 'text-[#f39aa4]'
                        : 'text-[#f2efe9]',
                  )}
                >
                  {formatSignedXp(plan.net_xp_gain)} xP
                </dd>
              </div>
              <div>
                <dt className="font-body text-[11px] font-medium text-[#8e9b93]">Bank · Next</dt>
                <dd className="mt-0.5 font-body text-[13.5px] font-extrabold text-[#f2efe9] tabular-nums">
                  {plan.resulting_bank_str} · {plan.free_transfers_next_gw} FT
                </dd>
              </div>
            </dl>
          </div>

          {/* Scrollable Explanatory Content (fully accessible, never stretches page layout) */}
          <div className="flex-1 space-y-5 overflow-y-auto px-5 py-4">
            {/* 1. Executive Rationale */}
            {isRecommended && reasons.length > 0 && (
              <section aria-label="Recommendation rationale">
                <h3 className="font-body text-[12px] font-bold tracking-[0.02em] text-[#9fb0a6]">
                  Why this plan
                </h3>
                <ul className="mt-2 space-y-1.5 text-[13px] leading-relaxed text-[#d2ddd6]">
                  {reasons.map((reason, idx) => (
                    <li key={idx} className="flex items-start gap-2">
                      <span className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-[#29bf80]" />
                      <span>{reason}</span>
                    </li>
                  ))}
                </ul>
              </section>
            )}

            {/* 2. Move-by-Move Breakdown & Fixture Runways */}
            {plan.transfers.length > 0 ? (
              <section aria-label="Move-by-move breakdown" className="space-y-3">
                <h3 className="font-body text-[12px] font-bold tracking-[0.02em] text-[#9fb0a6]">
                  Move-by-move breakdown
                </h3>
                <div className="divide-y divide-[#f2efe9]/[0.08] rounded-[8px] border border-[#f2efe9]/[0.08] bg-[#0b100d]">
                  {plan.transfers.map((leg) => (
                    <div
                      key={`drawer-leg-${leg.player_out.id}-${leg.player_in.id}`}
                      className="space-y-2.5 p-3.5"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-1.5 font-body text-[14px] font-bold">
                          <span className="rounded-[3px] bg-[#1a231e] px-1.5 py-0.5 font-mono text-[10px] font-bold text-[#9fb0a6]">
                            {leg.position}
                          </span>
                          <span className="text-[#f39aa4]">{leg.player_out.web_name}</span>
                          <span className="font-mono text-[11.5px] font-medium text-[#8a978f]">
                            {leg.player_out.selling_price_str}
                          </span>
                          <ArrowRight className="h-3.5 w-3.5 text-[#7e8b83]" aria-hidden="true" />
                          <span className="text-[#3fd697]">{leg.player_in.web_name}</span>
                          <span className="font-mono text-[11.5px] font-medium text-[#8a978f]">
                            {leg.player_in.buying_price_str}
                          </span>
                        </div>
                        <span
                          className={cn(
                            'font-mono text-[12px] font-bold tabular-nums',
                            leg.horizon_xp_delta >= 0 ? 'text-[#3fd697]' : 'text-[#ebc274]',
                          )}
                        >
                          {formatSignedXp(leg.horizon_xp_delta)} xP
                        </span>
                      </div>

                      <div className="space-y-1 text-[12.5px] leading-relaxed">
                        <p className="text-[#e7b5bc]">{leg.why_out}</p>
                        <p className="text-[#9ae3c3]">{leg.why_in}</p>
                      </div>

                      {leg.interaction_note && (
                        <div className="flex items-start gap-1.5 rounded-[5px] border border-[#dfa946]/25 bg-[#1d190f] px-2.5 py-2 text-[12px] leading-snug text-[#ebc274]">
                          <Layers
                            className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#dfa946]"
                            aria-hidden="true"
                          />
                          <span>{leg.interaction_note}</span>
                        </div>
                      )}

                      {/* Fixture Runway Comparison (preserving red/green FDR coding) */}
                      {(leg.player_out.fixtures.length > 0 || leg.player_in.fixtures.length > 0) && (
                        <div className="space-y-1.5 border-t border-[#f2efe9]/[0.06] pt-2 text-[11px]">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="w-20 shrink-0 truncate font-mono text-[10.5px] font-bold text-[#f39aa4]">
                              {leg.player_out.web_name}
                            </span>
                            {leg.player_out.fixtures.map((fx) => (
                              <span
                                key={`drawer-out-${leg.player_out.id}-${fx.gw}`}
                                className={cn(
                                  'rounded-[3px] border px-1.5 py-0.5 font-mono text-[10px]',
                                  fdrPillClass(fx.difficulty, fx.is_blank, fx.is_double),
                                )}
                              >
                                {fx.label}
                              </span>
                            ))}
                          </div>
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="w-20 shrink-0 truncate font-mono text-[10.5px] font-bold text-[#3fd697]">
                              {leg.player_in.web_name}
                            </span>
                            {leg.player_in.fixtures.map((fx) => (
                              <span
                                key={`drawer-in-${leg.player_in.id}-${fx.gw}`}
                                className={cn(
                                  'rounded-[3px] border px-1.5 py-0.5 font-mono text-[10px]',
                                  fdrPillClass(fx.difficulty, fx.is_blank, fx.is_double),
                                )}
                              >
                                {fx.label}
                              </span>
                            ))}
                          </div>
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              </section>
            ) : (
              <div className="rounded-[8px] border border-[#f2efe9]/[0.08] bg-[#0b100d] p-3.5 text-[13px] text-[#c2cdc6]">
                Hold all 15 players and carry{' '}
                <strong className="text-[#f2efe9]">{plan.free_transfers_next_gw} FT</strong> into
                GW{recGw + 1}
                {plan.wasted_ft_at_cap ? ' (capped at 5 FT)' : ''}.
              </div>
            )}

            {/* 3. Line-up & Scoring Details */}
            <section
              aria-label="Lineup and flexibility impact"
              className="grid grid-cols-2 gap-3 rounded-[8px] border border-[#f2efe9]/[0.08] bg-[#0b100d] p-3.5 text-[12.5px]"
            >
              <div>
                <div className="text-[11px] font-medium text-[#8a978f]">Optimal captain · XI</div>
                <div className="mt-0.5 font-bold text-[#f2efe9]">
                  {plan.captain?.web_name ?? '—'} · {plan.formation ?? '—'}
                </div>
              </div>
              <div>
                <div className="text-[11px] font-medium text-[#8a978f]">GW{recGw} immediate net</div>
                <div className="mt-0.5 font-bold text-[#f2efe9] tabular-nums">
                  {formatSignedXp(plan.immediate_gw_net_gain)} xP
                </div>
              </div>
              <div>
                <div className="text-[11px] font-medium text-[#8a978f]">FT flexibility delta</div>
                <div className="mt-0.5 font-bold text-[#d2ddd6] tabular-nums">
                  {formatSignedXp(plan.flexibility_delta_vs_roll)} xP
                </div>
              </div>
              <div>
                <div className="text-[11px] font-medium text-[#8a978f]">Decision score vs roll</div>
                <div className="mt-0.5 font-bold text-[#3fd697] tabular-nums">
                  {formatSignedXp(plan.decision_score_vs_roll)} xP
                </div>
              </div>
            </section>

            {/* 4. Why Roll / Fewer Transfers */}
            {whyFewerOrRoll && (
              <section
                aria-label="Alternative trade-off"
                className="rounded-[8px] border border-[#dfa946]/22 bg-[#16150f] p-3.5"
              >
                <h3 className="font-body text-[12px] font-bold text-[#ebc274]">
                  Why roll or use fewer transfers?
                </h3>
                <p className="mt-1 text-[12.5px] leading-relaxed text-[#c6d0ca]">
                  {whyFewerOrRoll}
                </p>
              </section>
            )}

            {/* 5. Model Assumptions & Solver Telemetry */}
            {(flexValuation?.assumptions || solverSummary) && (
              <section
                aria-label="Model assumptions"
                className="space-y-1.5 border-t border-[#f2efe9]/[0.08] pt-3.5 text-[11.5px] leading-relaxed text-[#8c9991]"
              >
                {flexValuation?.assumptions && (
                  <p>
                    <span className="font-semibold text-[#adb9b1]">FT flexibility basis: </span>
                    {flexValuation.assumptions}
                  </p>
                )}
                {solverSummary && <p className="font-mono text-[10.5px] text-[#78857d]">{solverSummary}</p>}
              </section>
            )}
          </div>

          {/* Sticky Drawer Footer */}
          <div className="shrink-0 border-t border-[#f2efe9]/[0.09] bg-[#0c110e] px-5 py-3.5">
            {applyPlanError && (
              <p
                role="alert"
                className="mb-2 flex items-start gap-1.5 text-[12px] font-semibold text-[#f39aa4]"
              >
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>{applyPlanError}</span>
              </p>
            )}

            {applyPlanSuccessMessage && !applyPlanError && (
              <p className="mb-2 text-[12px] font-semibold text-[#3fd697]">
                {applyPlanSuccessMessage}
              </p>
            )}

            <div className="flex items-center gap-2.5">
              {isRollPlan ? (
                <div className="flex flex-1 items-center gap-1.5 text-[12.5px] text-[#9aa79f]">
                  <ShieldCheck className="h-4 w-4 text-[#dfa946]" aria-hidden="true" />
                  <span>Holding squad — no draft transfers needed.</span>
                </div>
              ) : isOfficialSnapshotView ? (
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
                  disabled={isApplyingPlan || !onApplyPlan}
                  onClick={() => onApplyPlan?.(plan)}
                  className="flex flex-1 items-center justify-center gap-1.5 rounded-[6px] border border-[#29bf80]/50 bg-[#143527] px-3.5 py-2 font-body text-[13px] font-bold text-[#e9fff5] transition-colors hover:bg-[#1a4634] disabled:opacity-50 cursor-pointer"
                >
                  <Check className="h-4 w-4 text-[#3fd697]" aria-hidden="true" />
                  <span>
                    {isApplyingPlan
                      ? 'Applying to Draft…'
                      : `Apply ${plan.num_transfers} Transfer${plan.num_transfers > 1 ? 's' : ''} to Editable Draft`}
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
