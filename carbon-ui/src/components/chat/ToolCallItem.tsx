'use client'

import { Accordion, AccordionItem, InlineLoading, Tag, CodeSnippet } from '@carbon/react'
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
  const hasError = toolCall.tool_call_error
  const duration = toolCall.metrics?.duration ?? toolCall.metrics?.time
  const hasDuration = typeof duration === 'number'
  const executionTime = hasDuration ? `${duration.toFixed(2)}s` : null

  const getStatusTag = () => {
    if (hasError) {
      return <Tag type="red" size="sm">Error</Tag>
    }
    if (isInProgress) {
      return <InlineLoading description="Running" status="active" style={{ width: 'auto' }} />
    }
    if (toolCall.result || toolCall.content) {
      return <Tag type="green" size="sm">Success</Tag>
    }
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

  // Build the title node with index badge, tool name, execution time, and status
  const titleNode = (
    <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem', width: '100%' }}>
      <Tag type="cool-gray" size="sm" style={{ minWidth: '1.5rem', textAlign: 'center' }}>
        {index + 1}
      </Tag>
      <div style={{ display: 'flex', flexDirection: 'column', minWidth: 0, flex: 1 }}>
        <span
          style={{
            fontFamily: 'monospace',
            fontSize: '0.875rem',
            fontWeight: 500,
            textTransform: 'uppercase'
          }}
        >
          {toolCall.tool_name}
        </span>
        {executionTime && (
          <span
            style={{
              fontSize: '0.75rem',
              color: 'var(--cds-text-secondary, #525252)'
            }}
          >
            {executionTime}
          </span>
        )}
      </div>
      <div style={{ marginLeft: 'auto' }}>
        {getStatusTag()}
      </div>
    </div>
  )

  return (
    <Accordion size="sm">
      <AccordionItem title={titleNode}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: '0.75rem' }}>
          {/* Tool Call ID */}
          {toolCall.tool_call_id && (
            <div>
              <p
                style={{
                  fontSize: '0.75rem',
                  fontWeight: 600,
                  textTransform: 'uppercase',
                  color: 'var(--cds-text-secondary, #525252)',
                  marginBottom: '0.5rem',
                  margin: '0 0 0.5rem 0'
                }}
              >
                Tool Call ID
              </p>
              <CodeSnippet type="single" feedback="Copied to clipboard">
                {toolCall.tool_call_id}
              </CodeSnippet>
            </div>
          )}

          {/* Arguments */}
          <div>
            <p
              style={{
                fontSize: '0.75rem',
                fontWeight: 600,
                textTransform: 'uppercase',
                color: 'var(--cds-text-secondary, #525252)',
                marginBottom: '0.5rem',
                margin: '0 0 0.5rem 0'
              }}
            >
              Arguments
            </p>
            <CodeSnippet type="multi" feedback="Copied to clipboard">
              {JSON.stringify(toolCall.tool_args, null, 2)}
            </CodeSnippet>
          </div>

          {/* Duration */}
          {hasDuration && (
            <div>
              <p
                style={{
                  fontSize: '0.75rem',
                  fontWeight: 600,
                  textTransform: 'uppercase',
                  color: 'var(--cds-text-secondary, #525252)',
                  marginBottom: '0.5rem',
                  margin: '0 0 0.5rem 0'
                }}
              >
                Duration
              </p>
              <div
                style={{
                  display: 'flex',
                  gap: '0.5rem',
                  background: 'var(--cds-layer-02, #e0e0e0)',
                  padding: '0.5rem',
                  borderRadius: '4px',
                  fontSize: '0.875rem'
                }}
              >
                <span style={{ fontWeight: 500 }}>{duration!.toFixed(3)}s</span>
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
                fontWeight: 600,
                textTransform: 'uppercase',
                color: 'var(--cds-text-secondary, #525252)',
                marginBottom: '0.5rem',
                margin: '0 0 0.5rem 0'
              }}
            >
              Response
            </p>
            <CodeSnippet
              type="multi"
              feedback="Copied to clipboard"
              wrapText
            >
              {getResponse()}
            </CodeSnippet>
          </div>
        </div>
      </AccordionItem>
    </Accordion>
  )
}
