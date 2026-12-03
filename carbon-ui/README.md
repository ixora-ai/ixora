# Carbon UI

The Ixora web UI: chat with agents and teams, approve IBM i tool calls, and browse sessions, traces, and knowledge. Built with Next.js 16 (App Router), React 18, TypeScript, and IBM's Carbon Design System (`@carbon/react`). It replaced the shadcn/Tailwind `agent-ui`, now in `_archive/agent-ui/`.

## Run it

Needs Node 20 or later, pnpm, and a running AgentOS API.

```bash
cd carbon-ui
pnpm install
pnpm dev          # http://localhost:3001
```

| Script | Does |
|---|---|
| `pnpm dev` | Dev server on port 3001 |
| `pnpm build` | Production build |
| `pnpm start` | Serve the build on port 3001 |
| `pnpm test` | Unit tests (Vitest) |

The container image (`carbon-ui/Dockerfile`) installs with pnpm and runs `next start` on port 3000:

- Repo compose: the `carbon-ui` service, at `http://localhost:3000`.
- Release compose (`deploy/compose.yaml`): the `ui` service runs the published `ghcr.io/ixora-ai/ixora-ui` image, at `http://localhost:13000` (`IXORA_UI_PORT`). `ixora ui` opens it with a single-use login link.

## Which API it talks to

The browser calls the AgentOS API directly, at the endpoint the user picks. There is no server-side proxy in the request path.

- A new browser starts at `http://localhost:<IXORA_API_PORT>`. The UI server reads `IXORA_API_PORT` from its environment on each request; compose passes the port it published the API on. Without it, the port is 18000, the release compose file's default. Change the endpoint on the sign-in screen, in the header's endpoint menu, or with a login link from `ixora ui`, which names the endpoint.
- The API must allow the UI's origin. Its default, `CORS_ORIGINS=*`, does. An explicit list must include the UI origin.

## Sign-in

`GET /info` returns `auth_mode`: `jwt` when the API requires sign-in (`IXORA_AUTH=token`), `none` when it does not.

Each saved endpoint holds one credential. It lives in memory and in the tab's `sessionStorage`, never in `localStorage`: reloading the tab keeps it signed in, and closing the tab or the browser signs it out. A new tab starts signed out.

- A sign-in key (`ixp_…`) is exchanged at `POST /auth/token` for a 15-minute access JWT, kept in memory only.
- Any other value, such as a service-account token (`agno_pat_…`), is sent as the bearer unchanged.

Requests carry `Authorization: Bearer <token>`. The UI exchanges the sign-in key again:

- when the page loads;
- 60 seconds before the JWT expires;
- when an API call answers 401 (role change, revoked sign-in, expired token). `src/api/authFetch.ts` then retries the call once with the new JWT.

When the exchange itself answers 401, the UI clears the credential and opens `/login`.

### The sign-in screen

`/login` offers four ways in:

1. **User and password.**
2. **Invite or reset code** (`ixc_…`, from `ixora users invite` or `ixora users reset`), then a new password.
3. **Token or sign-in key** the user already holds. It is stored once `GET /auth/me` accepts it.
4. **Login link** from `ixora ui`: `/login#code=…&endpoint=…`, valid 60 seconds. The page removes the fragment from the URL and history as soon as it reads it, names the endpoint, and redeems the code only when the user clicks **Sign in**. The API cannot say whose account a code belongs to before it is redeemed, so the account is shown right after (and stays in the header).

Password, code, and link sign-ins create a browser sign-in key that lasts 7 days. After each sign-in the UI shows the user it signed in as.

The header shows the caller from `GET /auth/me` (name and role). **Sign out** revokes the sign-in key at `POST /auth/logout`, forgets it, and reloads the page at `/login`, which drops everything held in memory. The header's endpoint editor accepts a credential by the same rules.

Actions the caller's scopes do not allow are hidden: deleting sessions (`sessions:delete`), adding or editing knowledge (`knowledge:write`), deleting knowledge (`knowledge:delete`). The server enforces every route regardless.

## Pages

All pages except `/login` live under the `(app)` route group, which adds the header, side nav, and `AuthGate`.

| URL | Page |
|---|---|
| `/login` | Sign-in screen |
| `/` | Agent and team tiles |
| `/chat` | Chat with an agent or team, with inline tool-call approval |
| `/config` | Read-only agent or team configuration, opened from a home tile |
| `/knowledge` | Knowledge bases: list, add text, URL, or file, edit, delete |
| `/sessions` | Sessions across agents and teams, with a Details / Runs / Metrics panel |
| `/traces` | Trace stats per session, drilling into a span tree |
| `/traces/[session_id]` | One session's traces |
| `/studio` | Agent graph and chat. Off: `STUDIO_PAGE_ENABLED = false` |
| `/memory` | Placeholder. Off: `MEMORY_PAGE_ENABLED = false` |
| `/metrics`, `/settings` | Placeholders, not in the side nav |

