'use client'

import React from 'react'
import { CodeSnippet, Tag } from '@carbon/react'
import type { TraceNode } from '@/types/traces'

/** Props for SpanDetailPanel */
interface SpanDetailPanelProps {
  /** The currently selected span to display, or `null` for the empty state */
  span: TraceNode | null
}

function formatDuration(value: unknown): string {
  if (value === null || value === undefined) return '-'
  const seconds = Number(value)
  if (isNaN(seconds)) return '-'
  if (seconds < 0.001) return '<1ms'
  if (seconds < 1) return `${Math.round(seconds * 1000)}ms`
  return `${seconds.toFixed(2)}s`
}

function formatTimestamp(ts: string | null | undefined): string {
  if (!ts) return '-'
  const date = new Date(ts)
  if (isNaN(date.getTime())) return ts
  return date.toLocaleString('en-GB', {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit'
  })
}

function prettyJson(raw: string | null | undefined): string {
  if (!raw) return ''
  try {
    return JSON.stringify(JSON.parse(raw), null, 2)
  } catch {
    return raw
  }
}

/** Internal helper for a label-value row in the detail panel */
interface PropertyRowProps {
  /** Uppercase label text (e.g. "Duration") */
  label: string
  /** Value content — string or React node */
  value: React.ReactNode
}

/** Renders a single label + value row with a bottom border */
function PropertyRow({ label, value }: PropertyRowProps) {
  return (
    <div
      style={{
        display: 'flex',
        borderBottom: '1px solid var(--cds-border-subtle-01)',
        padding: '0.625rem 1rem'
      }}
    >
      <span
        style={{
          minWidth: '140px',
          fontSize: '0.75rem',
          fontFamily: 'var(--cds-code-01-font-family, monospace)',
          textTransform: 'uppercase',
          color: 'var(--cds-text-secondary)',
          flexShrink: 0
        }}
      >
        {label}
      </span>
      <span style={{ fontSize: '0.875rem', flex: 1 }}>{value}</span>
    </div>
  )
}

/**
 * SpanDetailPanel
 *
 * Right-side 55% panel inside `TraceDetailView` showing full details for the
 * selected `TraceNode`. Driven by `tracesActiveSpanId` in the Zustand store
 * (the active span is resolved in `TraceDetailView` before being passed here).
 *
 * Sections (each conditionally rendered):
 * - **Header** — span name, duration, OK/ERROR status tag
 * - **Properties** — Name, Type, Status, Duration, Start/End time, Step Type
 * - **Input** — Carbon `CodeSnippet type="multi"` with pretty-printed JSON
 * - **Output** — Carbon `CodeSnippet type="multi"` with pretty-printed JSON
 * - **Error** — Red-labelled `CodeSnippet` with error message
 * - **Metadata** — JSON blob from `span.metadata`
 * - **Extra Data** — JSON blob from `span.extra_data`
 *
 * Shows a centred "Select a span to view details" message when `span` is null.
 */
