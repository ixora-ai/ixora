'use client'

import React from 'react'
import { useStore } from '@/store'
import type { TraceNode } from '@/types/traces'

/** Props for TraceSpanTree */
interface TraceSpanTreeProps {
  /** Root-level span nodes to render (combined from all traces in the session) */
  tree: TraceNode[]
  /** Total number of traces in this session — shown in the sub-header */
  traceCount: number
}

/** The API's ready-made duration string as is; a number as seconds. */
function formatDuration(value: unknown): string {
  if (value === null || value === undefined) return ''
  if (typeof value === 'string') return value
  const seconds = Number(value)
  if (isNaN(seconds)) return ''
  if (seconds < 0.001) return '<1ms'
  if (seconds < 1) return `${Math.round(seconds * 1000)}ms`
  return `${seconds.toFixed(2)}s`
}

function getNodeTypeColor(type: string): string {
  switch (type) {
    case 'AGENT':
    case 'TEAM':
    case 'WORKFLOW':
      return 'var(--cds-support-warning)'
    case 'LLM':
      return 'var(--cds-support-info)'
    case 'TOOL':
      return 'var(--cds-interactive)'
    default:
      return 'var(--cds-text-secondary)'
  }
}

function getNodeTypeLabel(type: string): string {
  return type ? type.charAt(0).toUpperCase() : '•'
}

/** Props for the recursive SpanNode tree item */
interface SpanNodeProps {
  /** The span node data to render */
  node: TraceNode
  /** Current tree depth — drives left-padding for visual indentation */
  depth: number
  /** Whether to start expanded (default: `true`) */
  defaultExpanded?: boolean
}

/**
 * SpanNode
 *
 * Recursive tree item representing a single span. Renders:
 * - Expand/collapse toggle (if children exist) via SVG chevron
 * - Coloured type badge (letter initial) — colour keyed by `node.type`
 * - Span name (truncated with ellipsis)
 * - Duration badge (monospace, right-aligned)
 *
 * Clicking the row sets `tracesActiveSpanId` in the Zustand store, which
 * causes `SpanDetailPanel` to update its displayed span.
 *
 * Children are rendered recursively with `depth + 1`, with a vertical
 * connector line drawn via `position: absolute` border-left.
 */
function SpanNode({ node, depth, defaultExpanded = true }: SpanNodeProps) {
  const [expanded, setExpanded] = React.useState(defaultExpanded)
  const tracesActiveSpanId = useStore((state) => state.tracesActiveSpanId)
  const setTracesActiveSpanId = useStore((state) => state.setTracesActiveSpanId)

  const hasChildren = node.spans && node.spans.length > 0
  const isActive = tracesActiveSpanId === node.id
  const duration = formatDuration(node.duration)

  return (
    <div>
      <div
        onClick={() => setTracesActiveSpanId(node.id)}
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: '0.375rem',
          paddingTop: '0.375rem',
          paddingBottom: '0.375rem',
          paddingRight: '1rem',
          paddingLeft: `${depth * 20 + 12}px`,
          cursor: 'pointer',
          backgroundColor: isActive
            ? 'var(--cds-layer-selected)'
            : 'transparent',
          borderLeft: isActive
            ? '3px solid var(--cds-interactive)'
            : '3px solid transparent',
          transition: 'background-color 0.1s'
        }}
        onMouseEnter={(e) => {
          if (!isActive) {
            ;(e.currentTarget as HTMLElement).style.backgroundColor =
              'var(--cds-layer-hover)'
          }
        }}
        onMouseLeave={(e) => {
          if (!isActive) {
            ;(e.currentTarget as HTMLElement).style.backgroundColor =
              'transparent'
          }
        }}
      >
        {/* Expand/collapse toggle */}
        {hasChildren ? (
          <button
            onClick={(e) => {
              e.stopPropagation()
              setExpanded(!expanded)
            }}
            style={{
              background: 'none',
              border: 'none',
              cursor: 'pointer',
              padding: 0,
              flexShrink: 0,
              display: 'flex',
              alignItems: 'center',
              color: 'var(--cds-text-secondary)'
            }}
            aria-label={expanded ? 'Collapse' : 'Expand'}
          >
            <svg
              width="12"
              height="12"
              viewBox="0 0 12 12"
              style={{
                transform: expanded ? 'rotate(90deg)' : 'rotate(0deg)',
                transition: 'transform 0.15s'
              }}
            >
              <path d="M4 2l4 4-4 4" stroke="currentColor" strokeWidth="1.5" fill="none" />
            </svg>
          </button>
        ) : (
          <span style={{ width: '12px', flexShrink: 0 }} />
        )}

        {/* Type badge */}
        <span
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            justifyContent: 'center',
            width: '16px',
            height: '16px',
            borderRadius: '50%',
            backgroundColor: getNodeTypeColor(node.type),
            color: '#fff',
            fontSize: '9px',
            fontWeight: 700,
            flexShrink: 0,
            lineHeight: 1
          }}
          title={node.type}
        >
          {getNodeTypeLabel(node.type)}
        </span>

        {/* Name */}
        <span
          style={{
            flex: 1,
            fontSize: '0.8125rem',
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap'
          }}
        >
          {node.name}
        </span>

        {/* Duration */}
        {duration && (
          <span
            style={{
              flexShrink: 0,
              fontSize: '0.75rem',
              color: 'var(--cds-text-secondary)',
              fontFamily: 'var(--cds-code-01-font-family, monospace)'
            }}
          >
            {duration}
          </span>
        )}
      </div>

      {/* Children */}
      {hasChildren && expanded && (
        <div
          style={{
            position: 'relative'
          }}
        >
          <div
            style={{
              position: 'absolute',
              top: 0,
              bottom: 0,
              left: `${depth * 20 + 20}px`,
              borderLeft: '1px solid var(--cds-border-subtle-01)'
            }}
          />
          {node.spans.map((child) => (
            <SpanNode
              key={child.id}
              node={child}
              depth={depth + 1}
              defaultExpanded={true}
            />
          ))}
        </div>
      )}
    </div>
  )
}

/**
 * TraceSpanTree
 *
 * Container component for the span hierarchy. Renders a sub-header showing
 * the trace count then maps root nodes to `SpanNode` items. The first root
 * node is auto-expanded; all others start collapsed.
 *
 * Shows "No spans available" when `tree` is empty.
 */
export function TraceSpanTree({ tree, traceCount }: TraceSpanTreeProps) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%' }}>
      {/* Sub-header */}
      <div
        style={{
          padding: '0.625rem 1rem',
          borderBottom: '1px solid var(--cds-border-subtle-01)',
          flexShrink: 0
        }}
      >
        <span
          style={{
            fontSize: '0.75rem',
            fontFamily: 'var(--cds-code-01-font-family, monospace)',
            textTransform: 'uppercase',
            color: 'var(--cds-text-secondary)'
          }}
        >
          {traceCount} {traceCount === 1 ? 'trace' : 'traces'}
        </span>
      </div>

      {/* Tree */}
      <div style={{ flex: 1, overflowY: 'auto' }}>
        {tree.map((node, index) => (
          <SpanNode
            key={node.id}
            node={node}
            depth={0}
            defaultExpanded={index === 0}
          />
        ))}
        {tree.length === 0 && (
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              height: '100px',
              color: 'var(--cds-text-secondary)',
              fontSize: '0.875rem'
            }}
          >
            No spans available
          </div>
        )}
      </div>
    </div>
  )
}
