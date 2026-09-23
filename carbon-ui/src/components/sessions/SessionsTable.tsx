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
  TableToolbar,
  TableToolbarContent,
  TableToolbarSearch,
  TableBatchActions,
  TableBatchAction,
  TableSelectAll,
  TableSelectRow,
  Tag
} from '@carbon/react'
import { TrashCan } from '@carbon/icons-react'
import { useStore } from '@/store'
import { useHasScope } from '@/hooks/useHasScope'
import { bulkDeleteSessionsAPI } from '@/api/os'
import type { SessionEntry, SessionType } from '@/types/os'

const TABLE_HEADERS = [
  { key: 'session_name', header: 'Session Name' },
  { key: 'type', header: 'Type' },
  { key: 'created_at', header: 'Created At' },
  { key: 'updated_at', header: 'Updated At' }
]

function formatDate(timestamp: number | string | undefined) {
  if (!timestamp) return '-'
  let date: Date
  if (typeof timestamp === 'string') {
    date = new Date(timestamp)
  } else {
    date = new Date(timestamp < 1e12 ? timestamp * 1000 : timestamp)
  }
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

interface SessionsTableProps {
  sessions: SessionEntry[]
  loading: boolean
  totalCount?: number
  onDeleteComplete: () => void
}

interface SessionRow {
  id: string
  session_name: string
  type: SessionType
  created_at: number
  updated_at: number
}

export function SessionsTable({
  sessions,
  loading,
  totalCount,
  onDeleteComplete
}: SessionsTableProps) {
  const setActiveSessionId = useStore((state) => state.setActiveSessionId)
  const setSessionDetailOpen = useStore((state) => state.setSessionDetailOpen)
  const setSelectedSessionIds = useStore((state) => state.setSelectedSessionIds)
  const selectedEndpoint = useStore((state) => state.selectedEndpoint)
  const authToken = useStore((state) => state.authToken)
  const canDelete = useHasScope('sessions:delete')
  const [isDeleting, setIsDeleting] = React.useState(false)

  const rows: SessionRow[] = sessions.map((session) => ({
    id: session.session_id,
    session_name: session.session_name || 'Untitled',
    type: session.agent_id ? 'agent' : session.team_id ? 'team' : 'workflow',
    created_at: session.created_at,
    updated_at: session.updated_at || session.created_at
  }))

  const handleRowClick = (rowId: string) => {
    setActiveSessionId(rowId)
    setSessionDetailOpen(true)
  }

  const handleBatchDelete = async (selectedRows: Array<{ id: string }>) => {
    // DataTable's selectedRows carry only ids; the API needs each session's
    // type alongside its id, so look the type up on the derived rows.
    const selectedIds = new Set(selectedRows.map((r) => r.id))
    const selected = rows.filter((row) => selectedIds.has(row.id))
    if (!selected.length) return
    setIsDeleting(true)
    try {
      const response = await bulkDeleteSessionsAPI(
        selectedEndpoint,
        selected.map(({ id, type }) => ({ id, type })),
        '',
        authToken
      )
      if (response.ok) {
        setSelectedSessionIds(new Set())
        onDeleteComplete()
      }
    } finally {
      setIsDeleting(false)
    }
  }

  if (loading) {
    return (
      <DataTableSkeleton
        headers={TABLE_HEADERS}
        rowCount={8}
        columnCount={TABLE_HEADERS.length}
        aria-label="Loading sessions"
      />
    )
  }

  const totalShowing = sessions.length
  const total = totalCount ?? totalShowing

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
            getToolbarProps,
            onInputChange,
            getTableContainerProps,
            getSelectionProps,
            getBatchActionProps,
            selectedRows
          } = renderProps

          // Sync selections to Zustand store
          const ids = (selectedRows as Array<{ id: string }>).map((r) => r.id)
          const prevIds = React.useRef<string>('')
          const currentIds = ids.sort().join(',')
          if (prevIds.current !== currentIds) {
            prevIds.current = currentIds
            setSelectedSessionIds(new Set(ids))
          }

          const batchProps = getBatchActionProps()

          return (
            <TableContainer {...getTableContainerProps()}>
              <TableToolbar {...getToolbarProps()}>
                {canDelete && (
                  <TableBatchActions {...batchProps}>
                    <TableBatchAction
                      renderIcon={TrashCan}
                      iconDescription="Delete selected sessions"
                      onClick={() =>
                        handleBatchDelete(selectedRows as Array<{ id: string }>)
                      }
                      disabled={isDeleting}
                    >
                      {isDeleting ? 'Deleting...' : 'Delete'}
                    </TableBatchAction>
                  </TableBatchActions>
                )}
                <TableToolbarContent>
                  <TableToolbarSearch
                    onChange={onInputChange}
                    placeholder="Search sessions..."
                  />
                </TableToolbarContent>
              </TableToolbar>

              <Table {...getTableProps()} aria-label="Sessions table">
                <TableHead>
                  <TableRow>
                    {canDelete && <TableSelectAll {...getSelectionProps()} />}
                    {/* eslint-disable-next-line @typescript-eslint/no-explicit-any */}
                    {headers.map((header: any) => {
                      // eslint-disable-next-line @typescript-eslint/no-unused-vars
                      const { key: _k, ...headerProps } = getHeaderProps({
                        header
                      })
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
                      cells: Array<{
                        id: string
                        value: unknown
                        info: { header: string }
                      }>
                    }>
                  ).length === 0 ? (
                    <TableRow>
                      <TableCell
                        colSpan={TABLE_HEADERS.length + (canDelete ? 1 : 0)}
                        style={{
                          textAlign: 'center',
                          padding: '2rem',
                          color: 'var(--cds-text-secondary)'
                        }}
                      >
                        No sessions found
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
                      const { key, ...rowProps } = getRowProps({ row })
                      return (
                        <TableRow
                          key={row.id}
                          {...rowProps}
                          onClick={() => handleRowClick(row.id)}
                          style={{ cursor: 'pointer' }}
                        >
                        {canDelete && (
                          <TableSelectRow {...getSelectionProps({ row })} />
                        )}
                        {row.cells.map((cell) => (
                          <TableCell key={cell.id}>
                            {cell.info.header === 'session_name' ? (
                              <span style={{ fontWeight: 500 }}>
                                {String(cell.value ?? '')}
                              </span>
                            ) : cell.info.header === 'type' ? (
                              <Tag
                                type={
                                  cell.value === 'agent'
                                    ? 'blue'
                                    : cell.value === 'team'
                                      ? 'purple'
                                      : 'teal'
                                }
                                size="sm"
                              >
                                {String(cell.value ?? '').toUpperCase()}
                              </Tag>
                            ) : cell.info.header === 'created_at' ||
                              cell.info.header === 'updated_at' ? (
                              <span
                                style={{
                                  color: 'var(--cds-text-secondary)',
                                  fontSize: '0.875rem'
                                }}
                              >
                                {formatDate(
                                  cell.value as number | string | undefined
                                )}
                              </span>
                            ) : (
                              String(cell.value ?? '')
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
