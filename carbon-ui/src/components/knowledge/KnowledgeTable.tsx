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
import { TrashCan, Globe, DocumentAttachment, TextFont } from '@carbon/icons-react'
import { useStore } from '@/store'
import { useHasScope } from '@/hooks/useHasScope'
import { bulkDeleteKnowledgeContentAPI } from '@/api/knowledge'
import type { KnowledgeContent } from '@/types/knowledge'

const TABLE_HEADERS = [
  { key: 'name', header: 'Name' },
  { key: 'content_type', header: 'Content Type' },
  { key: 'status', header: 'Status' },
  { key: 'updated_at', header: 'Updated At' }
]

function formatDate(dateStr: string) {
  const date = new Date(dateStr)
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

function ContentTypeTag({ item }: { item: KnowledgeContent }) {
  if (item.linked_to) {
    return (
      <Tag type="blue" size="sm">
        <span style={{ display: 'flex', alignItems: 'center', gap: '0.25rem' }}>
          <Globe size={12} /> Web
        </span>
      </Tag>
    )
  }
  const t = (item.type || '').toLowerCase()
  if (t.includes('text') || t === 'text') {
    return (
      <Tag type="purple" size="sm">
        <span style={{ display: 'flex', alignItems: 'center', gap: '0.25rem' }}>
          <TextFont size={12} /> Text
        </span>
      </Tag>
    )
  }
  return (
    <Tag type="gray" size="sm">
      <span style={{ display: 'flex', alignItems: 'center', gap: '0.25rem' }}>
        <DocumentAttachment size={12} /> File
      </span>
    </Tag>
  )
}

function StatusTag({ status }: { status: string }) {
  if (status === 'completed') return <Tag type="green" size="sm">Completed</Tag>
  if (status === 'processing') return <Tag type="blue" size="sm">Processing</Tag>
  if (status === 'failed') return <Tag type="red" size="sm">Failed</Tag>
  return <Tag type="gray" size="sm">{status}</Tag>
}

/** Props for KnowledgeTable */
interface KnowledgeTableProps {
  /** Knowledge content items to display */
  content: KnowledgeContent[]
  /** When `true`, renders `DataTableSkeleton` instead of the real table */
  loading: boolean
  /** Total item count for display (not used for pagination — handled by parent) */
  totalCount?: number
  /** Knowledge base ID — required for the batch delete API call */
  knowledgeId: string
  /** Called after a successful batch delete to trigger parent re-fetch */
  onDeleteComplete: () => void
}

/**
 * KnowledgeTable
 *
 * Carbon `DataTable` for browsing knowledge base content. Supports:
 *
 * - Client-side **toolbar search** filtering (built into DataTable)
 * - **Checkbox row selection** with `TableSelectAll` / `TableSelectRow`
 * - **Batch delete** via `TableBatchActions` toolbar — calls
 *   `bulkDeleteKnowledgeContentAPI` and refreshes via `onDeleteComplete`
 * - **Row click** → sets `activeKnowledgeId` in Zustand and opens the
 *   `KnowledgeDetailPanel`
 * - `DataTableSkeleton` while `loading` is true
 *
 * Content type and status are rendered as coloured `Tag` components:
 * - Type: Web (blue), Text (purple), File (gray)
 * - Status: completed (green), processing (blue), failed (red)
 *
 * Selected IDs are synced to Zustand `selectedKnowledgeIds` via a ref-based
 * comparison to avoid triggering extra re-renders from inside the render prop.
 */
export function KnowledgeTable({
  content,
  loading,
  knowledgeId,
  onDeleteComplete
}: KnowledgeTableProps) {
  const setActiveKnowledgeId = useStore((state) => state.setActiveKnowledgeId)
  const setKnowledgeDetailOpen = useStore((state) => state.setKnowledgeDetailOpen)
  const setSelectedKnowledgeIds = useStore((state) => state.setSelectedKnowledgeIds)
  const selectedEndpoint = useStore((state) => state.selectedEndpoint)
  const authToken = useStore((state) => state.authToken)
  const canDelete = useHasScope('knowledge:delete')
  const [isDeleting, setIsDeleting] = React.useState(false)

  // Map content items by id for quick lookup
  const contentMap = React.useMemo(
    () => Object.fromEntries(content.map((item) => [item.id, item])),
    [content]
  )

  const rows = content.map((item) => ({
    id: item.id,
    name: item.name || 'Untitled',
    content_type: item.type || '',
    status: item.status,
    updated_at: item.updated_at
  }))

  const handleRowClick = (rowId: string) => {
    setActiveKnowledgeId(rowId)
    setKnowledgeDetailOpen(true)
  }

  const handleBatchDelete = async (selectedRows: Array<{ id: string }>) => {
    const ids = selectedRows.map((r) => r.id)
    if (!ids.length) return
    setIsDeleting(true)
    try {
      await bulkDeleteKnowledgeContentAPI(selectedEndpoint, ids, knowledgeId, authToken)
      setSelectedKnowledgeIds(new Set())
      onDeleteComplete()
    } finally {
      setIsDeleting(false)
    }
  }

  if (loading) {
    return (
      <DataTableSkeleton
        headers={TABLE_HEADERS}
        rowCount={6}
        columnCount={TABLE_HEADERS.length}
        aria-label="Loading knowledge content"
      />
    )
  }

  return (
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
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
        // We use a ref to avoid stale closure without triggering re-renders
        const prevIds = React.useRef<string>('')
        const currentIds = ids.sort().join(',')
        if (prevIds.current !== currentIds) {
          prevIds.current = currentIds
          setSelectedKnowledgeIds(new Set(ids))
        }

        const batchProps = getBatchActionProps()

        return (
          <TableContainer {...getTableContainerProps()}>
            <TableToolbar {...getToolbarProps()}>
              {canDelete && (
                <TableBatchActions {...batchProps}>
                  <TableBatchAction
                    renderIcon={TrashCan}
                    iconDescription="Delete selected items"
                    onClick={() => handleBatchDelete(selectedRows as Array<{ id: string }>)}
                    disabled={isDeleting}
                  >
                    {isDeleting ? 'Deleting...' : 'Delete'}
                  </TableBatchAction>
                </TableBatchActions>
              )}
              <TableToolbarContent>
                <TableToolbarSearch
                  onChange={onInputChange}
                  placeholder="Search content..."
                />
              </TableToolbarContent>
            </TableToolbar>

            <Table {...getTableProps()} aria-label="Knowledge content table">
              <TableHead>
                <TableRow>
                  {canDelete && <TableSelectAll {...getSelectionProps()} />}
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
                {(tableRows as Array<{ id: string; cells: Array<{ id: string; value: unknown; info: { header: string } }> }>).length === 0 ? (
                  <TableRow>
                    <TableCell
                      colSpan={TABLE_HEADERS.length + (canDelete ? 1 : 0)}
                      style={{
                        textAlign: 'center',
                        padding: '2rem',
                        color: 'var(--cds-text-secondary)'
                      }}
                    >
                      No knowledge content found
                    </TableCell>
                  </TableRow>
                ) : (
                  (tableRows as Array<{ id: string; cells: Array<{ id: string; value: unknown; info: { header: string } }> }>).map((row) => {
                    const item = contentMap[row.id]
                    return (
                      <TableRow
                        key={row.id}
                        {...getRowProps({ row })}
                        onClick={() => handleRowClick(row.id)}
                        style={{ cursor: 'pointer' }}
                      >
                        {canDelete && (
                          <TableSelectRow
                            {...getSelectionProps({ row })}
                          />
                        )}
                        {row.cells.map((cell) => (
                          <TableCell key={cell.id}>
                            {cell.info.header === 'content_type' && item ? (
                              <ContentTypeTag item={item} />
                            ) : cell.info.header === 'status' ? (
                              <StatusTag status={String(cell.value)} />
                            ) : cell.info.header === 'updated_at' ? (
                              <span style={{ color: 'var(--cds-text-secondary)', fontSize: '0.875rem' }}>
                                {formatDate(String(cell.value))}
                              </span>
                            ) : cell.info.header === 'name' ? (
                              <span style={{ fontWeight: 500 }}>{String(cell.value)}</span>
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
  )
}
