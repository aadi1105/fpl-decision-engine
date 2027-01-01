import * as React from 'react';
import { cn } from '@/lib/cn';
import { resolveClubKitAsset } from '@/lib/kits';
import {
  formatPlayerPrice,
  resolvePitchCardFixtureMeta,
  resolvePlayerXp,
  resolvePlayerXpStrengthPct,
  resolvePlayerXpTier,
  XP_STRENGTH_BASELINE_CEILING,
} from '@/lib/squad/playerCardSemantics';
import type { SquadPlayer } from '@/types/domain';
import { FixtureDisplay } from './FixtureDisplay';
import { PointsDisplay } from './PointsDisplay';

export interface PlayerCardProps {
  readonly player: SquadPlayer;
  readonly fallbackGameweek?: number | null;
  readonly xpScaleCeiling?: number;
  readonly onSelect?: (player: SquadPlayer) => void;
  readonly className?: string;
}

/**
 * Terrace Industrial V3 Player Card (Alternative C split-row composition + Terrace Industrial identity).
 * - Prominent local v3 club SVG shirt on warm dark pitch stage
 * - Sculpted dark nameplate (#1B231E) with bold Space Grotesk player name
 * - Split data row: Fixture left, right-aligned Space Grotesk emerald xP value (no solid emerald footer)
 * - Subtle bottom horizontal xP strength bar calibrated uniformly across all 15 squad players
 */
export function PlayerCard({
  player,
  fallbackGameweek,
  xpScaleCeiling = XP_STRENGTH_BASELINE_CEILING,
  onSelect,
  className,
}: PlayerCardProps) {
  const meta = resolvePitchCardFixtureMeta(player);
  const isBenchCard = player.is_starter === false;
  const posCode = String(player.position ?? player.element_type ?? '');
  const isGoalkeeper = posCode === 'GKP';
  const isDoubleGw =
    Boolean(player.is_double_gw) ||
    player.gw_fixture_status === 'DOUBLE' ||
    meta.gwFixtures.length >= 2;
  const priceLabel = formatPlayerPrice(player);
  const kit = resolveClubKitAsset(player, isGoalkeeper);
  const [imgSrc, setImgSrc] = React.useState(kit.src);

  React.useEffect(() => {
    setImgSrc(kit.src);
  }, [kit.src]);

  const xpValue = resolvePlayerXp(player);
  const effectiveCeiling = Math.max(XP_STRENGTH_BASELINE_CEILING, xpScaleCeiling);
  const xpStrengthPct =
    meta.cardState !== 'finished' ? resolvePlayerXpStrengthPct(xpValue, effectiveCeiling) : null;
  const xpTier = meta.cardState !== 'finished' ? resolvePlayerXpTier(xpValue) : null;

  const cardMetaTitle = [player.web_name, posCode, player.team_name, priceLabel]
    .filter(Boolean)
    .join(' · ');

  const handleImageError = () => {
    if (imgSrc !== kit.fallbackSrc) {
      setImgSrc(kit.fallbackSrc);
    }
  };

  return (
    <button
      type="button"
      onClick={() => onSelect?.(player)}
      title={`${cardMetaTitle} — click for player details`}
      data-card-state={meta.cardState}
      data-provisional={meta.hasProvisionalFixture ? 'true' : 'false'}
      data-bonus-confirmed={meta.bonusConfirmed ? 'true' : 'false'}
      data-pos={posCode || undefined}
      data-team={player.team_name ?? undefined}
      data-price={priceLabel || undefined}
      className={cn(
        'player-card-pitch',
        `is-state-${meta.cardState}`,
        meta.hasFinishedProvisionalFixture && 'is-provisional',
        isBenchCard && 'is-bench',
        player.is_captain && 'is-captain',
        isDoubleGw && 'has-double-fixture',
        className,
      )}
    >
      {player.is_captain ? (
        <span className="badge-cap" title="Captain" aria-label="Captain">
          C
        </span>
      ) : player.is_vice_captain ? (
        <span className="badge-vc" title="Vice-Captain" aria-label="Vice-Captain">
          V
        </span>
      ) : null}

      <div className="pitch-card-top">
        {posCode && (
          <span className="pitch-card-pos-watermark" aria-hidden="true">
            {posCode}
          </span>
        )}
        <img
          className="pitch-kit-img"
          src={imgSrc}
          alt={kit.alt}
          data-kit-code={kit.code}
          data-kit-variant={kit.variant}
          loading="eager"
          decoding="async"
          onError={handleImageError}
        />
      </div>

      <div className="pitch-card-body">
        <div className="pitch-card-name-band" title={player.web_name}>
          {player.web_name}
        </div>

        <div className="pitch-card-data-row">
          <FixtureDisplay player={player} fallbackGameweek={fallbackGameweek} meta={meta} />
          <PointsDisplay player={player} meta={meta} />
        </div>

        {xpStrengthPct !== null && xpValue !== null && xpTier !== null && (
          <span
            className="pitch-xp-bar-track"
            data-testid="player-xp-strength-bar"
            data-xp-value={xpValue.toFixed(2)}
            data-xp-strength-pct={xpStrengthPct.toFixed(1)}
            data-xp-scale-ceiling={effectiveCeiling.toFixed(2)}
            data-xp-tier={xpTier}
            aria-hidden="true"
          >
            <span
              className={cn('pitch-xp-bar-fill', `is-tier-${xpTier}`)}
              style={{ width: `${xpStrengthPct}%` }}
            />
          </span>
        )}
      </div>
    </button>
  );
}
