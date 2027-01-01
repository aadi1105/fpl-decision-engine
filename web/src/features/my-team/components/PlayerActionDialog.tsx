import * as React from 'react';
import {
  ArrowLeft,
  ArrowLeftRight,
  ArrowRight,
  BarChart3,
  Crown,
  Lock,
  Repeat,
  Shield,
} from 'lucide-react';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/Dialog';
import { cn } from '@/lib/cn';
import { resolveClubKitAsset } from '@/lib/kits';
import {
  formatPlayerPrice,
  resolveDisplayScoredPoints,
  resolvePitchCardFixtureMeta,
  resolvePlayerXp,
  resolvePlayerXpStrengthPct,
  resolvePlayerXpTier,
  resolveSquadXpScaleCeiling,
  XP_STRENGTH_BASELINE_CEILING,
} from '@/lib/squad/playerCardSemantics';
import type { SquadPlayer, UserSquadResponse } from '@/types/domain';
import {
  useApplyDraftTransferMutation,
  usePlayerDetailQuery,
  useTransferPreviewMutation,
  useUpdateUserSquadMutation,
} from '../hooks/useMyTeamQueries';
import {
  extractStartersAndBench,
  resolvePlayerId,
  resolvePlayerPos,
  type DemoModeContext,
  type GameweekBounds,
} from '../utils/myTeamSelectors';
import { PlayerProfileView } from './player-dialog/PlayerProfileView';
import { SubstitutePlayerStep } from './player-dialog/SubstitutePlayerStep';
import { TransferConfirmStep, TransferSelectStep } from './player-dialog/TransferOutStep';

export type PlayerDialogStep =
  | 'overview'
  | 'profile'
  | 'substitute'
  | 'transfer-select'
  | 'transfer-confirm';

export interface PlayerActionDialogProps {
  readonly open: boolean;
  readonly onOpenChange: (open: boolean) => void;
  readonly player: SquadPlayer | null;
  readonly isStarter: boolean;
  readonly isOfficialSnapshotView: boolean;
  readonly draftSquad?: UserSquadResponse | null;
  readonly demo: DemoModeContext;
  readonly bounds: GameweekBounds;
  readonly selectedGw: number;
  readonly onSwitchToEditableDraft: () => void;
}

