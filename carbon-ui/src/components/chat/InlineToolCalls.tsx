'use client'

import { useState } from 'react'
import { useStore } from '@/store'
import type { ToolCall } from '@/types/os'
import { InlineToolCallCard } from './InlineToolCallCard'
import { ToolsAlt } from '@carbon/icons-react'
import { InlineNotification, Button } from '@carbon/react'

interface InlineToolCallsProps {
  toolCalls: ToolCall[]
}

const getToolEmoji = (toolName: string): string => {
  const emojiMap: { [key: string]: string } = {
    'get_latest_ibmi_info': '📚',
    'search_knowledge': '🔍',
    'query_database': '💾',
    'execute_command': '⚙️',
    'analyze_system': '🔬',
    'read_file': '📄',
    'write_to_file': '✍️',
    'list_files': '📁',
    'search_files': '🔎',
    'default': '🛠️'
  }
  return emojiMap[toolName] || emojiMap['default']
}

const getToolResultEmoji = (): string => {
  return '✅'
}

export function InlineToolCalls({ toolCalls }: InlineToolCallsProps) {
  const inProgressToolCallIds = useStore((state) => state.inProgressToolCallIds)
  const isPaused = useStore((state) => state.isPaused)
  const continueRunFn = useStore((state) => state.continueRunFn)
  const setToolCallPanelOpen = useStore((state) => state.setToolCallPanelOpen)
  const setSelectedToolCalls = useStore((state) => state.setSelectedToolCalls)
  const setStreamingToolCalls = useStore((state) => state.setStreamingToolCalls)
  const isStreaming = useStore((state) => state.isStreaming)
  const [isReasoningExpanded, setIsReasoningExpanded] = useState(false)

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

  const toggleReasoning = (event?: React.MouseEvent) => {
    if (event) {
      event.preventDefault()
      event.stopPropagation()
    }
    setIsReasoningExpanded(!isReasoningExpanded)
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

      {/* Reasoning Toggle Header */}
      <div className="reasoning-toggle">
        <button
          className="reasoning-dropdown-btn"
          onClick={toggleReasoning}
          aria-expanded={isReasoningExpanded}
        >
          <span className="reasoning-label">Reasoning</span>
          <span className={`dropdown-icon ${isReasoningExpanded ? 'expanded' : ''}`}>
            ▼
          </span>
        </button>
      </div>

      {/* Reasoning Steps Container */}
      {isReasoningExpanded && (
        <div className="reasoning-steps-container">
          <div className="reasoning-steps">
            {toolCalls.map((toolCall, index) => {
              const toolCallId =
                toolCall.tool_call_id || `${toolCall.tool_name}-${toolCall.created_at}`
              const isInProgress = inProgressToolCallIds.has(toolCallId)
              const isPendingConfirmation =
                isPaused && !!toolCall.requires_confirmation && !toolCall.confirmed
              const hasResult = !!(toolCall.result || toolCall.content)

              return (
                <div key={toolCallId || `${toolCall.tool_name}-${index}`}>
                  {/* Tool Call Step */}
                  <div className="reasoning-step tool-call">
                    <div className="step-header">
                      <span className="step-emoji">{getToolEmoji(toolCall.tool_name)}</span>
                      <div className="step-title">
                        Tool Call: <span className="tool-name">{toolCall.tool_name}</span>
                      </div>
                    </div>
                    <div className="step-content">
                      <pre className="tool-args">
                        {JSON.stringify(toolCall.tool_args, null, 2)}
                      </pre>
                    </div>
                  </div>

                  {/* Tool Result Step */}
                  {hasResult && (
                    <div className="reasoning-step tool-result">
                      <div className="step-header">
                        <span className="step-emoji">{getToolResultEmoji()}</span>
                        <div className="step-title">Tool Result</div>
                      </div>
                      <div className="step-content">
                        <p className="result-preview">
                          {typeof (toolCall.result || toolCall.content) === 'string'
                            ? (toolCall.result || toolCall.content)
                            : JSON.stringify(toolCall.result || toolCall.content, null, 2)}
                        </p>
                      </div>
                    </div>
                  )}
                </div>
              )
            })}
          </div>
        </div>
      )}
    </div>
  )
}
