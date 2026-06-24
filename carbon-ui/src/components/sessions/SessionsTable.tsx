'use client'

import React from 'react'
import {
  DataTableSkeleton,
  TableToolbar,
  TableToolbarContent,
  TableToolbarSearch,
  TableBatchActions,
  TableBatchAction,
  Tag
} from '@carbon/react'
import { TrashCan } from '@carbon/icons-react'
import { DataTableShell } from '@/components/common/DataTableShell'
import { useStore } from '@/store'
import { bulkDeleteSessionsAPI } from '@/api/os'
import type { SessionEntry } from '@/types/os'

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
  const [isDeleting, setIsDeleting] = React.useState(false)

  const rows = sessions.map((session) => ({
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
    const ids = selectedRows.map((r) => r.id)
    if (!ids.length) return
    setIsDeleting(true)
    try {
      const response = await bulkDeleteSessionsAPI(
        selectedEndpoint,
        ids,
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
      <DataTableShell
        rows={rows}
        headers={TABLE_HEADERS}
        ariaLabel="Sessions table"
        emptyLabel="No sessions found"
        selectable
        onRowClick={handleRowClick}
        renderToolbar={(renderProps) => {
          const {
            getToolbarProps,
            onInputChange,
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

          return (
            <TableToolbar {...getToolbarProps()}>
              <TableBatchActions {...getBatchActionProps()}>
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
              <TableToolbarContent>
                <TableToolbarSearch
                  onChange={onInputChange}
                  placeholder="Search sessions..."
                />
              </TableToolbarContent>
            </TableToolbar>
          )
        }}
        renderCell={(cell) =>
          cell.info.header === 'session_name' ? (
            <span style={{ fontWeight: 500 }}>{String(cell.value ?? '')}</span>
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
              {formatDate(cell.value as number | string | undefined)}
            </span>
          ) : (
            String(cell.value ?? '')
          )
        }
      />
    </>
  )
}
