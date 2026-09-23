# Component Inventory — iXora Carbon UI

> All React components in `src/components/`, organized by domain.

---

## Shell

| Component | Purpose | Key Props |
|-----------|---------|-----------|
| `shell/CarbonThemeWrapper.tsx` | Bridges `next-themes` to Carbon `<Theme>` (`white` / `g90`) | `children` |
| `shell/AppHeader.tsx` | Top nav bar with endpoint selector, panel toggles, theme toggle | `isSideNavExpanded`, `onClickSideNavExpand` |
| `shell/AppSideNav.tsx` | Left rail navigation (Home, Chat, Studio, Knowledge, Memory, Sessions, Traces, Metrics) | `isSideNavExpanded`, `onSideNavBlur?` |
| `shell/EndpointSelector.tsx` | AgentOS endpoint management panel (add/edit/delete/select) | None (Zustand) |
| `shell/AuthGate.tsx` | Runs the sign-in refresher; renders the page once the bearer is resolved, or routes to `/login` | `children` |
| `shell/UserMenu.tsx` | The caller's name and role from `/auth/me`, and Sign out | None (Zustand) |

---

## Home

| Component | Purpose | Key Props |
|-----------|---------|-----------|
| `home/CollapsibleSection.tsx` | Accordion section with count badge for entity groups | `title`, `count?`, `children` |
| `home/EntityTile.tsx` | Clickable tile for an agent/team; navigates to `/chat` on click | `entity`, `type` |

---

## Chat

| Component | Purpose | Key Props |
|-----------|---------|-----------|
| `chat/ChatPage.tsx` | Top-level chat orchestrator; composes ChatArea + side panels | None |
| `chat/ChatArea.tsx` | Scrollable message list + sticky input | None |
| `chat/MessageList.tsx` | Maps store messages to `MessageItem`; auto-scrolls | None |
| `chat/MessageItem.tsx` | Single message — delegates to UserMessage or AgentMessage | `message`, `isLast` |
| `chat/MarkdownRenderer.tsx` | Renders markdown via `react-markdown` with GFM + sanitization | `content` |
| `chat/AgentThinkingLoader.tsx` | Animated "Thinking..." indicator (`InlineLoading`) | None |
| `chat/ChatBlankState.tsx` | Empty state tile when no messages exist | None |
| `chat/ChatInput.tsx` | Message input with Enter-to-send, stop button during streaming | None |
| `chat/InlineToolCalls.tsx` | Inline tool call cards with HITL approve/reject | `toolCalls` |
| `chat/InlineToolCallCard.tsx` | Single tool call card with name, args, result, approval buttons | `toolCall`, `isInProgress`, `isPendingConfirmation`, `onApprove`, `onReject` |
| `chat/ToolCallPanel.tsx` | Right-side 380px panel listing all session tool calls | None |
| `chat/ToolCallItem.tsx` | Single `AccordionItem` for a tool call in the panel | `toolCall`, `index` |
| `chat/SessionsPanel.tsx` | Right-side 320px panel listing chat sessions for current entity | None |
| `chat/SessionItem.tsx` | Single session row with name, date, delete button | `session`, `isActive`, `onSelect`, `onDelete` |
| `chat/DeleteSessionModal.tsx` | Confirmation modal for session deletion | `open`, `onClose`, `onConfirm`, `sessionName?` |
| `chat/multimedia/Images.tsx` | Renders image attachments | `images` |
| `chat/multimedia/Videos.tsx` | Renders video attachments | `videos` |
| `chat/multimedia/Audios.tsx` | Renders audio attachments | `audios` |

---

## Config

| Component | Purpose | Key Props |
|-----------|---------|-----------|
| `config/ConfigBreadcrumb.tsx` | Breadcrumb navigation for config page | `entityType`, `entityName` |
| `config/ConfigSection.tsx` | Accordion wrapper for a config section with key-value rows | `title`, `badge?`, `children` |

---

## Knowledge

| Component | Purpose | Key Props |
|-----------|---------|-----------|
| `knowledge/KnowledgePage.tsx` | Page orchestrator — fetches DB configs, content, pagination | None |
| `knowledge/KnowledgeFilterBar.tsx` | Database selector + sort dropdown | `databases`, `selectedDbId`, `onDbChange` |
| `knowledge/KnowledgeTable.tsx` | DataTable with batch delete, skeleton loading, row click | `content`, `loading`, `totalCount`, `dbId`, `onDeleteComplete` |
| `knowledge/KnowledgeDetailPanel.tsx` | Right-side 400px edit panel for selected knowledge item | `dbId`, `onDeleteComplete`, `onSaveComplete` |
| `knowledge/KnowledgeDetailForm.tsx` | Edit form for a knowledge content item | `item`, `dbId`, `onSave`, `onDelete` |
| `knowledge/AddContentModal.tsx` | Two-step modal: choose type (text/URL/file), then fill form | `open`, `onClose`, `dbId`, `onUploadComplete` |

---

## Sessions

| Component | Purpose | Key Props |
|-----------|---------|-----------|
| `sessions/SessionsPage.tsx` | Page orchestrator — aggregates sessions across agents/teams | None |
| `sessions/SessionsFilterBar.tsx` | ContentSwitcher (Agent/Team) + sort dropdown | None (nuqs URL state) |
| `sessions/SessionsTable.tsx` | DataTable with batch delete, skeleton loading, row click | `sessions`, `loading`, `totalCount`, `onDeleteComplete` |
| `sessions/SessionDetailPanel.tsx` | Right-side 480px tabbed panel (Details, Runs, Metrics) | `sessions`, `onDeleteComplete` |
| `sessions/tabs/DetailsTab.tsx` | Session metadata as StructuredList | `sessionData` |
| `sessions/tabs/RunsTab.tsx` | Accordion list of runs in a session | `sessionData` |
| `sessions/tabs/RunItem.tsx` | Single run AccordionItem with messages + tool calls | `run`, `index` |
| `sessions/tabs/MetricsTab.tsx` | Token counts and duration as StructuredList | `sessionData` |

---

## Traces

| Component | Purpose | Key Props |
|-----------|---------|-----------|
| `traces/TracesPage.tsx` | Page orchestrator — DB/time-range filters, pagination | None |
| `traces/TracesTable.tsx` | DataTable showing session-level trace stats | `sessions`, `loading`, `totalCount?` |
| `traces/TraceDetailView.tsx` | Detail view with copyable metadata tags + span tree | `dbId` |
| `traces/TraceSpanTree.tsx` | Recursive tree renderer for trace spans | `nodes`, `depth?` |
| `traces/SpanDetailPanel.tsx` | Right-side panel with span attributes + CodeSnippet | `span`, `onClose` |

---

## Studio

| Component | Purpose | Key Props |
|-----------|---------|-----------|
| `studio/StudioPage.tsx` | Resizable split pane: ReactFlow graph + chat | None |
| `studio/AgentGraph.tsx` | ReactFlow graph with PillNode, AgentNode, ToolCallNode | `nodeStates`, `toolNodes`, `activeEdge`, `completedEdges`, `agentName?` |
| `studio/StudioChat.tsx` | Chat panel with streaming content, tool call history, input | `content`, `status`, `statusDetail?`, `toolCallHistory`, `error?`, `onSend`, `disabled?` |
| `studio/useStudioStream.ts` | Hook: SSE streaming, node states, tool call accumulation | Returns: `nodeStates`, `activeEdge`, `completedEdges`, `toolCallHistory`, `content`, `status`, `error`, `sendMessage` |
