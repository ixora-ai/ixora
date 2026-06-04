'use client'

import { useEffect, useState } from 'react'
import {
  Tile,
  InlineNotification,
  SkeletonPlaceholder,
  DataTable as CarbonDataTable,
  Table,
  TableHead,
  TableRow,
  TableHeader,
  TableBody,
  TableCell
} from '@carbon/react'
import {
  AreaChart,
  StackedAreaChart,
  SimpleBarChart,
  GroupedBarChart,
  StackedBarChart,
  LineChart,
  PieChart,
  ScatterChart
} from '@carbon/charts-react'
import { useTheme } from 'next-themes'

import '@carbon/charts/styles.css'

import { useStore } from '@/store'
import { constructEndpointUrl } from '@/lib/constructEndpointUrl'
import { fetchDashboardQuery } from '@/api/dashboard'
import type { Chart, DashboardQueryResponse } from '@/types/dashboard'
import MarkdownRenderer from '@/components/chat/MarkdownRenderer'
import {
  buildCategoryData,
  buildPieOptions,
  buildXYData,
  buildXYOptions,
  formatValue
} from './chartTransform'

interface ChartCardProps {
  chart: Chart
  sessionId: string | null
  /** px height for the card body (derived from layout.h). */
  bodyHeight: number
}

type CarbonChartProps = { data: unknown[]; options: unknown }

const cardStyle: React.CSSProperties = {
  height: '100%',
  display: 'flex',
  flexDirection: 'column',
  padding: '1rem',
  overflow: 'hidden'
}

export default function ChartCard({
  chart,
  sessionId,
  bodyHeight
}: ChartCardProps) {
  const isDark = useIsDark()
  const theme = isDark ? 'g100' : 'white'

  if (chart.kind === 'markdown') {
    return (
      <Tile style={{ ...cardStyle, overflowY: 'auto' }}>
        {chart.title ? (
          <h4 className="cds--heading-compact-02" style={{ marginBottom: '0.5rem' }}>
            {chart.title}
          </h4>
        ) : null}
        <MarkdownRenderer>{chart.content ?? ''}</MarkdownRenderer>
      </Tile>
    )
  }

  return (
    <Tile style={cardStyle}>
      {chart.title ? (
        <h4
          className="cds--heading-compact-02"
          style={{ marginBottom: '0.5rem', color: 'var(--cds-text-secondary)' }}
        >
          {chart.title}
        </h4>
      ) : null}
      <div style={{ flex: 1, minHeight: 0 }}>
        <SqlChartBody
          chart={chart}
          sessionId={sessionId}
          theme={theme}
          bodyHeight={bodyHeight - (chart.title ? 36 : 12)}
        />
      </div>
    </Tile>
  )
}

function SqlChartBody({
  chart,
  sessionId,
  theme,
  bodyHeight
}: {
  chart: Chart
  sessionId: string | null
  theme: 'white' | 'g100'
  bodyHeight: number
}) {
  const endpoint = useStore((s) => s.selectedEndpoint)
  const authToken = useStore((s) => s.authToken)
  const [data, setData] = useState<DashboardQueryResponse | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [pending, setPending] = useState(true)

  const sql = chart.sql ?? ''

  useEffect(() => {
    let cancelled = false
    if (!sql.trim()) {
      setPending(false)
      setError('chart has no SQL')
      return
    }
    setPending(true)
    setError(null)
    fetchDashboardQuery(
      constructEndpointUrl(endpoint),
      sql,
      { sessionId, chartId: chart.id },
      authToken
    )
      .then((res) => {
        if (!cancelled) {
          setData(res)
          setPending(false)
        }
      })
      .catch((e: unknown) => {
        if (!cancelled) {
          setError(e instanceof Error ? e.message : String(e))
          setPending(false)
        }
      })
    return () => {
      cancelled = true
    }
  }, [sql, sessionId, chart.id, endpoint, authToken])

  if (pending) {
    return <SkeletonPlaceholder style={{ width: '100%', height: '100%' }} />
  }
  if (error) {
    return (
      <InlineNotification
        kind="error"
        lowContrast
        hideCloseButton
        title="Query failed"
        subtitle={error}
        style={{ maxWidth: '100%' }}
      />
    )
  }
  if (!data || data.rows.length === 0 || data.columns.length === 0) {
    return (
      <p
        className="cds--body-compact-01"
        style={{ color: 'var(--cds-text-secondary)' }}
      >
        No data
      </p>
    )
  }

  const height = `${Math.max(bodyHeight, 160)}px`

  switch (chart.kind) {
    case 'stat':
      return <StatBody chart={chart} data={data} />
    case 'table':
      return <TableBodyView data={data} />
    case 'line': {
      const { data: cd, isTimeSeries } = buildXYData(chart, data)
      const hasSeries = new Set(cd.map((d) => d.group)).size > 1
      const opts = buildXYOptions({ chart, isTimeSeries, theme, height, hasSeries })
      return renderCarbon(LineChart, cd, opts)
    }
    case 'scatter': {
      const { data: cd, isTimeSeries } = buildXYData(chart, data)
      const hasSeries = new Set(cd.map((d) => d.group)).size > 1
      const opts = buildXYOptions({ chart, isTimeSeries, theme, height, hasSeries })
      return renderCarbon(ScatterChart, cd, opts)
    }
    case 'bar': {
      const { data: cd, isTimeSeries } = buildXYData(chart, data)
      const hasSeries = !!chart.encoding?.series
      const opts = buildXYOptions({ chart, isTimeSeries, theme, height, hasSeries })
      const Comp = hasSeries ? GroupedBarChart : SimpleBarChart
      return renderCarbon(Comp, cd, opts)
    }
    case 'area': {
      const { data: cd, isTimeSeries } = buildXYData(chart, data)
      const hasSeries = !!chart.encoding?.series
      const opts = buildXYOptions({ chart, isTimeSeries, theme, height, hasSeries })
      const Comp = hasSeries ? StackedAreaChart : AreaChart
      return renderCarbon(Comp, cd, opts)
    }
    case 'pie': {
      const cd = buildCategoryData(chart, data)
      const opts = buildPieOptions(chart, theme, height)
      return renderCarbon(PieChart, cd, opts)
    }
    default:
      return (
        <InlineNotification
          kind="warning"
          lowContrast
          hideCloseButton
          title="Unsupported chart kind"
          subtitle={chart.kind}
        />
      )
  }
}

