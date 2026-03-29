'use client'

import { useState } from 'react'
import { useStore } from '@/store'
import type { ToolCall } from '@/types/os'
import { Tools } from '@carbon/icons-react'
import {
  Accordion,
  AccordionItem,
  InlineNotification,
  InlineLoading,
  Tag,
} from '@carbon/react'

interface InlineToolCallsProps {
  toolCalls: ToolCall[]
}

export function InlineToolCalls({ toolCalls }: InlineToolCallsProps) {
  const inProgressToolCallIds = useStore((state) => state.inProgressToolCallIds)
  const isPaused = useStore((state) => state.isPaused)
  const [isExpanded, setIsExpanded] = useState(false)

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

      <div className="reasoning-toggle">
        <button
          className="reasoning-dropdown-btn"
          onClick={() => setIsExpanded(!isExpanded)}
          aria-expanded={isExpanded}
        >
          <span className="reasoning-label">View reasoning</span>
          <span className={`dropdown-icon ${isExpanded ? 'expanded' : ''}`}>▼</span>
        </button>
      </div>

      {isExpanded && (
        <div className="tool-calls-panel">
          <div className="tool-calls-header-btn">
            <div className="tool-calls-header-left">
              <Tools size={16} className="tool-calls-icon" />
              <span className="tool-calls-label">TOOL CALLS</span>
              <Tag type="cool-gray" size="sm">{toolCalls.length}</Tag>
            </div>
          </div>

          <Accordion isFlush size="sm" className="tool-calls-accordion">
            {toolCalls.map((toolCall, index) => {
              const toolCallId = toolCall.tool_call_id || `${toolCall.tool_name}-${toolCall.created_at}`
              const isInProgress = inProgressToolCallIds.has(toolCallId)
              const hasResult = !!(toolCall.result || toolCall.content)
              const hasError = !!toolCall.tool_call_error
              const duration = toolCall.metrics?.duration ?? toolCall.metrics?.time
              const executionTime = typeof duration === 'number' ? `${duration.toFixed(2)}s` : null

              const titleNode = (
                <div className="tool-call-accordion-title">
                  <div className="tool-call-status-icon">
                    {isInProgress ? (
                      <InlineLoading
                        status="active"
                        iconDescription="Running"
                        style={{ width: '16px', height: '16px' }}
                      />
                    ) : hasError ? (
                      <span className="status-dot error-dot" />
                    ) : (
                      <span className="status-dot success-dot" />
                    )}
                  </div>
                  <span className="tool-call-name">{toolCall.tool_name}</span>
                  {executionTime && (
                    <span className="tool-call-time">{executionTime}</span>
                  )}
                  <Tag
                    type={hasError ? 'red' : isInProgress ? 'blue' : 'green'}
                    size="sm"
                  >
                    {hasError ? 'Error' : isInProgress ? 'Running' : 'Done'}
                  </Tag>
                </div>
              )

              return (
                <AccordionItem
                  key={toolCallId || `${toolCall.tool_name}-${index}`}
                  title={titleNode}
                  className="tool-call-accordion-item"
                >
                  <div className="tool-call-section">
                    <div className="tool-call-section-title">Arguments</div>
                    <pre className="tool-call-code">
                      {JSON.stringify(toolCall.tool_args, null, 2)}
                    </pre>
                  </div>

                  {(hasResult || hasError) && (
                    <div className="tool-call-section">
                      <div className="tool-call-section-title">
                        {hasError ? 'Error' : 'Response'}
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
                </AccordionItem>
              )
            })}
          </Accordion>
        </div>
      )}
    </div>
  )
}
