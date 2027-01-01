import { Ticket } from 'lucide-react';
import { SectionHeader } from '@/components/ui/SurfacePrimitives';
import { cn } from '@/lib/cn';
import type { SeasonChipStatus, SeasonHistoryResponse } from '@/types/domain';
import type { DemoModeContext } from '../utils/myTeamSelectors';

export interface SeasonChipsSectionProps {
  readonly seasonHistory?: SeasonHistoryResponse | null;
  readonly demo: DemoModeContext;
}

const DEFAULT_CHIPS: readonly SeasonChipStatus[] = [
  { label: 'Wildcard', status: 'AVAILABLE' },
  { label: 'Free Hit', status: 'AVAILABLE' },
  { label: 'Bench Boost', status: 'AVAILABLE' },
  { label: 'Triple Captain', status: 'AVAILABLE' },
];

export function SeasonChipsSection({ seasonHistory, demo }: SeasonChipsSectionProps) {
  const chips =
    seasonHistory?.chips_status && seasonHistory.chips_status.length > 0
      ? seasonHistory.chips_status
      : DEFAULT_CHIPS;

  return (
    <section
      data-slot="season-chips-section"
      className="fpl-panel overflow-hidden rounded-[10px]"
    >
      <div className="px-3.5 pt-2.5 pb-2">
        <SectionHeader
          title="Season Chips"
          icon={<Ticket className="h-3.5 w-3.5 text-[#9aa79f]" aria-hidden="true" />}
          meta={demo.isPublicSnapshotDemo ? 'Demo' : 'Official'}
          className="border-b-0 pb-0"
        />
      </div>

      <div className="grid grid-cols-2 divide-x divide-y divide-[#f2efe9]/[0.07] border-t border-[#f2efe9]/[0.08] bg-[#0e1310] sm:grid-cols-4 sm:divide-y-0 xl:grid-cols-2 xl:divide-y">
        {chips.map((chip) => {
          const upper = chip.status.toUpperCase();
          const isUnavailable = chip.is_available === false || upper.includes('UNAVAILABLE');
          const isUsed = !isUnavailable && upper.startsWith('USED');

          return (
            <div key={chip.label} className="px-3 py-2">
              <div className="font-body text-[11px] font-semibold text-[#8c9991]">
                {chip.label}
              </div>
              <div
                className={cn(
                  'mt-0.5 font-body text-[12.5px] font-extrabold uppercase tracking-[0.02em]',
                  isUnavailable
                    ? 'text-[#8a978f]'
                    : isUsed
                      ? 'text-[#ebc274]'
                      : 'text-[#3fd697]',
                )}
              >
                {chip.status}
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}
