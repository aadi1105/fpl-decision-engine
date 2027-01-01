import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { PlayerCard } from '@/components/squad/PlayerCard';
import { CLUB_KIT_ASSETS, CLUB_KIT_FALLBACK, resolveClubKitAsset } from '@/lib/kits';
import {
  resolvePlayerXpStrengthPct,
  resolvePlayerXpTier,
  resolveSquadXpScaleCeiling,
  XP_STRENGTH_BASELINE_CEILING,
} from '@/lib/squad/playerCardSemantics';
import type { SquadPlayer } from '@/types/domain';

describe('Club kit resolution', () => {
  it('maps all 20 clubs to promoted local v3 outfield and goalkeeper SVG assets', () => {
    expect(Object.keys(CLUB_KIT_ASSETS)).toHaveLength(20);
    expect(resolveClubKitAsset({ team_name: 'ARS' }, false)).toMatchObject({
      code: 'ARS',
      variant: 'home',
      src: '/static/assets/kits/ars-home.svg',
      isFallback: false,
    });
    expect(resolveClubKitAsset({ team_name: 'ARS' }, true)).toMatchObject({
      code: 'ARS',
      variant: 'gk',
      src: '/static/assets/kits/ars-gk.svg',
      isFallback: false,
    });
    expect(resolveClubKitAsset({ team_id: 15 }, false).src).toBe('/static/assets/kits/mci-home.svg');
  });

  it('falls back to generic shirts for unknown clubs', () => {
    expect(resolveClubKitAsset({ team_name: 'XYZ' }, false)).toMatchObject({
      src: CLUB_KIT_FALLBACK.home,
      isFallback: true,
    });
    expect(resolveClubKitAsset({ team_name: 'XYZ' }, true)).toMatchObject({
      src: CLUB_KIT_FALLBACK.gk,
      isFallback: true,
    });
  });
});