export function PlayerActionDialog({
  open,
  onOpenChange,
  player,
  isStarter,
  isOfficialSnapshotView,
  draftSquad,
  demo,
  bounds,
  selectedGw,
  onSwitchToEditableDraft,
}: PlayerActionDialogProps) {
  const [step, setStep] = React.useState<PlayerDialogStep>('overview');
  const [selectedReplacementId, setSelectedReplacementId] = React.useState<number | null>(null);
  const [actionError, setActionError] = React.useState<string | null>(null);

  const playerId = player ? resolvePlayerId(player) : null;

  // Enrich clicked player with selling/purchase price from the editable draft when available
  const enrichedPlayer = React.useMemo(() => {
    if (!player) return null;
    if (!draftSquad || !playerId) return player;
    const { all15 } = extractStartersAndBench(draftSquad);
    const match = all15.find((x) => resolvePlayerId(x) === playerId);
    if (!match) return player;
    return {
      ...match,
      ...player,
      selling_price: player.selling_price ?? match.selling_price,
      selling_price_str: player.selling_price_str ?? match.selling_price_str,
      purchase_price: player.purchase_price ?? match.purchase_price,
      purchase_price_str: player.purchase_price_str ?? match.purchase_price_str,
      team_id: player.team_id ?? match.team_id,
    };
  }, [player, draftSquad, playerId]);

  const resolvedIsStarter = React.useMemo(() => {
    if (!draftSquad || !playerId || isOfficialSnapshotView) return isStarter;
    const { starters } = extractStartersAndBench(draftSquad);
    return starters.some((p) => resolvePlayerId(p) === playerId);
  }, [draftSquad, playerId, isOfficialSnapshotView, isStarter]);

  const detailQuery = usePlayerDetailQuery(step === 'profile' ? playerId : null);
  const updateSquadMutation = useUpdateUserSquadMutation();
  const previewMutation = useTransferPreviewMutation();
  const applyTransferMutation = useApplyDraftTransferMutation();

  React.useEffect(() => {
    if (open) {
      setStep('overview');
      setSelectedReplacementId(null);
      setActionError(null);
      previewMutation.reset();
      applyTransferMutation.reset();
      updateSquadMutation.reset();
    }
    // Reset step only when opening or changing player
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, playerId]);

  if (!enrichedPlayer) return null;

  const pos = resolvePlayerPos(enrichedPlayer);
  const kit = resolveClubKitAsset(enrichedPlayer, pos === 'GKP');
  const cardMeta = resolvePitchCardFixtureMeta(enrichedPlayer);
  const scoredPts = resolveDisplayScoredPoints(enrichedPlayer);
  const isFinishedScoreView = cardMeta.cardState === 'finished' && scoredPts !== null;
  const isLiveOrProvScoreView =
    cardMeta.cardState === 'live' && (cardMeta.hasActualPts || cardMeta.isPendingSub);
  const showMatchdayBonusPanel =
    cardMeta.hasLiveFixture ||
    cardMeta.hasFinishedProvisionalFixture ||
    isFinishedScoreView;
  const liveMinsRaw = enrichedPlayer.live_minutes;
  const liveMinsDisplay =
    liveMinsRaw !== undefined && liveMinsRaw !== null && Number.isFinite(Number(liveMinsRaw))
      ? Math.round(Number(liveMinsRaw))
      : null;
  const fixtureStateLabel =
    cardMeta.fxStatus === 'FINISHED'
      ? 'FINISHED (CONFIRMED)'
      : cardMeta.fxStatus === 'FINISHED_PROVISIONAL'
        ? 'FINISHED (PROVISIONAL)'
        : cardMeta.fxStatus === 'LIVE'
          ? 'LIVE'
          : cardMeta.fxStatus === 'POSTPONED'
            ? 'POSTPONED'
            : cardMeta.fxStatus === 'BLANK'
              ? 'BLANK'
              : 'NOT STARTED';
  const fixtureStateTone: 'emerald' | 'amber' | 'rose' | 'neutral' =
    cardMeta.fxStatus === 'FINISHED'
      ? 'emerald'
      : cardMeta.fxStatus === 'FINISHED_PROVISIONAL'
        ? 'amber'
        : cardMeta.fxStatus === 'LIVE'
          ? 'rose'
          : 'neutral';
  const xpVal = resolvePlayerXp(enrichedPlayer);
  const xpScaleCeiling = draftSquad
    ? resolveSquadXpScaleCeiling(extractStartersAndBench(draftSquad).all15)
    : XP_STRENGTH_BASELINE_CEILING;
  const xpStrengthPct = !isFinishedScoreView
    ? resolvePlayerXpStrengthPct(xpVal, xpScaleCeiling)
    : null;
  const xpTier = !isFinishedScoreView ? resolvePlayerXpTier(xpVal) : null;
  const xminsRaw = enrichedPlayer.xMins ?? enrichedPlayer.expected_minutes_ml ?? null;
  const xminsVal = xminsRaw !== null && Number.isFinite(Number(xminsRaw)) ? Number(xminsRaw) : 0;
  const sellPxVal = enrichedPlayer.selling_price ?? enrichedPlayer.now_cost;
  const marketPxVal = enrichedPlayer.now_cost ?? sellPxVal;
  const sellPxStr =
    enrichedPlayer.selling_price_str ?? (sellPxVal ? `£${(sellPxVal / 10).toFixed(1)}m` : '—');
  const marketPxStr =
    enrichedPlayer.now_cost_str ?? (marketPxVal ? `£${(marketPxVal / 10).toFixed(1)}m` : '—');
  const priceDisplay = formatPlayerPrice(enrichedPlayer) || marketPxStr;
  const fxLabel =
    enrichedPlayer.fixture_display ??
    (enrichedPlayer.is_blank_gw
      ? `BLANK · GW${enrichedPlayer.fixture_gw ?? selectedGw}`
      : 'Fixture TBD');
  const isCaptain =
    Boolean(enrichedPlayer.is_captain) ||
    (!isOfficialSnapshotView && Boolean(draftSquad?.captain_id && Number(draftSquad.captain_id) === playerId));
  const isViceCaptain =
    !isCaptain &&
    (Boolean(enrichedPlayer.is_vice_captain) ||
      (!isOfficialSnapshotView &&
        Boolean(draftSquad?.vice_captain_id && Number(draftSquad.vice_captain_id) === playerId)));

  const handleSetCaptain = async (isVice: boolean) => {
    if (!draftSquad || !playerId) return;
    setActionError(null);
    const { starters, all15 } = extractStartersAndBench(draftSquad);
    const starterIds = starters.map(resolvePlayerId);

    const prevCap = Number(draftSquad.captain_id ?? starterIds[0]);
    const prevVc = Number(draftSquad.vice_captain_id ?? starterIds[1]);
    let nextCap = isVice ? prevCap : playerId;
    let nextVc = isVice ? playerId : prevVc;
    if (nextCap === nextVc) {
      if (isVice) {
        nextCap = prevVc !== playerId ? prevVc : (starterIds.find((id) => id !== playerId) ?? prevCap);
      } else {
        nextVc = prevCap !== playerId ? prevCap : (starterIds.find((id) => id !== playerId) ?? prevVc);
      }
    }

    try {
      await updateSquadMutation.mutateAsync({
        player_ids: all15.map(resolvePlayerId),
        bank: draftSquad.bank ?? 0,
        free_transfers: draftSquad.free_transfers ?? 1,
        active_chip: draftSquad.active_chip ?? null,
        captain_id: nextCap,
        vice_captain_id: nextVc,
        starter_ids: starterIds,
        validate_formation: false,
      });
      onOpenChange(false);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Failed to update captaincy.');
    }
  };

  const handleSwapPlayers = async (playerAId: number, playerBId: number) => {
    if (!draftSquad) return;
    setActionError(null);
    const { starters, bench } = extractStartersAndBench(draftSquad);
    const starterIds = starters.map(resolvePlayerId);
    const benchIds = bench.map(resolvePlayerId);

    const aInStarters = starterIds.includes(playerAId);
    const bInStarters = starterIds.includes(playerBId);
    const aInBench = benchIds.includes(playerAId);
    const bInBench = benchIds.includes(playerBId);

    let nextStarters = [...starterIds];
    let nextBench = [...benchIds];
    let swappedOutStarterId: number | null = null;

    if ((aInStarters && bInBench) || (bInStarters && aInBench)) {
      const sId = aInStarters ? playerAId : playerBId;
      const bId = aInBench ? playerAId : playerBId;
      nextStarters = starterIds.map((id) => (id === sId ? bId : id));
      nextBench = benchIds.map((id) => (id === bId ? sId : id));
      swappedOutStarterId = sId;
    } else if (aInBench && bInBench) {
      nextBench = benchIds.map((id) => (id === playerAId ? playerBId : id === playerBId ? playerAId : id));
    } else {
      setActionError('Selected players cannot be swapped.');
      return;
    }

    let capId = Number(draftSquad.captain_id ?? nextStarters[0]);
    let vcId = Number(draftSquad.vice_captain_id ?? nextStarters[1]);
    if (swappedOutStarterId !== null) {
      if (swappedOutStarterId === capId || !nextStarters.includes(capId)) {
        capId = vcId && nextStarters.includes(vcId) ? vcId : (nextStarters[0] ?? capId);
        if (vcId === capId || !nextStarters.includes(vcId)) {
          vcId = nextStarters.find((id) => id !== capId) ?? nextStarters[1] ?? vcId;
        }
      } else if (swappedOutStarterId === vcId || !nextStarters.includes(vcId)) {
        vcId = nextStarters.find((id) => id !== capId) ?? nextStarters[1] ?? vcId;
      }
    }

    try {
      await updateSquadMutation.mutateAsync({
        player_ids: [...nextStarters, ...nextBench],
        bank: draftSquad.bank ?? 0,
        free_transfers: draftSquad.free_transfers ?? 1,
        active_chip: draftSquad.active_chip ?? null,
        captain_id: capId,
        vice_captain_id: vcId,
        starter_ids: nextStarters,
        validate_formation: true,
      });
      onOpenChange(false);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Invalid substitution.');
    }
  };

  const handleSelectReplacement = (playerInId: number) => {
    if (!playerId) return;
    setSelectedReplacementId(playerInId);
    setStep('transfer-confirm');
    applyTransferMutation.reset();
    previewMutation.mutate({ player_out_id: playerId, player_in_id: playerInId });
  };

  const handleConfirmTransfer = async () => {
    if (!playerId || !selectedReplacementId) return;
    try {
      await applyTransferMutation.mutateAsync({
        player_out_id: playerId,
        player_in_id: selectedReplacementId,
      });
      onOpenChange(false);
    } catch {
      // Error surfaced via applyTransferMutation.error
    }
  };

  const dialogTitle =
    step === 'transfer-select'
      ? `Transfer Out ${enrichedPlayer.web_name}`
      : step === 'transfer-confirm'
        ? 'Confirm Draft Transfer'
        : step === 'substitute'
          ? `Substitute ${enrichedPlayer.web_name}`
          : enrichedPlayer.web_name;

  const dialogSubtitle =
    step === 'transfer-select'
      ? `Select a same-position (${pos}) replacement for GW${bounds.actionableGw} Editable Draft`
      : step === 'transfer-confirm'
        ? `Authoritative GW${bounds.actionableGw} transfer preview & confirmation`
        : step === 'substitute'
          ? `${pos} · ${enrichedPlayer.team_name} · ${resolvedIsStarter ? 'Starting XI' : 'Bench'}`
          : step === 'profile'
            ? `${pos} · ${enrichedPlayer.team_name} · ${priceDisplay}`
            : isOfficialSnapshotView
              ? `${demo.baselineLabel} GW${selectedGw} · Immutable Snapshot`
              : `GW${bounds.actionableGw} Editable Draft · ${resolvedIsStarter ? 'Starting XI' : 'Substitutes Bench'}`;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        className={cn(
          step === 'profile' || step === 'transfer-select'
            ? 'w-[min(95vw,660px)]'
            : 'w-[min(94vw,540px)]',
          isOfficialSnapshotView ? 'border-t-[#29bf80]' : 'border-t-[#dfa946]',
        )}
      >
        {step === 'overview' ? (
          <DialogHeader className="pb-4">
            <div className="flex items-center gap-4">
              {/* Cohesive Sculpted Club Shirt Plate */}
              <div
                className={cn(
                  'relative flex h-[76px] w-[76px] shrink-0 items-center justify-center rounded-[8px] border bg-[#0e1310] p-2',
                  isCaptain
                    ? 'border-[#dfa946]/55 bg-[radial-gradient(circle_at_50%_38%,rgba(223,169,70,0.16),transparent_72%),linear-gradient(180deg,#181f18_0%,#0e1310_100%)]'
                    : resolvedIsStarter
                      ? 'border-[#f2efe9]/[0.12] bg-[radial-gradient(circle_at_50%_38%,rgba(41,191,128,0.12),transparent_72%),linear-gradient(180deg,#151e19_0%,#0e1310_100%)]'
                      : 'border-[#f2efe9]/[0.09] bg-[#0e1310]',
                )}
              >
                <span
                  aria-hidden="true"
                  className="pointer-events-none absolute left-1.5 top-1 font-mono text-[8.5px] font-bold tracking-[0.08em] text-[#f2efe9]/38"
                >
                  {pos}
                </span>
                <img
                  src={kit.src}
                  alt={kit.alt}
                  className="h-full w-full object-contain drop-shadow-[0_5px_9px_rgba(0,0,0,0.58)]"
                />
              </div>

              {/* Player Identity Metadata + Name + Role Badges */}
              <div className="min-w-0 flex-1 space-y-1">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="font-mono text-[11px] font-bold tracking-[0.06em] text-[#9aa79f]">
                    <span className="uppercase">
                      {pos} · {enrichedPlayer.team_name}
                    </span>{' '}
                    · {priceDisplay}
                  </span>
                  {isCaptain && (
                    <Badge tone="amber" className="fpl-chamfer-sm rounded-none px-2 py-0.5 text-[10px]">
                      <Crown className="h-2.5 w-2.5" aria-hidden="true" />
                      Captain
                    </Badge>
                  )}
                  {isViceCaptain && (
                    <Badge tone="neutral" className="px-2 py-0.5 text-[10px] text-[#f2efe9]">
                      <Shield className="h-2.5 w-2.5" aria-hidden="true" />
                      Vice-Captain
                    </Badge>
                  )}
                </div>
                <DialogTitle className="truncate text-[25px] leading-[1.08] tracking-[0.01em]">
                  {dialogTitle}
                </DialogTitle>
                <DialogDescription className="text-[13px] text-[#9eb0a5]">
                  {dialogSubtitle}
                </DialogDescription>
              </div>
            </div>
          </DialogHeader>
        ) : (
          <DialogHeader>
            <DialogTitle>{dialogTitle}</DialogTitle>
            <DialogDescription>{dialogSubtitle}</DialogDescription>
          </DialogHeader>
        )}

        <div className="mt-4">
          {step === 'overview' && (
            <div className="space-y-4">
              {/* Structured Matchday Telemetry Plate */}
              <dl className="grid grid-cols-2 gap-px overflow-hidden rounded-[8px] border border-[#f2efe9]/[0.1] bg-[#f2efe9]/[0.07] tabular-nums">
                <div className="flex flex-col justify-between gap-1.5 bg-[#0e1310] p-3.5">
                  <dt className="font-mono text-[10px] font-bold uppercase tracking-[0.09em] text-[#8b9991]">
                    GW{enrichedPlayer.fixture_gw ?? selectedGw}{' '}
                    {isFinishedScoreView
                      ? 'Confirmed Points'
                      : isLiveOrProvScoreView
                        ? cardMeta.hasFinishedProvisionalFixture
                          ? 'Provisional Points'
                          : 'Live Points'
                        : 'Projected xP'}
                  </dt>
                  <div>
                    <dd className="flex flex-wrap items-baseline gap-x-2">
                      {isFinishedScoreView ? (
                        <>
                          <span className="font-display text-[22px] font-bold leading-none text-[#f2efe9]">
                            {scoredPts} pts
                          </span>
                          {cardMeta.isDnp ? (
                            <span className="font-mono text-[11px] font-bold text-[#9aa79f]">
                              · 0&apos; DNP
                            </span>
                          ) : liveMinsDisplay !== null ? (
                            <span className="font-body text-[12px] font-semibold text-[#9aa79f]">
                              · {liveMinsDisplay}&apos;
                            </span>
                          ) : null}
                        </>
                      ) : isLiveOrProvScoreView ? (
                        <>
                          {cardMeta.isPendingSub ? (
                            <span className="font-body text-[15px] font-extrabold leading-tight text-[#ebc274]">
                              Unused Sub (Pending)
                            </span>
                          ) : (
                            <span className="font-display text-[22px] font-bold leading-none text-[#f2efe9]">
                              {scoredPts} pts
                            </span>
                          )}
                          {cardMeta.isDnp ? (
                            <span className="font-mono text-[11px] font-bold text-[#9aa79f]">
                              · 0&apos; DNP
                            </span>
                          ) : liveMinsDisplay !== null && !cardMeta.isPendingSub ? (
                            <span className="font-body text-[12px] font-semibold text-[#9aa79f]">
                              · {liveMinsDisplay}&apos;
                            </span>
                          ) : null}
                          {xpVal !== null && (
                            <span className="font-body text-[11.5px] font-semibold text-[#8b9991]">
                              (Pre-match {xpVal.toFixed(2)} xP)
                            </span>
                          )}
                        </>
                      ) : (
                        <>
                          <span className="font-display text-[22px] font-bold leading-none text-[#3fd697]">
                            {xpVal !== null ? `${xpVal.toFixed(2)} xP` : '—'}
                          </span>
                          {xminsVal > 0 && (
                            <span className="font-body text-[12px] font-semibold text-[#9aa79f]">
                              · {Math.round(xminsVal)} mins
                            </span>
                          )}
                        </>
                      )}
                    </dd>
                    {xpStrengthPct !== null && xpTier !== null && !isLiveOrProvScoreView && (
                      <span className="pitch-xp-bar-track mt-2" aria-hidden="true">
                        <span
                          className={cn('pitch-xp-bar-fill', `is-tier-${xpTier}`)}
                          style={{ width: `${xpStrengthPct}%` }}
                        />
                      </span>
                    )}
                  </div>
                </div>

                <div className="flex flex-col justify-between gap-1.5 bg-[#0e1310] p-3.5">
                  <dt className="font-mono text-[10px] font-bold uppercase tracking-[0.09em] text-[#8b9991]">
                    GW{enrichedPlayer.fixture_gw ?? selectedGw} Fixture
                  </dt>
                  <dd className="flex flex-col gap-1">
                    <span className="font-body text-[16px] font-extrabold leading-tight text-[#f2efe9]">
                      {fxLabel}
                    </span>
                    {isOfficialSnapshotView && (
                      <span>
                        <Badge tone={fixtureStateTone} className="px-1.5 py-0.5 text-[9.5px]">
                          {fixtureStateLabel}
                        </Badge>
                      </span>
                    )}
                  </dd>
                </div>

                <div className="flex flex-col justify-between gap-1.5 bg-[#0e1310] p-3.5">
                  <dt className="font-mono text-[10px] font-bold uppercase tracking-[0.09em] text-[#8b9991]">
                    Squad Role
                  </dt>
                  <dd className="flex flex-col gap-0.5">
                    <span
                      className={cn(
                        'font-body text-[15px] font-extrabold leading-tight',
                        resolvedIsStarter ? 'text-[#3fd697]' : 'text-[#ebc274]',
                      )}
                    >
                      {resolvedIsStarter ? 'Starting XI' : 'Substitutes Bench'}
                    </span>
                    {(isCaptain || isViceCaptain) && (
                      <span className="font-mono text-[10px] font-bold uppercase tracking-[0.06em] text-[#9aa79f]">
                        {isCaptain ? '2× Armband Active' : 'Vice Armband'}
                      </span>
                    )}
                  </dd>
                </div>

                <div className="flex flex-col justify-between gap-1.5 bg-[#0e1310] p-3.5">
                  <dt className="font-mono text-[10px] font-bold uppercase tracking-[0.09em] text-[#8b9991]">
                    {isOfficialSnapshotView ? 'Market Value' : 'Draft Selling Value'}
                  </dt>
                  <dd className="flex flex-wrap items-baseline gap-x-1.5">
                    <span className="font-display text-[19px] font-bold leading-none text-[#3fd697]">
                      {isOfficialSnapshotView ? marketPxStr : sellPxStr}
                    </span>
                    {!isOfficialSnapshotView && sellPxVal !== marketPxVal && (
                      <span className="font-body text-[11.5px] font-semibold text-[#9aa79f]">
                        (Market {marketPxStr})
                      </span>
                    )}
                  </dd>
                </div>
              </dl>

              {showMatchdayBonusPanel && (
                <div
                  data-testid="player-bonus-bps-panel"
                  className="rounded-[8px] border border-[#f2efe9]/[0.1] bg-[#0e1310] px-3.5 py-2.5 text-[12.5px] tabular-nums"
                >
                  <div className="mb-1.5 flex items-center justify-between gap-2">
                    <span className="font-mono text-[10px] font-bold uppercase tracking-[0.08em] text-[#9aa79f]">
                      Bonus &amp; BPS Breakdown
                    </span>
                    <Badge
                      tone={cardMeta.bonusConfirmed ? 'emerald' : 'amber'}
                      className="px-1.5 py-0.5 text-[9.5px]"
                    >
                      {cardMeta.bonusConfirmed ? 'BONUS CONFIRMED' : 'BONUS PROVISIONAL'}
                    </Badge>
                  </div>
                  <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1">
                    <div>
                      <span className="text-[#8b9991]">Official Bonus: </span>
                      <span
                        className={cn(
                          'font-bold',
                          cardMeta.officialLiveBonus > 0
                            ? cardMeta.bonusConfirmed
                              ? 'text-[#3fd697]'
                              : 'text-[#ebc274]'
                            : 'text-[#f2efe9]',
                        )}
                      >
                        {cardMeta.officialLiveBonus > 0
                          ? `+${cardMeta.officialLiveBonus}B (${
                              cardMeta.bonusConfirmed
                                ? 'confirmed · incl. in total'
                                : 'provisional · incl. in total'
                            })`
                          : cardMeta.bonusConfirmed
                            ? '0B (confirmed)'
                            : '0B posted'}
                      </span>
                    </div>
                    <div>
                      <span className="text-[#8b9991]">
                        {cardMeta.bonusConfirmed ? 'Final BPS: ' : 'Live BPS: '}
                      </span>
                      <span className="font-bold text-[#f2efe9]">
                        {cardMeta.liveBps !== null ? cardMeta.liveBps : 'Unavailable'}
                      </span>
                    </div>
                  </div>
                  {!cardMeta.bonusConfirmed && cardMeta.estimatedProvisionalBonus !== null && (
                    <div className="mt-1.5 border-t border-[#f2efe9]/[0.07] pt-1.5 text-[12px] text-[#ebc274]">
                      <span className="font-semibold">BPS Estimate: </span>
                      {cardMeta.estimatedProvisionalBonus > 0
                        ? `~+${cardMeta.estimatedProvisionalBonus}B (estimated from live BPS · not added to official total)`
                        : '0B (outside current BPS top 3 · estimate only)'}
                    </div>
                  )}
                </div>
              )}

              {actionError && (
                <div
                  role="alert"
                  className="rounded-[6px] border border-[#e05263]/45 bg-[#1f1215] px-3 py-2 text-[12.5px] font-bold text-[#f39aa4]"
                >
                  {actionError}
                </div>
              )}

              {/* Read-Only vs Editable Draft Actions */}
              {isOfficialSnapshotView ? (
                <div className="space-y-3 rounded-[8px] border border-[#dfa946]/35 border-l-[3px] border-l-[#dfa946] bg-[#17150f] p-3.5 text-[13px]">
                  <div className="flex items-center gap-2 font-bold text-[#ebc274]">
                    <Lock className="h-4 w-4 shrink-0 text-[#dfa946]" aria-hidden="true" />
                    <span>
                      {demo.baselineLabel} GW{selectedGw} is read-only (immutable snapshot).
                    </span>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <Button
                      variant="warning"
                      size="sm"
                      className="fpl-chamfer-sm rounded-none border-[#dfa946] bg-[#dfa946] pr-3.5 font-extrabold text-[#090c0a] hover:bg-[#ebc274]"
                      onClick={() => {
                        onOpenChange(false);
                        onSwitchToEditableDraft();
                      }}
                    >
                      <span>Switch to GW{bounds.actionableGw} Draft to Edit</span>
                      <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                    </Button>
                    <Button variant="secondary" size="sm" onClick={() => setStep('profile')}>
                      <BarChart3 className="h-3.5 w-3.5 text-[#3fd697]" aria-hidden="true" />
                      Full Profile &amp; Fixtures
                    </Button>
                  </div>
                </div>
              ) : (
                <div className="space-y-2.5 border-t border-[#f2efe9]/[0.09] pt-3.5">
                  <div className="font-mono text-[10.5px] font-bold uppercase tracking-[0.09em] text-[#8b9991]">
                    Squad Management // Local Draft
                  </div>

                  {/* Captaincy Row: Burnished Gold Primary + Calm Neutral Secondary */}
                  <div className="grid grid-cols-2 gap-2.5">
                    <Button
                      variant="warning"
                      size="md"
                      className="fpl-chamfer-sm rounded-none border-[#dfa946] bg-[#dfa946] font-extrabold text-[#090c0a] hover:bg-[#ebc274]"
                      loading={updateSquadMutation.isPending}
                      onClick={() => void handleSetCaptain(false)}
                    >
                      <Crown className="h-3.5 w-3.5" aria-hidden="true" />
                      Make Captain (C)
                    </Button>
                    <Button
                      variant="secondary"
                      size="md"
                      className="border-[#f2efe9]/[0.14] bg-[#1a211d] text-[#f2efe9] hover:border-[#f2efe9]/28 hover:bg-[#222b26]"
                      loading={updateSquadMutation.isPending}
                      onClick={() => void handleSetCaptain(true)}
                    >
                      <Shield className="h-3.5 w-3.5 text-[#dce4df]" aria-hidden="true" />
                      Make Vice (V)
                    </Button>
                  </div>

                  {/* Squad Structure Actions: Restrained Emerald Accent for Transfer Out, Neutral Obsidian for Substitute */}
                  <div className="space-y-2 pt-0.5">
                    <Button
                      id="modal-transfer-out-btn"
                      variant="secondary"
                      size="md"
                      className="w-full justify-between border-[#29bf80]/45 border-l-[3px] border-l-[#29bf80] bg-[#10221a] px-4 font-extrabold text-[#e4f7ee] hover:border-[#29bf80]/75 hover:bg-[#163024]"
                      onClick={() => setStep('transfer-select')}
                    >
                      <span className="inline-flex items-center gap-2">
                        <Repeat className="h-4 w-4 text-[#3fd697]" aria-hidden="true" />
                        <span>Transfer Out (Replace in Draft)</span>
                      </span>
                      <ArrowRight className="h-3.5 w-3.5 text-[#3fd697]/80" aria-hidden="true" />
                    </Button>

                    <Button
                      variant="secondary"
                      size="md"
                      className="w-full justify-between border-[#f2efe9]/[0.13] bg-[#171e1a] px-4 font-bold text-[#f2efe9] hover:border-[#29bf80]/45 hover:bg-[#1e2722]"
                      onClick={() => setStep('substitute')}
                    >
                      <span className="inline-flex items-center gap-2">
                        <ArrowLeftRight className="h-4 w-4 text-[#9fb2a7]" aria-hidden="true" />
                        <span>
                          {resolvedIsStarter
                            ? 'Substitute (Swap with Bench)'
                            : 'Substitute into Starting XI / Reorder Bench'}
                        </span>
                      </span>
                      <ArrowRight className="h-3.5 w-3.5 text-[#8a9890]" aria-hidden="true" />
                    </Button>
                  </div>

                  {/* Secondary Analytical Link */}
                  <Button
                    variant="ghost"
                    size="sm"
                    className="w-full border border-[#f2efe9]/[0.09] text-[#bcc7c0] hover:border-[#f2efe9]/[0.18] hover:bg-[#1b231e] hover:text-[#f2efe9]"
                    onClick={() => setStep('profile')}
                  >
                    <BarChart3 className="h-3.5 w-3.5 text-[#3fd697]" aria-hidden="true" />
                    View Full Player Profile &amp; 4-GW Fixture Runway
                  </Button>
                </div>
              )}
            </div>
          )}

          {step === 'profile' && (
            <div className="space-y-4">
              <PlayerProfileView
                detail={detailQuery.data}
                isLoading={detailQuery.isPending}
                isError={detailQuery.isError}
                errorMessage={
                  detailQuery.error instanceof Error ? detailQuery.error.message : undefined
                }
                onRetry={() => void detailQuery.refetch()}
                isAnyDemo={demo.isAnyDemo}
                isPublicSnapshotDemo={demo.isPublicSnapshotDemo}
              />
              <div className="flex items-center justify-between border-t border-[#f2efe9]/[0.1] pt-3">
                <Button variant="secondary" size="sm" onClick={() => setStep('overview')}>
                  <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
                  Back to Actions
                </Button>
                <Button variant="ghost" size="sm" onClick={() => onOpenChange(false)}>
                  Close
                </Button>
              </div>
            </div>
          )}

          {step === 'substitute' && draftSquad && (
            <SubstitutePlayerStep
              player={enrichedPlayer}
              isStarter={resolvedIsStarter}
              draftSquad={draftSquad}
              isPending={updateSquadMutation.isPending}
              errorMessage={actionError}
              onSwapPlayers={(a, b) => void handleSwapPlayers(a, b)}
              onBack={() => setStep('overview')}
              onCancel={() => onOpenChange(false)}
            />
          )}

          {step === 'transfer-select' && draftSquad && (
            <TransferSelectStep
              playerOut={enrichedPlayer}
              draftSquad={draftSquad}
              onSelectReplacement={handleSelectReplacement}
              onBack={() => setStep('overview')}
              onCancel={() => onOpenChange(false)}
            />
          )}

          {step === 'transfer-confirm' && (
            <TransferConfirmStep
              preview={previewMutation.data}
              isLoadingPreview={previewMutation.isPending}
              previewError={
                previewMutation.error instanceof Error ? previewMutation.error.message : null
              }
              isApplying={applyTransferMutation.isPending}
              applyError={
                applyTransferMutation.error instanceof Error
                  ? applyTransferMutation.error.message
                  : null
              }
              onConfirm={() => void handleConfirmTransfer()}
              onRetryPreview={() => {
                if (playerId && selectedReplacementId) {
                  previewMutation.mutate({
                    player_out_id: playerId,
                    player_in_id: selectedReplacementId,
                  });
                }
              }}
              onBackToPlayers={() => setStep('transfer-select')}
              onCancel={() => onOpenChange(false)}
            />
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
