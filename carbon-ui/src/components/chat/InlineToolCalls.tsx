'use client'

import { useState } from 'react'
import { useStore } from '@/store'
import type { ToolCall } from '@/types/os'
import { Tools, Checkmark, Close } from '@carbon/icons-react'
import {
  Accordion,
  AccordionItem,
  InlineNotification,
  InlineLoading,
  Button,
} from '@carbon/react'

interface InlineToolCallsProps {
  toolCalls: ToolCall[]
  isExpanded: boolean
  onToggle: () => void
}

export function InlineToolCalls({ toolCalls, isExpanded, onToggle }: InlineToolCallsProps) {
  const inProgressToolCallIds = useStore((state) => state.inProgressToolCallIds)
  const isPaused = useStore((state) => state.isPaused)
  const continueRunFn = useStore((state) => state.continueRunFn)
  const [submittingId, setSubmittingId] = useState<string | null>(null)

  // Reset submittingId when isPaused changes (run continues)
  useState(() => {
    if (!isPaused) {
      setSubmittingId(null)
    }
  })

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

      {isExpanded && (
        <div className="tool-calls-panel">
          <div className="tool-calls-header-btn">
            <div className="tool-calls-header-left">
              <Tools size={16} className="tool-calls-icon" />
              <span className="tool-calls-label">TOOL CALLS</span>
              <span className="tool-calls-count">{toolCalls.length}</span>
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
                  <span className={`tool-call-status-badge ${hasError ? 'error' : isInProgress ? 'loading' : 'done'}`}>
                    {hasError ? 'Error' : isInProgress ? 'Running' : 'Done'}
                  </span>
                </div>
              )

              const needsApproval = isPaused && !hasResult && !hasError && !isInProgress

              return (
                <AccordionItem
                  key={toolCallId || `${toolCall.tool_name}-${index}`}
                  title={titleNode}
                  className="tool-call-accordion-item"
                  open={needsApproval || undefined}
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

                  {/* Approve / Reject buttons for tool calls awaiting confirmation */}
                  {needsApproval && continueRunFn && (
                    <div
                      style={{
                        display: 'flex',
                        gap: '0.5rem',
                        marginTop: '0.75rem',
                        paddingTop: '0.75rem',
                        borderTop: '1px solid var(--cds-border-subtle-01, #e0e0e0)'
                      }}
                    >
                      <Button
                        size="sm"
                        kind="primary"
                        renderIcon={Checkmark}
                        disabled={submittingId !== null}
                        onClick={async () => {
                          setSubmittingId(toolCallId)
                          try {
                            await continueRunFn([{ ...toolCall, confirmed: true }])
                          } finally {
                            // Reset after a short delay to allow UI to update
                            setTimeout(() => setSubmittingId(null), 500)
                          }
                        }}
                      >
                        Approve
                      </Button>
                      <Button
                        size="sm"
                        kind="danger--ghost"
                        renderIcon={Close}
                        disabled={submittingId !== null}
                        onClick={async () => {
                          setSubmittingId(toolCallId)
                          try {
                            await continueRunFn([{ ...toolCall, confirmed: false }])
                          } finally {
                            // Reset after a short delay to allow UI to update
                            setTimeout(() => setSubmittingId(null), 500)
                          }
                        }}
                      >
                        Reject
                      </Button>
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
