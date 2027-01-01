import * as React from 'react';
import {
  BarChart3,
  ChevronLeft,
  ChevronRight,
  Landmark,
  Pencil,
  RotateCcw,
  SlidersHorizontal,
  Sparkles,
} from 'lucide-react';
import { Badge } from '@/components/ui/Badge';
import { Button, IconButton } from '@/components/ui/Button';
import { cn } from '@/lib/cn';
import type { GameweekItem, SquadViewMode } from '@/types/domain';
import {
  resolveCanonicalGwStatus,
  type DemoModeContext,
  type GameweekBounds,
} from '../utils/myTeamSelectors';

export interface SquadControlBarProps {
  readonly demo: DemoModeContext;
  readonly bounds: GameweekBounds;
  readonly activeMode: SquadViewMode;
  readonly isDraftModified: boolean;
  readonly showToolbarResetBtn: boolean;
  readonly selectedGw: number;
  readonly gameweeks: readonly GameweekItem[];
  readonly selectedGwStatus: 'LIVE' | 'COMPLETED' | 'UPCOMING';
  readonly onSwitchMode: (mode: SquadViewMode) => void;
  readonly onOpenOptimalTab: () => void;
  readonly onSelectGw: (gw: number) => void;
  readonly onOpenEditDraft: () => void;
  readonly onOpenResetDraft: () => void;
  readonly onOpenCompare: () => void;
}

