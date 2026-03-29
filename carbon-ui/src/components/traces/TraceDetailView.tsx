'use client'

import React from 'react'
import { Button, InlineLoading, Tag } from '@carbon/react'
import { ArrowLeft, Copy } from '@carbon/icons-react'
import { useStore } from '@/store'
import { getTracesAPI, getTraceDetailAPI } from '@/api/traces'
import { TraceSpanTree } from './TraceSpanTree'
import { SpanDetailPanel } from './SpanDetailPanel'
import type { TraceDetail, TraceNode } from '@/types/traces'

/** Props for TraceDetailView */
interface TraceDetailViewProps {
  /** The trace database ID — required for all trace API calls */
  dbId: string
}

function formatDuration(value: unknown): string {
  if (value === null || value === undefined) return '-'
  const seconds = Number(value)
  if (isNaN(seconds)) return '-'
  if (seconds < 0.001) return '<1ms'
  if (seconds < 1) return `${Math.round(seconds * 1000)}ms`
  return `${seconds.toFixed(2)}s`
}

function formatDate(timestamp?: string | null): string {
  if (!timestamp) return '-'
  const date = new Date(timestamp)
  if (isNaN(date.getTime())) return '-'
  return (
    date.toLocaleDateString('en-GB', {
      day: 'numeric',
      month: 'short',
      year: 'numeric'
    }) +
    ', ' +
    date.toLocaleTimeString('en-GB', {
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit'
    })
  )
}

function findNodeById(nodes: TraceNode[], id: string): TraceNode | null {
  for (const node of nodes) {
    if (node.id === id) return node
    if (node.spans) {
      const found = findNodeById(node.spans, id)
      if (found) return found
    }
  }
  return null
}

/** Props for the CopyChip helper component */
interface CopyChipProps {
  /** Short label shown before the truncated value (e.g. "Trace", "Run") */
  label: string
  /** Full value to copy to clipboard on click */
  value: string
}

/**
 * CopyChip
 *
 * Clickable Carbon `Tag` that displays a truncated ID with a `Copy` icon.
 * Clicking copies the full value to the clipboard and briefly shows a
 * checkmark confirmation.
 */
function CopyChip({ label, value }: CopyChipProps) {
  const [copied, setCopied] = React.useState(false)

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(value)
      setCopied(true)
      setTimeout(() => setCopied(false), 2000)
    } catch {
      // ignore
    }
  }

  return (
    <Tag
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      onClick={handleCopy as any}
      size="sm"
      style={{ cursor: 'pointer', fontFamily: 'var(--cds-code-01-font-family, monospace)' }}
      title={`Copy ${label}: ${value}`}
    >
      <span style={{ color: 'var(--cds-text-secondary)', marginRight: '0.25rem', textTransform: 'uppercase', fontSize: '0.65rem' }}>
        {label}
      </span>
      <span>{value.slice(0, 8)}...</span>
      {copied ? (
        <span style={{ marginLeft: '0.25rem', color: 'var(--cds-support-success)', fontSize: '0.7rem' }}>✓</span>
      ) : (
        <Copy size={12} style={{ marginLeft: '0.25rem' }} />
      )}
    </Tag>
  )
}

/**
 * TraceDetailView
 *
 * Full-page detail view for a selected trace session. Fetches all traces for
 * `tracesActiveSessionId` from the store and renders:
 *
 * - **Header bar** — back button (returns to session list), date, and clickable
 *   `CopyChip` tags for Trace ID, Run ID, and Session ID. Duration and
 *   OK/ERROR status badge on the right.
 * - **Left pane (45%)** — `TraceSpanTree` showing the span hierarchy
 * - **Right pane (55%)** — `SpanDetailPanel` for the selected span's attributes
 *
 * State: fetches trace list → then fetches full detail for each trace in
 * parallel. Auto-selects the root span of the first trace after load.
 *
 * Navigation: `handleBack()` resets `tracesView` to `'sessions'` which causes
 * `TracesPage` to unmount this component and show `TracesTable` again.
 */
