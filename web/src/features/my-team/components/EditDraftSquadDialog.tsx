import * as React from 'react';
import { Save, Search, SlidersHorizontal, X } from 'lucide-react';
import { Button } from '@/components/ui/Button';
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/Dialog';
import { LoadingState } from '@/components/ui/StateFeedback';
import type { UserSquadUpdateRequest } from '@/lib/api/endpoints';
import type { ExplorerPlayer, UserSquadResponse } from '@/types/domain';
import { useExplorerPlayersQuery, usePlayersPoolQuery } from '../hooks/useMyTeamQueries';
import {
  extractStartersAndBench,
  resolvePlayerId,
  resolvePlayerPos,
} from '../utils/myTeamSelectors';

export interface EditDraftSquadDialogProps {
  readonly open: boolean;
  readonly onOpenChange: (open: boolean) => void;
  readonly draftSquad?: UserSquadResponse | null;
  readonly actionableGw: number;
  readonly isSaving: boolean;
  readonly saveError?: string | null;
  readonly onSave: (payload: UserSquadUpdateRequest) => void;
}

const POSITION_QUOTAS = { GKP: 2, DEF: 5, MID: 5, FWD: 3 } as const;

export function EditDraftSquadDialog({
  open,
  onOpenChange,
  draftSquad,
  actionableGw,
  isSaving,
  saveError,
  onSave,
}: EditDraftSquadDialogProps) {
  const poolQuery = usePlayersPoolQuery(open);
  const explorerQuery = useExplorerPlayersQuery(open);

  const [selectedIds, setSelectedIds] = React.useState<number[]>([]);
  const [bankMillions, setBankMillions] = React.useState('0.0');
  const [freeTransfers, setFreeTransfers] = React.useState('1');
  const [activeChip, setActiveChip] = React.useState('none');
  const [search, setSearch] = React.useState('');
  const [localError, setLocalError] = React.useState<string | null>(null);

  React.useEffect(() => {
    if (!open || !draftSquad) return;
    const { all15 } = extractStartersAndBench(draftSquad);
    setSelectedIds(all15.map(resolvePlayerId).filter((id) => id > 0));
    setBankMillions(((draftSquad.bank ?? 0) / 10).toFixed(1));
    setFreeTransfers(String(Math.max(1, Math.min(5, draftSquad.free_transfers ?? 1))));
    setActiveChip(draftSquad.active_chip && draftSquad.active_chip !== 'none' ? draftSquad.active_chip : 'none');
    setSearch('');
    setLocalError(null);
  }, [open, draftSquad]);

  const playerMap = React.useMemo(() => {
    const map = new Map<number, ExplorerPlayer>();
    for (const p of poolQuery.data ?? []) {
      map.set(p.id, p);
    }
    for (const p of explorerQuery.data ?? []) {
      const existing = map.get(p.id);
      map.set(p.id, existing ? { ...existing, ...p } : p);
    }
    if (draftSquad) {
      const { all15 } = extractStartersAndBench(draftSquad);
      for (const p of all15) {
        const pid = resolvePlayerId(p);
        if (pid > 0 && !map.has(pid)) {
          map.set(pid, {
            id: pid,
            web_name: p.web_name,
            position: resolvePlayerPos(p),
            team_name: p.team_name ?? '',
            now_cost: p.now_cost ?? 0,
          });
        }
      }
    }
    return map;
  }, [poolQuery.data, explorerQuery.data, draftSquad]);

  const selectedPlayers = React.useMemo(
    () =>
      selectedIds
        .map((id) => playerMap.get(id))
        .filter((p): p is ExplorerPlayer => p !== undefined),
    [selectedIds, playerMap],
  );

  const counts = React.useMemo(() => {
    const c = { GKP: 0, DEF: 0, MID: 0, FWD: 0 };
    for (const p of selectedPlayers) {
      const pos = String(p.position ?? p.element_type ?? 'MID').toUpperCase();
      if (pos === 'GKP' || pos === 'DEF' || pos === 'MID' || pos === 'FWD') {
        c[pos] += 1;
      }
    }
    return c;
  }, [selectedPlayers]);

  const searchResults = React.useMemo(() => {
    const q = search.trim().toLowerCase();
    const chosen = new Set(selectedIds);
    return Array.from(playerMap.values())
      .filter((p) => !chosen.has(p.id))
      .filter((p) => {
        if (!q) return true;
        return (
          p.web_name.toLowerCase().includes(q) ||
          String(p.team_name ?? '')
            .toLowerCase()
            .includes(q)
        );
      })
      .sort(
        (a, b) =>
          Number(b.gw_xp ?? b.next_gw_xp ?? b.total_xp ?? 0) -
          Number(a.gw_xp ?? a.next_gw_xp ?? a.total_xp ?? 0),
      )
      .slice(0, 40);
  }, [playerMap, search, selectedIds]);

  const totalCostTenths = selectedPlayers.reduce(
    (sum, p) => sum + Number(p.now_cost ?? Math.round(Number(p.price ?? 0) * 10)),
    0,
  );

  const handleSave = () => {
    if (selectedIds.length !== 15) {
      setLocalError(`Select exactly 15 players (currently ${selectedIds.length}).`);
      return;
    }
    if (
      counts.GKP !== POSITION_QUOTAS.GKP ||
      counts.DEF !== POSITION_QUOTAS.DEF ||
      counts.MID !== POSITION_QUOTAS.MID ||
      counts.FWD !== POSITION_QUOTAS.FWD
    ) {
      setLocalError(
        `Invalid position balance (${counts.GKP} GKP, ${counts.DEF} DEF, ${counts.MID} MID, ${counts.FWD} FWD). Required: 2-5-5-3.`,
      );
      return;
    }
    setLocalError(null);

    const bankTenths = Math.max(0, Math.round(Number(bankMillions || 0) * 10));
    const prevStarters = draftSquad
      ? extractStartersAndBench(draftSquad).starters.map(resolvePlayerId)
      : [];
    const preservedStarters = prevStarters.filter((id) => selectedIds.includes(id));

    onSave({
      player_ids: selectedIds,
      bank: bankTenths,
      free_transfers: Number(freeTransfers || 1),
      active_chip: activeChip === 'none' ? null : activeChip,
      captain_id:
        draftSquad?.captain_id && selectedIds.includes(draftSquad.captain_id)
          ? draftSquad.captain_id
          : undefined,
      vice_captain_id:
        draftSquad?.vice_captain_id && selectedIds.includes(draftSquad.vice_captain_id)
          ? draftSquad.vice_captain_id
          : undefined,
      starter_ids: preservedStarters.length === 11 ? preservedStarters : undefined,
      validate_formation: false,
    });
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="w-[min(95vw,820px)] border-t-[#dfa946]">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <SlidersHorizontal className="h-4 w-4 text-[#dfa946]" aria-hidden="true" />
            <span>Edit GW{actionableGw} Draft Squad</span>
          </DialogTitle>
          <DialogDescription>
            Configure your local 15-player planning sandbox (2 GKP, 5 DEF, 5 MID, 3 FWD), bank,
            free transfers, and active chip. Official FPL squad remains untouched.
          </DialogDescription>
        </DialogHeader>

        <div className="mt-4 space-y-4">
          {/* Financial Controls */}
          <div className="grid grid-cols-1 gap-3 rounded-[8px] border border-[#f2efe9]/[0.1] bg-[#0e1310] p-3.5 sm:grid-cols-3">
            <label className="block space-y-1">
              <span className="font-mono text-[9.5px] font-bold uppercase tracking-[0.08em] text-[#8a978f]">
                Bank Value (£m)
              </span>
              <input
                type="number"
                step="0.1"
                min="0"
                max="30"
                value={bankMillions}
                onChange={(e) => setBankMillions(e.target.value)}
                className="w-full rounded-[6px] border border-[#f2efe9]/[0.14] bg-[#131715] px-3 py-2 text-[13px] font-bold text-[#f2efe9] tabular-nums focus:border-[#29bf80] focus:outline-none"
              />
            </label>

            <label className="block space-y-1">
              <span className="font-mono text-[9.5px] font-bold uppercase tracking-[0.08em] text-[#8a978f]">
                Free Transfers
              </span>
              <select
                value={freeTransfers}
                onChange={(e) => setFreeTransfers(e.target.value)}
                className="w-full rounded-[6px] border border-[#f2efe9]/[0.14] bg-[#131715] px-3 py-2 text-[13px] font-bold text-[#f2efe9] focus:border-[#29bf80] focus:outline-none"
              >
                {[1, 2, 3, 4, 5].map((n) => (
                  <option key={n} value={String(n)}>
                    {n} FT{n > 1 ? 's' : ''}
                  </option>
                ))}
              </select>
            </label>

            <label className="block space-y-1">
              <span className="font-mono text-[9.5px] font-bold uppercase tracking-[0.08em] text-[#8a978f]">
                Active Chip
              </span>
              <select
                value={activeChip}
                onChange={(e) => setActiveChip(e.target.value)}
                className="w-full rounded-[6px] border border-[#f2efe9]/[0.14] bg-[#131715] px-3 py-2 text-[13px] font-bold text-[#f2efe9] focus:border-[#29bf80] focus:outline-none"
              >
                <option value="none">None</option>
                <option value="wildcard">Wildcard</option>
                <option value="freehit">Free Hit</option>
                <option value="benchboost">Bench Boost</option>
                <option value="triplecaptain">Triple Captain</option>
              </select>
            </label>
          </div>

          {/* Selected Roster */}
          <div>
            <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-[12.5px]">
              <span className="font-mono text-[10px] font-bold uppercase tracking-[0.09em] text-[#ebc274]">
                Selected 15-Player Roster
              </span>
              <span className="font-bold text-[#d0dbd4] tabular-nums">
                {selectedIds.length} / 15 · GKP {counts.GKP}/2 · DEF {counts.DEF}/5 · MID{' '}
                {counts.MID}/5 · FWD {counts.FWD}/3
              </span>
            </div>

            <div className="grid max-h-[190px] grid-cols-1 gap-2 overflow-y-auto rounded-[8px] border border-[#f2efe9]/[0.1] bg-[#0a0e0c] p-2.5 sm:grid-cols-3">
              {selectedPlayers.map((p) => {
                const pos = String(p.position ?? p.element_type ?? '');
                const cost = Number(p.now_cost ?? Math.round(Number(p.price ?? 0) * 10));
                return (
                  <div
                    key={p.id}
                    className="flex items-center justify-between gap-2 rounded-[6px] border border-[#f2efe9]/[0.1] bg-[#1b231e] px-2.5 py-1.5 text-[12.5px]"
                  >
                    <div className="min-w-0">
                      <div className="truncate font-extrabold text-[#f2efe9]">{p.web_name}</div>
                      <div className="text-[11px] text-[#9aa79f] tabular-nums">
                        {pos} · {p.team_name} · £{(cost / 10).toFixed(1)}m
                      </div>
                    </div>
                    <button
                      type="button"
                      aria-label={`Remove ${p.web_name}`}
                      onClick={() => setSelectedIds((prev) => prev.filter((id) => id !== p.id))}
                      className="rounded p-1 text-[#9aa79f] hover:bg-[#e05263]/20 hover:text-[#f39aa4] cursor-pointer"
                    >
                      <X className="h-3.5 w-3.5" aria-hidden="true" />
                    </button>
                  </div>
                );
              })}
            </div>
          </div>

          {/* Add Players */}
          <div>
            <div className="mb-2 flex items-center gap-2 rounded-[6px] border border-[#f2efe9]/[0.14] bg-[#0e1310] px-3 py-1.5">
              <Search className="h-3.5 w-3.5 text-[#8a978f]" aria-hidden="true" />
              <input
                type="text"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Search player or club to add to draft…"
                className="w-full bg-transparent text-[13px] text-[#f2efe9] placeholder:text-[#7e8b83] focus:outline-none"
              />
            </div>

            {poolQuery.isPending && explorerQuery.isPending ? (
              <LoadingState compact label="Loading player pool…" />
            ) : (
              <div className="max-h-[160px] space-y-1.5 overflow-y-auto rounded-[8px] border border-[#f2efe9]/[0.1] bg-[#0a0e0c] p-2">
                {searchResults.map((p) => {
                  const pos = String(p.position ?? p.element_type ?? '');
                  const cost = Number(p.now_cost ?? Math.round(Number(p.price ?? 0) * 10));
                  const xp = Number(p.gw_xp ?? p.next_gw_xp ?? p.total_xp ?? 0);
                  return (
                    <div
                      key={p.id}
                      className="flex items-center justify-between gap-2 rounded-[6px] border border-[#f2efe9]/[0.07] bg-[#131715] px-3 py-1.5 text-[12.5px]"
                    >
                      <div className="flex items-center gap-2 min-w-0">
                        <span className="font-extrabold text-[#f2efe9] truncate">{p.web_name}</span>
                        <span className="text-[12px] text-[#9aa79f] tabular-nums">
                          {pos} · {p.team_name} · £{(cost / 10).toFixed(1)}m ·{' '}
                          <span className="font-bold text-[#3fd697]">{xp.toFixed(2)} xP</span>
                        </span>
                      </div>
                      <Button
                        size="sm"
                        variant="secondary"
                        disabled={selectedIds.length >= 15}
                        onClick={() => setSelectedIds((prev) => [...prev, p.id])}
                      >
                        Add
                      </Button>
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {(localError || saveError) && (
            <div
              role="alert"
              className="rounded-[6px] border border-[#e05263]/45 bg-[#1f1215] px-3 py-2 text-[12.5px] font-bold text-[#f39aa4]"
            >
              {localError ?? saveError}
            </div>
          )}
        </div>

        <DialogFooter className="justify-between">
          <span className="fpl-display-metric text-[14px] font-bold text-[#3fd697]">
            Squad Market Value: £{(totalCostTenths / 10).toFixed(1)}m
          </span>
          <div className="flex items-center gap-2">
            <DialogClose asChild>
              <Button variant="secondary" size="sm" disabled={isSaving}>
                Cancel
              </Button>
            </DialogClose>
            <Button variant="primary" size="sm" loading={isSaving} onClick={handleSave}>
              {!isSaving && <Save className="h-3.5 w-3.5" aria-hidden="true" />}
              Save Draft Squad
            </Button>
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
