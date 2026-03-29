'use client'

import { useState } from 'react'
import { InlineLoading } from '@carbon/react'
import { ChevronDown, ChevronUp } from '@carbon/icons-react'
import type { ToolCall } from '@/types/os'

/** Props for ToolCallItem */
interface ToolCallItemProps {
  /** The tool call to render */
  toolCall: ToolCall
  /** 0-based position in the list — rendered as a 1-based numeric badge */
  index: number
  /** Whether this tool call is currently executing */
  isInProgress?: boolean
}

/**
 * ToolCallItem
 *
 * Expandable row rendered inside `ToolCallPanel` for a single tool call.
 * Uses a custom collapsible layout (not Carbon Accordion) to support the
 * richer status-aware header design.
 *
 * Header shows:
 * - Numeric position badge
 * - Tool name (monospace, uppercase)
 * - Execution time (from `toolCall.metrics`)
 * - Status badge: `InlineLoading` when running, coloured pill for success/error
 *
 * Expanded body shows:
 * - Tool Call ID (if available)
 * - Arguments as pretty-printed JSON
 * - Duration (seconds + milliseconds)
 * - Response / error output
 *
 * Border colour adapts to status using Carbon support tokens.
 */
export function ToolCallItem({
  toolCall,
  index,
  isInProgress = false
}: ToolCallItemProps) {
  const [isExpanded, setIsExpanded] = useState(false)

  const hasError = toolCall.tool_call_error
  const duration = toolCall.metrics?.duration ?? toolCall.metrics?.time
  const hasDuration = typeof duration === 'number'
  const executionTime = hasDuration ? `${duration.toFixed(2)}s` : null

  const borderColor = hasError
    ? 'var(--cds-support-error, #da1e28)'
    : isInProgress
      ? 'var(--cds-support-warning, #f1c21b)'
      : 'var(--cds-border-subtle-01, #e0e0e0)'

  const getStatusBadge = () => {
    if (hasError)
      return (
        <span
          style={{
            fontSize: '0.75rem',
            padding: '0.125rem 0.5rem',
            borderRadius: '999px',
            background: 'rgba(218,30,40,0.2)',
            color: 'var(--cds-support-error, #da1e28)'
          }}
        >
          Error
        </span>
      )
    if (isInProgress)
      return <InlineLoading description="Running" status="active" style={{ width: 'auto' }} />
    if (toolCall.result || toolCall.content)
      return (
        <span
          style={{
            fontSize: '0.75rem',
            padding: '0.125rem 0.5rem',
            borderRadius: '999px',
            background: 'rgba(36,161,72,0.2)',
            color: 'var(--cds-support-success, #24a148)'
          }}
        >
          Success
        </span>
      )
    return null
  }

  const getResponse = () => {
    if (isInProgress) return 'Executing tool...'
    const response = toolCall.result || toolCall.content
    if (!response) return 'Pending response...'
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
        border: `1px solid ${borderColor}`,
        borderRadius: '4px',
        overflow: 'hidden'
      }}
    >
      {/* Header */}
      <button
        onClick={() => setIsExpanded(!isExpanded)}
        style={{
          display: 'flex',
          width: '100%',
          alignItems: 'center',
          justifyContent: 'space-between',
          padding: '0.75rem',
          background: hasError
            ? 'rgba(218,30,40,0.1)'
            : isInProgress
              ? 'rgba(241,194,27,0.1)'
              : 'var(--cds-layer-02, #e0e0e0)',
          border: 'none',
          cursor: 'pointer',
          textAlign: 'left'
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem', minWidth: 0 }}>
          <span
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              width: '1.5rem',
              height: '1.5rem',
              borderRadius: '4px',
              background: 'var(--cds-layer-03, #c6c6c6)',
              fontSize: '0.75rem',
              fontWeight: 500,
              flexShrink: 0
            }}
          >
            {index + 1}
          </span>
          <div style={{ minWidth: 0 }}>
            <div
              style={{
                fontFamily: 'monospace',
                fontSize: '0.875rem',
                fontWeight: 500,
                textTransform: 'uppercase',
                overflow: 'hidden',
                textOverflow: 'ellipsis',
                whiteSpace: 'nowrap'
              }}
            >
              {toolCall.tool_name}
            </div>
            {executionTime && (
              <div
                style={{
                  fontSize: '0.75rem',
                  color: 'var(--cds-text-secondary, #525252)'
                }}
              >
                {executionTime}
              </div>
            )}
          </div>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', flexShrink: 0 }}>
          {getStatusBadge()}
          {isExpanded ? <ChevronUp size={16} /> : <ChevronDown size={16} />}
        </div>
      </button>

      {/* Expanded Content */}
      {isExpanded && (
        <div
          style={{
            borderTop: `1px solid ${borderColor}`,
            padding: '0.75rem',
            background: 'var(--cds-layer-01, #f4f4f4)'
          }}
        >
          {/* Tool Call ID */}
          {toolCall.tool_call_id && (
            <div style={{ marginBottom: '0.75rem' }}>
              <p
                style={{
                  fontSize: '0.75rem',
                  fontWeight: 500,
                  textTransform: 'uppercase',
                  color: 'var(--cds-text-secondary, #525252)',
                  marginBottom: '0.25rem'
                }}
              >
                Tool Call ID
              </p>
              <code
                style={{
                  display: 'block',
                  background: 'var(--cds-layer-02, #e0e0e0)',
                  padding: '0.25rem 0.5rem',
                  borderRadius: '4px',
                  fontFamily: 'monospace',
                  fontSize: '0.75rem'
                }}
              >
                {toolCall.tool_call_id}
              </code>
            </div>
          )}

          {/* Arguments */}
          <div style={{ marginBottom: '0.75rem' }}>
            <p
              style={{
                fontSize: '0.75rem',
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
                fontFamily: 'monospace',
                fontSize: '0.75rem',
                margin: 0
              }}
            >
              {JSON.stringify(toolCall.tool_args, null, 2)}
            </pre>
          </div>

          {/* Duration */}
          {hasDuration && (
            <div style={{ marginBottom: '0.75rem' }}>
              <p
                style={{
                  fontSize: '0.75rem',
                  fontWeight: 500,
                  textTransform: 'uppercase',
                  color: 'var(--cds-text-secondary, #525252)',
                  marginBottom: '0.25rem'
                }}
              >
                Duration
              </p>
              <div
                style={{
                  display: 'flex',
                  gap: '0.5rem',
                  background: 'var(--cds-layer-02, #e0e0e0)',
                  padding: '0.375rem 0.5rem',
                  borderRadius: '4px',
                  fontSize: '0.75rem'
                }}
              >
                <span>{duration!.toFixed(3)}s</span>
                <span style={{ color: 'var(--cds-text-secondary, #525252)' }}>
                  ({(duration! * 1000).toFixed(0)}ms)
                </span>
              </div>
            </div>
          )}

          {/* Response */}
          <div>
            <p
              style={{
                fontSize: '0.75rem',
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
                minHeight: '2rem',
                overflow: 'auto',
                whiteSpace: 'pre-wrap',
                wordBreak: 'break-word',
                background: hasError ? 'rgba(218,30,40,0.1)' : 'var(--cds-layer-02, #e0e0e0)',
                border: hasError
                  ? '1px solid rgba(218,30,40,0.3)'
                  : '1px solid var(--cds-border-subtle-01, #e0e0e0)',
                padding: '0.5rem',
                borderRadius: '4px',
                fontFamily: 'monospace',
                fontSize: '0.75rem',
                margin: 0,
                color: hasError ? 'var(--cds-support-error, #da1e28)' : undefined
              }}
            >
              {getResponse()}
            </pre>
          </div>
        </div>
      )}
    </div>
  )
}
