'use client'

import { useState, useEffect } from 'react'
import { Button } from '@carbon/react'
import { ChevronDown, ChevronUp, Checkmark, Close } from '@carbon/icons-react'
import type { ToolCall } from '@/types/os'

/** Possible lifecycle states for a tool call rendered inline in a message */
type ToolStatus = 'pending' | 'running' | 'done' | 'error' | 'awaiting_approval'

/** Props for InlineToolCallCard */
interface InlineToolCallCardProps {
  /** The tool call data to render */
  toolCall: ToolCall
  /** Whether this tool call is currently executing (drives `running` status) */
  isInProgress?: boolean
  /**
   * Whether this tool call is paused awaiting HITL approval.
   * When `true`, the card auto-expands and shows Approve/Reject buttons.
   */
  isPendingConfirmation?: boolean
  /** Called when user clicks Approve — passes the tool call to the parent HITL handler */
  onApprove?: (toolCall: ToolCall) => void
  /** Called when user clicks Reject — passes the tool call to the parent HITL handler */
  onReject?: (toolCall: ToolCall) => void
}

function getToolStatus(
  toolCall: ToolCall,
  isInProgress: boolean,
  isPendingConfirmation: boolean
): ToolStatus {
  if (isPendingConfirmation) return 'awaiting_approval'
  if (toolCall.tool_call_error) return 'error'
  if (isInProgress) return 'running'
  if (toolCall.result || toolCall.content) return 'done'
  return 'pending'
}

const STATUS_LABELS: Record<ToolStatus, string> = {
  pending: 'Pending',
  running: 'Running',
  done: 'Done',
  error: 'Error',
  awaiting_approval: 'Awaiting Approval'
}

const STATUS_COLORS: Record<ToolStatus, string> = {
  pending: 'var(--cds-text-secondary, #525252)',
  running: 'var(--cds-support-warning, #f1c21b)',
  done: 'var(--cds-support-success, #24a148)',
  error: 'var(--cds-support-error, #da1e28)',
  awaiting_approval: 'var(--cds-support-info, #0043ce)'
}

/**
 * InlineToolCallCard
 *
 * Compact expandable card rendered inline within `InlineToolCalls` (inside a
 * message bubble). Shows the tool name, a coloured status dot, execution time,
 * and a status badge.
 *
 * Expanded body shows:
 * - **Arguments** — `tool_args` as pretty-printed JSON
 * - **Response** — `result` or `content`, parsed as JSON if valid string
 * - **Approve / Reject** buttons when `isPendingConfirmation` is true (HITL)
 *
 * Status → colour mapping uses Carbon support tokens:
 * - `pending` → text-secondary
 * - `running` → support-warning (yellow, animated pulse)
 * - `done` → support-success (green)
 * - `error` → support-error (red)
 * - `awaiting_approval` → support-info (blue, animated pulse)
 */