A page that is off returns 404 and is hidden from the nav. The flags are constants in `src/lib/features.ts`, not settings.

Query parameters that survive a reload (`nuqs`):

| Page | Parameters |
|---|---|
| `/chat` | `agent` or `team`, `session`, `db_id` |
| `/config` | `agent` or `team` |
| `/sessions` | `sort_by` (default `date_desc`), `type` (default `agent`), `page` |
| `/traces` | `page` |
| `/studio` | `studio_agent`, `studio_team`, `studio_mode` |

## How it is built

```text
src/
├── app/            # routes: layout.tsx (theme + nuqs), login/, (app)/ (shell + pages)
├── api/            # AgentOS calls; routes.ts lists every endpoint
├── components/     # by page: shell, home, chat, config, knowledge, sessions, traces, studio
├── hooks/          # streaming, sessions, auth session, scope checks
├── lib/            # auth helpers, feature flags, URL building
├── store.ts        # Zustand store
└── types/          # AgentOS, auth, knowledge, and trace types
```

The component inventory is in [`src/components/COMPONENTS.md`](src/components/COMPONENTS.md).

### State

`src/store.ts` is one Zustand store. Only three keys persist, to `localStorage` under `endpoint-storage`:

| Key | Holds |
|---|---|
| `savedEndpoints` | Each saved endpoint: id, name, URL. Credentials are left out; they persist only to `sessionStorage` under `endpoint-credentials`, by endpoint id |
| `activeEndpointId` | The endpoint in use |
| `selectedEndpoint` | Its URL |

Everything else is in memory: the access token and its expiry, the caller from `/auth/me`, chat messages, streaming and pause state, tool calls, panel visibility, and loaded agents and teams.

To reset a browser (saved endpoints included, and the tab's credentials), open `/clear-storage.html` in that tab.

### API calls

- `src/api/routes.ts` builds every AgentOS URL.
- `os.ts` (agents, teams, sessions, cancel), `knowledge.ts`, and `traces.ts` call through `authFetch`, which handles the 401 retry.
- `auth.ts` calls `/info`, `/auth/login`, `/auth/token`, `/auth/logout`, and `/auth/me`.

### Chat streaming and approvals

1. `ChatInput` submits. `useAIStreamHandler` POSTs to `/agents/{id}/runs` or `/teams/{id}/runs`.
2. `useAIResponseStream` reads the streamed response and parses each JSON event.
3. `useAIStreamHandler` applies each event (`RunEvent` in `src/types/os.ts`) to the store; the message list and tool-call cards re-render.
4. On `RunPaused` or `TeamRunPaused`, the store records the paused requirements and `InlineToolCalls` shows **Approve** and **Reject** on each pending call.
5. Once every pending call has a decision, `continueRun` POSTs to `/agents/{id}/runs/{run_id}/continue` (or the team route) and the stream resumes.

## Theming

- `next-themes` holds the theme: `dark` by default, no system detection. The toggle is in the side nav.
- `CarbonThemeWrapper` maps `light` to Carbon `white` and `dark` to Carbon `g100`.
- `src/app/globals.css` imports the pre-built `@carbon/styles/css/styles.css`. Carbon's SCSS entry references `~@ibm/plex`, which Turbopack cannot resolve.
- Style with Carbon tokens, such as `var(--cds-text-primary)` and `var(--cds-layer-01)`, not hex values, so colors follow the theme.

## Add a page

1. Create the route, `src/app/(app)/my-page/page.tsx`, rendering a component.
2. Create the component in `src/components/my-page/` with `'use client'`, built from `@carbon/react` and `@carbon/icons-react`.
3. Add a nav entry to `NAV_ITEMS` in `src/components/shell/AppSideNav.tsx`.
4. Call the API through a function in `src/api/` that uses `authFetch`, with the URL from `routes.ts`.

## Known issues

- **Theme hydration.** `resolvedTheme` is `undefined` during server rendering. `CarbonThemeWrapper` and the side nav's toggle set a `mounted` flag in `useEffect` and render theme-dependent UI only after mount.
- **Studio graph colors.** The ReactFlow canvas (`@xyflow/react`, `src/components/studio/AgentGraph.tsx`) does not follow Carbon themes; its node colors are fixed.