export function SquadControlBar({
  demo,
  bounds,
  activeMode,
  isDraftModified,
  showToolbarResetBtn,
  selectedGw,
  gameweeks,
  selectedGwStatus,
  onSwitchMode,
  onOpenOptimalTab,
  onSelectGw,
  onOpenEditDraft,
  onOpenResetDraft,
  onOpenCompare,
}: SquadControlBarProps) {
  const stripRef = React.useRef<HTMLDivElement | null>(null);
  const [scrollEdges, setScrollEdges] = React.useState<{ left: boolean; right: boolean }>({
    left: false,
    right: false,
  });

  const updateScrollEdges = React.useCallback(() => {
    const strip = stripRef.current;
    if (!strip) return;
    const maxScroll = Math.max(0, strip.scrollWidth - strip.clientWidth);
    const hasLeft = strip.scrollLeft > 4;
    const hasRight = maxScroll - strip.scrollLeft > 4;
    setScrollEdges((prev) =>
      prev.left === hasLeft && prev.right === hasRight ? prev : { left: hasLeft, right: hasRight },
    );
  }, []);

  const scrollGwIntoCenter = React.useCallback(
    (gwId: number, behavior: ScrollBehavior = 'smooth') => {
      const strip = stripRef.current;
      if (!strip) return;
      const activeBtn = strip.querySelector<HTMLButtonElement>(`[data-gw-id="${gwId}"]`);
      if (!activeBtn) return;
      const targetLeft = Math.max(
        0,
        activeBtn.offsetLeft - strip.clientWidth / 2 + activeBtn.clientWidth / 2,
      );
      if (typeof strip.scrollTo === 'function') {
        strip.scrollTo({ left: targetLeft, behavior });
      } else {
        strip.scrollLeft = targetLeft;
      }
      requestAnimationFrame(updateScrollEdges);
    },
    [updateScrollEdges],
  );

  React.useEffect(() => {
    scrollGwIntoCenter(selectedGw, 'smooth');
  }, [selectedGw, gameweeks.length, scrollGwIntoCenter]);

  React.useEffect(() => {
    const strip = stripRef.current;
    if (!strip) return;
    updateScrollEdges();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(updateScrollEdges);
    observer.observe(strip);
    return () => observer.disconnect();
  }, [updateScrollEdges, gameweeks.length]);

  const handleStripKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    const strip = stripRef.current;
    if (!strip) return;
    const buttons = Array.from(strip.querySelectorAll<HTMLButtonElement>('[data-gw-id]'));
    if (buttons.length === 0) return;
    const currIdx = buttons.indexOf(document.activeElement as HTMLButtonElement);
    if (currIdx < 0) return;

    let nextIdx: number | null = null;
    if (e.key === 'ArrowRight') nextIdx = Math.min(buttons.length - 1, currIdx + 1);
    else if (e.key === 'ArrowLeft') nextIdx = Math.max(0, currIdx - 1);
    else if (e.key === 'Home') nextIdx = 0;
    else if (e.key === 'End') nextIdx = buttons.length - 1;

    if (nextIdx !== null && nextIdx !== currIdx) {
      e.preventDefault();
      const targetBtn = buttons[nextIdx];
      if (!targetBtn) return;
      targetBtn.focus();
      const gwId = Number(targetBtn.dataset.gwId);
      if (Number.isFinite(gwId)) {
        scrollGwIntoCenter(gwId, 'smooth');
      }
    }
  };

  const handleStripWheel = (e: React.WheelEvent<HTMLDivElement>) => {
    const strip = stripRef.current;
    if (!strip) return;
    if (Math.abs(e.deltaY) > Math.abs(e.deltaX)) {
      strip.scrollLeft += e.deltaY;
      updateScrollEdges();
    }
  };

  const minGw = gameweeks[0]?.id ?? 1;
  const maxGw = gameweeks[gameweeks.length - 1]?.id ?? 38;

  return (
    <div
      data-slot="squad-control-bar"
      className="flex flex-col gap-2.5 border-b border-[#f2efe9]/[0.09] pb-3 xl:flex-row xl:items-center xl:justify-between xl:gap-3"
    >
      {/* Left: 3-Squad Mode Segmented Control */}
      <div className="flex flex-wrap items-center justify-between gap-2.5 xl:contents">
        <div
          role="tablist"
          aria-label="Squad views"
          className="grid w-full grid-cols-[minmax(0,1.2fr)_minmax(0,1.2fr)_minmax(0,0.82fr)] items-center gap-0.5 rounded-[7px] border border-[#f2efe9]/[0.1] bg-[#0e1310] p-0.5 sm:inline-flex sm:w-auto"
        >
          <button
            type="button"
            role="tab"
            aria-selected={activeMode === 'ACTUAL_FPL'}
            onClick={() => onSwitchMode('ACTUAL_FPL')}
            className={cn(
              'inline-flex h-8 items-center justify-center gap-1.5 rounded-[5px] px-2 font-body text-[12.5px] font-bold transition-colors cursor-pointer sm:px-3.5 sm:text-[13.5px]',
              activeMode === 'ACTUAL_FPL'
                ? 'border border-[#29bf80]/45 bg-[#1b231e] text-[#3fd697] shadow-[inset_0_1px_0_rgba(242,239,233,0.07)]'
                : 'border border-transparent text-[#9aa79f] hover:bg-[#f2efe9]/[0.04] hover:text-[#f2efe9]',
            )}
          >
            <Landmark className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span className="truncate">{demo.baselineLabel}</span>
          </button>

          <button
            type="button"
            role="tab"
            aria-selected={activeMode === 'EDITABLE_DRAFT'}
            onClick={() => onSwitchMode('EDITABLE_DRAFT')}
            className={cn(
              'inline-flex h-8 items-center justify-center gap-1.5 rounded-[5px] px-2 font-body text-[12.5px] font-bold transition-colors cursor-pointer sm:px-3.5 sm:text-[13.5px]',
              activeMode === 'EDITABLE_DRAFT'
                ? 'border border-[#dfa946]/50 bg-[#1b231e] text-[#ebc274] shadow-[inset_0_1px_0_rgba(242,239,233,0.07)]'
                : 'border border-transparent text-[#9aa79f] hover:bg-[#f2efe9]/[0.04] hover:text-[#f2efe9]',
            )}
          >
            <Pencil className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span className="truncate">Editable Draft</span>
            {isDraftModified && (
              <span
                className="h-1.5 w-1.5 shrink-0 rounded-full bg-[#dfa946]"
                title="Uncommitted local draft edits saved"
                aria-label="Modified draft indicator"
              />
            )}
          </button>

          <button
            type="button"
            role="tab"
            aria-selected={false}
            onClick={onOpenOptimalTab}
            title="Open Theoretical Optimal MILP solver workspace"
            className="inline-flex h-8 items-center justify-center gap-1.5 rounded-[5px] border border-transparent px-2 font-body text-[12.5px] font-bold text-[#9aa79f] transition-colors hover:bg-[#f2efe9]/[0.04] hover:text-[#f2efe9] cursor-pointer sm:px-3.5 sm:text-[13.5px]"
          >
            <Sparkles className="h-3.5 w-3.5 shrink-0 text-[#8a978f]" aria-hidden="true" />
            <span className="truncate">Optimal</span>
          </button>
        </div>

        {/* Actions */}
        <div className="flex w-full flex-wrap items-center gap-2 sm:w-auto xl:order-3">
          {showToolbarResetBtn && (
            <Button
              variant="warning"
              size="sm"
              onClick={onOpenResetDraft}
              className="flex-1 sm:flex-none"
            >
              <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Reset Draft</span>
            </Button>
          )}

          <Button
            variant="secondary"
            size="sm"
            onClick={onOpenEditDraft}
            className="flex-1 sm:flex-none"
          >
            <SlidersHorizontal className="h-3.5 w-3.5 text-[#b3beb7]" aria-hidden="true" />
            <span>Edit GW{bounds.actionableGw} Draft</span>
          </Button>

          <Button
            variant="secondary"
            size="sm"
            onClick={onOpenCompare}
            className="flex-1 sm:flex-none"
          >
            <BarChart3 className="h-3.5 w-3.5 text-[#b3beb7]" aria-hidden="true" />
            <span>Compare</span>
          </Button>
        </div>
      </div>

      {/* Center: Terrace Industrial Gameweek Selector (Active GW = Chamfered Warm-Chalk Stamp) */}
      <div className="flex min-w-0 items-center gap-2 xl:order-2">
        <div className="flex min-w-0 flex-1 items-center gap-0.5 rounded-[7px] border border-[#f2efe9]/[0.1] bg-[#0e1310] px-1 py-0.5 xl:flex-initial">
          <IconButton
            label="Previous Gameweek"
            size="sm"
            variant="ghost"
            disabled={selectedGw <= minGw}
            onClick={() => onSelectGw(Math.max(minGw, selectedGw - 1))}
          >
            <ChevronLeft className="h-4 w-4" aria-hidden="true" />
          </IconButton>

          <div className="relative min-w-0 flex-1 overflow-hidden xl:flex-initial">
            <div
              aria-hidden="true"
              data-edge-fade="left"
              className={cn(
                'pointer-events-none absolute inset-y-0 left-0 z-10 w-5 bg-gradient-to-r from-[#0e1310] via-[#0e1310]/85 to-transparent transition-opacity duration-150',
                scrollEdges.left ? 'opacity-100' : 'opacity-0',
              )}
            />
            <div
              aria-hidden="true"
              data-edge-fade="right"
              className={cn(
                'pointer-events-none absolute inset-y-0 right-0 z-10 w-5 bg-gradient-to-l from-[#0e1310] via-[#0e1310]/85 to-transparent transition-opacity duration-150',
                scrollEdges.right ? 'opacity-100' : 'opacity-0',
              )}
            />

            <div
              ref={stripRef}
              onScroll={updateScrollEdges}
              onKeyDown={handleStripKeyDown}
              onWheel={handleStripWheel}
              role="group"
              aria-label="Gameweek selector"
              className="fpl-gw-strip relative flex w-full items-center gap-1 overflow-x-auto px-2 xl:max-w-[304px] 2xl:max-w-[372px]"
            >
              {gameweeks.map((gw) => {
                const status = resolveCanonicalGwStatus(gw);
                const isSelected = gw.id === selectedGw;
                return (
                  <button
                    key={gw.id}
                    type="button"
                    data-gw-id={gw.id}
                    data-gw-status={status}
                    aria-pressed={isSelected}
                    aria-current={isSelected ? 'true' : undefined}
                    onClick={() => onSelectGw(gw.id)}
                    className={cn(
                      'inline-flex h-7 shrink-0 items-center gap-1 px-2.5 tabular-nums transition-colors cursor-pointer',
                      'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#29bf80]/75',
                      isSelected
                        ? 'fpl-chamfer-sm bg-[#f2efe9] pl-2.5 pr-3 font-display text-[13px] font-bold tracking-[0.03em] text-[#090c0a]'
                        : status === 'LIVE'
                          ? 'rounded-[4px] border border-[#e05263]/40 bg-[#e05263]/14 font-body text-[12.5px] font-bold text-[#f39aa4] hover:bg-[#e05263]/22'
                          : 'rounded-[4px] font-body text-[12.5px] font-bold text-[#a3b0a8] hover:bg-[#f2efe9]/[0.06] hover:text-[#f2efe9]',
                    )}
                  >
                    <span>GW{gw.id}</span>
                    {status === 'LIVE' && (
                      <span
                        className="h-1.5 w-1.5 rounded-full bg-[#e05263]"
                        aria-hidden="true"
                      />
                    )}
                    {status === 'COMPLETED' && !isSelected && (
                      <span className="text-[10px] text-[#29bf80]/80" aria-hidden="true">
                        ✓
                      </span>
                    )}
                  </button>
                );
              })}
            </div>
          </div>

          <IconButton
            label="Next Gameweek"
            size="sm"
            variant="ghost"
            disabled={selectedGw >= maxGw}
            onClick={() => onSelectGw(Math.min(maxGw, selectedGw + 1))}
          >
            <ChevronRight className="h-4 w-4" aria-hidden="true" />
          </IconButton>
        </div>

        <Badge
          tone={
            selectedGwStatus === 'LIVE'
              ? 'rose'
              : selectedGwStatus === 'COMPLETED'
                ? 'emerald'
                : 'neutral'
          }
          className="shrink-0 py-1"
        >
          {selectedGwStatus === 'LIVE' && (
            <span className="h-1.5 w-1.5 rounded-full bg-[#e05263]" aria-hidden="true" />
          )}
          <span className="hidden sm:inline">GW{selectedGw} </span>
          <span>{selectedGwStatus}</span>
        </Badge>
      </div>
    </div>
  );
}
