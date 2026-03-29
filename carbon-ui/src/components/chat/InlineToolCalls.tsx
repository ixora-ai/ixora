'use client'

import { useStore } from '@/store'
import type { ToolCall } from '@/types/os'
import { InlineToolCallCard } from './InlineToolCallCard'
import { ToolsAlt } from '@carbon/icons-react'
import { InlineNotification, Button } from '@carbon/react'

interface InlineToolCallsProps {
  toolCalls: ToolCall[]
}

export function InlineToolCalls({ toolCalls }: InlineToolCallsProps) {
  const inProgressToolCallIds = useStore((state) => state.inProgressToolCallIds)
  const isPaused = useStore((state) => state.isPaused)
  const continueRunFn = useStore((state) => state.continueRunFn)
  const setToolCallPanelOpen = useStore((state) => state.setToolCallPanelOpen)
  const setSelectedToolCalls = useStore((state) => state.setSelectedToolCalls)
  const setStreamingToolCalls = useStore((state) => state.setStreamingToolCalls)
  const isStreaming = useStore((state) => state.isStreaming)

  const handleOpenPanel = () => {
    const toolCallsCopy = JSON.parse(JSON.stringify(toolCalls))
    setSelectedToolCalls(toolCallsCopy)
    if (isStreaming) {
      setStreamingToolCalls(toolCallsCopy)
    }
    setToolCallPanelOpen(true)
  }

  const handleApprove = (toolCall: ToolCall) => {
    if (!continueRunFn) return
    const tools = toolCalls.map((tc) => ({
      ...tc,
      confirmed: tc.tool_call_id === toolCall.tool_call_id
    }))
    continueRunFn(tools)
  }

  const handleReject = (toolCall: ToolCall) => {
    if (!continueRunFn) return
    const tools = toolCalls.map((tc) => ({
      ...tc,
      confirmed: tc.tool_call_id !== toolCall.tool_call_id
    }))
    continueRunFn(tools)
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '0.5rem' }}>
      {isPaused && (
        <InlineNotification
          kind="warning"
          title="Agent Paused — Awaiting Tool Approval"
          subtitle="Review and approve or reject the tool calls below."
          lowContrast
          hideCloseButton
          style={{ marginBottom: '0.5rem' }}
        />
      )}

      {/* Header */}
      <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
        <Button
          kind="ghost"
          size="sm"
          renderIcon={ToolsAlt}
          onClick={handleOpenPanel}
          iconDescription="Open tool calls panel"
          hasIconOnly
        />
        <span
          style={{
            fontSize: '0.75rem',
            fontWeight: 500,
            textTransform: 'uppercase',
            color: 'var(--cds-text-secondary, #525252)'
          }}
        >
          Tool Calls
        </span>
        <span
          style={{
            fontSize: '0.625rem',
            padding: '0.125rem 0.375rem',
            borderRadius: '999px',
            background: 'var(--cds-layer-02, #e0e0e0)',
            color: 'var(--cds-text-primary, #161616)'
          }}
        >
          {toolCalls.length}
        </span>
      </div>

      {/* Cards */}
      <div style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
        {toolCalls.map((toolCall, index) => {
          const toolCallId =
            toolCall.tool_call_id || `${toolCall.tool_name}-${toolCall.created_at}`
          const isInProgress = inProgressToolCallIds.has(toolCallId)
          const isPendingConfirmation =
            isPaused && !!toolCall.requires_confirmation && !toolCall.confirmed
          return (
            <InlineToolCallCard
              key={toolCallId || `${toolCall.tool_name}-${index}`}
              toolCall={toolCall}
              isInProgress={isInProgress}
              isPendingConfirmation={isPendingConfirmation}
              onApprove={handleApprove}
              onReject={handleReject}
            />
          )
        })}
      </div>
    </div>
  )
}
