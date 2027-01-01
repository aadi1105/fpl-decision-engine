import { Lock, RefreshCw, Sparkles } from 'lucide-react';
import { Button } from '@/components/ui/Button';
import { cn } from '@/lib/cn';
import type { SeasonStateResponse } from '@/types/domain';
import type { DemoModeContext, GameweekBounds } from '../utils/myTeamSelectors';

export type AppTab = 'my-team' | 'optimizer' | 'mini-league' | 'explorer' | 'model-audit';

const NAV_ITEMS: readonly { readonly id: AppTab; readonly label: string }[] = [
  { id: 'optimizer', label: 'Optimal (MILP)' },
  { id: 'my-team', label: 'My Team' },
  { id: 'mini-league', label: 'Mini-League' },
  { id: 'explorer', label: 'Player Explorer' },
  { id: 'model-audit', label: 'Model Audit' },
];

export interface TopNavHeaderProps {
  readonly activeTab: AppTab;
  readonly onSelectTab: (tab: AppTab) => void;
  readonly seasonState?: SeasonStateResponse | null;
  readonly demo: DemoModeContext;
  readonly bounds: GameweekBounds;
  readonly isSyncing: boolean;
  readonly syncFeedback?: string | null;
  readonly onManualSync: () => void;
}

export function TopNavHeader({
  activeTab,
  onSelectTab,
  seasonState,
  demo,
  bounds,
  isSyncing,
  syncFeedback,
  onManualSync,
}: TopNavHeaderProps) {
  const isLive =
    typeof seasonState?.is_live === 'boolean'
      ? seasonState.is_live
      : Boolean(seasonState?.status === 'GAMEWEEK_LIVE' && seasonState?.active_gameweek != null);
  const banner = seasonState?.demo_banner;
  const showDemoBanner = demo.isAnyDemo;

  const statusTextCompact = isLive
    ? `GW${bounds.activeGw} LIVE`
    : `GW${bounds.confirmedGw}→${bounds.actionableGw}`;
  const statusTextFull = isLive
    ? `GW${bounds.activeGw} LIVE → GW${bounds.actionableGw}`
    : `GW${bounds.confirmedGw} → GW${bounds.actionableGw} UPCOMING`;

  const demoBadgeLabel =
    banner?.badge ??
    (seasonState?.snapshot_is_stale || banner?.is_stale
      ? 'STALE PUBLIC SNAPSHOT'
      : demo.isPublicSnapshotDemo
        ? 'PUBLIC DATA DEMO'
        : 'OFFLINE DEMO');

  return (
    <>
      <header className="sticky top-0 z-40 border-b border-[#f2efe9]/[0.1] bg-[#090c0a]/96 backdrop-blur-sm">
        <div className="mx-auto flex max-w-[var(--workspace-max-width)] flex-wrap items-center justify-between gap-x-2 px-3 sm:gap-x-4 sm:px-5 lg:flex-nowrap lg:px-6 xl:px-8">
          {/* Terrace Industrial Crest & Wordmark (order 1) */}
          <div className="order-1 flex h-13 shrink-0 items-center gap-2 sm:gap-2.5">
            <span className="fpl-chamfer-sm inline-flex h-6.5 items-center bg-[#29bf80] pl-1.5 pr-2 font-display text-[12px] font-bold tracking-[0.06em] text-[#06150e] sm:h-7 sm:pl-2 sm:pr-2.5 sm:text-[13px]">
              FPL
            </span>
            <div className="flex items-baseline gap-2 whitespace-nowrap">
              <span className="font-display text-[15px] font-bold uppercase tracking-[0.025em] text-[#f2efe9] sm:text-[19.5px] sm:tracking-[0.04em]">
                Decision Engine
              </span>
              <span className="hidden font-mono text-[11px] font-bold tracking-[0.06em] text-[#8a978f] sm:inline">
                // 26/27
              </span>
            </div>
          </div>

          {/* Primary Navigation — single responsive <nav> across phone, tablet, laptop & monitor */}
          <nav
            aria-label="Primary sections"
            className="fpl-gw-strip order-3 -mx-3 flex w-[calc(100%+1.5rem)] items-center justify-between overflow-x-auto border-t border-[#f2efe9]/[0.07] bg-[#0e1310]/96 px-2 py-1 sm:-mx-5 sm:w-[calc(100%+2.5rem)] sm:justify-start sm:gap-1 sm:px-5 lg:order-2 lg:mx-0 lg:w-auto lg:overflow-visible lg:border-t-0 lg:bg-transparent lg:px-0 lg:py-0"
          >
            {NAV_ITEMS.map((item) => {
              const isActive = activeTab === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  aria-current={isActive ? 'page' : undefined}
                  onClick={() => onSelectTab(item.id)}
                  className={cn(
                    'relative inline-flex items-center justify-center rounded-[5px] px-2 py-1.5 font-body text-[12.5px] font-bold tracking-[0.01em] transition-colors cursor-pointer whitespace-nowrap sm:px-3 lg:h-13 lg:rounded-none lg:px-2.5 lg:text-[13.5px] xl:px-3 2xl:px-4 2xl:text-[14.5px]',
                    'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#29bf80]/75',
                    isActive
                      ? 'bg-[#1b231e] text-[#f2efe9] lg:bg-transparent lg:text-[#f2efe9]'
                      : 'text-[#92a098] hover:bg-[#f2efe9]/[0.04] hover:text-[#f2efe9] lg:hover:bg-transparent lg:hover:text-[#f2efe9]',
                  )}
                >
                  <span>{item.label}</span>
                  {isActive && (
                    <span
                      aria-hidden="true"
                      className="pointer-events-none absolute inset-x-1.5 bottom-0 h-[2.5px] bg-[#29bf80] lg:inset-x-2"
                    />
                  )}
                </button>
              );
            })}
          </nav>

          {/* Live Status & Sync Controls (order 2 on phone/tablet, order 3 on desktop) */}
          <div className="order-2 flex h-13 shrink-0 items-center gap-1.5 sm:gap-2 lg:order-3">
            <div className="inline-flex items-center gap-1.5 rounded-[5px] border border-[#f2efe9]/[0.1] bg-[#131715] px-2 py-1 font-mono text-[10px] font-bold tracking-[0.03em] text-[#d6ded9] whitespace-nowrap sm:px-2.5 sm:text-[11px] sm:tracking-[0.04em]">
              <span
                className={cn(
                  'h-1.5 w-1.5 shrink-0 rounded-full',
                  isLive ? 'bg-[#e05263]' : 'bg-[#29bf80]',
                )}
                style={isLive ? { animation: 'fpl-live-pulse 1.5s infinite' } : undefined}
                aria-hidden="true"
              />
              <span className="tabular-nums sm:hidden">{statusTextCompact}</span>
              <span className="hidden tabular-nums sm:inline">{statusTextFull}</span>
            </div>

            {demo.syncDisabled ? (
              <span
                title="Live FPL API sync is disabled in demo mode"
                className="inline-flex h-7 items-center gap-1 rounded-[5px] border border-[#f2efe9]/[0.09] bg-[#131715] px-2 font-mono text-[10px] font-bold text-[#92a098] whitespace-nowrap sm:h-8 sm:gap-1.5 sm:px-2.5 sm:text-[11px]"
              >
                <Lock className="h-3 w-3 shrink-0 text-[#7e8b83]" aria-hidden="true" />
                <span className="sm:hidden">Demo</span>
                <span className="hidden sm:inline">Sync Disabled (Demo)</span>
              </span>
            ) : (
              <Button
                variant="secondary"
                size="sm"
                loading={isSyncing}
                onClick={onManualSync}
                title="Synchronise official FPL squads, fixtures, and live scores"
              >
                {!isSyncing && <RefreshCw className="h-3.5 w-3.5 text-[#3fd697]" aria-hidden="true" />}
                <span>Sync FPL</span>
              </Button>
            )}
          </div>
        </div>
      </header>

      {/* Optional Sync Feedback Notice */}
      {syncFeedback && (
        <div className="mx-auto mt-2.5 max-w-[var(--workspace-max-width)] px-3 sm:px-5 lg:px-6 xl:px-8">
          <div className="flex items-center gap-2 rounded-[7px] border border-[#f2efe9]/[0.09] border-l-[3px] border-l-[#29bf80] bg-[#131715] px-3.5 py-2 font-body text-[13px] font-semibold text-[#e2e7e3]">
            <Sparkles className="h-3.5 w-3.5 shrink-0 text-[#3fd697]" aria-hidden="true" />
            <span>{syncFeedback}</span>
          </div>
        </div>
      )}

      {/* Editorial-Accented Demo Notice Strip */}
      {showDemoBanner && (
        <div className="mx-auto mt-2.5 max-w-[var(--workspace-max-width)] px-3 sm:px-5 lg:px-6 xl:px-8">
          <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 rounded-[7px] border border-[#f2efe9]/[0.09] border-l-[3px] border-l-[#dfa946] bg-[#131715] px-3.5 py-2">
            <span className="shrink-0 font-mono text-[11px] font-bold uppercase tracking-[0.08em] text-[#ebc274]">
              {demoBadgeLabel}
            </span>
            {banner?.title && (
              <span className="font-body text-[13.5px] font-bold text-[#ebc274]">
                {banner.title}
              </span>
            )}
            <span className="hidden text-[#4c5951] sm:inline" aria-hidden="true">
              //
            </span>
            <p className="font-body text-[13.5px] font-medium leading-snug text-[#c0cbc4]">
              {banner?.message ??
                (demo.isPublicSnapshotDemo
                  ? 'PUBLIC DATA DEMO — Real FPL players and fixtures. Fictional manager squad (Decision XI). Model-estimated projections.'
                  : 'Offline demonstration environment with sample fixtures and model-estimated projections.')}
            </p>
          </div>
        </div>
      )}
    </>
  );
}