describe('PlayerCard, FixtureDisplay, and PointsDisplay', () => {
  it('renders an upcoming starter with captain badge, home fixture, projected xP, and v3 outfield shirt', async () => {
    const user = userEvent.setup();
    const onSelect = vi.fn();
    const player: SquadPlayer = {
      id: 10,
      web_name: 'Saka',
      position: 'MID',
      team_name: 'ARS',
      now_cost_str: '£10.2m',
      is_starter: true,
      is_captain: true,
      projected_xp: 6.42,
      fixture_gw: 14,
      fixture_status: 'NOT_STARTED',
      gw_fixtures: [{ opponent_short: 'FUL', is_home: true, difficulty: 2, status: 'UPCOMING' }],
    };

    render(<PlayerCard player={player} onSelect={onSelect} />);

    const card = screen.getByRole('button', { name: /Saka/i });
    expect(card).toHaveAttribute('data-card-state', 'upcoming');
    expect(card).toHaveClass('is-state-upcoming');
    expect(card).not.toHaveClass('is-bench');

    expect(screen.getByLabelText('Captain')).toHaveTextContent('C');
    expect(screen.getByText('FUL (H)')).toBeInTheDocument();
    expect(screen.getByText('6.42 xP')).toBeInTheDocument();

    // V3 split-row composition: fixture & xP share .pitch-card-data-row, bar sits at bottom of .pitch-card-body
    const body = card.querySelector('.pitch-card-body');
    const dataRow = card.querySelector('.pitch-card-data-row');
    expect(body).not.toBeNull();
    expect(dataRow).not.toBeNull();
    expect(dataRow?.querySelector('.pitch-card-fixture-line')).toHaveTextContent('FUL (H)');
    expect(dataRow?.querySelector('.pitch-card-points-band')).toHaveTextContent('6.42 xP');
    expect(body?.lastElementChild).toHaveAttribute('data-testid', 'player-xp-strength-bar');

    const img = screen.getByAltText('Arsenal home shirt');
    expect(img).toHaveAttribute('src', '/static/assets/kits/ars-home.svg');

    await user.click(card);
    expect(onSelect).toHaveBeenCalledWith(player);
  });

  it('renders a live player with live actual points, secondary pre-match xP, and vice-captain badge', () => {
    const player: SquadPlayer = {
      id: 11,
      web_name: 'Haaland',
      position: 'FWD',
      team_name: 'MCI',
      is_starter: true,
      is_vice_captain: true,
      actual_pts: 9,
      projected_xp: 7.15,
      fixture_gw: 14,
      fixture_status: 'LIVE',
      gw_fixtures: [{ opponent_short: 'BRE', is_home: false, status: 'LIVE' }],
    };

    render(<PlayerCard player={player} />);

    const card = screen.getByRole('button', { name: /Haaland/i });
    expect(card).toHaveAttribute('data-card-state', 'live');
    expect(screen.getByLabelText('Vice-Captain')).toHaveTextContent('V');
    expect(screen.getByText('BRE (A)')).toBeInTheDocument();
    expect(screen.getByText('9 pts')).toBeInTheDocument();
    expect(screen.getByText('7.15 xP')).toBeInTheDocument();
  });

  it('renders a finished goalkeeper with GK shirt, doubled captain points, and omits pre-match xP', () => {
    const player: SquadPlayer = {
      id: 12,
      web_name: 'Raya',
      position: 'GKP',
      team_name: 'ARS',
      is_starter: true,
      is_captain: true,
      actual_pts: 6,
      projected_xp: 4.18,
      fixture_gw: 13,
      fixture_status: 'FINISHED',
      gw_fixtures: [{ opponent_short: 'EVE', is_home: true, status: 'FINISHED' }],
    };

    render(<PlayerCard player={player} />);

    const card = screen.getByRole('button', { name: /Raya/i });
    expect(card).toHaveAttribute('data-card-state', 'finished');
    expect(screen.getByAltText('Arsenal goalkeeper shirt')).toHaveAttribute(
      'src',
      '/static/assets/kits/ars-gk.svg',
    );
    expect(screen.getByText('12 pts')).toBeInTheDocument();
    expect(screen.queryByText('4.18 xP')).not.toBeInTheDocument();
  });

  it('keeps mixed Double Gameweek cards in active live state with both fixtures displayed', () => {
    const player: SquadPlayer = {
      id: 13,
      web_name: 'Wirtz',
      position: 'MID',
      team_name: 'LIV',
      is_starter: true,
      actual_pts: 7,
      projected_xp: 8.94,
      is_double_gw: true,
      gw_fixture_status: 'DOUBLE',
      fixture_gw: 14,
      gw_fixtures: [
        { opponent_short: 'CHE', is_home: false, status: 'FINISHED' },
        { opponent_short: 'NEW', is_home: true, status: 'UPCOMING' },
      ],
    };

    render(<PlayerCard player={player} />);

    const card = screen.getByRole('button', { name: /Wirtz/i });
    expect(card).toHaveAttribute('data-card-state', 'live');
    expect(screen.getByText('CHE (A) ✓')).toBeInTheDocument();
    expect(screen.getByText('NEW (H)')).toBeInTheDocument();
    expect(screen.getByText('7 pts')).toBeInTheDocument();
    expect(screen.getByText('8.94 xP')).toBeInTheDocument();
  });

  it('renders Blank Gameweek bench appearance and falls back to generic kit on image load error', () => {
    const player: SquadPlayer = {
      id: 14,
      web_name: 'Palmer',
      position: 'MID',
      team_name: 'CHE',
      is_starter: false,
      is_blank_gw: true,
      gw_fixture_status: 'BLANK',
      fixture_gw: 14,
      fixture_status: 'BLANK',
      projected_xp: 0,
    };

    render(<PlayerCard player={player} />);

    const card = screen.getByRole('button', { name: /Palmer/i });
    expect(card).toHaveClass('is-bench');
    expect(screen.getByText('BLANK')).toBeInTheDocument();
    expect(screen.getByText('0.00 xP')).toBeInTheDocument();

    const img = screen.getByAltText('Chelsea home shirt');
    fireEvent.error(img);
    expect(img).toHaveAttribute('src', CLUB_KIT_FALLBACK.home);

    const zeroBar = screen.getByTestId('player-xp-strength-bar');
    expect(zeroBar).toHaveAttribute('data-xp-value', '0.00');
    expect(zeroBar).toHaveAttribute('data-xp-strength-pct', '0.0');
    expect(zeroBar).toHaveAttribute('data-xp-scale-ceiling', '8.00');
    expect(zeroBar).toHaveAttribute('data-xp-tier', 'low');
    expect(zeroBar.querySelector('.pitch-xp-bar-fill')).toHaveClass('is-tier-low');
  });

  it('maps xP strength-bar semantic tiers accurately across the 3.00 and 4.00 boundaries', () => {
    expect(resolvePlayerXpTier(null)).toBeNull();
    expect(resolvePlayerXpTier(Number.NaN)).toBeNull();
    expect(resolvePlayerXpTier(0)).toBe('low');
    expect(resolvePlayerXpTier(2.85)).toBe('low');
    expect(resolvePlayerXpTier(2.99)).toBe('low');
    expect(resolvePlayerXpTier(3.0)).toBe('medium');
    expect(resolvePlayerXpTier(3.55)).toBe('medium');
    expect(resolvePlayerXpTier(3.99)).toBe('medium');
    expect(resolvePlayerXpTier(4.0)).toBe('high');
    expect(resolvePlayerXpTier(5.44)).toBe('high');

    const basePlayer: SquadPlayer = {
      id: 30,
      web_name: 'BoundaryTest',
      position: 'MID',
      team_name: 'BOU',
      is_starter: true,
      fixture_gw: 14,
      fixture_status: 'NOT_STARTED',
      gw_fixtures: [{ opponent_short: 'HUL', is_home: true, status: 'UPCOMING' }],
    };

    const { rerender } = render(
      <PlayerCard player={{ ...basePlayer, projected_xp: 2.99 }} xpScaleCeiling={8} />,
    );
    let bar = screen.getByTestId('player-xp-strength-bar');
    expect(bar).toHaveAttribute('data-xp-tier', 'low');
    expect(bar.querySelector('.pitch-xp-bar-fill')).toHaveClass('is-tier-low');

    rerender(<PlayerCard player={{ ...basePlayer, projected_xp: 3.0 }} xpScaleCeiling={8} />);
    bar = screen.getByTestId('player-xp-strength-bar');
    expect(bar).toHaveAttribute('data-xp-tier', 'medium');
    expect(bar.querySelector('.pitch-xp-bar-fill')).toHaveClass('is-tier-medium');

    rerender(<PlayerCard player={{ ...basePlayer, projected_xp: 3.99 }} xpScaleCeiling={8} />);
    bar = screen.getByTestId('player-xp-strength-bar');
    expect(bar).toHaveAttribute('data-xp-tier', 'medium');
    expect(bar.querySelector('.pitch-xp-bar-fill')).toHaveClass('is-tier-medium');

    rerender(<PlayerCard player={{ ...basePlayer, projected_xp: 4.0 }} xpScaleCeiling={8} />);
    bar = screen.getByTestId('player-xp-strength-bar');
    expect(bar).toHaveAttribute('data-xp-tier', 'high');
    expect(bar.querySelector('.pitch-xp-bar-fill')).toHaveClass('is-tier-high');
  });

  it('scales the xP strength bar consistently across starters and bench without exaggerating small gaps', () => {
    const starter: SquadPlayer = {
      id: 21,
      web_name: 'Tavernier',
      position: 'MID',
      team_name: 'BOU',
      is_starter: true,
      is_captain: true,
      projected_xp: 5.44,
      fixture_gw: 14,
      fixture_status: 'NOT_STARTED',
      gw_fixtures: [{ opponent_short: 'HUL', is_home: true, status: 'UPCOMING' }],
    };
    const benchSub: SquadPlayer = {
      id: 22,
      web_name: 'Mfuni',
      position: 'DEF',
      team_name: 'COV',
      is_starter: false,
      projected_xp: 2.85,
      fixture_gw: 14,
      fixture_status: 'NOT_STARTED',
      gw_fixtures: [{ opponent_short: 'MUN', is_home: false, status: 'UPCOMING' }],
    };

    const ceiling = resolveSquadXpScaleCeiling([starter, benchSub]);
    expect(ceiling).toBe(XP_STRENGTH_BASELINE_CEILING);
    expect(resolvePlayerXpStrengthPct(5.44, ceiling)).toBe(68.0);
    expect(resolvePlayerXpStrengthPct(2.85, ceiling)).toBe(35.6);

    // Double Gameweek squad exceeding 8.00 xP expands ceiling uniformly for all players
    const dgwCeiling = resolveSquadXpScaleCeiling([
      starter,
      { ...benchSub, projected_xp: 10.0 },
    ]);
    expect(dgwCeiling).toBe(10.0);
    expect(resolvePlayerXpStrengthPct(5.44, dgwCeiling)).toBe(54.4);
    expect(resolvePlayerXpStrengthPct(10.0, dgwCeiling)).toBe(100.0);

    const { rerender } = render(<PlayerCard player={starter} xpScaleCeiling={ceiling} />);
    const starterBar = screen.getByTestId('player-xp-strength-bar');
    expect(starterBar).toHaveAttribute('data-xp-strength-pct', '68.0');
    expect(starterBar).toHaveAttribute('data-xp-scale-ceiling', '8.00');
    expect(screen.getByRole('button', { name: /Tavernier/i })).toHaveClass('is-captain');

    rerender(<PlayerCard player={benchSub} xpScaleCeiling={ceiling} />);
    const benchBar = screen.getByTestId('player-xp-strength-bar');
    expect(benchBar).toHaveAttribute('data-xp-strength-pct', '35.6');
    expect(benchBar).toHaveAttribute('data-xp-scale-ceiling', '8.00');

    // Finished cards omit pre-match xP strength bar
    rerender(
      <PlayerCard
        player={{
          ...starter,
          actual_pts: 8,
          fixture_status: 'FINISHED',
          gw_fixtures: [{ opponent_short: 'HUL', is_home: true, status: 'FINISHED' }],
        }}
        xpScaleCeiling={ceiling}
      />,
    );
    expect(screen.queryByTestId('player-xp-strength-bar')).not.toBeInTheDocument();
  });
});
