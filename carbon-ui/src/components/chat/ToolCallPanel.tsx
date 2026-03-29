'use client'

import { useStore } from '@/store'
import { ToolCallItem } from './ToolCallItem'
import { Close, ToolsAlt } from '@carbon/icons-react'
import { Button, InlineLoading, Tag } from '@carbon/react'

/**
 * ToolCallPanel
 *
 * Right-side 380px flex-sibling panel that lists all tool calls from the
 * current chat session. Visibility is controlled by `toolCallPanelOpen` in
 * the Zustand store (toggled via the `ToolsAlt` button in `AppHeader`).
 *
 * During active streaming:
 * - Shows `streamingToolCalls` (real-time updates as tool calls arrive)
 * - Displays a spinning `InlineLoading` badge while `inProgressToolCallIds` is non-empty
 *
 * After streaming completes:
 * - Shows `selectedToolCalls` (the tool calls from the last message clicked)
 *
 * Each tool call is rendered as a `ToolCallItem` (`AccordionItem`) showing the
 * tool name, arguments JSON, and result JSON.
 *
 * Returns `null` when `toolCallPanelOpen` is `false` to avoid rendering an
 * invisible 380px gap in the layout.
 */
export function ToolCallPanel() {
  const toolCallPanelOpen = useStore((state) => state.toolCallPanelOpen)
  const setToolCallPanelOpen = useStore((state) => state.setToolCallPanelOpen)
  const selectedToolCalls = useStore((state) => state.selectedToolCalls)
  const streamingToolCalls = useStore((state) => state.streamingToolCalls)
  const inProgressToolCallIds = useStore((state) => state.inProgressToolCallIds)
  const isStreaming = useStore((state) => state.isStreaming)

  const toolCalls =
    isStreaming && streamingToolCalls.length > 0
      ? streamingToolCalls
      : selectedToolCalls

  if (!toolCallPanelOpen) return null

  return (
    <div
      style={{
        width: '380px',
        flexShrink: 0,
        display: 'flex',
        flexDirection: 'column',
        height: '100%',
        borderLeft: '1px solid var(--cds-border-subtle-01, #e0e0e0)',
        background: 'var(--cds-layer-01, #f4f4f4)'
      }}
    >
      {/* Header */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          padding: '1rem',
          borderBottom: '1px solid var(--cds-border-subtle-01, #e0e0e0)'
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
          <ToolsAlt size={20} />
          <span style={{ fontWeight: 500 }}>Tool Calls</span>
          <Tag type="gray" size="sm">
            {toolCalls.length}
          </Tag>
          {isStreaming && inProgressToolCallIds.size > 0 && (
            <InlineLoading
              description="Running"
              status="active"
              style={{ width: 'auto' }}
            />
          )}
        </div>
        <Button
          kind="ghost"
          renderIcon={Close}
          iconDescription="Close tool calls panel"
          hasIconOnly
          size="sm"
          onClick={() => setToolCallPanelOpen(false)}
        />
      </div>

      {/* Content */}
      <div
        style={{
          flex: 1,
          overflowY: 'auto',
          padding: '1rem'
        }}
      >
        {toolCalls.length === 0 ? (
          <div
            style={{
              display: 'flex',
              flexDirection: 'column',
              alignItems: 'center',
              justifyContent: 'center',
              height: '100%',
              textAlign: 'center',
              gap: '0.75rem',
              color: 'var(--cds-text-secondary, #525252)'
            }}
          >
            <ToolsAlt size={32} style={{ opacity: 0.4 }} />
            <p style={{ fontSize: '0.875rem', margin: 0 }}>No tool calls to display</p>
            <p style={{ fontSize: '0.75rem', margin: 0, opacity: 0.6 }}>
              Tool calls will appear here when the agent uses tools
            </p>
          </div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: '0.75rem' }}>
            {toolCalls.map((toolCall, index) => {
              const toolCallId =
                toolCall.tool_call_id ||
                `${toolCall.tool_name}-${toolCall.created_at}`
              const isInProgress = inProgressToolCallIds.has(toolCallId)
              return (
                <ToolCallItem
                  key={toolCallId || `${toolCall.tool_name}-${index}`}
                  toolCall={toolCall}
                  index={index}
                  isInProgress={isInProgress}
                />
              )
            })}
          </div>
        )}
      </div>
    </div>
  )
}