export function InlineToolCallCard({
  toolCall,
  isInProgress = false,
  isPendingConfirmation = false,
  onApprove,
  onReject
}: InlineToolCallCardProps) {
  const [isExpanded, setIsExpanded] = useState(isPendingConfirmation)
  const [isSubmitting, setIsSubmitting] = useState(false)

  useEffect(() => {
    if (isPendingConfirmation) setIsExpanded(true)
  }, [isPendingConfirmation])

  // Reset isSubmitting when no longer pending confirmation
  useEffect(() => {
    if (!isPendingConfirmation) {
      setIsSubmitting(false)
    }
  }, [isPendingConfirmation])

  const status = getToolStatus(toolCall, isInProgress, isPendingConfirmation)
  const statusColor = STATUS_COLORS[status]
  const statusLabel = STATUS_LABELS[status]

  const duration = toolCall.metrics?.duration ?? toolCall.metrics?.time
  const hasDuration = typeof duration === 'number'
  const executionTime = hasDuration ? `${duration.toFixed(2)}s` : null

  const getResponse = () => {
    if (status === 'awaiting_approval' || status === 'pending') return 'Pending...'
    if (status === 'running') return 'Executing...'
    const response = toolCall.result || toolCall.content
    if (!response) return 'Pending...'
    if (typeof response === 'string') {
      try {
        return JSON.stringify(JSON.parse(response), null, 2)
      } catch {
        return response
      }
    }
    return String(response)
  }

  return (
    <div
      style={{
        border: `1px solid ${statusColor}40`,
        borderRadius: '4px',
        overflow: 'hidden',
        marginBottom: '0.25rem'
      }}
    >
      {/* Header */}
      <button
        onClick={() => setIsExpanded(!isExpanded)}
        aria-expanded={isExpanded}
        style={{
          display: 'flex',
          width: '100%',
          alignItems: 'center',
          justifyContent: 'space-between',
          padding: '0.5rem 0.75rem',
          background: 'var(--cds-layer-01, #f4f4f4)',
          border: 'none',
          cursor: 'pointer',
          textAlign: 'left'
        }}
      >
        <div
          style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', minWidth: 0 }}
        >
          <span
            style={{
              width: '8px',
              height: '8px',
              borderRadius: '50%',
              backgroundColor: statusColor,
              flexShrink: 0,
              animation: status === 'running' || status === 'awaiting_approval' ? 'pulse 1.5s infinite' : 'none'
            }}
          />
          <span
            style={{
              fontFamily: "'IBM Plex Mono', monospace",
              fontSize: '0.75rem',
              fontWeight: 500,
              textTransform: 'uppercase',
              overflow: 'hidden',
              textOverflow: 'ellipsis',
              whiteSpace: 'nowrap'
            }}
          >
            {toolCall.tool_name}
          </span>
          {executionTime && (
            <span
              style={{
                fontSize: '0.75rem',
                color: 'var(--cds-text-secondary, #525252)',
                flexShrink: 0
              }}
            >
              {executionTime}
            </span>
          )}
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
          <span
            style={{
              fontSize: '0.625rem',
              padding: '0.125rem 0.5rem',
              borderRadius: '999px',
              backgroundColor: `${statusColor}20`,
              color: statusColor,
              flexShrink: 0
            }}
          >
            {statusLabel}
          </span>
          {isExpanded ? <ChevronUp size={16} /> : <ChevronDown size={16} />}
        </div>
      </button>

      {/* Expanded Content */}
      {isExpanded && (
        <div
          style={{
            borderTop: `1px solid ${statusColor}40`,
            padding: '0.75rem',
            background: 'var(--cds-layer-01, #f4f4f4)'
          }}
        >
          {/* Arguments */}
          <div style={{ marginBottom: '0.5rem' }}>
            <p
              style={{
                fontSize: '0.625rem',
                fontWeight: 500,
                textTransform: 'uppercase',
                color: 'var(--cds-text-secondary, #525252)',
                marginBottom: '0.25rem'
              }}
            >
              Arguments
            </p>
            <pre
              style={{
                maxHeight: '12rem',
                overflow: 'auto',
                background: 'var(--cds-layer-02, #e0e0e0)',
                padding: '0.5rem',
                borderRadius: '4px',
                fontFamily: "'IBM Plex Mono', monospace",
                fontSize: '0.75rem',
                margin: 0
              }}
            >
              {JSON.stringify(toolCall.tool_args, null, 2)}
            </pre>
          </div>

          {/* Response */}
          <div>
            <p
              style={{
                fontSize: '0.625rem',
                fontWeight: 500,
                textTransform: 'uppercase',
                color: 'var(--cds-text-secondary, #525252)',
                marginBottom: '0.25rem'
              }}
            >
              Response
            </p>
            <pre
              style={{
                maxHeight: '16rem',
                minHeight: '1.5rem',
                overflow: 'auto',
                whiteSpace: 'pre-wrap',
                wordBreak: 'break-word',
                background: 'var(--cds-layer-02, #e0e0e0)',
                border: `1px solid ${statusColor}30`,
                padding: '0.5rem',
                borderRadius: '4px',
                fontFamily: "'IBM Plex Mono', monospace",
                fontSize: '0.75rem',
                margin: 0,
                color:
                  status === 'error'
                    ? 'var(--cds-support-error, #da1e28)'
                    : undefined
              }}
            >
              {getResponse()}
            </pre>
          </div>

          {/* Approve / Reject buttons */}
          {status === 'awaiting_approval' && onApprove && onReject && (
            <div
              style={{
                display: 'flex',
                gap: '0.5rem',
                marginTop: '0.75rem'
              }}
            >
              <Button
                size="sm"
                kind="primary"
                disabled={isSubmitting}
                renderIcon={Checkmark}
                onClick={(e) => {
                  e.stopPropagation()
                  setIsSubmitting(true)
                  try {
                    onApprove(toolCall)
                  } finally {
                    // Reset after a short delay to allow UI to update
                    setTimeout(() => setIsSubmitting(false), 500)
                  }
                }}
              >
                Approve
              </Button>
              <Button
                size="sm"
                kind="danger--ghost"
                disabled={isSubmitting}
                renderIcon={Close}
                onClick={(e) => {
                  e.stopPropagation()
                  setIsSubmitting(true)
                  try {
                    onReject(toolCall)
                  } finally {
                    // Reset after a short delay to allow UI to update
                    setTimeout(() => setIsSubmitting(false), 500)
                  }
                }}
              >
                Reject
              </Button>
            </div>
          )}
        </div>
      )}
    </div>
  )
}
