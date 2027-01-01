import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/Dialog';
import { PlayerProfileView } from '@/features/my-team/components/player-dialog/PlayerProfileView';
import { usePlayerDetailQuery } from '@/features/my-team/hooks/useMyTeamQueries';
import type { DemoModeContext } from '@/features/my-team/utils/myTeamSelectors';

export interface PlayerDetailDialogSubject {
  readonly id: number;
  readonly web_name: string;
  readonly position?: string | null;
  readonly team_name?: string | null;
}

export interface PlayerDetailDialogProps {
  readonly open: boolean;
  readonly onOpenChange: (open: boolean) => void;
  readonly player: PlayerDetailDialogSubject | null;
  readonly demo: DemoModeContext;
}

/**
 * Shared player-detail modal wrapping Milestone 2's PlayerProfileView.
 * Reused across Player Explorer and Model Audit so every screen shares one
 * authoritative player-detail experience and TanStack Query cache entry.
 */
export function PlayerDetailDialog({
  open,
  onOpenChange,
  player,
  demo,
}: PlayerDetailDialogProps) {
  const playerId = open && player ? player.id : null;
  const detailQuery = usePlayerDetailQuery(playerId);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="w-[min(94vw,680px)] max-h-[90vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{detailQuery.data?.web_name ?? player?.web_name ?? 'Player Profile'}</DialogTitle>
          <DialogDescription>
            {(detailQuery.data?.position ?? player?.position ?? '').toUpperCase()}
            {detailQuery.data?.team_name || player?.team_name
              ? ` · ${detailQuery.data?.team_name ?? player?.team_name}`
              : ''}
            {' · '}Observed season data, upcoming fixture runway &amp; model projections
          </DialogDescription>
        </DialogHeader>

        <div className="mt-4">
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
        </div>
      </DialogContent>
    </Dialog>
  );
}
