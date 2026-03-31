# Component Inventory — iXora Carbon UI

> All React components in `src/components/`. Listed by domain with description, props, Carbon components used, and notes.

---

## Table of Contents

- [Shell](#shell)
- [Home](#home)
- [Chat](#chat)
- [Config](#config)
- [Knowledge](#knowledge)
- [Sessions](#sessions)
- [Traces](#traces)
- [Studio](#studio)

---

## Shell

> Global application layout: header, navigation, and theming wrapper.

---

### `shell/CarbonThemeWrapper.tsx`

**Purpose:** Bridges `next-themes` resolved theme to Carbon's `<Theme>` component. Renders children inside the correct Carbon theme context.

**Props:**

| Prop | Type | Description |
|------|------|-------------|
| `children` | `React.ReactNode` | Content to theme |

**Carbon Components:** `Theme`

**Notes:**
- Uses a `mounted` guard to avoid SSR hydration mismatch. Defaults to `white` theme until client-side mount.
- Maps `next-themes` values: `'dark'` → `'g90'`, everything else → `'white'`.
- Wraps with `style={{ minHeight: '100vh' }}` to ensure full-height theming.

**Used by:** `src/app/(app)/layout.tsx`

---

### `shell/AppHeader.tsx`

**Purpose:** Top navigation bar. Contains the app name, endpoint selector, chat-specific panel toggles (tool calls, sessions), and the light/dark theme toggle.

**Props:**

| Prop | Type | Description |
|------|------|-------------|
| `isSideNavExpanded` | `boolean` | Whether the side nav is currently expanded |
| `onClickSideNavExpand` | `() => void` | Callback to toggle the side nav |

**Carbon Components:** `Header`, `HeaderMenuButton`, `HeaderName`, `HeaderGlobalBar`, `HeaderGlobalAction`, `SkipToContent`

**Icons:** `Light`, `Moon`, `ToolsAlt`, `Events`

**Behavior:**
- Tool call panel toggle and sessions panel toggle are **only rendered on `/chat`** routes (detected via `usePathname`).
- Theme toggle uses `mounted` state to prevent hydration mismatch — renders `<Moon />` server-side and switches to the correct icon after client mount.
- Reads/writes `toolCallPanelOpen` and `chatSessionsPanelOpen` from Zustand store.

**Used by:** `src/app/(app)/layout.tsx`

---

### `shell/AppSideNav.tsx`

**Purpose:** Left rail navigation with icons for all 8 primary sections.

**Props:**

| Prop | Type | Description |
|------|------|-------------|
| `isSideNavExpanded` | `boolean` | Drives the expanded/collapsed state |
| `onSideNavBlur?` | `() => void` | Called when focus leaves the nav (collapse on blur) |

**Carbon Components:** `SideNav`, `SideNavItems`, `SideNavLink`

**Navigation Items:**

| Label | Path | Icon |
|-------|------|------|
| Home | `/` | `Home` |
| Chat | `/chat` | `Chat` |
| Studio | `/studio` | `IbmWatsonStudio` |
| Knowledge | `/knowledge` | `DataBase` |
| Memory | `/memory` | `Cognitive` |
| Sessions | `/sessions` | `DataVolume` |
| Traces | `/traces` | `Activity` |
| Metrics | `/metrics` | `Dashboard` |

**Active State:** Determined by `usePathname()`. Exact match for `/`, `startsWith` for all others.

**Used by:** `src/app/(app)/layout.tsx`

---

### `shell/EndpointSelector.tsx`

**Purpose:** Full AgentOS endpoint management panel. Triggered by the server icon in the header. Supports add, edit, delete, and select endpoints.

**Props:** None (reads/writes directly from Zustand store)

**Carbon Components:** `HeaderGlobalAction`, `HeaderPanel`, `Button`, `TextInput`, `PasswordInput`, `RadioButtonGroup`, `RadioButton`, `Tag`

**Icons:** `ServerDns`, `Add`, `TrashCan`, `Close`

**State (local):**
- `panelOpen` — whether the `HeaderPanel` is visible
- `editingId` — the ID of the endpoint currently being edited (null = not editing)
- `showAddForm` — whether the "add new endpoint" form is visible
- `newEndpoint` — form state for a new endpoint
- `editValues` — form state for the currently-edited endpoint

**Zustand:** `savedEndpoints`, `setSavedEndpoints`, `activeEndpointId`, `setActiveEndpointId`, `isEndpointActive`

**Key Functions:**

| Function | Description |
|----------|-------------|
| `handleAdd()` | Validates and adds a new endpoint to the store |
| `handleDelete(id)` | Removes endpoint; falls back to first remaining |
| `handleSaveEdit(id)` | Persists edits to the store |
| `startEdit(endpoint)` | Populates edit form values |

**Used by:** `shell/AppHeader.tsx`

---

## Home

> Agent and team discovery landing page.

---

### `home/CollapsibleSection.tsx`

**Purpose:** Accordion section with a count badge for displaying groups of entities (agents, teams).

**Props:**

| Prop | Type | Description |
|------|------|-------------|
| `title` | `string` | Section heading |
| `count?` | `number` | Badge count shown next to title |
| `children` | `React.ReactNode` | Content inside the accordion |

**Carbon Components:** `Accordion`, `AccordionItem`, `Tag`

**Notes:**
- Open by default (`open={true}` on `AccordionItem`).
- Count badge uses `Tag type="gray"` for a neutral pill appearance.

**Used by:** `src/app/(app)/page.tsx`

---

### `home/EntityTile.tsx`

**Purpose:** Clickable tile representing a single agent or team. Shows the entity name, model tag, and navigates to the chat page on click.

**Props:**

| Prop | Type | Description |
|------|------|-------------|
| `entity` | `AgentDetails \| TeamDetails` | The agent or team to display |
| `type` | `'agent' \| 'team'` | Determines the navigation query parameter |

**Carbon Components:** `ClickableTile`, `Tag`

**Behavior:**
- On click: sets `?agent=<id>` or `?team=<id>` in the URL and navigates to `/chat`.
- Model name shown as `Tag type="blue"` when available.

**Used by:** `src/app/(app)/page.tsx`

---

## Chat

> Full chat interface with streaming, HITL, side panels, and multimedia support.

---

### `chat/ChatPage.tsx`

**Purpose:** Top-level orchestrator for the chat view. Handles endpoint initialization, auth token from environment, and session loading. Composes `ChatArea`, `ToolCallPanel`, and `SessionsPanel` in a horizontal flex layout.

**Props:** None

**Hooks:** `useChatActions`, `useChatSessions`

**Zustand:** `selectedEndpoint`, `hydrated`, `mode`, `authToken`, `setAuthToken`, `savedEndpoints`, `setSavedEndpoints`, `activeEndpointId`

**Notes:**
- Applies `NEXT_PUBLIC_OS_SECURITY_KEY` from environment to auto-populate auth token on first load.
- The three child panels flex horizontally: `ChatArea` takes remaining space, panels slide in from right.

**Used by:** `src/app/(app)/chat/page.tsx`

---

### `chat/ChatArea.tsx`

**Purpose:** Scrollable message list + sticky bottom input. Uses Carbon `Layer` to elevate the chat surface.

**Props:** None

**Carbon Components:** `Layer`

**Layout:**
- Outer flex column, fills available width
- Message area: `flex: 1`, overflows vertically, max-width 672px centered
- Input area: fixed height, bordered top

**Used by:** `chat/ChatPage.tsx`

---

### `chat/MessageList.tsx`

**Purpose:** Maps `messages` from the store to `MessageItem` components. Implements auto-scroll to the latest message. Shows `ChatBlankState` when no messages exist.

**Props:** None

**Zustand:** `messages`, `isStreaming`

**Refs:** `useRef` for the bottom scroll sentinel; `useEffect` on `messages.length` triggers `scrollIntoView`.

**Used by:** `chat/ChatArea.tsx`

---

### `chat/MessageItem.tsx`

**Purpose:** Renders a single chat message. Delegates to `UserMessage` (right-aligned) or `AgentMessage` (left-aligned with full content).

**Agent message content:**
- `MarkdownRenderer` for text content
- `InlineToolCalls` for tool call groups
- `Images`, `Videos`, `Audios` for multimedia
- `AgentThinkingLoader` when `isStreaming` and message is last

**Used by:** `chat/MessageList.tsx`

---

### `chat/MarkdownRenderer.tsx`

**Purpose:** Renders markdown content using `react-markdown` with GitHub Flavored Markdown and safe HTML support.

**Props:**

| Prop | Type | Description |
|------|------|-------------|
| `content` | `string` | Markdown string to render |

**Libraries:** `react-markdown`, `remark-gfm`, `rehype-raw`, `rehype-sanitize`

**Notes:**
- Custom component overrides style headings, code blocks, and links using Carbon CSS tokens.
- `rehype-sanitize` prevents XSS in raw HTML content.

**Used by:** `chat/MessageItem.tsx`, `sessions/tabs/RunItem.tsx`

---

### `chat/AgentThinkingLoader.tsx`

**Purpose:** Animated "thinking" indicator shown while the agent stream is active and no content has arrived yet.

**Props:** None

**Carbon Components:** `InlineLoading`

**Notes:** Renders `<InlineLoading description="Thinking…" />` with Carbon's animated spinner.

**Used by:** `chat/MessageItem.tsx`

---

### `chat/ChatBlankState.tsx`

**Purpose:** Empty state shown when no messages exist in the current session.

**Props:** None

**Carbon Components:** `Tile`

**Content:** Tile with an icon and instructional text "Select an agent or team and start chatting".

**Used by:** `chat/MessageList.tsx`

---

### `chat/ChatInput.tsx`

**Purpose:** Chat message composition. Supports keyboard submit (`Enter`), streaming cancellation, and HITL continuation registration.

**Props:** None

**Carbon Components:** `TextArea`, `Button`

**Icons:** `SendAlt`, `StopOutline`

**Key Logic:**
- `handleSubmit()` — trims input, calls `useAIStreamHandler.handleStreamResponse()`
- `handleKeyDown()` — submits on `Enter` (not `Shift+Enter`, not composing)
- During streaming: shows Stop (`StopOutline`) button instead of Send
- Disabled when no `?agent` or `?team` query param is present
- Registers `continueRunFn` in store on mount so `InlineToolCalls` can call it

**Used by:** `chat/ChatArea.tsx`

---

### `chat/InlineToolCalls.tsx`

**Purpose:** Renders tool call cards inline within a message, with HITL approve/reject actions and a link to open the tool call panel.

**Props:**

| Prop | Type | Description |
|------|------|-------------|
| `toolCalls` | `ToolCall[]` | Tool calls to display |

**Carbon Components:** `InlineNotification`, `Button`

**Icons:** `ToolsAlt`

**HITL Flow:**
1. When `isPaused`, shows a `kind="warning"` `InlineNotification`
2. Each card with `requires_confirmation` shows Approve/Reject buttons
3. `handleApprove(tc)` marks the tool call as confirmed and calls `continueRunFn`
4. `handleReject(tc)` marks all other tool calls confirmed and calls `continueRunFn`

**Used by:** `chat/MessageItem.tsx`

---

### `chat/InlineToolCallCard.tsx`

**Purpose:** Expandable card for a single tool call within the message flow. Shows tool name, arguments, result, and approval buttons.

**Props:**

| Prop | Type | Description |
|------|------|-------------|
| `toolCall` | `ToolCall` | The tool call to render |
| `isInProgress` | `boolean` | Show loading state |
| `isPendingConfirmation` | `boolean` | Show approve/reject buttons |
| `onApprove` | `(tc: ToolCall) => void` | Approve callback |
| `onReject` | `(tc: ToolCall) => void` | Reject callback |

**Carbon Components:** `Button`

**Notes:** Arguments and results rendered as preformatted JSON.

**Used by:** `chat/InlineToolCalls.tsx`

---

### `chat/ToolCallPanel.tsx`

**Purpose:** Right-side sliding panel (380px) showing all tool calls from the current session. Controlled by `toolCallPanelOpen` in Zustand.

**Props:** None

**Carbon Components:** `Accordion`

**Child Components:** `ToolCallItem`

**Notes:** Panel appears as a flex sibling (not a modal/overlay). Hidden with `display: none` when closed.

**Used by:** `chat/ChatPage.tsx`

---

### `chat/ToolCallItem.tsx`

**Purpose:** Single `AccordionItem` showing a tool call's name, arguments (JSON), and result (JSON) in the tool call panel.

**Props:**

| Prop | Type | Description |
|------|------|-------------|
| `toolCall` | `ToolCall` | Tool call data |
| `index` | `number` | Position in list (for default title) |

**Carbon Components:** `AccordionItem`

**Used by:** `chat/ToolCallPanel.tsx`

---

### `chat/SessionsPanel.tsx`

**Purpose:** Right-side sliding panel (320px) listing all chat sessions for the current agent/team. Controlled by `chatSessionsPanelOpen` in Zustand.

**Props:** None

**Child Components:** `SessionItem`

**Notes:**
- Loads sessions via `useChatSessions` hook in `ChatPage`
- Sessions filtered to the `?agent` or `?team` currently selected
- "New Chat" button creates a new session

**Used by:** `chat/ChatPage.tsx`

---

### `chat/SessionItem.tsx`

**Purpose:** Single row in the sessions panel. Shows session name, date, and delete button.

**Props:**

| Prop | Type | Description |
|------|------|-------------|
| `session` | `SessionEntry` | Session data |
| `isActive` | `boolean` | Whether this is the selected session |
| `onSelect` | `() => void` | Callback to select the session |
| `onDelete` | `() => void` | Callback to open delete confirmation |

**Carbon Components:** `Button`

**Icons:** `TrashCan`

**Used by:** `chat/SessionsPanel.tsx`

---

### `chat/DeleteSessionModal.tsx`

**Purpose:** Carbon `Modal` confirmation dialog for deleting a session.

**Props:**

| Prop | Type | Description |
|------|------|-------------|
| `open` | `boolean` | Whether modal is visible |
| `onClose` | `() => void` | Cancel callback |
| `onConfirm` | `() => void` | Delete confirmation callback |
| `sessionName?` | `string` | Session name shown in message body |

**Carbon Components:** `Modal`

**Notes:** Uses `danger` variant (`primaryButtonText="Delete"` with red styling).

**Used by:** `chat/SessionsPanel.tsx`

---

### `chat/multimedia/Images.tsx`

**Purpose:** Renders image attachments from a message as `<img>` elements.

**Props:**

| Prop | Type | Description |
|------|------|-------------|
| `images` | `ImageData[]` | Array of image data (url or base64) |

**Notes:** Supports both URL strings and base64-encoded data URIs.

**Used by:** `chat/MessageItem.tsx`

---

### `chat/multimedia/Videos.tsx`

**Purpose:** Renders video attachments using native HTML5 `<video>` element.

**Props:**

| Prop | Type | Description |
|------|------|-------------|
| `videos` | `VideoData[]` | Array of video data |

**Used by:** `chat/MessageItem.tsx`

---

### `chat/multimedia/Audios.tsx`

**Purpose:** Renders audio attachments using native HTML5 `<audio>` element with controls.

**Props:**

| Prop | Type | Description |
|------|------|-------------|
| `audios` | `AudioData[]` | Array of audio data |

**Used by:** `chat/MessageItem.tsx`

---

## Config

> Read-only configuration viewer for agent configuration.

---

### `config/ConfigBreadcrumb.tsx`

**Purpose:** Carbon `Breadcrumb` navigation for the config page.

**Props:**

| Prop | Type | Description |
|------|------|-------------|
| `agentName?` | `string` | Current agent name |

**Carbon Components:** `Breadcrumb`, `BreadcrumbItem`

**Used by:** `src/app/(app)/config/page.tsx`

---

### `config/ConfigSection.tsx`

**Purpose:** `AccordionItem` wrapper for a config section. Renders labeled key-value pairs (`ConfigRow`).

**Props:**

| Prop | Type | Description |
|------|------|-------------|
| `title` | `string` | Section label |
| `badge?` | `number` | Optional count badge |
| `children` | `React.ReactNode` | Config rows |

**Carbon Components:** `AccordionItem`, `Tag`

**Used by:** `src/app/(app)/config/page.tsx`

---

## Knowledge

> Knowledge base management with CRUD operations, filtering, and batch actions.

---

### `knowledge/KnowledgePage.tsx`

**Purpose:** Full-page orchestrator for the knowledge base. Fetches database configs and content, manages pagination and sort state, and composes all sub-components.

**Props:** None (reads from Zustand store)

**Carbon Components:** `Button`, `Pagination`

**Icons:** `Add`, `Renew`

**State:**
- `databases` — Available knowledge databases from config API
- `selectedDbId` — Currently selected database
- `currentPage` — Pagination page
- `content` — Loaded knowledge content items
- `paginationMeta` — Total count from API
- `loading` — Fetch in progress
- `addModalOpen` — Whether the Add Content modal is open

**Key Methods:**
- `fetchContent()` — Fetches paginated, sorted content for the selected DB
- `handleDeleteComplete()` — Refreshes content after deletion

**Used by:** `src/app/(app)/knowledge/page.tsx`

---

### `knowledge/KnowledgeFilterBar.tsx`

**Purpose:** Filter bar with database selector dropdown and sort order dropdown.

**Props:**

| Prop | Type | Description |
|------|------|-------------|
| `databases` | `KnowledgeDatabaseConfig[]` | Available databases |
| `selectedDbId` | `string` | Currently selected DB ID |
| `onDbChange` | `(id: string) => void` | Callback when DB changes |

**Carbon Components:** `Dropdown`

**Zustand:** `knowledgeSortOrder`, `setKnowledgeSortOrder`

**Used by:** `knowledge/KnowledgePage.tsx`

---

### `knowledge/KnowledgeTable.tsx`

**Purpose:** `DataTable` listing knowledge content with checkboxes for batch delete, skeleton loading states, and row click to open detail panel.

**Props:**

| Prop | Type | Description |
|------|------|-------------|
| `content` | `KnowledgeContent[]` | Items to display |
| `loading` | `boolean` | Show skeleton rows |
| `totalCount` | `number` | For header count display |
| `dbId` | `string` | Required for delete API calls |
| `onDeleteComplete` | `() => void` | Refresh callback |

**Carbon Components:** `DataTable`, `Table`, `TableHead`, `TableRow`, `TableHeader`, `TableBody`, `TableCell`, `TableSelectAll`, `TableSelectRow`, `TableToolbar`, `TableBatchActions`, `TableBatchAction`, `SkeletonText`

**Zustand:** `selectedKnowledgeIds`, `setSelectedKnowledgeIds`, `setSelectedKnowledgeItem`

**Used by:** `knowledge/KnowledgePage.tsx`

---

### `knowledge/KnowledgeDetailPanel.tsx`

**Purpose:** Right-side 400px panel showing details and edit form for a selected knowledge item.

**Props:**

| Prop | Type | Description |
|------|------|-------------|
| `dbId` | `string` | Database ID (required for API calls) |
| `onDeleteComplete` | `() => void` | Refresh callback after delete |
| `onSaveComplete` | `() => void` | Refresh callback after save |

**Carbon Components:** `Button`

**Child Components:** `KnowledgeDetailForm`

**Zustand:** `selectedKnowledgeItem`, `setSelectedKnowledgeItem`

**Notes:** Visible only when `selectedKnowledgeItem` is non-null in the store.

**Used by:** `knowledge/KnowledgePage.tsx`

---

### `knowledge/KnowledgeDetailForm.tsx`

**Purpose:** Edit form for a knowledge content item. Shows name, content, metadata, and Save / Delete actions.

**Props:**

| Prop | Type | Description |
|------|------|-------------|
| `item` | `KnowledgeContent` | Item to edit |
| `dbId` | `string` | Database ID |
| `onSave` | `() => void` | Save success callback |
| `onDelete` | `() => void` | Delete success callback |

**Carbon Components:** `TextInput`, `TextArea`, `Button`

**Used by:** `knowledge/KnowledgeDetailPanel.tsx`

---

### `knowledge/AddContentModal.tsx`

**Purpose:** Two-step modal for adding knowledge content. Step 1: choose type (text, URL, file). Step 2: fill the form for that type.

**Props:**

| Prop | Type | Description |
|------|------|-------------|
| `open` | `boolean` | Modal visibility |
| `onClose` | `() => void` | Close callback |
| `dbId` | `string` | Target database |
| `onUploadComplete` | `() => void` | Refresh callback |

**Carbon Components:** `Modal`, `FileUploader`, `TextInput`, `TextArea`, `Button`

**Steps:**
1. `'select'` — Icon grid of content type options
2. `'form'` — Type-specific form (text editor, URL input, file upload)

**Used by:** `knowledge/KnowledgePage.tsx`

---

## Sessions

> Cross-agent session browser with pagination, sorting, and detail view.

---

### `sessions/SessionsPage.tsx`

**Purpose:** Page orchestrator. Fetches sessions across all agents and teams (parallel API calls), applies client-side sort, paginates, and renders table + detail panel.

**Props:** None

**Carbon Components:** `Button`, `Pagination`

**URL State (nuqs):** `?sort_by`, `?type`, `?page`

**Key Logic:**
- Iterates over all `agents` (or `teams`) from store and fetches sessions for each
- Merges results into a single flat array
- Sorts with `useMemo` based on `sortBy` query param
- Paginates client-side (25 items/page)

**Used by:** `src/app/(app)/sessions/page.tsx`

---

### `sessions/SessionsFilterBar.tsx`

**Purpose:** Filter controls with `ContentSwitcher` for type (Agent/Team) and `Dropdown` for sort order.

**Props:** None (reads/writes URL query state via `nuqs`)

**Carbon Components:** `ContentSwitcher`, `Switch`, `Dropdown`

**URL Params:** `?type`, `?sort_by`

**Used by:** `sessions/SessionsPage.tsx`

---

### `sessions/SessionsTable.tsx`

**Purpose:** `DataTable` for sessions with batch delete, skeleton loading, and row click to open the detail panel.

**Props:**

| Prop | Type | Description |
|------|------|-------------|
| `sessions` | `SessionEntry[]` | Sessions to display |
| `loading` | `boolean` | Show skeleton rows |
| `totalCount` | `number` | For display |
| `onDeleteComplete` | `() => void` | Refresh after delete |

**Carbon Components:** `DataTable`, `TableToolbar`, `TableBatchActions`, `TableBatchAction`, `SkeletonText`

**Zustand:** `selectedSessionIds`, `setSelectedSessionIds`, `setSelectedSessionItem`

**Used by:** `sessions/SessionsPage.tsx`

---

### `sessions/SessionDetailPanel.tsx`

**Purpose:** Right-side 480px panel with `Tabs` for session details. Closes when a different session is selected.

**Props:**

| Prop | Type | Description |
|------|------|-------------|
| `sessions` | `SessionEntry[]` | Full session list (for lookup) |
| `onDeleteComplete` | `() => void` | Refresh callback |

**Carbon Components:** `Tabs`, `Tab`, `TabList`, `TabPanels`, `TabPanel`, `Button`

**Tabs:** Details, Runs, Metrics

**Zustand:** `selectedSessionItem`, `setSelectedSessionItem`

**Used by:** `sessions/SessionsPage.tsx`

---

### `sessions/tabs/DetailsTab.tsx`

**Purpose:** Tab content showing session metadata as a `StructuredList`.

**Props:**

| Prop | Type | Description |
|------|------|-------------|
| `sessionData` | `SessionDetail` | Loaded session detail |

**Carbon Components:** `StructuredList`, `StructuredListHead`, `StructuredListBody`, `StructuredListRow`, `StructuredListCell`

**Rows:** Session ID (with copy), Agent/Team, Created, Updated

**Used by:** `sessions/SessionDetailPanel.tsx`

---

### `sessions/tabs/RunsTab.tsx`

**Purpose:** Tab content listing all runs in a session as `Accordion` items.

**Props:**

| Prop | Type | Description |
|------|------|-------------|
| `sessionData` | `SessionDetail` | Loaded session detail |

**Carbon Components:** `Accordion`

**Child Components:** `RunItem`

**Used by:** `sessions/SessionDetailPanel.tsx`

---

### `sessions/tabs/RunItem.tsx`

**Purpose:** Single `AccordionItem` for a run. Shows run messages with `MarkdownRenderer` and associated tool calls.

**Props:**

| Prop | Type | Description |
|------|------|-------------|
| `run` | `RunDetail` | Run data |
| `index` | `number` | Position in list |

**Carbon Components:** `AccordionItem`, `Tag`

**Used by:** `sessions/tabs/RunsTab.tsx`

---

### `sessions/tabs/MetricsTab.tsx`

**Purpose:** Tab content showing run metrics as a `StructuredList` (token counts, duration, etc.).

**Props:**

| Prop | Type | Description |
|------|------|-------------|
| `sessionData` | `SessionDetail` | Loaded session detail |

**Carbon Components:** `StructuredList`

**Metrics displayed:** Input tokens, output tokens, total tokens, run duration

**Used by:** `sessions/SessionDetailPanel.tsx`

---

## Traces

> Distributed tracing viewer with span-level drill-down.

---

### `traces/TracesPage.tsx`

**Purpose:** Page orchestrator. Fetches trace database configs and session stats. Provides DB and time-range filter dropdowns. Switches to `TraceDetailView` when `tracesView === 'detail'`.

**Props:** None

**Carbon Components:** `Button`, `Dropdown`, `Pagination`, `Tag`

**Icons:** `Renew`

**Time Ranges:** All Time, Last 24h, Last 7 days, Last 30 days

**URL State (nuqs):** `?page`

**Zustand:** `tracesView`, `selectedEndpoint`, `authToken`

**Used by:** `src/app/(app)/traces/page.tsx`

---

### `traces/TracesTable.tsx`

**Purpose:** `DataTable` showing session-level trace stats: session ID, span count, duration, status.

**Props:**

| Prop | Type | Description |
|------|------|-------------|
| `sessions` | `TraceSessionStats[]` | Sessions to display |
| `loading` | `boolean` | Show skeleton |
| `totalCount?` | `number` | For header display |

**Carbon Components:** `DataTable`, `SkeletonText`

**Behavior:** Row click sets `selectedTraceSessionId` in Zustand and switches `tracesView` to `'detail'`.

**Used by:** `traces/TracesPage.tsx`

---

### `traces/TraceDetailView.tsx`

**Purpose:** Detail view for a single trace session. Shows a header with copyable metadata tags and `TraceSpanTree` for the span hierarchy.

**Props:**

| Prop | Type | Description |
|------|------|-------------|
| `dbId` | `string` | Database ID for API calls |

**Carbon Components:** `Button`, `Tag`

**Icons:** `ArrowLeft`, `Copy`

**Notes:**
- Back button sets `tracesView` back to `'list'`
- Copyable tags for session ID, run ID, trace ID, model

**Used by:** `traces/TracesPage.tsx`

---

### `traces/TraceSpanTree.tsx`

**Purpose:** Recursive tree renderer for distributed trace spans. Each span is an expandable row showing duration, status, and attributes.

**Props:**

| Prop | Type | Description |
|------|------|-------------|
| `nodes` | `TraceNode[]` | Root-level span nodes |
| `depth?` | `number` | Indentation level (default: 0) |

**Carbon Components:** `Accordion`, `AccordionItem`

**Notes:** Child spans are rendered recursively. Depth controls left-padding for visual hierarchy.

**Used by:** `traces/TraceDetailView.tsx`

---

### `traces/SpanDetailPanel.tsx`

**Purpose:** Right-side panel showing attributes and events for a selected span as a `StructuredList` and `CodeSnippet`.

**Props:**

| Prop | Type | Description |
|------|------|-------------|
| `span` | `TraceNode` | Selected span |
| `onClose` | `() => void` | Close callback |

**Carbon Components:** `StructuredList`, `CodeSnippet`, `Button`

**Displays:** Duration, status code, HTTP method, input/output tokens, raw attributes JSON

**Used by:** `traces/TraceDetailView.tsx`

---

## Studio

> Real-time agent graph visualization with an integrated chat interface.

---

### `studio/StudioPage.tsx`

**Purpose:** Full studio page with resizable split pane: ReactFlow graph on the left, `StudioChat` on the right. Manages agent/team selection and SSE streaming.

**Props:** None

**Carbon Components:** `ContentSwitcher`, `Switch`, `Select`, `SelectItem`

**External Libraries:** `@xyflow/react` (`ReactFlowProvider`)

**Local State:**
- `agents` / `teams` — Loaded from API
- `selectedAgentId` / `selectedTeamId` — Current selection
- `mode` — `'agent' \| 'team'`
- `graphPct` — Width percentage for graph panel (30–80%, default 60%)
- `isDragging` — Ref tracking drag state

**Resizable Split Pane:**
- Drag handle between graph and chat panels
- Mouse down/move/up event listeners on `window`
- Clamped between 30% and 80%

**Used by:** `src/app/(app)/studio/page.tsx`

---

### `studio/AgentGraph.tsx`

**Purpose:** ReactFlow-based visualization of the agent graph. Renders three node types: `PillNode` (model), `AgentNode` (agent), `ToolsNode` (tool set). Animates edges during streaming.

**Props:**

| Prop | Type | Description |
|------|------|-------------|
| `nodeStates` | `Record<string, string>` | Agent node state map (idle/active/done) |
| `activeEdge` | `string \| null` | Currently animating edge ID |
| `completedEdges` | `Set<string>` | Edges that have completed |

**External Libraries:** `@xyflow/react`

**Node Types:**
- `PillNode` — Model node (top)
- `AgentNode` — Agent with input/output handles
- `ToolsNode` — Tool group node

**Notes:** Must be wrapped in `ReactFlowProvider`. Node colors do not inherit Carbon themes — uses fixed color constants.

**Used by:** `studio/StudioPage.tsx`

---

### `studio/StudioChat.tsx`

**Purpose:** Chat panel for the Studio. Displays streaming content, run status, tool call history as `StructuredList`, and a `TextArea` for message input.

**Props:**

| Prop | Type | Description |
|------|------|-------------|
| `content` | `string` | Current streaming/completed response |
| `status` | `string` | Run status label |
| `statusDetail?` | `string` | Additional status info |
| `toolCallHistory` | `Array<{tool, args, result?}>` | Tool calls from this run |
| `error?` | `string` | Error message to display |
| `onSend` | `(msg: string) => void` | Submit callback |
| `disabled?` | `boolean` | Disable input when no entity selected |

**Carbon Components:** `InlineLoading`, `StructuredList`, `TextArea`, `Button`

**Used by:** `studio/StudioPage.tsx`

---

### `studio/useStudioStream.ts`

**Purpose:** Custom hook managing SSE streaming for the Studio. Parses agent graph events and accumulates tool call history, node states, and response content.

**Returns:**

| Field | Type | Description |
|-------|------|-------------|
| `nodeStates` | `Record<string, string>` | Per-agent-node state |
| `activeEdge` | `string \| null` | Currently active graph edge |
| `completedEdges` | `Set<string>` | Completed graph edges |
| `toolCallHistory` | `ToolCallRecord[]` | All tool calls in this run |
| `content` | `string` | Accumulated response text |
| `status` | `string` | Human-readable run status |
| `statusDetail` | `string` | Additional status context |
| `error` | `string \| null` | Error message if failed |
| `sendMessage` | `(msg, agentId, teamId, mode) => void` | Start a new stream |

**Used by:** `studio/StudioPage.tsx`
