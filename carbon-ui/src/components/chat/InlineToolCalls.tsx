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

  // Track per-tool decisions while waiting for all parallel approvals.
  // Key: tool_call_id (or name-timestamp fallback), Value: true = approved, false = rejected
  const [decisions, setDecisions] = useState<Map<string, boolean>>(() => new Map())

  const getToolCallKey = (tc: ToolCall) =>
    tc.tool_call_id || `${tc.tool_name}-${tc.created_at}`

  const submitDecision = (updated: Map<string, boolean>) => {
    if (!continueRunFn) return
    // Collect tools that still need a user decision
    const pendingTools = toolCalls.filter(
      (tc) => tc.requires_confirmation && !tc.confirmed
    )
    const allDecided = pendingTools.every((tc) => updated.has(getToolCallKey(tc)))
    if (!allDecided) return

    const tools = toolCalls.map((tc) => {
      const key = getToolCallKey(tc)
      const decision = updated.get(key)
      // Rejected tools: use external_execution_required so the backend adds a
      // tool_result directly (via handle_external_execution_update) without
      // calling reject_tool_call, which requires a function-registry lookup that
      // can throw when the function is not found.
      if (tc.requires_confirmation && !tc.confirmed && decision === false) {
        return {
          ...tc,
          confirmed: false,
          requires_confirmation: false,
          external_execution_required: true,
          result: tc.confirmation_note || 'Rejected by user',
          tool_call_error: true,
        }
      }
      return {
        ...tc,
        confirmed: decision !== undefined ? decision : tc.confirmed,
      }
    })
    continueRunFn(tools)
  }

  const handleApprove = (toolCall: ToolCall) => {
    if (!continueRunFn) return
    const updated = new Map(decisions)
    updated.set(getToolCallKey(toolCall), true)
    setDecisions(updated)
    submitDecision(updated)
  }

  const handleReject = (toolCall: ToolCall) => {
    if (!continueRunFn) return
    const updated = new Map(decisions)
    updated.set(getToolCallKey(toolCall), false)
    setDecisions(updated)
    submitDecision(updated)
  }

  const pendingCount = toolCalls.filter(
    (tc) => tc.requires_confirmation && !tc.confirmed && !decisions.has(getToolCallKey(tc))
  ).length
  const decidedCount = toolCalls.filter(
    (tc) => tc.requires_confirmation && !tc.confirmed && decisions.has(getToolCallKey(tc))
  ).length

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '0.5rem' }}>
      {isPaused && pendingCount > 0 && (
        <InlineNotification
          kind="warning"
          title="Agent Paused — Awaiting Tool Approval"
          subtitle={
            decidedCount > 0
              ? `${decidedCount} decided, ${pendingCount} remaining. Decide all to continue.`
              : 'Review and approve or reject the tool calls below.'
          }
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

              // Show approval buttons only if this specific tool needs a decision
              const alreadyDecided = decisions.has(toolCallId)
              const needsApproval =
                isPaused &&
                !!toolCall.requires_confirmation &&
                !toolCall.confirmed &&
                !alreadyDecided &&
                !hasResult &&
                !hasError &&
                !isInProgress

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
                  <span className={`tool-call-status-badge ${hasError ? 'error' : isInProgress ? 'loading' : needsApproval ? 'pending-approval' : alreadyDecided ? 'decided' : 'done'}`}>
                    {hasError ? 'Error' : isInProgress ? 'Running' : needsApproval ? 'Awaiting Approval' : alreadyDecided ? (decisions.get(toolCallId) ? 'Approved' : 'Rejected') : 'Done'}
                  </span>
                </div>
              )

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

                  {/* Approve / Reject buttons — hidden once decided, shown until all decided */}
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
                        onClick={() => handleApprove(toolCall)}
                      >
                        Approve
                      </Button>
                      <Button
                        size="sm"
                        kind="danger--ghost"
                        renderIcon={Close}
                        onClick={() => handleReject(toolCall)}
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
