'use client'

import React from 'react'
import {
  DataTable,
  DataTableSkeleton,
  Table,
  TableHead,
  TableRow,
  TableHeader,
  TableBody,
  TableCell,
  TableContainer,
  Tag
} from '@carbon/react'
import { useStore } from '@/store'
import type { TraceSessionStats } from '@/types/traces'

const TABLE_HEADERS = [
  { key: 'session_id', header: 'Session ID' },
  { key: 'total_traces', header: 'Traces' },
  { key: 'user_id', header: 'User' },
  { key: 'entity', header: 'Agent / Team / Workflow' },
  { key: 'first_trace_at', header: 'First Trace' },
  { key: 'last_trace_at', header: 'Last Trace' }
]

function formatDate(timestamp: string | undefined | null) {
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
    date.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })
  )
}

/** Props for TracesTable */
interface TracesTableProps {
  /** Session-level trace stats to display */
  sessions: TraceSessionStats[]
  /** When `true`, renders `DataTableSkeleton` */
  loading: boolean
  /** Total item count from the pagination meta (may differ from `sessions.length` after dedup) */
  totalCount?: number
}

/**
 * TracesTable
 *
 * Carbon `DataTable` listing session-level trace statistics. Each row
 * represents a unique session with its trace count, associated agent/team/workflow,
 * and first/last trace timestamps.
 *
 * Row click sets `tracesActiveSessionId` in Zustand and switches `tracesView`
 * to `'detail'`, causing `TracesPage` to mount `TraceDetailView`.
 *
 * Deduplicates sessions by `session_id` to handle pagination overlap.
 * Session ID column shows a 12-character truncated monospace value.
 * Trace count is displayed as a `Tag type="blue"`.
 *
 * Shows `DataTableSkeleton` with 8 rows while `loading` is true.
 */
export function TracesTable({ sessions, loading, totalCount }: TracesTableProps) {
  const setTracesView = useStore((state) => state.setTracesView)
  const setTracesActiveSessionId = useStore((state) => state.setTracesActiveSessionId)

  // Deduplicate by session_id
  const uniqueSessions = React.useMemo(() => {
    const seen = new Set<string>()
    return sessions.filter((s) => {
      if (seen.has(s.session_id)) return false
      seen.add(s.session_id)
      return true
    })
  }, [sessions])

  const rows = uniqueSessions.map((session) => ({
    id: session.session_id,
    session_id: session.session_id,
    total_traces: session.total_traces,
    user_id: session.user_id || '-',
    entity: session.agent_id || session.team_id || session.workflow_id || '-',
    first_trace_at: session.first_trace_at,
    last_trace_at: session.last_trace_at
  }))

  const handleRowClick = (rowId: string) => {
    setTracesActiveSessionId(rowId)
    setTracesView('detail')
  }

  const totalShowing = uniqueSessions.length
  const total = totalCount ?? totalShowing

  if (loading) {
    return (
      <DataTableSkeleton
        headers={TABLE_HEADERS}
        rowCount={8}
        columnCount={TABLE_HEADERS.length}
        aria-label="Loading trace sessions"
      />
    )
  }

  return (
    <>
      {total > 0 && (
        <p
          style={{
            fontSize: '0.75rem',
            color: 'var(--cds-text-secondary)',
            marginBottom: '0.25rem'
          }}
        >
          Showing {totalShowing} of {total} session{total !== 1 ? 's' : ''}
        </p>
      )}
      {/* eslint-disable-next-line @typescript-eslint/no-explicit-any */}
      <DataTable rows={rows as any} headers={TABLE_HEADERS}>
        {/* eslint-disable-next-line @typescript-eslint/no-explicit-any */}
        {(renderProps: any) => {
          const {
            rows: tableRows,
            headers,
            getHeaderProps,
            getRowProps,
            getTableProps,
            getTableContainerProps
          } = renderProps

          return (
            <TableContainer {...getTableContainerProps()}>
              <Table {...getTableProps()} aria-label="Trace sessions table">
                <TableHead>
                  <TableRow>
                    {/* eslint-disable-next-line @typescript-eslint/no-explicit-any */}
                    {headers.map((header: any) => {
                      // eslint-disable-next-line @typescript-eslint/no-unused-vars
                      const { key: _k, ...headerProps } = getHeaderProps({ header })
                      return (
                        <TableHeader key={header.key} {...headerProps}>
                          {header.header}
                        </TableHeader>
                      )
                    })}
                  </TableRow>
                </TableHead>
                <TableBody>
                  {(
                    tableRows as Array<{
                      id: string
                      cells: Array<{ id: string; value: unknown; info: { header: string } }>
                    }>
                  ).length === 0 ? (
                    <TableRow>
                      <TableCell
                        colSpan={TABLE_HEADERS.length}
                        style={{
                          textAlign: 'center',
                          padding: '2rem',
                          color: 'var(--cds-text-secondary)'
                        }}
                      >
                        No trace sessions found
                      </TableCell>
                    </TableRow>
                  ) : (
                    (
                      tableRows as Array<{
                        id: string
                        cells: Array<{
                          id: string
                          value: unknown
                          info: { header: string }
                        }>
                      }>
                    ).map((row) => {
                      // eslint-disable-next-line @typescript-eslint/no-unused-vars
                      const { key: _k, ...rowProps } = getRowProps({ row })
                      return (
                        <TableRow
                          key={row.id}
                          {...rowProps}
                          onClick={() => handleRowClick(row.id)}
                          style={{ cursor: 'pointer' }}
                        >
                        {row.cells.map((cell) => (
                          <TableCell key={cell.id}>
                            {cell.info.header === 'session_id' ? (
                              <span
                                style={{
                                  fontFamily: 'var(--cds-code-01-font-family, monospace)',
                                  fontSize: '0.75rem'
                                }}
                              >
                                {String(cell.value ?? '').slice(0, 12)}
                                {String(cell.value ?? '').length > 12 ? '...' : ''}
                              </span>
                            ) : cell.info.header === 'total_traces' ? (
                              <Tag type="blue" size="sm">
                                {String(cell.value ?? '0')}
                              </Tag>
                            ) : cell.info.header === 'first_trace_at' ||
                              cell.info.header === 'last_trace_at' ? (
                              <span style={{ color: 'var(--cds-text-secondary)', fontSize: '0.875rem' }}>
                                {formatDate(cell.value as string)}
                              </span>
                            ) : (
                              <span style={{ color: 'var(--cds-text-secondary)' }}>
                                {String(cell.value ?? '-')}
                              </span>
                            )}
                          </TableCell>
                        ))}
                        </TableRow>
                      )
                    })
                  )}
                </TableBody>
              </Table>
            </TableContainer>
          )
        }}
      </DataTable>
    </>
  )
}
