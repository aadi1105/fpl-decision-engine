# Frontend Architecture

The frontend is a **React 19 + TypeScript + Vite** single-page application
located in [`web/`](../web/). In production and Docker deployments, Vite builds
static assets into `web/dist/`, which FastAPI serves directly alongside
`/api/v1/*`.

---

## 1. Technology Stack & Typography

- **Core:** React `19.0`, TypeScript `5.8`, Vite `6.2`.
- **Server State:** `@tanstack/react-query` v5 (`createAppQueryClient()` in
  [`web/src/lib/query/queryClient.ts`](../web/src/lib/query/queryClient.ts):
  `staleTime: 30s`, `gcTime: 5m`, `refetchOnWindowFocus: false`, zero retry on
  deterministic `4xx` `ApiError`).
- **Runtime API Validation:** `zod` v4 schemas validate API payloads before
  entering UI state.
- **Styling & Accessible Primitives:** Tailwind CSS v4 (`@tailwindcss/vite`),
  `@radix-ui/react-dialog`, `@radix-ui/react-tabs`, `@radix-ui/react-tooltip`,
  `lucide-react`, `clsx`, `tailwind-merge`.
- **Self-Hosted SIL OFL 1.1 Typography (`web/src/styles/fonts.css`):** Zero
  runtime CDN calls. Bundles **Space Grotesk** (variable `300–700`, display &
  UI body), **Space Mono** (`400`/`700`, tactical micro-labels & coordinates),
  and **Fraunces** (italic `500–700`, editorial accents). All fonts are
  licensed under SIL OFL 1.1 (`web/src/assets/fonts/OFL-1.1.txt`).
- **Club Kit Graphics (`web/public/static/assets/kits/`):** 43 original
  procedural geometric club kit SVGs resolved via `web/src/lib/kits.ts`.

---

## 2. Five Application Workspaces (`web/src/app/AppShell.tsx`)

`AppShell` lazy-loads each workspace on first visit (`React.lazy` +
`ErrorBoundary` + `Suspense`) and keeps visited tabs mounted (hidden when
inactive) so in-progress draft edits and optimiser results persist across tab
switches. Hash and path routing syncs cleanly with `sessionStorage`.

| Tab Key | Route Aliases | Workspace Module | Primary Capabilities |
| --- | --- | --- | --- |
| `my-team` | `#my-team`, `/my-team` | `features/my-team/MyTeamPage.tsx` | Official Confirmed vs Editable Draft squad toggle, interactive pitch & bench, live GW scoring with P2/P3 polling & provisional bonus/BPS labels, Lineup Intelligence drawer, Multi-Transfer Planner, player action dialogs, season GW log. |
| `optimizer` | `#optimizer`, `#optimal` | `features/optimizer/OptimizerPage.tsx` | Async OR-Tools MILP squad solver across 5 strategies, horizon diagnostics table, custom budget/locks/bans, counterfactual analysis, and 3-squad comparison modal. |
| `mini-league` | `#mini-league`, `#rivals` | `features/mini-league/MiniLeaguePage.tsx` | Classic league selector, rank/gap overview, `AUTO` / `DEFENSIVE` / `AGGRESSIVE` posture toggle, rival GW-aligned squad comparison drawer, effective ownership, captaincy threat & differential cards. |
| `explorer` | `#explorer`, `#player-explorer` | `features/player-explorer/PlayerExplorerPage.tsx` | Searchable, position-filterable player explorer, current GW leaders strip, fixture runway, and player component xP inspection. |
| `model-audit` | `#model-audit`, `#audit` | `features/model-audit/ModelAuditPage.tsx` | Projection diagnostics table, known-player benchmark sanity panel, position/xP distribution charts, and consensus/role competition audit. |

---

## 3. Directory & Component Organisation

```text
web/src/
  main.tsx                 # React 19 root mount
  app/
    App.tsx                # QueryClientProvider + TooltipProvider
    AppShell.tsx           # TopNavHeader, 5 lazy workspaces, shared 3-squad compare dialog
  components/
    squad/                 # Reusable PlayerCard, FixtureDisplay, PointsDisplay, UpcomingFixtureRunway
    ui/                    # Badge, Button, Dialog, ErrorBoundary, StateFeedback, SurfacePrimitives, Tooltip
  features/
    my-team/               # MyTeamPage, hooks/useMyTeamQueries.ts, components/, utils/
    optimizer/             # OptimizerPage, hooks/, components/, schemas.ts, types.ts
    mini-league/           # MiniLeaguePage, components/RivalDetailDrawer.tsx, hooks/
    player-explorer/       # PlayerExplorerPage, schemas.ts, components/
    model-audit/           # ModelAuditPage, BenchmarkSanityPanel, ModelAuditCharts, schemas.ts
  lib/
    api/                   # client.ts (typed fetch + ApiError + AbortSignal), endpoints.ts
    query/                 # keys.ts (centralised query key factory), queryClient.ts
    squad/                 # playerCardSemantics.ts (shared live/provisional/pending card rules)
    kits.ts                # Club kit SVG lookup
  styles/
    fonts.css              # @font-face declarations for Space Grotesk, Space Mono, Fraunces
    tokens.css             # CSS custom properties (Terrace Industrial dark theme)
    index.css              # Tailwind v4 @theme + pitch/card/chamfer utility styles
  types/
    domain.ts, schemas.ts  # Shared domain types & Zod contracts
```

---

## 4. API Communication, Query Invalidation & Live Polling

- **Centralised Query Keys (`web/src/lib/query/keys.ts`):** All server queries
  share structured keys (`seasonState`, `gameweeks`, `userSquad`, `liveGw`,
  `miniLeague`, `players`, `optimizer`).
- **Manual Sync Cache Invalidation (`useManualSyncMutation`):** After a
  successful `POST /api/v1/season/sync`, invalidates season state, squad,
  gameweeks, Mini-League, player explorer, and decision/optimiser queries so
  all five workspaces stay consistent without full-page reloads.
- **Adaptive Live Polling (`useMyTeamQueries.ts`):** Queries
  `GET /api/v1/user-squad/gameweek/{gw}` and `GET /api/v1/fpl/live/{gw}` using
  a dynamic `refetchInterval` driven by the backend's `recommended_poll_seconds`
  (`60s` during active matches, `150s` during provisional bonus windows, `600s`
  heartbeat, sleeping until `KO - 2m`, or `false` when `ALL_FINISHED`) with
  `refetchIntervalInBackground: false` so hidden browser tabs pause network
  activity automatically.
- **Shared Card Semantics (`web/src/lib/squad/playerCardSemantics.ts`):**
  Translates backend P3 fields (`official_live_bonus`,
  `estimated_provisional_bonus`, `live_bps`, `bonus_source`, fixture status)
  into consistent pitch card and drawer badges (`PROVISIONAL`, `EST`, `DNP`,
  pending `-`, or confirmed scores).