function renderCarbon(Comp: React.ElementType, data: unknown[], options: unknown) {
  const props: CarbonChartProps = { data, options }
  return <Comp {...props} />
}

function StatBody({ chart, data }: { chart: Chart; data: DashboardQueryResponse }) {
  const valueCol = chart.encoding?.value ?? data.columns[0]
  const idx = Math.max(data.columns.indexOf(valueCol), 0)
  const raw = data.rows[0]?.[idx]
  const formatted = formatValue(
    raw,
    chart.format?.value ?? 'number',
    chart.format?.value_decimals
  )
  return (
    <div
      style={{
        display: 'flex',
        flexDirection: 'column',
        justifyContent: 'center',
        height: '100%',
        gap: '0.25rem'
      }}
    >
      <span
        className="cds--label-01"
        style={{ color: 'var(--cds-text-secondary)' }}
      >
        {valueCol}
      </span>
      <span
        style={{
          fontSize: '2.25rem',
          fontWeight: 300,
          lineHeight: 1.1,
          fontVariantNumeric: 'tabular-nums'
        }}
      >
        {formatted}
      </span>
    </div>
  )
}

function TableBodyView({ data }: { data: DashboardQueryResponse }) {
  const headers = data.columns.map((c, i) => ({ key: `c${i}`, header: c }))
  const rows = data.rows.map((r, ri) => {
    const row: Record<string, unknown> = { id: String(ri) }
    r.forEach((cell, ci) => {
      row[`c${ci}`] = cell == null ? '' : String(cell)
    })
    return row as { id: string } & Record<string, string>
  })
  return (
    <div style={{ height: '100%', overflow: 'auto' }}>
      <CarbonDataTable rows={rows} headers={headers} size="sm">
        {({ rows: tRows, headers: tHeaders, getHeaderProps, getRowProps, getTableProps }) => (
          <Table {...getTableProps()}>
            <TableHead>
              <TableRow>
                {tHeaders.map((header) => {
                  const { key, ...rest } = getHeaderProps({ header })
                  return (
                    <TableHeader key={key as string} {...rest}>
                      {header.header}
                    </TableHeader>
                  )
                })}
              </TableRow>
            </TableHead>
            <TableBody>
              {tRows.map((row) => {
                const { key, ...rest } = getRowProps({ row })
                return (
                  <TableRow key={key as string} {...rest}>
                    {row.cells.map((cell) => (
                      <TableCell key={cell.id}>{cell.value}</TableCell>
                    ))}
                  </TableRow>
                )
              })}
            </TableBody>
          </Table>
        )}
      </CarbonDataTable>
    </div>
  )
}

function useIsDark(): boolean {
  const { resolvedTheme } = useTheme()
  const [mounted, setMounted] = useState(false)
  useEffect(() => setMounted(true), [])
  return mounted && resolvedTheme === 'dark'
}
