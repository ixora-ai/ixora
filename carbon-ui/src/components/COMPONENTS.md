# Components

Every React component under `src/components/`, by folder. Props are in each file's `…Props` interface. Hooks live in `src/hooks/`.

## shell

| Component | Purpose |
|---|---|
| `AppHeader.tsx` | Top bar. Shows `ChatHeaderControls` on `/chat`, `StudioHeaderControls` on `/studio`, `AgentOSDropdown` on `/`, `/sessions`, `/traces`, and `/knowledge`, and `UserMenu` everywhere. Opens `AgentConfigModal`. |
| `AppSideNav.tsx` | Left rail: Home, Chat, Knowledge, Sessions, Traces (plus Studio and Memory when their flags are on), and the light/dark toggle |
| `AuthGate.tsx` | Runs the sign-in refresher for the active endpoint. Renders the page once the bearer is resolved, or routes to `/login`. |
| `UserMenu.tsx` | The caller's name and role from `GET /auth/me`, and **Sign out** |
| `AgentOSDropdown.tsx` | Saved AgentOS endpoints: add, edit, delete, select, each with its credential |
| `ChatHeaderControls.tsx` | Chat header: endpoint, agent/team mode, agent or team picker, config, sessions panel, new chat |
| `StudioHeaderControls.tsx` | Studio header: endpoint, mode, agent or team picker |
| `AgentConfigModal.tsx` | Configuration of the selected agent or team |
| `CarbonThemeWrapper.tsx` | Maps the `next-themes` theme to Carbon `<Theme>`: `white` or `g100` |

Not imported anywhere: `EndpointSelector.tsx`, `EndpointDropdown.tsx`, `ThemeToggle.tsx`.

## home

| Component | Purpose |
|---|---|
| `CollapsibleSection.tsx` | Accordion section with a count badge for a group of tiles |
| `EntityTile.tsx` | Agent or team tile. Opens `/chat`; its config action opens `/config`. |

## chat

| Component | Purpose |
|---|---|
| `ChatPage.tsx` | Page: chat area plus the side panels |
| `ChatArea.tsx` | Scrolling message list and the input |
| `ChatBlankState.tsx` | Empty state before the first message |
| `ChatInput.tsx` | Message input. Enter sends; a stop button cancels a streaming run. |
| `MessageList.tsx` | Renders store messages as `MessageItem`s and scrolls to the end |
| `MessageItem.tsx` | One message: `UserMessage` or `AgentMessage` |
| `MarkdownRenderer.tsx` | Markdown with GFM and sanitizing (`react-markdown`) |
| `CodeBlock.tsx` | Highlighted code block with copy and copy-as-Markdown |
| `AgentThinkingLoader.tsx` | "Thinking..." indicator |
| `InlineToolCalls.tsx` | Tool-call cards in the message. Collects Approve / Reject for every pending call, then continues the run. |
| `InlineToolCallCard.tsx` | One tool call: name, arguments, result, and approval buttons |
| `ToolCallPanel.tsx` | Right panel listing the session's tool calls, live while streaming |
| `ToolCallItem.tsx` | One tool call in that panel |
| `SessionsPanel.tsx` | Right panel listing the selected agent's or team's sessions |
| `SessionItem.tsx` | One session row: select or delete (delete needs `sessions:delete`) |
| `DeleteSessionModal.tsx` | Confirms a session delete |
| `multimedia/Images.tsx`, `Videos.tsx`, `Audios.tsx` | Media attachments in a message |

## config

| Component | Purpose |
|---|---|
| `ConfigBreadcrumb.tsx` | Breadcrumb for the config page |
| `ConfigSection.tsx` | Accordion item grouping config rows |

## knowledge

| Component | Purpose |
|---|---|
| `KnowledgePage.tsx` | Page: knowledge bases, content, pagination. Adding content needs `knowledge:write`. |
| `KnowledgeFilterBar.tsx` | Knowledge base picker and sort |
| `KnowledgeTable.tsx` | Content table with batch delete (needs `knowledge:delete`) |
| `KnowledgeDetailPanel.tsx` | Right panel for one item. Save needs `knowledge:write`, delete `knowledge:delete`. |
| `KnowledgeDetailForm.tsx` | Edit form for one item |
| `AddContentModal.tsx` | Two steps: pick file, web, or text, then fill it in |

## sessions

| Component | Purpose |
|---|---|
| `SessionsPage.tsx` | Page: sessions across agents or teams |
| `SessionsFilterBar.tsx` | Agent/team switch and sort, kept in the URL |
| `SessionsTable.tsx` | Session table with batch delete (needs `sessions:delete`) |
| `SessionDetailPanel.tsx` | Right panel with Details, Runs, and Metrics tabs. Delete needs `sessions:delete`. |
| `tabs/DetailsTab.tsx` | Session metadata |
| `tabs/RunsTab.tsx`, `tabs/RunItem.tsx` | The session's runs, each with its messages and tool calls |
| `tabs/MetricsTab.tsx` | Token counts and durations |

## traces

| Component | Purpose |
|---|---|
| `TracesPage.tsx` | Page: database and time-range filters (24 h, 7 days, 30 days, all), pagination |
| `TracesTable.tsx` | One row per session: trace count, agent/team/workflow, first and last trace. A row opens the detail view. |
| `TraceDetailView.tsx` | One session's traces: copyable ids and the span tree |
| `TraceSpanTree.tsx` | Collapsible span tree |
| `SpanDetailPanel.tsx` | One span's properties and attributes |

## studio

The Studio page is off (`STUDIO_PAGE_ENABLED` in `src/lib/features.ts`).

| Component | Purpose |
|---|---|
| `StudioPage.tsx` | Resizable split: agent graph and chat |
| `AgentGraph.tsx` | ReactFlow graph of the agent, its tools, and the live run state |
| `StudioChat.tsx` | Chat panel with streamed content and tool-call history |

The streaming state comes from `src/hooks/useStudioStream.ts`.
