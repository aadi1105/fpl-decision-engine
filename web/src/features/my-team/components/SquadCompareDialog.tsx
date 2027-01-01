import { ArrowRight, BarChart3, Sparkles, Zap } from 'lucide-react';
import { Button } from '@/components/ui/Button';
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/Dialog';
import { ErrorState, LoadingState } from '@/components/ui/StateFeedback';
import type { SquadCompareResponse } from '@/types/domain';
import type { DemoModeContext, GameweekBounds } from '../utils/myTeamSelectors';

export interface SquadCompareDialogProps {
  readonly open: boolean;
  readonly onOpenChange: (open: boolean) => void;
  readonly data?: SquadCompareResponse | null;
  readonly isLoading: boolean;
  readonly isError: boolean;
  readonly errorMessage?: string;
  readonly onRetry: () => void;
  readonly demo: DemoModeContext;
  readonly bounds: GameweekBounds;
}

export function SquadCompareDialog({
  open,
  onOpenChange,
  data,
  isLoading,
  isError,
  errorMessage,
  onRetry,
  demo,
  bounds,
}: SquadCompareDialogProps) {
  const comp = data?.comparison;
  const baseName = demo.isPublicSnapshotDemo
    ? 'Demo Reference Squad'
    : demo.isSyntheticDemo
      ? 'Demo Baseline Squad'
      : 'Actual FPL Squad';

  const actualXp = Number(
    comp?.actual_fpl_squad_starting_xp ?? comp?.my_squad_starting_xp ?? 0,
  );
  const draftXp = Number(
    comp?.editable_draft_starting_xp ?? comp?.my_squad_starting_xp ?? 0,
  );
  const optXp = Number(
    comp?.optimal_squad_total_xi_xp ?? comp?.optimal_squad_starting_xp ?? 0,
  );
  const diff = Number(comp?.xp_gain_with_captain_vs_draft ?? optXp - draftXp);
  const draftDelta = Number(comp?.draft_vs_actual_xp_delta ?? 0);
  const rec = comp?.recommended_transfer ?? comp?.actionable_1ft_recommendation;
  const outList = (comp?.transfers_out ?? []).map((p) => p.web_name).join(', ') || 'None';
  const inList = (comp?.transfers_in ?? []).map((p) => p.web_name).join(', ') || 'None';

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="w-[min(94vw,760px)]">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <BarChart3 className="h-5 w-5 text-[#3fd697]" aria-hidden="true" />
            <span>3-Squad Separation &amp; Comparison (GW{bounds.actionableGw} Projections)</span>
          </DialogTitle>
          <DialogDescription>
            Side-by-side comparison of your <strong className="text-[#f2efe9]">{baseName}</strong>{' '}
            (read-only baseline), <strong className="text-[#f2efe9]">Editable Draft Squad</strong>{' '}
            (local planning sandbox), and{' '}
            <strong className="text-[#f2efe9]">Theoretical Optimal Squad</strong> (unconstrained
            MILP Free-Hit ceiling).
          </DialogDescription>
        </DialogHeader>

        <div className="mt-4">
          {isLoading ? (
            <LoadingState
              label="Running 3-squad MILP comparison…"
              detail="Solving unconstrained optimal ceiling against your baseline and editable draft."
            />
          ) : isError || !comp ? (
            <ErrorState
              title="Comparison unavailable"
              message={errorMessage ?? 'Could not compute 3-squad comparison.'}
              onRetry={onRetry}
            />
          ) : (
            <div className="space-y-4">
              {/* 3-Column Comparison Cards */}
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <div className="rounded-[8px] border border-[#29bf80]/35 bg-[#10221a] p-3.5 text-center">
                  <div className="font-mono text-[9.5px] font-bold uppercase tracking-[0.08em] text-[#3fd697]">
                    1. {baseName} (GW{bounds.confirmedGw})
                  </div>
                  <div className="mt-1.5 font-display text-[28px] font-bold leading-none text-[#f2efe9] tabular-nums">
                    {actualXp.toFixed(2)}
                  </div>
                  <div className="mt-1.5 text-[12px] text-[#9aa79f]">
                    Baseline XI xP (incl. Cap)
                  </div>
                </div>

                <div className="rounded-[8px] border border-[#dfa946]/40 bg-[#191710] p-3.5 text-center">
                  <div className="font-mono text-[9.5px] font-bold uppercase tracking-[0.08em] text-[#ebc274]">
                    2. Editable Draft (GW{bounds.actionableGw})
                  </div>
                  <div className="mt-1.5 font-display text-[28px] font-bold leading-none text-[#f2efe9] tabular-nums">
                    {draftXp.toFixed(2)}
                  </div>
                  <div
                    className={
                      comp.editable_draft_is_modified
                        ? 'mt-1.5 text-[12px] font-bold text-[#ebc274]'
                        : 'mt-1.5 text-[12px] text-[#9aa79f]'
                    }
                  >
                    {comp.editable_draft_is_modified
                      ? `Modified (${draftDelta >= 0 ? '+' : ''}${draftDelta.toFixed(2)} xP vs baseline)`
                      : `Identical to ${baseName}`}
                  </div>
                </div>

                <div className="fpl-chamfer border border-[#29bf80]/45 bg-[#122a1f] p-3.5 text-center">
                  <div className="font-mono text-[9.5px] font-bold uppercase tracking-[0.08em] text-[#3fd697]">
                    3. Theoretical Optimal (GW{bounds.actionableGw})
                  </div>
                  <div className="mt-1.5 font-display text-[28px] font-bold leading-none text-[#3fd697] tabular-nums">
                    {optXp.toFixed(2)}
                  </div>
                  <div className="mt-1.5 text-[12px] text-[#b3beb7]">
                    Unconstrained Total xP (incl. Cap)
                  </div>
                </div>
              </div>

              <div className="fpl-display-metric rounded-[8px] border border-[#f2efe9]/[0.12] bg-[#0e1310] py-2.5 text-center text-[15px] font-bold text-[#3fd697]">
                {diff >= 0 ? '+' : ''}
                {diff.toFixed(2)} xP Theoretical Free-Hit Ceiling vs Editable Draft
              </div>

              {/* Overlap Breakdown */}
              <div className="rounded-[8px] border border-[#f2efe9]/[0.1] bg-[#0e1310] p-3.5 text-[13.5px] space-y-2">
                <div className="inline-flex items-center gap-1.5 font-mono text-[10px] font-bold uppercase tracking-[0.08em] text-[#b3beb7]">
                  <Sparkles className="h-3.5 w-3.5 text-[#dfa946]" aria-hidden="true" />
                  <span>
                    Theoretical Optimal vs Your Squad ({comp.transfers_required_count ?? 0}{' '}
                    Transfers Apart)
                  </span>
                </div>
                <p className="text-[#d0dbd4]">
                  <strong className="text-[#f39aa4]">In Your Squad, Not Optimal:</strong> {outList}
                </p>
                <p className="text-[#d0dbd4]">
                  <strong className="text-[#3fd697]">In Optimal 15, Not Yours:</strong> {inList}
                </p>
              </div>

              {/* Best Single Legal Transfer */}
              {rec && (
                <div className="rounded-[8px] border border-[#29bf80]/35 border-l-[3px] border-l-[#29bf80] bg-[#10221a] p-3.5 text-[12.5px]">
                  <div className="mb-2 inline-flex items-center gap-1.5 font-mono text-[10px] font-bold uppercase tracking-[0.08em] text-[#3fd697]">
                    <Zap className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>Best Single Legal Transfer (1 FT Within Bank)</span>
                  </div>
                  <div className="flex flex-wrap items-center justify-between gap-2 rounded-[6px] bg-[#090c0a]/70 px-3.5 py-2.5">
                    <div>
                      <span className="font-bold text-[#f39aa4]">SELL:</span>{' '}
                      <strong className="text-[#f2efe9]">{rec.sell.web_name}</strong>{' '}
                      <span className="text-[#9aa79f]">
                        ({rec.sell.now_cost_str ?? rec.sell.price_str ?? ''})
                      </span>
                    </div>
                    <ArrowRight className="h-4 w-4 text-[#dfa946]" aria-hidden="true" />
                    <div>
                      <span className="font-bold text-[#3fd697]">BUY:</span>{' '}
                      <strong className="text-[#f2efe9]">{rec.buy.web_name}</strong>{' '}
                      <span className="text-[#9aa79f]">
                        ({rec.buy.now_cost_str ?? rec.buy.price_str ?? ''})
                      </span>
                    </div>
                  </div>
                  <div className="mt-2 flex items-center justify-between text-[#d0dbd4] tabular-nums">
                    <span>
                      Bank After: <strong className="text-[#f2efe9]">{rec.bank_after_str ?? '—'}</strong>
                    </span>
                    <span className="font-extrabold text-[#3fd697]">
                      GW{bounds.actionableGw} xP Gain: +{rec.gw_xp_gain.toFixed(2)} pts
                    </span>
                  </div>
                </div>
              )}
            </div>
          )}
        </div>

        <DialogFooter>
          <DialogClose asChild>
            <Button variant="secondary" size="sm">
              Close
            </Button>
          </DialogClose>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