export function SpanDetailPanel({ span }: SpanDetailPanelProps) {
  if (!span) {
    return (
      <div
        style={{
          display: 'flex',
          height: '100%',
          alignItems: 'center',
          justifyContent: 'center'
        }}
      >
        <p style={{ color: 'var(--cds-text-secondary)', fontSize: '0.875rem' }}>
          Select a span to view details
        </p>
      </div>
    )
  }

  const statusOk = !span.error && span.status !== 'ERROR'
  const metadataStr = span.metadata ? JSON.stringify(span.metadata, null, 2) : null
  const extraDataStr = span.extra_data ? JSON.stringify(span.extra_data, null, 2) : null
  const inputStr = prettyJson(span.input)
  const outputStr = prettyJson(span.output)

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%', overflowY: 'auto' }}>
      {/* Header */}
      <div
        style={{
          padding: '0.75rem 1rem',
          borderBottom: '1px solid var(--cds-border-subtle-01)',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: '1rem',
          flexShrink: 0
        }}
      >
        <span
          style={{
            fontWeight: 500,
            fontSize: '0.875rem',
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap'
          }}
        >
          {span.name}
        </span>
        <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', flexShrink: 0 }}>
          <span style={{ fontSize: '0.75rem', color: 'var(--cds-text-secondary)' }}>
            {formatDuration(span.duration)}
          </span>
          <Tag type={statusOk ? 'green' : 'red'} size="sm">
            {statusOk ? 'OK' : 'ERROR'}
          </Tag>
        </div>
      </div>

      {/* Properties */}
      <div style={{ flexShrink: 0 }}>
        <PropertyRow label="Name" value={span.name} />
        <PropertyRow label="Type / Kind" value={span.type || '-'} />
        <PropertyRow
          label="Status"
          value={
            <Tag type={statusOk ? 'green' : 'red'} size="sm">
              {span.status || (statusOk ? 'OK' : 'ERROR')}
            </Tag>
          }
        />
        <PropertyRow label="Duration" value={formatDuration(span.duration)} />
        <PropertyRow label="Start Time" value={formatTimestamp(span.start_time)} />
        <PropertyRow label="End Time" value={formatTimestamp(span.end_time)} />
        {span.step_type && (
          <PropertyRow label="Step Type" value={span.step_type} />
        )}
      </div>

      {/* Input */}
      {inputStr && (
        <div style={{ padding: '1rem', borderBottom: '1px solid var(--cds-border-subtle-01)' }}>
          <p
            style={{
              fontSize: '0.75rem',
              fontFamily: 'var(--cds-code-01-font-family, monospace)',
              textTransform: 'uppercase',
              color: 'var(--cds-text-secondary)',
              marginBottom: '0.5rem'
            }}
          >
            Input
          </p>
          <CodeSnippet type="multi" feedback="Copied!" hideCopyButton={false}>
            {inputStr}
          </CodeSnippet>
        </div>
      )}

      {/* Output */}
      {outputStr && (
        <div style={{ padding: '1rem', borderBottom: '1px solid var(--cds-border-subtle-01)' }}>
          <p
            style={{
              fontSize: '0.75rem',
              fontFamily: 'var(--cds-code-01-font-family, monospace)',
              textTransform: 'uppercase',
              color: 'var(--cds-text-secondary)',
              marginBottom: '0.5rem'
            }}
          >
            Output
          </p>
          <CodeSnippet type="multi" feedback="Copied!" hideCopyButton={false}>
            {outputStr}
          </CodeSnippet>
        </div>
      )}

      {/* Error */}
      {span.error && (
        <div style={{ padding: '1rem', borderBottom: '1px solid var(--cds-border-subtle-01)' }}>
          <p
            style={{
              fontSize: '0.75rem',
              fontFamily: 'var(--cds-code-01-font-family, monospace)',
              textTransform: 'uppercase',
              color: 'var(--cds-support-error)',
              marginBottom: '0.5rem'
            }}
          >
            Error
          </p>
          <CodeSnippet type="multi" feedback="Copied!" hideCopyButton={false}>
            {span.error}
          </CodeSnippet>
        </div>
      )}

      {/* Metadata */}
      {metadataStr && (
        <div style={{ padding: '1rem', borderBottom: '1px solid var(--cds-border-subtle-01)' }}>
          <p
            style={{
              fontSize: '0.75rem',
              fontFamily: 'var(--cds-code-01-font-family, monospace)',
              textTransform: 'uppercase',
              color: 'var(--cds-text-secondary)',
              marginBottom: '0.5rem'
            }}
          >
            Metadata
          </p>
          <CodeSnippet type="multi" feedback="Copied!" hideCopyButton={false}>
            {metadataStr}
          </CodeSnippet>
        </div>
      )}

      {/* Extra Data */}
      {extraDataStr && (
        <div style={{ padding: '1rem' }}>
          <p
            style={{
              fontSize: '0.75rem',
              fontFamily: 'var(--cds-code-01-font-family, monospace)',
              textTransform: 'uppercase',
              color: 'var(--cds-text-secondary)',
              marginBottom: '0.5rem'
            }}
          >
            Extra Data
          </p>
          <CodeSnippet type="multi" feedback="Copied!" hideCopyButton={false}>
            {extraDataStr}
          </CodeSnippet>
        </div>
      )}
    </div>
  )
}
