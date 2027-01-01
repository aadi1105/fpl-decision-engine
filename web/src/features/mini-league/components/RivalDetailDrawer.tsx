import * as DialogPrimitive from '@radix-ui/react-dialog';
import { AlertTriangle, Crown, Shield, Ticket, Users, X } from 'lucide-react';
import { cn } from '@/lib/cn';
import type { RivalProfile } from '@/types/domain';

export interface RivalDetailDrawerProps {
  readonly open: boolean;
  readonly onOpenChange: (open: boolean) => void;
  readonly rival: RivalProfile | null;
}

export function RivalDetailDrawer({ open, onOpenChange, rival }: RivalDetailDrawerProps) {
  if (!rival) return null;

  const isAhead = rival.points_gap_vs_user > 0;
  const gapLabel =
    rival.points_gap_vs_user === 0
      ? 'Level on points'
      : isAhead
        ? `+${rival.points_gap_vs_user} pts ahead of you`
        : `${Math.abs(rival.points_gap_vs_user)} pts behind you`;

  return (
    <DialogPrimitive.Root open={open} onOpenChange={onOpenChange}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="fixed inset-0 z-50 bg-[#050806]/75 backdrop-blur-[2px]" />
        <DialogPrimitive.Content
          data-testid="rival-detail-drawer"
          className={cn(
            'fixed inset-y-0 right-0 z-50 flex w-full max-w-[496px] flex-col',
            'border-l border-[#f2efe9]/[0.14] border-l-[#29bf80]/45 bg-[#101512] text-[#f2efe9]',
            'shadow-[-24px_0_64px_rgba(0,0,0,0.75)] focus:outline-none',
          )}
        >
          {/* Sticky Header */}
          <div className="shrink-0 border-b border-[#f2efe9]/[0.09] bg-[#0c110e] px-5 pt-4 pb-3.5">
            <div className="flex items-start justify-between gap-3">
              <div className="min-w-0">
                <DialogPrimitive.Title className="truncate font-display text-[20px] font-bold tracking-[0.01em] text-[#f2efe9]">
                  #{rival.rank} · {rival.entry_name}
                </DialogPrimitive.Title>
                <DialogPrimitive.Description className="mt-0.5 flex flex-wrap items-center gap-1.5 font-body text-[12.5px] text-[#9aa79f]">
                  <span>{rival.player_name}</span>
                  <span>·</span>
                  <span
                    className={cn(
                      'font-semibold',
                      isAhead ? 'text-[#f39aa4]' : 'text-[#3fd697]',
                    )}
                  >
                    {gapLabel}
                  </span>
                </DialogPrimitive.Description>
              </div>

              <DialogPrimitive.Close
                aria-label="Close rival dossier"
                className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-[6px] border border-[#f2efe9]/[0.12] bg-[#18201b] text-[#b3beb7] transition-colors hover:border-[#29bf80]/60 hover:text-[#f2efe9] cursor-pointer"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </DialogPrimitive.Close>
            </div>

            <dl className="mt-3 grid grid-cols-4 gap-2 border-t border-[#f2efe9]/[0.08] pt-3 tabular-nums">
              <div>
                <dt className="text-[11px] font-medium text-[#8e9b93]">Total pts</dt>
                <dd className="mt-0.5 font-display text-[15.5px] font-bold text-[#f2efe9]">
                  {rival.total_points}
                </dd>
              </div>
              <div>
                <dt className="text-[11px] font-medium text-[#8e9b93]">GW{rival.picks_gw ?? ''} pts</dt>
                <dd className="mt-0.5 font-body text-[14px] font-extrabold text-[#d2ddd6]">
                  {rival.event_total}
                </dd>
              </div>
              <div>
                <dt className="text-[11px] font-medium text-[#8e9b93]">Overlap</dt>
                <dd className="mt-0.5 font-display text-[15px] font-bold text-[#3fd697]">
                  {rival.overlap_pct !== null && rival.overlap_pct !== undefined
                    ? `${rival.overlap_pct.toFixed(0)}%`
                    : 'N/A'}
                </dd>
              </div>
              <div>
                <dt className="text-[11px] font-medium text-[#8e9b93]">GW moves</dt>
                <dd className="mt-0.5 font-body text-[14px] font-extrabold text-[#d2ddd6]">
                  {rival.gw_transfers_made !== null && rival.gw_transfers_made !== undefined
                    ? `${rival.gw_transfers_made}${rival.gw_hits_taken ? ` (-${rival.gw_hits_taken})` : ''}`
                    : 'N/A'}
                </dd>
              </div>
            </dl>
          </div>

          {/* Scrollable Body */}
          <div className="flex-1 space-y-5 overflow-y-auto px-5 py-4">
            {rival.data_status_note && (
              <div className="flex items-start gap-2 rounded-[7px] border border-[#dfa946]/30 bg-[#1c180f] p-3 text-[12px] text-[#ebc274]">
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>{rival.data_status_note}</span>
              </div>
            )}

            {/* Captain & Vice-Captain Exposure */}
            <section aria-label="Rival captaincy" className="space-y-2">
              <h3 className="font-body text-[12px] font-bold text-[#9fb0a6]">
                Confirmed GW{rival.picks_gw ?? ''} Captaincy &amp; Chip
              </h3>
              {rival.picks_available ? (
                <div className="grid grid-cols-2 gap-2.5 rounded-[8px] border border-[#f2efe9]/[0.08] bg-[#0b100d] p-3 text-[12.5px]">
                  <div>
                    <div className="inline-flex items-center gap-1 text-[11px] text-[#8a978f]">
                      <Crown className="h-3 w-3 text-[#dfa946]" aria-hidden="true" />
                      <span>Captain</span>
                    </div>
                    <div className="mt-0.5 font-bold text-[#f2efe9]">
                      {rival.captain?.web_name ?? '—'}
                      {rival.captain && !rival.captain.owned_by_user && (
                        <span className="ml-1.5 rounded-[3px] bg-[#2a1518] px-1 py-0.5 font-mono text-[9.5px] text-[#f39aa4]">
                          Unowned
                        </span>
                      )}
                    </div>
                  </div>
                  <div>
                    <div className="inline-flex items-center gap-1 text-[11px] text-[#8a978f]">
                      <Shield className="h-3 w-3 text-[#3fd697]" aria-hidden="true" />
                      <span>Vice · Active Chip</span>
                    </div>
                    <div className="mt-0.5 font-bold text-[#d2ddd6]">
                      {rival.vice_captain?.web_name ?? '—'}
                      {rival.active_chip_confirmed_gw && (
                        <span className="ml-1.5 rounded-[3px] bg-[#142d22] px-1 py-0.5 font-mono text-[9.5px] text-[#3fd697]">
                          {rival.active_chip_confirmed_gw}
                        </span>
                      )}
                    </div>
                  </div>
                </div>
              ) : (
                <p className="rounded-[7px] border border-[#f2efe9]/[0.08] bg-[#0b100d] p-3 text-[12px] text-[#8e9b93]">
                  Confirmed GW picks unavailable for this manager.
                </p>
              )}
            </section>

            {/* Rival Threats (Owned by Rival, Missing from Your Squad) */}
            {rival.picks_available && (
              <section aria-label="Rival threats" className="space-y-2">
                <h3 className="font-body text-[12px] font-bold text-[#f39aa4]">
                  Their differentials against you ({rival.rival_threats.length})
                </h3>
                {rival.rival_threats.length === 0 ? (
                  <p className="text-[12px] text-[#8e9b93]">No unique rival players — 100% squad match.</p>
                ) : (
                  <div className="divide-y divide-[#f2efe9]/[0.06] rounded-[8px] border border-[#f2efe9]/[0.08] bg-[#0b100d]">
                    {rival.rival_threats.map((p) => (
                      <div key={p.id} className="flex items-center justify-between px-3 py-2 text-[12.5px]">
                        <div className="flex items-center gap-2">
                          <span className="font-mono text-[10px] text-[#8a978f]">{p.position}</span>
                          <span className="font-bold text-[#f2efe9]">{p.web_name}</span>
                          <span className="font-mono text-[10.5px] text-[#7e8b83]">
                            {p.team_short} · {p.price_str}
                          </span>
                        </div>
                        <span className="font-mono text-[11.5px] font-bold text-[#f39aa4] tabular-nums">
                          {p.gw_xp.toFixed(2)} xP
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </section>
            )}

            {/* Your Differentials Against This Rival */}
            {rival.picks_available && (
              <section aria-label="Your differentials" className="space-y-2">
                <h3 className="font-body text-[12px] font-bold text-[#3fd697]">
                  Your differentials against them ({rival.user_differentials.length})
                </h3>
                {rival.user_differentials.length === 0 ? (
                  <p className="text-[12px] text-[#8e9b93]">No unique players vs this rival.</p>
                ) : (
                  <div className="divide-y divide-[#f2efe9]/[0.06] rounded-[8px] border border-[#f2efe9]/[0.08] bg-[#0b100d]">
                    {rival.user_differentials.map((p) => (
                      <div key={p.id} className="flex items-center justify-between px-3 py-2 text-[12.5px]">
                        <div className="flex items-center gap-2">
                          <span className="font-mono text-[10px] text-[#8a978f]">{p.position}</span>
                          <span className="font-bold text-[#f2efe9]">{p.web_name}</span>
                          <span className="font-mono text-[10.5px] text-[#7e8b83]">
                            {p.team_short} · {p.price_str}
                          </span>
                        </div>
                        <span className="font-mono text-[11.5px] font-bold text-[#3fd697] tabular-nums">
                          {p.gw_xp.toFixed(2)} xP
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </section>
            )}

            {/* Chips Exposure & Recent Form */}
            <section aria-label="Chip exposure" className="space-y-2">
              <h3 className="inline-flex items-center gap-1.5 font-body text-[12px] font-bold text-[#9fb0a6]">
                <Ticket className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Chip exposure &amp; recent form</span>
              </h3>
              {rival.history_available ? (
                <div className="space-y-2.5 rounded-[8px] border border-[#f2efe9]/[0.08] bg-[#0b100d] p-3 text-[12px]">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="text-[#8a978f]">Remaining:</span>
                    {rival.remaining_chips.length > 0 ? (
                      rival.remaining_chips.map((c) => (
                        <span
                          key={c}
                          className="rounded-[3px] border border-[#29bf80]/35 bg-[#10261d] px-1.5 py-0.5 font-mono text-[10px] font-bold text-[#3fd697]"
                        >
                          {c}
                        </span>
                      ))
                    ) : (
                      <span className="font-semibold text-[#8e9b93]">None remaining in half</span>
                    )}
                  </div>

                  {rival.used_chips.length > 0 && (
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="text-[#8a978f]">Used:</span>
                      {rival.used_chips.map((uc, idx) => (
                        <span
                          key={`${uc.chip}-${uc.event}-${idx}`}
                          className="rounded-[3px] border border-[#dfa946]/30 bg-[#221d11] px-1.5 py-0.5 font-mono text-[10px] font-bold text-[#ebc274]"
                        >
                          {uc.label} (GW{uc.event})
                        </span>
                      ))}
                    </div>
                  )}

                  {rival.recent_gw_points.length > 0 && (
                    <div className="flex flex-wrap items-center gap-2 border-t border-[#f2efe9]/[0.06] pt-2">
                      <span className="text-[#8a978f]">Recent GWs:</span>
                      {rival.recent_gw_points.map((g) => (
                        <span
                          key={g.gw}
                          className="rounded-[3px] bg-[#161e19] px-1.5 py-0.5 font-mono text-[10.5px] text-[#d2ddd6] tabular-nums"
                        >
                          GW{g.gw}: <strong>{g.points}</strong>
                          {g.hit > 0 ? ` (-${g.hit})` : ''}
                        </span>
                      ))}
                    </div>
                  )}
                </div>
              ) : (
                <p className="rounded-[7px] border border-[#f2efe9]/[0.08] bg-[#0b100d] p-3 text-[12px] text-[#8e9b93]">
                  Season chip &amp; transfer history unavailable for this manager.
                </p>
              )}
            </section>

            {/* Shared Players Count */}
            {rival.picks_available && rival.shared_players.length > 0 && (
              <section aria-label="Shared players" className="space-y-1.5">
                <h3 className="inline-flex items-center gap-1.5 font-body text-[12px] font-bold text-[#9fb0a6]">
                  <Users className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Shared players ({rival.shared_players.length})</span>
                </h3>
                <div className="flex flex-wrap gap-1.5">
                  {rival.shared_players.map((p) => (
                    <span
                      key={p.id}
                      className="rounded-[4px] border border-[#f2efe9]/[0.08] bg-[#131916] px-2 py-0.5 font-body text-[11.5px] font-semibold text-[#c6d1ca]"
                    >
                      {p.web_name}
                    </span>
                  ))}
                </div>
              </section>
            )}
          </div>

          <div className="shrink-0 flex justify-end border-t border-[#f2efe9]/[0.09] bg-[#0c110e] px-5 py-3">
            <DialogPrimitive.Close className="rounded-[6px] border border-[#f2efe9]/[0.14] bg-[#18201b] px-4 py-1.5 font-body text-[13px] font-bold text-[#d2ddd6] hover:border-[#f2efe9]/28 hover:text-[#f2efe9] cursor-pointer">
              Close
            </DialogPrimitive.Close>
          </div>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}
