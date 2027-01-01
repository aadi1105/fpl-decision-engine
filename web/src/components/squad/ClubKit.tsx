import { cn } from '@/lib/cn';
import { resolveClubKitAsset, type KitLookupInput } from '@/lib/kits';

export type ClubKitSize = 'xs' | 'sm' | 'md' | 'lg';

const SIZE_CLASS: Record<ClubKitSize, string> = {
  xs: 'h-5 w-5',
  sm: 'h-7 w-7',
  md: 'h-9 w-9',
  lg: 'h-16 w-16',
};

export interface ClubKitProps {
  readonly club: string | KitLookupInput | null | undefined;
  readonly isGoalkeeper?: boolean;
  readonly size?: ClubKitSize;
  readonly className?: string;
}

/**
 * Shared club jersey component backed by promoted Candidate v3 SVG assets.
 * Reused across My Team, Optimizer diagnostics, Player Explorer, and Model Audit.
 */
export function ClubKit({ club, isGoalkeeper = false, size = 'md', className }: ClubKitProps) {
  const kit = resolveClubKitAsset(club, isGoalkeeper);
  return (
    <img
      src={kit.src}
      alt={kit.alt}
      loading="lazy"
      decoding="async"
      className={cn(
        'shrink-0 object-contain drop-shadow-[0_3px_8px_rgba(0,0,0,0.48)]',
        SIZE_CLASS[size],
        className,
      )}
    />
  );
}
