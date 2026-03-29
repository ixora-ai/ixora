'use client'

// Updated tool call styling with collapsible items
import { useState } from 'react'
import { useStore } from '@/store'
import type { ToolCall } from '@/types/os'
import { InlineToolCallCard } from './InlineToolCallCard'
import { Tools, Checkmark, ChevronDown, ChevronUp } from '@carbon/icons-react'
import { InlineNotification, Button, InlineLoading } from '@carbon/react'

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
  const [expandedToolCallIds, setExpandedToolCallIds] = useState<Set<string>>(new Set())

  const toggleToolCall = (toolCallId: string) => {
    setExpandedToolCallIds(prev => {
      const newSet = new Set(prev)
      if (newSet.has(toolCallId)) {
        newSet.delete(toolCallId)
      } else {
        newSet.add(toolCallId)
      }
      return newSet
    })
  }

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

      {/* Reasoning Toggle Header - Keep original styling */}
      <div className="reasoning-toggle">
        <button
          className="reasoning-dropdown-btn"
          onClick={toggleReasoning}
          aria-expanded={isReasoningExpanded}
        >
          <span className="reasoning-label">View reasoning</span>
          <span className={`dropdown-icon ${isReasoningExpanded ? 'expanded' : ''}`}>
            ▼
          </span>
        </button>
      </div>

      {/* Reasoning Steps Container */}
      {isReasoningExpanded && (
        <div className="reasoning-steps-container">
          {/* Tool Calls Header inside expanded view */}
          <div className="tool-calls-header-container">
            <div className="tool-calls-header-btn">
              <div className="tool-calls-header-left">
                <Tools size={20} className="tool-calls-icon" />
                <span className="tool-calls-label">TOOL CALLS</span>
                <span className="tool-calls-count">{toolCalls.length}</span>
              </div>
            </div>
          </div>
          
          <div className="reasoning-steps">
            {toolCalls.map((toolCall, index) => {
              const toolCallId =
                toolCall.tool_call_id || `${toolCall.tool_name}-${toolCall.created_at}`
              const isInProgress = inProgressToolCallIds.has(toolCallId)
              const hasResult = !!(toolCall.result || toolCall.content)
              const hasError = !!toolCall.tool_call_error
              const isExpanded = expandedToolCallIds.has(toolCallId)
              const duration = toolCall.metrics?.duration ?? toolCall.metrics?.time
              const executionTime = typeof duration === 'number' ? `${duration.toFixed(2)}s` : null

              return (
                <div key={toolCallId || `${toolCall.tool_name}-${index}`} className="tool-call-item">
                  {/* Tool Call Header - Collapsible */}
                  <button
                    className="tool-call-header"
                    onClick={() => toggleToolCall(toolCallId)}
                    aria-expanded={isExpanded}
                  >
                    <div className="tool-call-header-left">
                      {/* Status Icon */}
                      <div className="tool-call-status-icon">
                        {isInProgress ? (
                          <InlineLoading status="active" description="" style={{ width: '16px', height: '16px' }} />
                        ) : hasError ? (
                          <span className="error-icon">✕</span>
                        ) : (
                          <Checkmark size={16} className="success-icon" />
                        )}
                      </div>
                      
                      {/* Tool Name */}
                      <span className="tool-call-name">{toolCall.tool_name}</span>
                      
                      {/* Execution Time */}
                      {executionTime && (
                        <span className="tool-call-time">{executionTime}</span>
                      )}
                    </div>

                    <div className="tool-call-header-right">
                      {/* Status Badge */}
                      <span className={`tool-call-status-badge ${hasError ? 'error' : isInProgress ? 'loading' : 'done'}`}>
                        {hasError ? 'Error' : isInProgress ? 'Running' : 'Done'}
                      </span>
                      
                      {/* Expand/Collapse Icon */}
                      {isExpanded ? <ChevronUp size={16} /> : <ChevronDown size={16} />}
                    </div>
                  </button>

                  {/* Tool Call Details - Expandable */}
                  {isExpanded && (
                    <div className="tool-call-details">
                      {/* Arguments */}
                      <div className="tool-call-section">
                        <div className="tool-call-section-title">Arguments</div>
                        <pre className="tool-call-code">
                          {JSON.stringify(toolCall.tool_args, null, 2)}
                        </pre>
                      </div>

                      {/* Result or Error */}
                      {(hasResult || hasError) && (
                        <div className="tool-call-section">
                          <div className="tool-call-section-title">
                            {hasError ? 'Error' : 'Output'}
                          </div>
                          <pre className={`tool-call-code ${hasError ? 'error' : ''}`}>
                            {hasError
                              ? toolCall.tool_call_error
                              : typeof (toolCall.result || toolCall.content) === 'string'
                                ? (toolCall.result || toolCall.content)
                                : JSON.stringify(toolCall.result || toolCall.content, null, 2)}
                          </pre>
                        </div>
                      )}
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
