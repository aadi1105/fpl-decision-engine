import { AlertTriangle, ArrowRight, Landmark, Pencil, RotateCcw, Undo2 } from 'lucide-react';
import { Button } from '@/components/ui/Button';
import type { UserSquadResponse } from '@/types/domain';
import type { DemoModeContext, GameweekBounds } from '../utils/myTeamSelectors';

export interface DraftStatusBannersProps {
  readonly isOfficialSnapshotView: boolean;
  readonly draftSquad?: UserSquadResponse | null;
  readonly activeSquad?: UserSquadResponse | null;
  readonly demo: DemoModeContext;
  readonly bounds: GameweekBounds;
  readonly isUndoing: boolean;
  readonly onOpenResetDraft: () => void;
  readonly onViewOfficial: () => void;
  readonly onOpenDraft: () => void;
  readonly onUndoLastTransfer: () => void;
}

/**
 * Renders the consolidated stale-draft warning banner and the conditional draft-diff banner.
 * Enforces the approved UX rule: when the stale warning banner is visible, it owns the single
 * primary "Reset to Latest Official" action and single secondary "View Latest Official" action
 * (no duplicate reset/view buttons in the diff banner or top toolbar).
 */
export function DraftStatusBanners({
  isOfficialSnapshotView,
  draftSquad,
  activeSquad,
  demo,
  bounds,
  isUndoing,
  onOpenResetDraft,
  onViewOfficial,
  onOpenDraft,
  onUndoLastTransfer,
}: DraftStatusBannersProps) {
  const baseSquad = draftSquad ?? activeSquad;
  const isDraftModified = Boolean(baseSquad?.is_local_draft);
  const canUndoTransfer = Boolean(
    activeSquad?.can_undo_draft_transfer || baseSquad?.can_undo_draft_transfer,
  );
  const isStaleVsOfficial =
    !isOfficialSnapshotView &&
    Boolean(
      activeSquad?.draft_based_on_older_official || baseSquad?.draft_based_on_older_official,
    );

  // Viewing Official / Demo Reference while local edits exist in the upcoming Draft
  if (isOfficialSnapshotView) {
    if (!isDraftModified) return null;
    return (
      <div
        role="status"
        className="flex flex-wrap items-center justify-between gap-2 rounded-[7px] border border-[#f2efe9]/[0.09] border-l-[3px] border-l-[#dfa946] bg-[#131715] px-3.5 py-2.5 text-[13.5px]"
      >
        <div className="flex items-center gap-2 font-medium text-[#d6ded9]">
          <Pencil className="h-3.5 w-3.5 shrink-0 text-[#dfa946]" aria-hidden="true" />
          <span>
            Unconfirmed local edits saved in your{' '}
            <strong className="font-bold text-[#ebc274]">
              GW{bounds.actionableGw} Editable Draft
            </strong>
            .
          </span>
        </div>
        <Button variant="warning" size="sm" onClick={onOpenDraft}>
          <span>Open GW{bounds.actionableGw} Draft</span>
          <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
        </Button>
      </div>
    );
  }

  // Viewing Editable Draft
  const draftChanges = baseSquad?.draft_changes;
  const draftHitPts = Number(
    activeSquad?.draft_transfer_hit_pts ?? baseSquad?.draft_transfer_hit_pts ?? 0,
  );
  const lastTransfer = activeSquad?.last_draft_transfer ?? baseSquad?.last_draft_transfer;
  const staleWarningMsg =
    activeSquad?.draft_stale_warning ??
    baseSquad?.draft_stale_warning ??
    'Your official FPL squad has changed since this draft was created.';

  const transfersIn = draftChanges?.transfers_in ?? [];
  const transfersOut = draftChanges?.transfers_out ?? [];

  const diffParts: string[] = [];
  if (transfersIn.length > 0 || transfersOut.length > 0) {
    diffParts.push(
      `IN: ${transfersIn.join(', ') || 'None'} / OUT: ${transfersOut.join(', ') || 'None'}`,
    );
  }
  if (draftChanges?.lineup_changed) diffParts.push('Lineup/Bench modified');
  if (draftChanges?.captain_changed) diffParts.push('Captaincy modified');

  const showDiffBanner = isDraftModified || canUndoTransfer || isStaleVsOfficial;

  if (!isStaleVsOfficial && !showDiffBanner) {
    return null;
  }

  return (
    <div className="flex flex-col gap-2">
      {/* Consolidated Stale-Draft Warning Banner */}
      {isStaleVsOfficial && (
        <div
          id="draft-stale-official-banner"
          role="alert"
          className="flex flex-wrap items-center justify-between gap-3 rounded-[7px] border border-[#e05263]/40 border-l-[3px] border-l-[#e05263] bg-[#1a1113] px-3.5 py-2.5 text-[13.5px]"
        >
          <div className="flex items-start gap-2.5 text-[#f7dade]">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-[#e05263]" aria-hidden="true" />
            <p className="leading-relaxed">
              <strong className="font-bold text-[#f2efe9]">{staleWarningMsg}</strong>{' '}
              <span className="text-[#dfc0c5]">
                Your local draft has been preserved — reset to load the newly synchronised squad.
              </span>
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <Button
              id="stale-banner-reset-btn"
              variant="warning"
              size="sm"
              className="bg-[#dfa946] text-[#090c0a] border-[#dfa946] font-extrabold hover:bg-[#ebc274]"
              onClick={onOpenResetDraft}
            >
              <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
              Reset to Latest Official
            </Button>
            <Button
              id="stale-banner-view-official-btn"
              variant="secondary"
              size="sm"
              onClick={onViewOfficial}
            >
              <Landmark className="h-3.5 w-3.5 text-[#3fd697]" aria-hidden="true" />
              View Latest Official
            </Button>
          </div>
        </div>
      )}

      {/* Conditional Draft Diff / Undo Banner */}
      {showDiffBanner && (
        <div
          id="squad-separation-status-banner"
          className="flex flex-wrap items-center justify-between gap-2 rounded-[7px] border border-[#f2efe9]/[0.09] border-l-[3px] border-l-[#dfa946] bg-[#131715] px-3.5 py-2.5 text-[13.5px]"
        >
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[#d6ded9]">
            <Pencil className="h-3.5 w-3.5 shrink-0 text-[#dfa946]" aria-hidden="true" />
            <span className="font-medium text-[#a6b2ab]">
              {demo.isPublicSnapshotDemo
                ? `Draft changes vs ${demo.baselineLabel}:`
                : `Draft changes vs GW${bounds.confirmedGw} ${demo.baselineShortLabel}:`}
            </span>
            <span className="font-bold text-[#f2efe9]">
              {diffParts.length > 0 ? diffParts.join(' · ') : 'Finances / Settings updated'}
            </span>
            {draftHitPts > 0 && (
              <span className="rounded-[4px] border border-[#e05263]/42 bg-[#e05263]/14 px-1.5 py-0.5 font-mono text-[11px] font-bold text-[#f39aa4] tabular-nums">
                -{draftHitPts} pts hit
              </span>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {canUndoTransfer && (
              <Button
                id="undo-draft-transfer-btn"
                variant="warning"
                size="sm"
                loading={isUndoing}
                title={
                  lastTransfer?.player_out_name && lastTransfer?.player_in_name
                    ? `Undo ${lastTransfer.player_out_name} → ${lastTransfer.player_in_name}`
                    : 'Undo last local draft transfer'
                }
                onClick={onUndoLastTransfer}
              >
                {!isUndoing && <Undo2 className="h-3.5 w-3.5" aria-hidden="true" />}
                Undo Last Transfer
              </Button>
            )}

            {!isStaleVsOfficial && (
              <Button
                id="banner-view-official-btn"
                variant="secondary"
                size="sm"
                onClick={onViewOfficial}
              >
                <Landmark className="h-3.5 w-3.5 text-[#3fd697]" aria-hidden="true" />
                {demo.isPublicSnapshotDemo
                  ? 'View Demo Reference'
                  : `View GW${bounds.confirmedGw} ${demo.baselineShortLabel}`}
              </Button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