export function TraceDetailView({ dbId }: TraceDetailViewProps) {
  const selectedEndpoint = useStore((state) => state.selectedEndpoint)
  const authToken = useStore((state) => state.authToken)
  const tracesActiveSessionId = useStore((state) => state.tracesActiveSessionId)
  const tracesActiveSpanId = useStore((state) => state.tracesActiveSpanId)
  const setTracesView = useStore((state) => state.setTracesView)
  const setTracesActiveSpanId = useStore((state) => state.setTracesActiveSpanId)

  const [traceDetails, setTraceDetails] = React.useState<TraceDetail[]>([])
  const [loading, setLoading] = React.useState(true)

  React.useEffect(() => {
    if (!tracesActiveSessionId || !dbId) return

    const fetchAllTraces = async () => {
      setLoading(true)
      const result = await getTracesAPI(
        selectedEndpoint,
        { session_id: tracesActiveSessionId, db_id: dbId },
        authToken
      )
      if (result && result.length > 0) {
        const details = await Promise.all(
          result.map((t) =>
            getTraceDetailAPI(selectedEndpoint, t.trace_id, { db_id: dbId }, authToken)
          )
        )
        const validDetails = details.filter(Boolean) as TraceDetail[]
        setTraceDetails(validDetails)
        // Auto-select root span of first trace
        if (validDetails.length > 0 && validDetails[0].tree?.length > 0) {
          setTracesActiveSpanId(validDetails[0].tree[0].id)
        }
      } else {
        setTraceDetails([])
      }
      setLoading(false)
    }

    fetchAllTraces()
  }, [tracesActiveSessionId, dbId, selectedEndpoint, authToken, setTracesActiveSpanId])

  const handleBack = () => {
    setTracesView('sessions')
  }

  // Combine all trace trees into one flat list
  const combinedTree = React.useMemo(
    () => traceDetails.flatMap((d) => d.tree ?? []),
    [traceDetails]
  )

  // Find the active span across all traces
  const activeSpan = tracesActiveSpanId
    ? findNodeById(combinedTree, tracesActiveSpanId)
    : null

  // Find which trace contains the active span (for header info)
  const activeTrace = React.useMemo(() => {
    if (!tracesActiveSpanId) return traceDetails[0] ?? null
    for (const detail of traceDetails) {
      if (findNodeById(detail.tree ?? [], tracesActiveSpanId)) return detail
    }
    return traceDetails[0] ?? null
  }, [traceDetails, tracesActiveSpanId])

  const statusOk =
    activeTrace && !activeTrace.error && activeTrace.status !== 'ERROR'

  if (loading) {
    return (
      <div
        style={{
          display: 'flex',
          height: '100%',
          alignItems: 'center',
          justifyContent: 'center'
        }}
      >
        <InlineLoading description="Loading trace details..." />
      </div>
    )
  }

  if (traceDetails.length === 0) {
    return (
      <div style={{ display: 'flex', flexDirection: 'column', height: '100%' }}>
        <div
          style={{
            padding: '0.75rem 1rem',
            borderBottom: '1px solid var(--cds-border-subtle-01)'
          }}
        >
          <Button
            kind="ghost"
            size="sm"
            renderIcon={ArrowLeft}
            iconDescription="Back to sessions"
            onClick={handleBack}
          >
            Sessions
          </Button>
        </div>
        <div
          style={{
            flex: 1,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center'
          }}
        >
          <p style={{ color: 'var(--cds-text-secondary)', fontSize: '0.875rem' }}>
            No trace data found
          </p>
        </div>
      </div>
    )
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%' }}>
      {/* Header bar */}
      <div
        style={{
          padding: '0.625rem 1rem',
          borderBottom: '1px solid var(--cds-border-subtle-01)',
          flexShrink: 0
        }}
      >
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: '1rem'
          }}
        >
          {/* Left: back button + trace chips */}
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: '0.75rem',
              minWidth: 0,
              flex: 1
            }}
          >
            <Button
              kind="ghost"
              size="sm"
              renderIcon={ArrowLeft}
              iconDescription="Back"
              onClick={handleBack}
              style={{ flexShrink: 0 }}
            >
              Sessions
            </Button>

            {activeTrace && (
              <div
                style={{
                  display: 'flex',
                  flexWrap: 'wrap',
                  alignItems: 'center',
                  gap: '0.375rem'
                }}
              >
                <span
                  style={{
                    fontSize: '0.75rem',
                    color: 'var(--cds-text-secondary)'
                  }}
                >
                  {formatDate(activeTrace.created_at)}
                </span>
                <CopyChip label="Trace" value={activeTrace.trace_id} />
                {activeTrace.run_id && (
                  <CopyChip label="Run" value={activeTrace.run_id} />
                )}
                {activeTrace.session_id && (
                  <CopyChip label="Session" value={activeTrace.session_id} />
                )}
              </div>
            )}
          </div>

          {/* Right: duration + status */}
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: '0.75rem',
              flexShrink: 0
            }}
          >
            {activeTrace && (
              <Tag size="sm" style={{ fontFamily: 'var(--cds-code-01-font-family, monospace)' }}>
                {formatDuration(activeTrace.duration)}
              </Tag>
            )}
            <Tag type={statusOk ? 'green' : 'red'} size="sm">
              {statusOk ? 'OK' : 'ERROR'}
            </Tag>
          </div>
        </div>
      </div>

      {/* Content: span tree (45%) + detail panel (55%) */}
      <div style={{ display: 'flex', flex: 1, minHeight: 0 }}>
        {/* Left: Span Tree */}
        <div
          style={{
            width: '45%',
            overflowY: 'auto',
            borderRight: '1px solid var(--cds-border-subtle-01)'
          }}
        >
          <TraceSpanTree tree={combinedTree} traceCount={traceDetails.length} />
        </div>

        {/* Right: Span Detail */}
        <div style={{ width: '55%', overflowY: 'auto' }}>
          <SpanDetailPanel span={activeSpan} />
        </div>
      </div>
    </div>
  )
}
