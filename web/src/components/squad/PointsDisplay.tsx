import { cn } from '@/lib/cn';
import {
  resolveDisplayScoredPoints,
  resolvePitchCardFixtureMeta,
  resolvePlayerXp,
  type PitchCardFixtureMeta,
} from '@/lib/squad/playerCardSemantics';
import type { SquadPlayer } from '@/types/domain';

export interface PointsDisplayProps {
  readonly player: SquadPlayer;
  readonly meta?: PitchCardFixtureMeta;
  readonly className?: string;
}

/**
 * Renders the 3-state player-card points / projected xP value aligned right inside
 * the sculpted nameplate split row (no solid emerald footer box):
 * - Upcoming: authoritative projected xP
 * - Live / Mixed DGW: live actual scored points + subtle pre-match projected xP
 * - Finished: final actual scored points (omits pre-match xP)
 */
export function PointsDisplay({ player, meta: providedMeta, className }: PointsDisplayProps) {
  const meta = providedMeta ?? resolvePitchCardFixtureMeta(player);
  const xpValue = resolvePlayerXp(player);
  const hasXp = xpValue !== null;
  const xpDisplay = hasXp ? xpValue.toFixed(2) : null;
  const scoredPts = resolveDisplayScoredPoints(player);

  const bpsSuffix = meta.liveBps !== null ? ` (BPS ${meta.liveBps})` : '';

  if (meta.hasActualPts && scoredPts !== null) {
    if (meta.cardState === 'live') {
      const showProvOfficialBonus = meta.officialLiveBonus > 0 && !meta.bonusConfirmed;
      // Independent of showProvOfficialBonus so DGW players with official bonus in Match 1
      // and a legitimate BPS estimate in an unfinalized Match 2 surface both clearly.
      const showBpsEstimateBonus =
        !meta.bonusConfirmed &&
        meta.estimatedProvisionalBonus !== null &&
        meta.estimatedProvisionalBonus > 0;

      return (
        <div
          className={cn('pitch-card-points-band', className)}
          data-points-mode="live"
          data-provisional={meta.hasProvisionalFixture ? 'true' : 'false'}
          data-dnp={meta.isDnp ? 'true' : undefined}
        >
          <span className="pitch-pts-primary">{scoredPts} pts</span>
          {meta.isDnp ? (
            <span
              className="pitch-bonus-chip is-dnp"
              data-bonus-state="dnp"
              title="Did not play (0 minutes)"
            >
              DNP
            </span>
          ) : (
            <>
              {showProvOfficialBonus && (
                <span
                  className="pitch-bonus-chip is-provisional"
                  data-bonus-state="provisional-official"
                  title={`Includes +${meta.officialLiveBonus} provisional official bonus${bpsSuffix} — awaiting confirmation`}
                >
                  +{meta.officialLiveBonus}B prov
                </span>
              )}
              {showBpsEstimateBonus && (
                <span
                  className="pitch-bonus-chip is-estimate"
                  data-bonus-state="bps-estimate"
                  title={`Estimated +${meta.estimatedProvisionalBonus} bonus from live BPS${bpsSuffix} — not yet added to official total`}
                >
                  ~+{meta.estimatedProvisionalBonus}B est
                </span>
              )}
            </>
          )}
          {xpDisplay !== null && (
            <span className="pitch-pts-secondary" title="Pre-match projected xP">
              {xpDisplay} xP
            </span>
          )}
        </div>
      );
    }

    return (
      <div
        className={cn('pitch-card-points-band', className)}
        data-points-mode="finished"
        data-provisional="false"
        data-dnp={meta.isDnp ? 'true' : undefined}
      >
        <span className="pitch-pts-primary">{scoredPts} pts</span>
        {meta.isDnp ? (
          <span
            className="pitch-bonus-chip is-dnp"
            data-bonus-state="dnp"
            title="Did not play (0 minutes)"
          >
            DNP
          </span>
        ) : meta.bonusConfirmed && meta.officialLiveBonus > 0 ? (
          <span
            className="pitch-bonus-chip is-confirmed"
            data-bonus-state="confirmed"
            title={`Confirmed +${meta.officialLiveBonus} bonus${bpsSuffix} (included in total)`}
          >
            +{meta.officialLiveBonus}B
          </span>
        ) : null}
      </div>
    );
  }

  if (meta.isPendingSub) {
    return (
      <div
        className={cn('pitch-card-points-band', className)}
        data-points-mode="pending-sub"
        title="Unused substitute in active match — points pending"
      >
        <span className="pitch-pts-primary">{xpDisplay !== null ? `${xpDisplay} xP` : 'Pending'}</span>
        <span className="pitch-bonus-chip is-dnp" data-bonus-state="pending-sub">
          Sub
        </span>
      </div>
    );
  }

  if (xpDisplay !== null && meta.cardState !== 'finished') {
    return (
      <div className={cn('pitch-card-points-band', className)} data-points-mode="projected">
        <span className="pitch-pts-primary">{xpDisplay} xP</span>
      </div>
    );
  }

  return (
    <div
      className={cn('pitch-card-points-band is-muted-na', className)}
      data-points-mode="unavailable"
    >
      <span className="pitch-pts-primary">{meta.cardState === 'finished' ? '—' : 'N/A'}</span>
    </div>
  );
}
