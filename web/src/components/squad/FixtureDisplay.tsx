import * as React from 'react';
import { cn } from '@/lib/cn';
import {
  resolvePitchCardFixtureMeta,
  type PitchCardFixtureMeta,
} from '@/lib/squad/playerCardSemantics';
import type { SquadPlayer } from '@/types/domain';

export interface FixtureDisplayProps {
  readonly player: SquadPlayer;
  readonly fallbackGameweek?: number | null;
  readonly meta?: PitchCardFixtureMeta;
  readonly className?: string;
}

/**
 * Renders the compact player-card fixture line preserving single, double (DGW),
 * blank (BGW), live, finished, and TBD fixture states.
 */
export function FixtureDisplay({
  player,
  fallbackGameweek,
  meta: providedMeta,
  className,
}: FixtureDisplayProps) {
  const meta = providedMeta ?? resolvePitchCardFixtureMeta(player);
  const gwNum = player.fixture_gw ?? fallbackGameweek ?? null;
  const gwLabel = gwNum ? `GW${gwNum}` : 'GW';
  const gwFxStatus = player.gw_fixture_status ?? null;
  const { gwFixtures, perFixtureStatuses } = meta;

  if (player.is_blank_gw || gwFxStatus === 'BLANK') {
    return (
      <div
        className={cn('pitch-card-fixture-line fixture-blank', className)}
        data-fx-status="BLANK"
        title={`Blank Gameweek (${gwLabel}) — no fixture scheduled`}
      >
        BLANK
      </div>
    );
  }

  if (player.is_double_gw || gwFxStatus === 'DOUBLE' || gwFixtures.length >= 2) {
    const fullTitle = player.fixture_display
      ? `${player.fixture_display} (${gwLabel} Double)`
      : `Double Gameweek (${gwLabel})`;

    if (gwFixtures.length >= 2) {
      return (
        <div
          className={cn('pitch-card-fixture-line fixture-double', className)}
          data-fx-type="DOUBLE"
          title={fullTitle}
        >
          {gwFixtures.map((fx, idx) => {
            const status = perFixtureStatuses[idx] ?? 'UPCOMING';
            const ha = fx.is_home ? 'H' : 'A';
            const haClass = fx.is_home ? 'is-home' : 'is-away';
            const label = `${fx.opponent_short} (${ha})`;

            return (
              <React.Fragment key={`${fx.opponent_short}-${ha}-${idx}`}>
                {idx > 0 && (
                  <span className="pitch-fx-sep" aria-hidden="true">
                    ·
                  </span>
                )}
                {status === 'LIVE' ? (
                  <span
                    className={cn('pitch-fx-item is-live', haClass)}
                    data-fx-status="LIVE"
                    title={`${gwLabel} Live: ${label}`}
                  >
                    <span className="pitch-fx-dot is-live" aria-hidden="true" />
                    {label}
                  </span>
                ) : status === 'FINISHED_PROVISIONAL' ? (
                  <span
                    className={cn('pitch-fx-item is-provisional', haClass)}
                    data-fx-status="FINISHED_PROVISIONAL"
                    title={`${gwLabel} Provisional FT (bonus pending official confirmation): ${label}`}
                  >
                    <span>{label}</span>
                    <span className="pitch-fx-prov-tag">PROV</span>
                  </span>
                ) : status === 'POSTPONED' ? (
                  <span
                    className={cn('pitch-fx-item is-postponed', haClass)}
                    data-fx-status="POSTPONED"
                    title={`${gwLabel} Postponed: ${label}`}
                  >
                    <span>{label}</span>
                    <span className="pitch-fx-ppd-tag">PPD</span>
                  </span>
                ) : status === 'FINISHED' ? (
                  <span
                    className={cn('pitch-fx-item is-finished', haClass)}
                    data-fx-status="FINISHED"
                    title={`${gwLabel} Finished: ${label}`}
                  >
                    {label} ✓
                  </span>
                ) : (
                  <span
                    className={cn('pitch-fx-item is-upcoming', haClass)}
                    data-fx-status="UPCOMING"
                    title={`${gwLabel} Upcoming: ${label}`}
                  >
                    {label}
                  </span>
                )}
              </React.Fragment>
            );
          })}
        </div>
      );
    }

    return (
      <div
        className={cn('pitch-card-fixture-line fixture-double', className)}
        data-fx-type="DOUBLE"
        title={fullTitle}
      >
        {player.fixture_display ?? `DGW · ${gwLabel}`}
      </div>
    );
  }

  if (gwFixtures.length === 1) {
    const fx = gwFixtures[0]!;
    const status = perFixtureStatuses[0] ?? 'UPCOMING';
    const ha = fx.is_home ? 'H' : 'A';
    const venueClass = fx.is_home ? 'fixture-home' : 'fixture-away';
    const shortDisp = fx.opponent_short
      ? `${fx.opponent_short} (${ha})`
      : (fx.opponent ?? fx.display ?? player.fixture_display ?? 'TBD');
    const fullDisp = fx.display ?? player.fixture_display ?? shortDisp;
    const fdrHint = fx.difficulty ? ` · FDR ${fx.difficulty}` : '';

    const titlePrefix =
      status === 'LIVE'
        ? `${gwLabel} Live: `
        : status === 'FINISHED_PROVISIONAL'
          ? `${gwLabel} Provisional FT (bonus pending official confirmation): `
          : status === 'POSTPONED'
            ? `${gwLabel} Postponed: `
            : status === 'FINISHED'
              ? `${gwLabel} Finished: `
              : `${gwLabel}: `;

    return (
      <div
        className={cn(
          'pitch-card-fixture-line',
          venueClass,
          status === 'FINISHED_PROVISIONAL' && 'is-provisional',
          status === 'POSTPONED' && 'is-postponed',
          className,
        )}
        data-fx-status={status}
        title={`${titlePrefix}${fullDisp}${fdrHint}`}
      >
        {status === 'LIVE' && <span className="pitch-fx-dot is-live" aria-hidden="true" />}
        <span>{shortDisp}</span>
        {status === 'FINISHED_PROVISIONAL' && (
          <span className="pitch-fx-prov-tag" aria-label="Provisional full time">
            PROV
          </span>
        )}
        {status === 'POSTPONED' && (
          <span className="pitch-fx-ppd-tag" aria-label="Postponed">
            PPD
          </span>
        )}
      </div>
    );
  }

  if (player.fixture_display) {
    const isHome = player.fixture_display.includes('· H') || player.fixture_display.includes('(H)');
    const compact = player.fixture_display
      .replace(/^[A-Z]{2,4}\s+vs\s+/i, '')
      .replace(/\s*·\s*([HA])$/, ' ($1)');
    return (
      <div
        className={cn('pitch-card-fixture-line', isHome ? 'fixture-home' : 'fixture-away', className)}
        title={`${gwLabel}: ${player.fixture_display}`}
      >
        <span>{compact}</span>
      </div>
    );
  }

  return (
    <div
      className={cn('pitch-card-fixture-line fixture-tbd', className)}
      data-fx-status="TBD"
      title={`${gwLabel} fixture data unavailable`}
    >
      {gwLabel} · TBD
    </div>
  );
}
