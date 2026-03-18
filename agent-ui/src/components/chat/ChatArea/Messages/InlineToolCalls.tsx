'use client'

import { useStore } from '@/store'
import { ToolCall } from '@/types/os'
import { InlineToolCallCard } from './InlineToolCallCard'
import Icon from '@/components/ui/icon'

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
    <div className="flex flex-col gap-2">
      {/* Header */}
      <div className="flex items-center gap-2">
        <button
          onClick={handleOpenPanel}
          className="rounded-md bg-background-secondary p-1 transition-colors hover:bg-background-secondary/80"
          aria-label="Open tool calls panel"
        >
          <Icon type="hammer" size="sm" color="secondary" />
        </button>
        <span className="text-xs font-medium uppercase text-secondary">
          Tool Calls
        </span>
        <span className="rounded-full bg-accent px-1.5 py-0.5 text-[10px] text-primary">
          {toolCalls.length}
        </span>
      </div>

      {/* Cards */}
      <div className="flex flex-col gap-1.5">
        {toolCalls.map((toolCall, index) => {
          const toolCallId =
            toolCall.tool_call_id ||
            `${toolCall.tool_name}-${toolCall.created_at}`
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
