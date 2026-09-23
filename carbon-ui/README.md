# iXora Carbon UI

> IBM Carbon Design System frontend for the **iXora** AgentOS platform.
> Built with Next.js 16 (App Router), TypeScript, and `@carbon/react` v11.

---

## Table of Contents

1. [Overview](#overview)
2. [Getting Started](#getting-started)
3. [Environment Variables](#environment-variables)
4. [Architecture Overview](#architecture-overview)
5. [Folder Structure](#folder-structure)
6. [Routing](#routing)
7. [State Management](#state-management)
8. [API Integration](#api-integration)
9. [Theming](#theming)
10. [Carbon Component Usage](#carbon-component-usage)
11. [Key Features](#key-features)
12. [Adding a New Page](#adding-a-new-page)
13. [Adding a New Component](#adding-a-new-component)
14. [Dependencies](#dependencies)
15. [Known Issues & Workarounds](#known-issues--workarounds)

---

## Overview

`carbon-ui` is a complete rewrite of the original `agent-ui` (shadcn/ui + Tailwind) using IBM's **Carbon Design System**. It maintains full feature parity with the original while adopting Carbon's accessible, enterprise-grade component library. The original agent-ui has been archived to `_archive/agent-ui/`.

### What it covers

| Section | Description |
|---------|-------------|
| **Home** | Agent/team discovery via clickable tiles |
| **Chat** | Streaming multi-agent conversations with HITL tool approval |
| **Studio** | Real-time agent graph visualization + chat interface |
| **Knowledge** | Vector knowledge base CRUD with file/URL upload |
| **Sessions** | Paginated session browser with detail view |
| **Traces** | Distributed tracing viewer with span tree |
| **Config** | Read-only agent configuration viewer |
| **Memory / Metrics / Settings** | Placeholder pages (ready for implementation) |

---

## Getting Started

### Prerequisites

- Node.js ≥ 18
- npm ≥ 9 (or pnpm / yarn)
- A running **AgentOS** backend (default: `http://localhost:7777`)

### Install & Run

```bash
cd carbon-ui
npm install
npm run dev
```

The app starts on **http://localhost:3000** (or the next available port).

### Build for Production

```bash
npm run build
npm start
```

---

## Architecture Overview

```
Browser
  │
  ├── Next.js App Router (carbon-ui/src/app/)
  │     ├── Root layout — ThemeProvider + NuqsAdapter
  │     └── (app) layout — AppHeader + AppSideNav + Content
  │
  ├── Zustand Store (src/store.ts)
  │     └── Persisted to localStorage (endpoints, theme prefs, panel states)
  │
  ├── API Layer (src/api/)
  │     ├── os.ts — AgentOS REST API (agents, sessions, runs)
  │     ├── knowledge.ts — Knowledge base API
  │     └── traces.ts — Distributed tracing API
  │
  ├── Hooks (src/hooks/)
  │     ├── useAIResponseStream — SSE event parser (17+ event types)
  │     ├── useAIStreamHandler — Chat submit / cancel / HITL continue
  │     ├── useChatActions — Endpoint initialization
  │     ├── useChatSessions — Session listing for chat sidebar
  │     └── useSessionDetail — Session detail data fetcher
  │
  └── Components (src/components/)
        ├── shell/ — AppHeader, AppSideNav, CarbonThemeWrapper, EndpointSelector
        ├── home/ — CollapsibleSection, EntityTile
        ├── chat/ — 20 components covering the full chat flow
        ├── knowledge/ — KnowledgePage, Table, FilterBar, DetailPanel, AddModal
        ├── sessions/ — SessionsPage, Table, FilterBar, DetailPanel + tabs
        ├── traces/ — TracesPage, Table, TraceDetailView, SpanTree, SpanDetailPanel
        ├── studio/ — StudioPage, AgentGraph (ReactFlow), StudioChat, useStudioStream
        └── config/ — ConfigBreadcrumb, ConfigSection
```

### Data Flow — Chat SSE Streaming

```
User types → ChatInput.handleSubmit()
  → useAIStreamHandler.handleStreamResponse()
    → AgentOS POST /v1/runs (SSE)
      → useAIResponseStream (parses 17 RunEvent types)
        → Updates Zustand store (messages, toolCalls, streaming state)
          → React re-renders MessageList, InlineToolCalls, AgentThinkingLoader
```

### HITL (Human-in-the-Loop) Tool Approval

When an agent emits a `RunEvent.ToolCallPaused` event:

1. `useAIResponseStream` sets `isPaused = true` in the store
2. `InlineToolCalls` renders a warning `InlineNotification`
3. User clicks Approve / Reject on each `InlineToolCallCard`
4. `InlineToolCalls.handleApprove/handleReject` calls `continueRunFn(tools)`
5. `useAIStreamHandler.continueRun` resumes the SSE stream

---

## Folder Structure

```
carbon-ui/
├── public/                      # Static assets
├── src/
│   ├── app/
│   │   ├── globals.css          # Imports @carbon/styles/css/styles.css
│   │   ├── layout.tsx           # Root layout: ThemeProvider + NuqsAdapter
│   │   └── (app)/
│   │       ├── layout.tsx       # Shell: AppHeader + AppSideNav + Content
│   │       ├── page.tsx         # Home page
│   │       ├── chat/page.tsx
│   │       ├── config/page.tsx
│   │       ├── knowledge/page.tsx
│   │       ├── memory/page.tsx
│   │       ├── metrics/page.tsx
│   │       ├── sessions/page.tsx
│   │       ├── settings/page.tsx
│   │       ├── studio/page.tsx
│   │       └── traces/
│   │           ├── page.tsx
│   │           └── [session_id]/page.tsx
│   ├── api/                     # AgentOS REST + trace API wrappers
│   ├── components/
│   │   ├── shell/               # Layout shell (Header, SideNav, Theming)
│   │   ├── home/                # Home page components
│   │   ├── chat/                # Chat page + HITL + panels
│   │   ├── config/              # Config page components
│   │   ├── knowledge/           # Knowledge base management
│   │   ├── sessions/            # Session browser
│   │   ├── traces/              # Distributed tracing
│   │   └── studio/              # Agent graph + studio chat
│   ├── hooks/                   # Custom React hooks
│   ├── lib/                     # Utilities (URL construction, audio, etc.)
│   ├── store.ts                 # Zustand global store
│   └── types/                   # TypeScript type definitions
├── next.config.ts
├── tsconfig.json
└── package.json
```

---

## Routing

All pages live under the `(app)` route group, which wraps them in the Carbon UIShell layout.

| URL | Component | Description |
|-----|-----------|-------------|
| `/` | `src/app/(app)/page.tsx` | Home — agent/team tile grid |
| `/chat` | `src/components/chat/ChatPage.tsx` | Chat with agents/teams |
| `/studio` | `src/components/studio/StudioPage.tsx` | Agent graph + live chat |
| `/knowledge` | `src/components/knowledge/KnowledgePage.tsx` | Knowledge base management |
| `/sessions` | `src/components/sessions/SessionsPage.tsx` | Session browser |
| `/traces` | `src/components/traces/TracesPage.tsx` | Distributed trace viewer |
| `/traces/[session_id]` | Dynamic trace detail page | Single session trace |
| `/config` | `src/app/(app)/config/page.tsx` | Agent config viewer |
| `/memory` | Placeholder | Memory management (TBD) |
| `/metrics` | Placeholder | Metrics dashboard (TBD) |
| `/settings` | Placeholder | Application settings (TBD) |

### URL Query State

The app uses **nuqs** for URL-persisted query state (survives page refresh):

| Page | Query Params |
|------|-------------|
| Chat | `?agent=<id>` or `?team=<id>`, `?session=<id>` |
| Sessions | `?sort_by=date_desc`, `?type=agent`, `?page=1` |
| Traces | `?page=1` |

---

## State Management

Powered by **Zustand** with `persist` middleware (stores to `localStorage` under the key `ixora-store`).

### Persisted State

| Key | Type | Description |
|-----|------|-------------|
| `savedEndpoints` | `EndpointConfig[]` | All saved AgentOS endpoint configurations, each with its `credential` (see [Auth](#auth)) |
| `activeEndpointId` | `string \| null` | Currently selected endpoint |
| `isEndpointActive` | `boolean` | Connection status indicator |

### Session State (in-memory)

| Key | Description |
|-----|-------------|
| `authToken` | Bearer for the active endpoint, resolved from its credential |
| `authMe` | The caller from `GET /auth/me`: name, role and scopes |
| `messages` | Current chat messages array |
| `isStreaming` | Whether an SSE stream is active |
| `isPaused` | Whether the agent is paused waiting for HITL approval |
| `toolCalls` | All tool calls seen in current session |
| `inProgressToolCallIds` | Set of tool call IDs currently executing |
| `toolCallPanelOpen` | Whether the tool call side panel is visible |
| `chatSessionsPanelOpen` | Whether the sessions side panel is visible |
| `selectedToolCalls` | Tool calls shown in the detail panel |
| `continueRunFn` | Callback to resume a paused run (HITL) |
| `agents` / `teams` | Loaded agent/team lists |
| `mode` | `'agent' \| 'team'` chat mode |

---

## API Integration

### Base URL

Resolved from `selectedEndpoint.url` via `constructEndpointUrl()` in `src/lib/constructEndpointUrl.ts`.

### Auth

`GET /info` tells the UI whether an endpoint requires sign-in (`auth_mode: "jwt"`) or not (`"none"`). Each saved endpoint stores one credential in `localStorage`:

- A sign-in key (`ixp_…`) is exchanged at `POST /auth/token` for a 15-minute JWT, which is kept in memory only. The UI exchanges the key on load, 60 seconds before the JWT expires, and when an API call answers 401 (a role change, a revoked sign-in, an expired token); that call is then retried once with the new JWT (`src/api/authFetch.ts`). When the exchange answers 401, the UI clears the credential and opens `/login`.
- Any other value, such as a service-account token (`agno_pat_…`), is sent as the bearer as-is.

Requests carry `Authorization: Bearer <authToken>`. `/login` signs in with a name and password, with an invite or reset code and a new password, with a token or sign-in key the user already holds (stored once `GET /auth/me` accepts it), or with a login link from `ixora ui` (`/login#code=…&endpoint=…`). A login link is redeemed at once only for an endpoint the browser already uses and holds no sign-in for; any other link asks first, naming the endpoint. Password, code, and link sign-ins create a browser sign-in key that lasts 7 days, and each sign-in names the user it signed in as. The header shows the caller from `GET /auth/me`, and Sign out revokes the key at `POST /auth/logout`. The endpoint editor in the header accepts a credential by the same rule.

Actions whose scope the caller lacks, such as adding knowledge content or deleting sessions, are hidden. The server enforces every route regardless.

### Key API Modules

#### `src/api/os.ts` — AgentOS Core

| Function | Method | Description |
|----------|--------|-------------|
| `getAgentsAPI` | GET | List all registered agents |
| `getTeamsAPI` | GET | List all registered teams |
| `getAgentConfigAPI` | GET | Fetch full agent configuration |
| `getTeamConfigAPI` | GET | Fetch full team configuration |
| `getAllSessionsAPI` | GET | List sessions for agent/team |
| `getSessionAPI` | GET | Get session detail with runs |
| `createSessionAPI` | POST | Create a new chat session |
| `renameSessionAPI` | PATCH | Rename a session |
| `deleteSessionAPI` | DELETE | Delete a single session |
| `bulkDeleteSessionsAPI` | DELETE | Bulk delete sessions |
| `cancelAgentRunAPI` | POST | Cancel in-progress agent run |
| `cancelTeamRunAPI` | POST | Cancel in-progress team run |

#### `src/api/knowledge.ts` — Knowledge Base

| Function | Description |
|----------|-------------|
| `getKnowledgeConfigAPI` | Fetch available knowledge databases |
| `listKnowledgeContentAPI` | Paginated content listing |
| `getKnowledgeContentAPI` | Fetch single content entry |
| `createKnowledgeContentAPI` | Add text/URL content |
| `updateKnowledgeContentAPI` | Update existing content |
| `deleteKnowledgeContentAPI` | Delete content entry |
| `bulkDeleteKnowledgeContentAPI` | Bulk delete |
| `uploadKnowledgeFileAPI` | Upload file to knowledge base |

#### `src/api/traces.ts` — Distributed Tracing

| Function | Description |
|----------|-------------|
| `getOSConfigAPI` | Fetch config (including trace DB list) |
| `getTraceSessionStatsAPI` | Get session-level trace stats |
| `getTracesBySessionIdAPI` | Get spans for a session |

### SSE Streaming

The chat uses **Server-Sent Events** for real-time streaming. Handled by `src/hooks/useAIResponseStream.tsx`.

Supported `RunEvent` types:

| Event | Description |
|-------|-------------|
| `RunStarted` | Stream begins |
| `RunCompleted` | Stream ends successfully |
| `RunError` | Stream error |
| `RunCancelled` | User cancelled |
| `RunResponse` | Text chunk from agent |
| `ToolCallStarted` | Tool execution started |
| `ToolCallCompleted` | Tool execution finished |
| `ToolCallPaused` | HITL: awaiting approval |
| `ReasoningStarted` | Reasoning step started |
| `ReasoningStep` | Reasoning step content |
| `ReasoningCompleted` | Reasoning done |
| `UpdatingMemory` | Memory update in progress |
| `TeamRunStarted` | Team run begins |
| `TeamRunCompleted` | Team run ends |

---

## Theming

The app supports **light** (White) and **dark** (G90) Carbon themes.

### Stack

```
next-themes (ThemeProvider)
  → resolvedTheme: 'light' | 'dark'
    → CarbonThemeWrapper
      → Carbon <Theme theme="white" | "g90">
```

### Implementation Details

- `src/app/layout.tsx` — Wraps with `ThemeProvider` (next-themes)
- `src/components/shell/CarbonThemeWrapper.tsx` — Bridges next-themes → Carbon's `<Theme>` component
- `src/app/globals.css` — Imports `@carbon/styles/css/styles.css` (pre-built, avoids SCSS `@ibm/plex` tilde issues with Turbopack)
- `src/components/shell/AppHeader.tsx` — Toggle button with `mounted` guard to prevent SSR hydration mismatch

### Adding Custom Styles

Use Carbon CSS custom properties (design tokens):

```css
/* Good — uses Carbon tokens */
color: var(--cds-text-primary);
background: var(--cds-layer-01);
border: 1px solid var(--cds-border-subtle-01);

/* Avoid — hardcoded values that don't respond to theme */
color: #161616;
```

---

## Carbon Component Usage

### Shell

| Component | Usage |
|-----------|-------|
| `Header` | Top navigation bar |
| `HeaderMenuButton` | Hamburger to expand/collapse SideNav |
| `HeaderName` | App name / logo area |
| `HeaderGlobalBar` | Right side of header (actions) |
| `HeaderGlobalAction` | Individual icon buttons in header bar |
| `HeaderPanel` | Sliding panel from header (endpoint selector) |
| `SkipToContent` | Accessibility skip link |
| `SideNav` | Left rail navigation |
| `SideNavItems` | Container for nav items |
| `SideNavLink` | Individual navigation link |
| `Theme` | Carbon theme wrapper |
| `Content` | Main content area |

### Data Display

| Component | Usage |
|-----------|-------|
| `DataTable` | Knowledge, Sessions, Traces listing tables |
| `TableToolbar` | Search, batch action bar for DataTable |
| `Pagination` | Page navigation for large datasets |
| `StructuredList` | Session details, span details, metrics |
| `Accordion` / `AccordionItem` | Config sections, tool call items, run history |
| `Tabs` / `Tab` | Session detail panel tabs (Details, Runs, Metrics) |
| `Tag` | Labels, status indicators, count badges |
| `CodeSnippet` | Span attributes, JSON display |

### Forms & Inputs

| Component | Usage |
|-----------|-------|
| `TextArea` | Chat input |
| `TextInput` | Endpoint URL/name fields, knowledge edit form |
| `PasswordInput` | Auth token input |
| `RadioButtonGroup` / `RadioButton` | Endpoint selection |
| `Dropdown` | Knowledge sort, traces DB/time filter |
| `ContentSwitcher` / `Switch` | Studio mode (Agent/Team), Sessions type filter |
| `Select` / `SelectItem` | Studio entity picker |
| `FileUploader` | Knowledge base file upload |

### Feedback & Status

| Component | Usage |
|-----------|-------|
| `InlineLoading` | Agent thinking indicator |
| `InlineNotification` | HITL pause warning |
| `SkeletonText` / `SkeletonPlaceholder` | Loading states in tables |
| `Modal` | Delete confirmation, Add Content form |
| `Button` | All interactive actions |
| `ClickableTile` | Home page agent/team cards |
| `Layer` | Elevation layer for chat area |

---

## Key Features

### 1. Multi-Endpoint Support

Configure multiple AgentOS backend endpoints from the header. Endpoints are saved to `localStorage` and survive page refresh. Supports:
- Add / Edit / Delete endpoints
- A sign-in key or token per endpoint
- Visual connection status indicator

### 2. Real-time Chat Streaming

Full SSE streaming with:
- Progressive message rendering
- Tool call visualization (inline cards + side panel)
- Agent thinking/reasoning steps
- Multimedia messages (images, video, audio)
- Markdown rendering with GFM support

### 3. Human-in-the-Loop (HITL)

When an agent pauses for tool approval:
- Warning banner appears in chat
- Each pending tool call shows Approve / Reject buttons
- Approved tools resume the stream; rejected tools skip execution

### 4. Chat Sessions

- Persistent sessions stored in AgentOS backend
- Sessions panel slides in from the right on `/chat`
- Create new sessions, rename, delete with confirmation modal
- Session history preserved across page reloads

### 5. Knowledge Base Management

- Browse vector knowledge databases
- Full CRUD on knowledge entries (text, URL, file)
- Right-side detail panel with edit form
- Batch delete with DataTable checkboxes

### 6. Session Browser

- Cross-agent/team session aggregation
- Sort by date / name
- URL-persisted pagination and filters
- Tabbed detail view: Details, Runs (with messages), Metrics

### 7. Distributed Traces

- Session-level trace stats table
- Drill into individual spans with collapsible tree
- Span detail panel with attributes as CodeSnippet
- Time range filter (24h, 7d, 30d, All)

### 8. Studio

- Resizable split pane (ReactFlow graph + chat)
- Live node state highlighting during agent runs
- Agent/team mode switcher
- Drag handle for custom pane sizing (30%–80%)

---

## Adding a New Page

1. **Create the route file:**

```
src/app/(app)/my-page/page.tsx
```

```tsx
import MyPage from '@/components/my-page/MyPage'

export const metadata = { title: 'My Page — iXora' }

export default function Page() {
  return <MyPage />
}
```

2. **Create the page component:**

```
src/components/my-page/MyPage.tsx
```

```tsx
'use client'
// Build with Carbon components
import { Button } from '@carbon/react'

export function MyPage() {
  return (
    <div style={{ padding: '1.5rem 2rem' }}>
      <h1 className="cds--heading-04">My Page</h1>
      <Button>Click me</Button>
    </div>
  )
}
```

3. **Add to the navigation** in `src/components/shell/AppSideNav.tsx`:

```tsx
import { MyIcon } from '@carbon/icons-react'

const NAV_ITEMS: NavItem[] = [
  // ...existing items
  { label: 'My Page', href: '/my-page', icon: MyIcon }
]
```

---

## Adding a New Component

1. Create `src/components/<section>/MyComponent.tsx`
2. Import Carbon components from `@carbon/react`
3. Import Carbon icons from `@carbon/icons-react`
4. Use Carbon CSS tokens for any custom styling:

```tsx
'use client'
import { Tile, Tag } from '@carbon/react'
import { Checkmark } from '@carbon/icons-react'

interface MyComponentProps {
  /** Title text to display */
  title: string
  /** Whether the item is active */
  isActive?: boolean
}

/**
 * MyComponent — displays a titled tile with optional active state.
 */
export function MyComponent({ title, isActive = false }: MyComponentProps) {
  return (
    <Tile>
      <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
        <span>{title}</span>
        {isActive && (
          <Tag type="green" size="sm" renderIcon={Checkmark}>
            Active
          </Tag>
        )}
      </div>
    </Tile>
  )
}
```

---

## Dependencies

### Core

| Package | Version | Purpose |
|---------|---------|---------|
| `next` | 15.x | App framework with App Router |
| `react` / `react-dom` | 19.x | UI framework |
| `typescript` | 5.x | Static typing |

### Carbon Design System

| Package | Purpose |
|---------|---------|
| `@carbon/react` | All UI components |
| `@carbon/icons-react` | Icon library |
| `@carbon/styles` | CSS styles (using pre-built bundle) |
| `@carbon/ibm-products` | Extended IBM product components (available, not yet used) |

### State & Navigation

| Package | Purpose |
|---------|---------|
| `zustand` | Global state management |
| `nuqs` | URL query state |
| `next-themes` | Light/dark theme management |

### Chat & Streaming

| Package | Purpose |
|---------|---------|
| `react-markdown` | Markdown rendering |
| `remark-gfm` | GitHub Flavored Markdown |
| `rehype-raw` | Raw HTML in markdown |
| `rehype-sanitize` | XSS protection |
| `sonner` | Toast notifications |

### Studio Graph

| Package | Purpose |
|---------|---------|
| `@xyflow/react` | ReactFlow — agent graph visualization |

---

## Known Issues & Workarounds

### 1. Hydration Mismatch — Theme Toggle Icon

**Issue:** `next-themes` `resolvedTheme` is `undefined` during SSR, causing the theme icon to differ between server and client render.

**Fix in `AppHeader.tsx` and `CarbonThemeWrapper.tsx`:** A `mounted` state is set to `true` in a `useEffect`. Theme-sensitive UI only renders after mount; SSR renders a neutral default.

```tsx
const [mounted, setMounted] = useState(false)
useEffect(() => { setMounted(true) }, [])
const isDark = mounted && resolvedTheme === 'dark'
```

### 2. SCSS `@ibm/plex` Font Resolution

**Issue:** Carbon's SCSS entry point references `@ibm/plex` with tilde (`~@ibm/plex`) which Next.js Turbopack cannot resolve.

**Fix:** Import the pre-built CSS bundle instead of SCSS in `globals.css`:

```css
@import '@carbon/styles/css/styles.css';
```

### 3. `clsx` / `tailwind-merge` Not Available

**Issue:** The original `agent-ui` (now archived to `_archive/agent-ui/`) used `clsx` and `tailwind-merge` via a `cn()` utility. These are not in `carbon-ui`'s dependencies.

**Fix:** `src/lib/utils.ts` uses plain string joining — no external dependency needed since Carbon doesn't use Tailwind classes.

### 4. ReactFlow in Studio

**Issue:** IBM Carbon has no equivalent graph visualization component.

**Decision:** ReactFlow (`@xyflow/react`) is retained in `src/components/studio/AgentGraph.tsx`. It is wrapped with `ReactFlowProvider` in `StudioPage.tsx`. The ReactFlow canvas does not inherit Carbon themes — node colors are hard-coded.
