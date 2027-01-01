import { ArrowLeft, ArrowLeftRight, Lock } from 'lucide-react';
import { Button } from '@/components/ui/Button';
import { resolveClubKitAsset } from '@/lib/kits';
import { formatPlayerPrice, resolvePlayerXp } from '@/lib/squad/playerCardSemantics';
import type { SquadPlayer, UserSquadResponse } from '@/types/domain';
import {
  checkSubstitutionFormationHint,
  extractStartersAndBench,
  resolvePlayerId,
  resolvePlayerPos,
} from '../../utils/myTeamSelectors';

export interface SubstitutePlayerStepProps {
  readonly player: SquadPlayer;
  readonly isStarter: boolean;
  readonly draftSquad: UserSquadResponse;
  readonly isPending: boolean;
  readonly errorMessage?: string | null;
  readonly onSwapPlayers: (playerAId: number, playerBId: number) => void;
  readonly onBack: () => void;
  readonly onCancel: () => void;
}

export function SubstitutePlayerStep({
  player,
  isStarter,
  draftSquad,
  isPending,
  errorMessage,
  onSwapPlayers,
  onBack,
  onCancel,
}: SubstitutePlayerStepProps) {
  const { starters, bench } = extractStartersAndBench(draftSquad);
  const playerId = resolvePlayerId(player);
  const candidates = isStarter ? bench : starters;
  const playerPos = resolvePlayerPos(player);
  const otherBench =
    !isStarter && playerPos !== 'GKP'
      ? bench.filter(
          (b) => resolvePlayerId(b) !== playerId && resolvePlayerPos(b) !== 'GKP',
        )
      : [];

  return (
    <div className="space-y-3.5">
      {errorMessage && (
        <div
          role="alert"
          className="rounded-[6px] border border-[#e05263]/45 bg-[#1f1215] px-3 py-2 text-[12.5px] font-bold text-[#f39aa4]"
        >
          {errorMessage}
        </div>
      )}

      <div>
        <div className="mb-2 font-mono text-[11px] font-bold uppercase tracking-[0.08em] text-[#8a978f]">
          Select player to swap with ({isStarter ? 'Bench Options' : 'Starting XI Options'})
        </div>

        <div className="max-h-[260px] space-y-2 overflow-y-auto pr-1">
          {candidates.map((cand) => {
            const candId = resolvePlayerId(cand);
            const starterObj = isStarter ? player : cand;
            const benchObj = isStarter ? cand : player;
            const check = checkSubstitutionFormationHint(starterObj, benchObj, starters);
            const candPos = resolvePlayerPos(cand);
            const kit = resolveClubKitAsset(cand, candPos === 'GKP');
            const candXp = resolvePlayerXp(cand) ?? 0;

            return (
              <div
                key={candId}
                className={
                  check.legal
                    ? 'flex items-center justify-between gap-3 rounded-[8px] border border-[#f2efe9]/[0.1] bg-[#0e1310] px-3 py-2.5'
                    : 'flex items-center justify-between gap-3 rounded-[8px] border border-[#e05263]/30 bg-[#1a1113] px-3 py-2.5 opacity-80'
                }
              >
                <div className="flex items-center gap-3 min-w-0">
                  <img
                    src={kit.src}
                    alt={kit.alt}
                    className="h-9 w-9 shrink-0 object-contain"
                  />
                  <div className="min-w-0">
                    <div className="truncate text-[14px] font-extrabold text-[#f2efe9]">
                      {cand.web_name}
                    </div>
                    {check.legal ? (
                      <div className="text-[13px] text-[#a6b3ab] tabular-nums">
                        {candPos} · {cand.team_name} · {formatPlayerPrice(cand)} ·{' '}
                        <span className="font-bold text-[#3fd697]">{candXp.toFixed(2)} xP</span>
                      </div>
                    ) : (
                      <div className="inline-flex items-center gap-1 text-[12px] font-bold text-[#f39aa4]">
                        <Lock className="h-3 w-3 shrink-0" aria-hidden="true" />
                        <span>{check.reason}</span>
                      </div>
                    )}
                  </div>
                </div>

                <Button
                  size="sm"
                  variant={check.legal ? 'primary' : 'secondary'}
                  disabled={!check.legal || isPending}
                  loading={isPending}
                  onClick={() => onSwapPlayers(resolvePlayerId(starterObj), resolvePlayerId(benchObj))}
                >
                  {check.legal ? (
                    <>
                      <ArrowLeftRight className="h-3.5 w-3.5" aria-hidden="true" />
                      Swap
                    </>
                  ) : (
                    'Invalid'
                  )}
                </Button>
              </div>
            );
          })}
        </div>
      </div>

      {/* Bench Priority Reordering */}
      {otherBench.length > 0 && (
        <div className="border-t border-[#f2efe9]/[0.1] pt-3">
          <div className="mb-2 font-mono text-[11px] font-bold uppercase tracking-[0.08em] text-[#ebc274]">
            Or Reorder Bench Priority (Swap Bench Slot)
          </div>
          <div className="space-y-2">
            {otherBench.map((cand) => {
              const candId = resolvePlayerId(cand);
              const candPos = resolvePlayerPos(cand);
              const kit = resolveClubKitAsset(cand, candPos === 'GKP');
              const candXp = resolvePlayerXp(cand) ?? 0;

              return (
                <div
                  key={candId}
                  className="flex items-center justify-between gap-3 rounded-[8px] border border-[#dfa946]/30 bg-[#181610] px-3 py-2"
                >
                  <div className="flex items-center gap-3 min-w-0">
                    <img
                      src={kit.src}
                      alt={kit.alt}
                      className="h-8 w-8 shrink-0 object-contain"
                    />
                    <div className="min-w-0">
                      <div className="truncate text-[13px] font-extrabold text-[#f2efe9]">
                        {cand.web_name}
                      </div>
                      <div className="text-[13px] text-[#a6b3ab] tabular-nums">
                        {candPos} · {cand.team_name} ·{' '}
                        <span className="font-bold text-[#ebc274]">{candXp.toFixed(2)} xP</span>
                      </div>
                    </div>
                  </div>

                  <Button
                    size="sm"
                    variant="warning"
                    disabled={isPending}
                    onClick={() => onSwapPlayers(playerId, candId)}
                  >
                    <ArrowLeftRight className="h-3.5 w-3.5" aria-hidden="true" />
                    Swap Bench Slot
                  </Button>
                </div>
              );
            })}
          </div>
        </div>
      )}

      <div className="flex items-center gap-2 pt-2 border-t border-[#f2efe9]/[0.1]">
        <Button variant="secondary" size="sm" className="flex-1" onClick={onBack}>
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
          Back
        </Button>
        <Button variant="danger" size="sm" className="flex-1" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </div>
  );
}
