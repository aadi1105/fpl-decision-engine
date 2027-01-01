import { AlertTriangle, Lock, RotateCcw } from 'lucide-react';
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
import type { UserSquadResponse } from '@/types/domain';
import type { DemoModeContext, GameweekBounds } from '../utils/myTeamSelectors';

export interface ResetDraftDialogProps {
  readonly open: boolean;
  readonly onOpenChange: (open: boolean) => void;
  readonly draftSquad?: UserSquadResponse | null;
  readonly officialSquad?: UserSquadResponse | null;
  readonly demo: DemoModeContext;
  readonly bounds: GameweekBounds;
  readonly isPending: boolean;
  readonly errorMessage?: string | null;
  readonly onConfirmReset: () => void;
}

export function ResetDraftDialog({
  open,
  onOpenChange,
  draftSquad,
  officialSquad,
  demo,
  bounds,
  isPending,
  errorMessage,
  onConfirmReset,
}: ResetDraftDialogProps) {
  const targetLabel = demo.isPublicSnapshotDemo
    ? 'Decision XI Demo Reference'
    : `GW${officialSquad?.confirmed_gw ?? bounds.confirmedGw} Official Confirmed Squad`;

  const summary = draftSquad?.draft_change_summary;
  const changes = draftSquad?.draft_changes;
  const transfersIn = summary?.transfers_in ?? changes?.transfers_in ?? [];
  const transfersOut = summary?.transfers_out ?? changes?.transfers_out ?? [];
  const transfersMade = Number(
    summary?.transfers_made_count ?? draftSquad?.draft_transfers_made_count ?? transfersIn.length,
  );
  const hitPts = Number(summary?.draft_hit_pts ?? draftSquad?.draft_transfer_hit_pts ?? 0);
  const totalChanges = Number(summary?.total_changes_count ?? 0);
  const isStaleVsOfficial = Boolean(draftSquad?.draft_based_on_older_official);

  const bullets: string[] = [];
  if (transfersMade > 0 || transfersIn.length > 0 || transfersOut.length > 0) {
    const countTxt =
      transfersMade > 0
        ? `${transfersMade} local transfer${transfersMade === 1 ? '' : 's'}`
        : `${transfersIn.length} squad swap${transfersIn.length === 1 ? '' : 's'}`;
    const namesTxt =
      transfersIn.length > 0 || transfersOut.length > 0
        ? ` (IN: ${transfersIn.join(', ') || 'None'} · OUT: ${transfersOut.join(', ') || 'None'})`
        : '';
    bullets.push(`${countTxt}${namesTxt}`);
  }
  if (hitPts > 0) {
    bullets.push(`Accumulated draft transfer hit (-${hitPts} pts) will be cleared`);
  }
  if (summary?.lineup_changed || changes?.lineup_changed) {
    bullets.push('Starting XI / bench ordering modifications');
  }
  if (summary?.captain_changed || changes?.captain_changed) {
    bullets.push('Captain / vice-captain changes');
  }
  if (summary?.chip_changed && draftSquad?.active_chip) {
    bullets.push(`Local draft chip selection (${draftSquad.active_chip})`);
  }
  if (
    officialSquad?.bank_str &&
    draftSquad?.bank_str &&
    officialSquad.bank_str !== draftSquad.bank_str
  ) {
    bullets.push(`Bank balance restored: ${draftSquad.bank_str} → ${officialSquad.bank_str}`);
  }
  if (
    officialSquad?.free_transfers !== undefined &&
    officialSquad?.free_transfers !== null &&
    draftSquad?.free_transfers !== undefined &&
    draftSquad?.free_transfers !== null &&
    officialSquad.free_transfers !== draftSquad.free_transfers
  ) {
    bullets.push(
      `Free transfers restored: ${draftSquad.free_transfers} FT → ${officialSquad.free_transfers} FT`,
    );
  }
  if (bullets.length === 0) {
    bullets.push(
      `Re-syncs all 15 players, formation, captaincy, bank, and free transfers with ${targetLabel}.`,
    );
  }

  const changeCountLabel =
    totalChanges > 0
      ? `${totalChanges} uncommitted draft change${totalChanges === 1 ? '' : 's'} will be discarded`
      : 'No uncommitted differences detected (safe to re-sync)';

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="w-[min(94vw,520px)] border-t-[#dfa946]">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2 text-[#ebc274]">
            <RotateCcw className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>Reset Draft to Latest Official Squad</span>
          </DialogTitle>
          <DialogDescription>Restore {targetLabel}</DialogDescription>
        </DialogHeader>

        <div className="mt-4 space-y-3">
          {isStaleVsOfficial && (
            <div className="flex items-start gap-2.5 rounded-[8px] border border-[#e05263]/45 bg-[#1f1215] px-3.5 py-2.5 text-[12.5px] font-semibold text-[#f7dade]">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-[#e05263]" aria-hidden="true" />
              <span>
                Your official FPL squad has changed since this draft was created. Resetting will
                load the newly synchronised {targetLabel}.
              </span>
            </div>
          )}

          <div
            id="reset-draft-confirm-summary"
            className="rounded-[8px] border border-[#dfa946]/38 border-l-[3px] border-l-[#dfa946] bg-[#181610] px-3.5 py-3"
          >
            <div className="mb-1.5 text-[13px] font-extrabold text-[#ebc274]">{changeCountLabel}</div>
            <ul className="list-disc space-y-1 pl-4 text-[12.5px] text-[#d0dbd4]">
              {bullets.map((line) => (
                <li key={line}>{line}</li>
              ))}
            </ul>
          </div>

          <div className="space-y-1.5 rounded-[8px] border border-[#f2efe9]/[0.1] bg-[#0e1310] px-3.5 py-3 text-[13.5px] text-[#c0cbc4] leading-relaxed">
            <p>
              • All uncommitted local draft changes, transfer history, and Undo Last Transfer state
              will be discarded.
            </p>
            <p>
              • Your 15 players, formation, captain/vice-captain, bank balance, and free transfers
              will be restored from the latest confirmed official squad.
            </p>
            <p className="flex items-center gap-1.5 pt-1 font-bold text-[#3fd697]">
              <Lock className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>
                Local only: This action does not make or reverse any transfers on the official FPL
                website.
              </span>
            </p>
          </div>

          {errorMessage && (
            <div
              role="alert"
              className="rounded-[6px] border border-[#e05263]/45 bg-[#1f1215] px-3 py-2 text-[12.5px] font-bold text-[#f39aa4]"
            >
              {errorMessage}
            </div>
          )}
        </div>

        <DialogFooter>
          <DialogClose asChild>
            <Button id="cancel-reset-draft-btn" variant="secondary" disabled={isPending}>
              Cancel
            </Button>
          </DialogClose>
          <Button
            id="confirm-reset-draft-btn"
            variant="warning"
            loading={isPending}
            className="bg-[#dfa946] text-[#090c0a] border-[#dfa946] font-extrabold hover:bg-[#ebc274]"
            onClick={onConfirmReset}
          >
            {!isPending && <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />}
            Confirm Reset Draft
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
