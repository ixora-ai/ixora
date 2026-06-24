'use client'

import React from 'react'
import {
  DataTable,
  Table,
  TableHead,
  TableRow,
  TableHeader,
  TableBody,
  TableCell,
  TableContainer,
  TableSelectAll,
  TableSelectRow
} from '@carbon/react'

/** A single cell within a rendered Carbon DataTable row. */
export interface ShellCell {
  id: string
  value: unknown
  info: { header: string }
}

/** A single rendered Carbon DataTable row. */
export interface ShellRow {
  id: string
  cells: ShellCell[]
}

interface Header {
  key: string
  header: string
}

interface DataTableShellProps {
  /** Plain row objects (each needs an `id`); passed through to Carbon's `DataTable`. */
  rows: Array<Record<string, unknown> & { id: string }>
  /** Column headers. */
  headers: Header[]
  /** `aria-label` for the `<Table>`. */
  ariaLabel: string
  /** Message shown in the empty-state row when there are no rows. */
  emptyLabel: string
  /** When `true`, renders selection checkbox columns. */
  selectable?: boolean
  /** Called with the clicked row's id. */
  onRowClick?: (rowId: string) => void
  /** Renders the content of a single cell. */
  renderCell: (cell: ShellCell, row: ShellRow) => React.ReactNode
  /**
   * Optional toolbar; receives the toolbar-related render props from Carbon's
   * `DataTable`. Only meaningful when `selectable` is `true`.
   */
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  renderToolbar?: (renderProps: any) => React.ReactNode
}

/**
 * DataTableShell
 *
 * Shared wrapper around Carbon's render-prop `DataTable` that owns the
 * boilerplate duplicated across the traces / sessions / knowledge tables:
 * the single `rows as any` cast Carbon's strict row typing forces, the header
 * mapping, the empty-state row, and the selection columns. Callers supply only
 * the per-cell rendering (`renderCell`) and, when selectable, a toolbar.
 */
export function DataTableShell({
  rows,
  headers,
  ariaLabel,
  emptyLabel,
  selectable = false,
  onRowClick,
  renderCell,
  renderToolbar
}: DataTableShellProps) {
  const colSpan = headers.length + (selectable ? 1 : 0)

  return (
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    <DataTable rows={rows as any} headers={headers}>
      {/* eslint-disable-next-line @typescript-eslint/no-explicit-any */}
      {(renderProps: any) => {
        const {
          rows: tableRows,
          headers: tableHeaders,
          getHeaderProps,
          getRowProps,
          getTableProps,
          getTableContainerProps,
          getSelectionProps
        } = renderProps

        const shellRows = tableRows as ShellRow[]

        return (
          <TableContainer {...getTableContainerProps()}>
            {renderToolbar?.(renderProps)}
            <Table {...getTableProps()} aria-label={ariaLabel}>
              <TableHead>
                <TableRow>
                  {selectable && <TableSelectAll {...getSelectionProps()} />}
                  {/* eslint-disable-next-line @typescript-eslint/no-explicit-any */}
                  {(tableHeaders as Header[]).map((header) => {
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
                {shellRows.length === 0 ? (
                  <TableRow>
                    <TableCell
                      colSpan={colSpan}
                      style={{
                        textAlign: 'center',
                        padding: '2rem',
                        color: 'var(--cds-text-secondary)'
                      }}
                    >
                      {emptyLabel}
                    </TableCell>
                  </TableRow>
                ) : (
                  shellRows.map((row) => {
                    // eslint-disable-next-line @typescript-eslint/no-unused-vars
                    const { key: _k, ...rowProps } = getRowProps({ row })
                    return (
                      <TableRow
                        key={row.id}
                        {...rowProps}
                        onClick={
                          onRowClick ? () => onRowClick(row.id) : undefined
                        }
                        style={onRowClick ? { cursor: 'pointer' } : undefined}
                      >
                        {selectable && (
                          <TableSelectRow {...getSelectionProps({ row })} />
                        )}
                        {row.cells.map((cell) => (
                          <TableCell key={cell.id}>
                            {renderCell(cell, row)}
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
