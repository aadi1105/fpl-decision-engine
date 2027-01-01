import * as React from 'react';
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  Check,
  Lock,
  Search,
} from 'lucide-react';
import { Button } from '@/components/ui/Button';
import { ErrorState, LoadingState } from '@/components/ui/StateFeedback';
import { cn } from '@/lib/cn';
import { resolveClubKitAsset } from '@/lib/kits';
import { resolvePlayerXp } from '@/lib/squad/playerCardSemantics';
import type {
  SquadPlayer,
  TransferPreviewResponse,
  UserSquadResponse,
} from '@/types/domain';
import { useExplorerPlayersQuery } from '../../hooks/useMyTeamQueries';
import {
  extractStartersAndBench,
  resolvePlayerId,
  resolvePlayerPos,
} from '../../utils/myTeamSelectors';

export interface TransferSelectStepProps {
  readonly playerOut: SquadPlayer;
  readonly draftSquad: UserSquadResponse;
  readonly onSelectReplacement: (playerInId: number) => void;
  readonly onBack: () => void;
  readonly onCancel: () => void;
}

type TransferSort = 'xp_desc' | 'price_desc' | 'price_asc';

export function TransferSelectStep({
  playerOut,
  draftSquad,
  onSelectReplacement,
  onBack,
  onCancel,
}: TransferSelectStepProps) {
  const outId = resolvePlayerId(playerOut);
  const outPos = resolvePlayerPos(playerOut);
  const explorerQuery = useExplorerPlayersQuery(true, outPos);

  const [search, setSearch] = React.useState('');
  const [sortBy, setSortBy] = React.useState<TransferSort>('xp_desc');
  const [onlyEligible, setOnlyEligible] = React.useState(false);

  const outKit = resolveClubKitAsset(playerOut, outPos === 'GKP');
  const sellPx = Number(playerOut.selling_price ?? playerOut.now_cost ?? 0);
  const bankVal = Number(draftSquad.bank ?? 0);
  const maxBudget = sellPx + bankVal;
  const fts = Number(draftSquad.free_transfers ?? 0);
  const outXp = resolvePlayerXp(playerOut) ?? 0;

  const candidates = React.useMemo(() => {
    const { all15 } = extractStartersAndBench(draftSquad);
    const ownedIds = new Set(all15.map(resolvePlayerId));
    const remainingClubCounts = new Map<string, number>();

    for (const pick of all15) {
      if (resolvePlayerId(pick) === outId) continue;
      const key = pick.team_id ? `id:${pick.team_id}` : `name:${pick.team_name ?? ''}`;
      remainingClubCounts.set(key, (remainingClubCounts.get(key) ?? 0) + 1);
    }

    const basePool = explorerQuery.data ?? [];
    const q = search.trim().toLowerCase();

    const mapped = basePool
      .map((merged) => {
        const pos = String(merged.position ?? merged.element_type ?? '').toUpperCase();
        const nowCost = Number(merged.now_cost ?? Math.round(Number(merged.price ?? 0) * 10));
        const xp = Number(
          merged.expected_points_gw ??
            merged.gw_xp ??
            merged.next_gw_xp ??
            merged.total_xp ??
            merged.expected_points ??
            0,
        );
        const isOwned = ownedIds.has(merged.id);
        const overBudget = nowCost > maxBudget;
        const clubKey = merged.team_id
          ? `id:${merged.team_id}`
          : `name:${merged.team_name ?? ''}`;
        const clubCountAfter = (remainingClubCounts.get(clubKey) ?? 0) + 1;
        const exceedsClubLimit = clubCountAfter > 3;

        let blockReason = '';
        if (isOwned) blockReason = 'Already in squad';
        else if (overBudget)
          blockReason = `Over budget (£${((nowCost - maxBudget) / 10).toFixed(1)}m short)`;
        else if (exceedsClubLimit) blockReason = `Max 3 from ${merged.team_name ?? 'club'}`;

        return {
          ...merged,
          resolvedPos: pos,
          resolvedCost: nowCost,
          resolvedXp: xp,
          isEligible: !blockReason,
          blockReason,
          resultingBank: maxBudget - nowCost,
        };
      })
      .filter((c) => c.resolvedPos === outPos && c.id !== outId)
      .filter((c) => {
        if (!q) return true;
        return (
          c.web_name.toLowerCase().includes(q) ||
          String(c.team_name ?? '')
            .toLowerCase()
            .includes(q)
        );
      })
      .filter((c) => (!onlyEligible ? true : c.isEligible));

    if (sortBy === 'price_desc') {
      mapped.sort((a, b) => b.resolvedCost - a.resolvedCost || b.resolvedXp - a.resolvedXp);
    } else if (sortBy === 'price_asc') {
      mapped.sort((a, b) => a.resolvedCost - b.resolvedCost || b.resolvedXp - a.resolvedXp);
    } else {
      mapped.sort((a, b) => b.resolvedXp - a.resolvedXp || a.resolvedCost - b.resolvedCost);
    }

    return mapped.slice(0, 80);
  }, [
    draftSquad,
    outId,
    outPos,
    maxBudget,
    explorerQuery.data,
    search,
    sortBy,
    onlyEligible,
  ]);

  const isLoadingPool = explorerQuery.isPending;

  return (
    <div className="space-y-3">
      {/* Outgoing Player Budget Header */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-[8px] border border-[#dfa946]/38 border-l-[3px] border-l-[#dfa946] bg-[#181610] px-3.5 py-2.5">
        <div className="flex items-center gap-3">
          <img
            src={outKit.src}
            alt={outKit.alt}
            className="h-10 w-10 shrink-0 object-contain drop-shadow-[0_3px_6px_rgba(0,0,0,0.45)]"
          />
          <div>
            <div className="text-[14px] font-extrabold text-[#f2efe9]">
              OUT: {playerOut.web_name}{' '}
              <span className="text-[12px] font-semibold text-[#9aa79f]">
                ({playerOut.team_name} · {outPos})
              </span>
            </div>
            <div className="text-[12px] text-[#ebc274] tabular-nums">
              Selling Value: <strong>£{(sellPx / 10).toFixed(1)}m</strong> · Bank:{' '}
              <strong>£{(bankVal / 10).toFixed(1)}m</strong> · Max Buy:{' '}
              <strong>£{(maxBudget / 10).toFixed(1)}m</strong>
            </div>
          </div>
        </div>
        <div className="text-right text-[12px] text-[#b3beb7] tabular-nums">
          <div>
            <strong className="text-[#f2efe9]">{fts} FT</strong> available
          </div>
          <div>
            Current xP: <strong className="text-[#3fd697]">{outXp.toFixed(2)}</strong>
          </div>
        </div>
      </div>

      {/* Filters */}
      <div className="flex flex-wrap items-center gap-2">
        <div className="flex min-w-[180px] flex-1 items-center gap-2 rounded-[6px] border border-[#f2efe9]/[0.14] bg-[#0e1310] px-2.5 py-1.5">
          <Search className="h-3.5 w-3.5 text-[#8a978f]" aria-hidden="true" />
          <input
            id="transfer-search-input"
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder={`Search ${outPos} player or club…`}
            className="w-full bg-transparent text-[12.5px] text-[#f2efe9] placeholder:text-[#7e8b83] focus:outline-none"
          />
        </div>

        <select
          id="transfer-sort-select"
          value={sortBy}
          onChange={(e) => setSortBy(e.target.value as TransferSort)}
          className="rounded-[6px] border border-[#f2efe9]/[0.14] bg-[#0e1310] px-2.5 py-1.5 text-[12.5px] font-bold text-[#f2efe9] focus:border-[#29bf80] focus:outline-none"
        >
          <option value="xp_desc">Sort: Projected xP</option>
          <option value="price_desc">Sort: Price (High–Low)</option>
          <option value="price_asc">Sort: Price (Low–High)</option>
        </select>

        <label className="inline-flex items-center gap-1.5 text-[12.5px] font-medium text-[#b3beb7] cursor-pointer select-none">
          <input
            id="transfer-eligible-only"
            type="checkbox"
            checked={onlyEligible}
            onChange={(e) => setOnlyEligible(e.target.checked)}
            className="accent-[#29bf80]"
          />
          <span>Eligible only</span>
        </label>
      </div>

      <p className="text-[13.5px] text-[#a6b3ab]">
        Showing <strong className="text-[#f2efe9]">{outPos}</strong> replacements to preserve
        2-5-5-3 quotas. Selecting a player opens the authoritative backend transfer preview before
        applying.
      </p>

      {/* Candidate List */}
      {isLoadingPool ? (
        <LoadingState compact label={`Loading ${outPos} replacements…`} />
      ) : explorerQuery.isError ? (
        <ErrorState
          compact
          title="Unable to load replacement candidates"
          message={
            explorerQuery.error instanceof Error
              ? explorerQuery.error.message
              : 'Could not load player explorer pool.'
          }
          onRetry={() => void explorerQuery.refetch()}
        />
      ) : candidates.length === 0 ? (
        <div className="rounded-[8px] border border-[#f2efe9]/[0.1] bg-[#0e1310] py-6 text-center text-[12.5px] text-[#9aa79f]">
          No matching {outPos} replacements found.
        </div>
      ) : (
        <div
          id="transfer-candidates-list"
          className="max-h-[300px] space-y-2 overflow-y-auto pr-1"
        >
          {candidates.map((cand) => {
            const kit = resolveClubKitAsset(cand, outPos === 'GKP');
            const nextRun =
              cand.next_3_fixtures && cand.next_3_fixtures.length > 0
                ? cand.next_3_fixtures
                    .slice(0, 3)
                    .map((fx) => (fx.is_blank ? 'BLANK' : (fx.opponent ?? 'TBD')))
                    .join(', ')
                : null;
            const fxTxt =
              nextRun ?? cand.fixture_display ?? cand.next_fixture ?? cand.opponent ?? 'Fixture TBD';

            return (
              <div
                key={cand.id}
                data-cand-id={cand.id}
                className={cn(
                  'flex items-center justify-between gap-2.5 rounded-[8px] border px-3 py-2 transition-colors',
                  cand.isEligible
                    ? 'border-[#f2efe9]/[0.1] bg-[#0e1310] hover:border-[#29bf80]/40'
                    : 'border-[#e05263]/25 bg-[#1a1113] opacity-80',
                )}
              >
                <div className="flex items-center gap-3 min-w-0">
                  <img
                    src={kit.src}
                    alt={kit.alt}
                    className="h-9 w-9 shrink-0 object-contain"
                  />
                  <div className="min-w-0">
                    <div className="truncate text-[13.5px] font-extrabold text-[#f2efe9]">
                      {cand.web_name}{' '}
                      <span className="font-bold text-[#9aa79f]">{cand.team_name}</span>
                    </div>
                    {cand.isEligible ? (
                      <div className="truncate text-[13.5px] text-[#a6b3ab] tabular-nums">
                        {fxTxt} ·{' '}
                        <span className="font-bold text-[#3fd697]">
                          {cand.resolvedXp.toFixed(2)} xP
                        </span>{' '}
                        · Bank after:{' '}
                        <span className="font-bold text-[#d0dbd4]">
                          £{(cand.resultingBank / 10).toFixed(1)}m
                        </span>
                      </div>
                    ) : (
                      <div className="inline-flex items-center gap-1 text-[12px] font-bold text-[#f39aa4]">
                        <Lock className="h-3 w-3 shrink-0" aria-hidden="true" />
                        <span>{cand.blockReason}</span>
                      </div>
                    )}
                  </div>
                </div>

                <div className="flex items-center gap-2.5 shrink-0">
                  <span className="text-[13px] font-extrabold text-[#f2efe9] tabular-nums">
                    £{(cand.resolvedCost / 10).toFixed(1)}m
                  </span>
                  <Button
                    size="sm"
                    variant={cand.isEligible ? 'primary' : 'secondary'}
                    disabled={!cand.isEligible}
                    data-select-id={cand.id}
                    onClick={() => onSelectReplacement(cand.id)}
                  >
                    {cand.isEligible ? 'Select' : 'Blocked'}
                  </Button>
                </div>
              </div>
            );
          })}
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

export interface TransferConfirmStepProps {
  readonly preview?: TransferPreviewResponse | null;
  readonly isLoadingPreview: boolean;
  readonly previewError?: string | null;
  readonly isApplying: boolean;
  readonly applyError?: string | null;
  readonly onConfirm: () => void;
  readonly onRetryPreview: () => void;
  readonly onBackToPlayers: () => void;
  readonly onCancel: () => void;
}

export function TransferConfirmStep({
  preview,
  isLoadingPreview,
  previewError,
  isApplying,
  applyError,
  onConfirm,
  onRetryPreview,
  onBackToPlayers,
  onCancel,
}: TransferConfirmStepProps) {
  if (isLoadingPreview) {
    return (
      <LoadingState
        compact
        label="Calculating authoritative transfer preview…"
        detail="Verifying FPL selling price, bank balance, free transfers, and club limits."
      />
    );
  }

  if (previewError || !preview) {
    return (
      <div className="space-y-3">
        <ErrorState
          compact
          title="Could not calculate transfer preview"
          message={previewError ?? 'Unexpected error loading transfer preview.'}
          onRetry={onRetryPreview}
        />
        <Button variant="secondary" size="sm" className="w-full" onClick={onBackToPlayers}>
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
          Back to Players
        </Button>
      </div>
    );
  }

  const pOut = preview.player_out;
  const pIn = preview.player_in;
  const outPos = String(pOut.position ?? pOut.element_type ?? '');
  const inPos = String(pIn.position ?? pIn.element_type ?? '');
  const outKit = resolveClubKitAsset(pOut, outPos === 'GKP');
  const inKit = resolveClubKitAsset(pIn, inPos === 'GKP');
  const thisHit = preview.transfer_cost_pts;
  const totalHit = preview.cumulative_draft_hit_pts;

  return (
    <div className="space-y-3.5">
      {!preview.is_legal && (
        <div
          id="transfer-preview-error"
          role="alert"
          className="flex items-start gap-2 rounded-[8px] border border-[#e05263]/45 bg-[#1f1215] px-3.5 py-2.5 text-[12.5px] font-bold text-[#f39aa4]"
        >
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-[#e05263]" aria-hidden="true" />
          <span>{preview.legality_reason ?? 'Transfer violates FPL squad rules.'}</span>
        </div>
      )}

      {/* Side-by-Side Transfer Visual */}
      <div
        id="transfer-confirmation-summary"
        className="grid grid-cols-[1fr_auto_1fr] items-center gap-3 rounded-[8px] border border-[#f2efe9]/[0.1] bg-[#0e1310] p-4"
      >
        <div className="flex flex-col items-center text-center">
          <span className="mb-1.5 font-mono text-[9.5px] font-bold uppercase tracking-[0.09em] text-[#f39aa4]">
            OUT (SELL)
          </span>
          <img
            src={outKit.src}
            alt={outKit.alt}
            className="h-14 w-14 object-contain drop-shadow-[0_4px_8px_rgba(0,0,0,0.5)]"
          />
          <div className="mt-1.5 text-[14.5px] font-extrabold text-[#f2efe9]">{pOut.web_name}</div>
          <div className="text-[13.5px] text-[#a6b3ab]">
            {pOut.team_name} · {outPos}
          </div>
          <div className="mt-1 text-[12.5px] font-extrabold text-[#ebc274] tabular-nums">
            Sell {pOut.selling_price_str ?? '—'}
          </div>
          <div className="text-[11px] text-[#8a978f] tabular-nums">
            {pOut.fixture_display ? `${pOut.fixture_display} · ` : ''}
            {Number(pOut.gw_xp ?? 0).toFixed(2)} xP
          </div>
        </div>

        <div className="flex h-9 w-9 items-center justify-center rounded-full border border-[#dfa946]/40 bg-[#dfa946]/12 text-[#ebc274]">
          <ArrowRight className="h-4 w-4" aria-hidden="true" />
        </div>

        <div className="flex flex-col items-center text-center">
          <span className="mb-1.5 font-mono text-[9.5px] font-bold uppercase tracking-[0.09em] text-[#3fd697]">
            IN (BUY)
          </span>
          <img
            src={inKit.src}
            alt={inKit.alt}
            className="h-14 w-14 object-contain drop-shadow-[0_4px_8px_rgba(0,0,0,0.5)]"
          />
          <div className="mt-1.5 text-[14.5px] font-extrabold text-[#f2efe9]">{pIn.web_name}</div>
          <div className="text-[13.5px] text-[#a6b3ab]">
            {pIn.team_name} · {inPos}
          </div>
          <div className="mt-1 text-[12.5px] font-extrabold text-[#3fd697] tabular-nums">
            Buy {pIn.now_cost_str ?? '—'}
          </div>
          <div className="text-[11px] text-[#8a978f] tabular-nums">
            {pIn.fixture_display ? `${pIn.fixture_display} · ` : ''}
            {Number(pIn.gw_xp ?? 0).toFixed(2)} xP
          </div>
        </div>
      </div>

      {/* Authoritative Financial Impact Grid */}
      <div className="grid grid-cols-2 gap-2.5 tabular-nums">
        <div className="rounded-[8px] border border-[#f2efe9]/[0.1] bg-[#0e1310] px-3 py-2.5">
          <div className="font-mono text-[9.5px] font-bold uppercase tracking-[0.08em] text-[#8a978f]">
            Resulting Bank
          </div>
          <div
            id="transfer-preview-bank"
            className={cn(
              'fpl-display-metric mt-0.5 text-[17px] font-bold',
              preview.resulting_bank >= 0 ? 'text-[#3fd697]' : 'text-[#f39aa4]',
            )}
          >
            {preview.resulting_bank_str}{' '}
            <span className="font-body text-[11.5px] font-semibold text-[#9aa79f]">
              (was {preview.current_bank_str})
            </span>
          </div>
        </div>

        <div className="rounded-[8px] border border-[#f2efe9]/[0.1] bg-[#0e1310] px-3 py-2.5">
          <div className="font-mono text-[9.5px] font-bold uppercase tracking-[0.08em] text-[#8a978f]">
            Free Transfers Remaining
          </div>
          <div
            id="transfer-preview-fts"
            className="fpl-display-metric mt-0.5 text-[17px] font-bold text-[#f2efe9]"
          >
            {preview.resulting_free_transfers} FT{' '}
            <span className="font-body text-[11.5px] font-semibold text-[#9aa79f]">
              (was {preview.current_free_transfers} FT)
            </span>
          </div>
        </div>

        <div className="rounded-[8px] border border-[#f2efe9]/[0.1] bg-[#0e1310] px-3 py-2.5">
          <div className="font-mono text-[9.5px] font-bold uppercase tracking-[0.08em] text-[#8a978f]">
            This Transfer Cost
          </div>
          <div
            id="transfer-preview-cost"
            className={cn(
              'fpl-display-metric mt-0.5 text-[17px] font-bold',
              thisHit > 0 ? 'text-[#f39aa4]' : 'text-[#3fd697]',
            )}
          >
            {thisHit > 0 ? `-${thisHit} pts Hit` : 'Free (0 pts)'}
          </div>
        </div>

        <div className="rounded-[8px] border border-[#f2efe9]/[0.1] bg-[#0e1310] px-3 py-2.5">
          <div className="font-mono text-[9.5px] font-bold uppercase tracking-[0.08em] text-[#8a978f]">
            Total Draft Hit
          </div>
          <div
            id="transfer-preview-total-hit"
            className={cn(
              'fpl-display-metric mt-0.5 text-[17px] font-bold',
              totalHit > 0 ? 'text-[#f39aa4]' : 'text-[#f2efe9]',
            )}
          >
            {totalHit > 0 ? `-${totalHit} pts` : '0 pts'}
          </div>
        </div>
      </div>

      {applyError && (
        <div
          id="transfer-apply-feedback"
          role="alert"
          className="rounded-[6px] border border-[#e05263]/45 bg-[#1f1215] px-3 py-2 text-[12.5px] font-bold text-[#f39aa4]"
        >
          {applyError}
        </div>
      )}

      <p className="text-[13.5px] text-[#a6b3ab]">
        Updates your local Editable Draft only — Official FPL Squad / Demo Reference remains
        unchanged and this transfer can be undone anytime.
      </p>

      <div className="flex items-center gap-2 pt-2 border-t border-[#f2efe9]/[0.1]">
        <Button variant="secondary" size="sm" disabled={isApplying} onClick={onBackToPlayers}>
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
          Players
        </Button>
        <Button variant="danger" size="sm" disabled={isApplying} onClick={onCancel}>
          Cancel
        </Button>
        <Button
          id="confirm-draft-transfer-btn"
          variant="primary"
          size="sm"
          className="flex-1"
          disabled={!preview.is_legal || isApplying}
          loading={isApplying}
          onClick={onConfirm}
        >
          {!isApplying && <Check className="h-3.5 w-3.5" aria-hidden="true" />}
          Confirm Transfer
        </Button>
      </div>
    </div>
  );
}
