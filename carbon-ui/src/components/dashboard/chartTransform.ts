// Maps a {columns, rows} query result + a chart's encoding into the shapes
// @carbon/charts expects: an array of `{ group, key, value }` (or `{ group, value }`
// for pie) plus an `options` object. Kept dependency-free so it's easy to test.

import type {
  Chart,
  DashboardQueryResponse,
  FormatHints,
  FormatKind
} from '@/types/dashboard'

export interface CarbonChartDatum {
  group: string
  key?: string | number
  value: number
  date?: Date
}

interface ChartScales {
  bottom?: { mapsTo: string; title?: string; scaleType?: string }
  left?: { mapsTo: string; title?: string; scaleType?: string }
}

export interface CarbonChartOptions {
  title?: string
  theme: 'white' | 'g100'
  height: string
  axes?: ChartScales
  data?: { groupMapsTo: string }
  legend?: { enabled: boolean }
  pie?: { labels?: { formatter?: (d: { value: number }) => string } }
  resizable: boolean
}

const toNumber = (v: unknown): number | null => {
  if (v === null || v === undefined) return null
  if (typeof v === 'number') return Number.isFinite(v) ? v : null
  const n = Number(v)
  return Number.isFinite(n) ? n : null
}

const toDate = (v: unknown): Date | null => {
  if (v === null || v === undefined) return null
  const d = v instanceof Date ? v : new Date(v as string | number)
  return Number.isFinite(d.getTime()) ? d : null
}

const looksLikeDate = (v: unknown): boolean =>
  typeof v === 'string' && /^\d{4}-\d{2}/.test(v) && toDate(v) !== null

const currencyFmt = new Intl.NumberFormat(undefined, {
  style: 'currency',
  currency: 'USD'
})
const percentFmt = new Intl.NumberFormat(undefined, {
  style: 'percent',
  maximumFractionDigits: 1
})
const numberFmt = new Intl.NumberFormat(undefined)
const dateFmt = new Intl.DateTimeFormat(undefined, {
  month: 'short',
  day: 'numeric',
  year: 'numeric'
})

export function formatValue(
  value: unknown,
  kind: FormatKind | null | undefined,
  decimals?: number | null
): string {
  if (value === null || value === undefined) return '—'
  if (kind === 'currency') {
    const n = toNumber(value)
    if (n === null) return String(value)
    if (decimals != null) {
      return new Intl.NumberFormat(undefined, {
        style: 'currency',
        currency: 'USD',
        minimumFractionDigits: decimals,
        maximumFractionDigits: decimals
      }).format(n)
    }
    return currencyFmt.format(n)
  }
  if (kind === 'percent') {
    const n = toNumber(value)
    if (n === null) return String(value)
    const ratio = Math.abs(n) > 1 ? n / 100 : n
    return percentFmt.format(ratio)
  }
  if (kind === 'number') {
    const n = toNumber(value)
    if (n === null) return String(value)
    if (decimals != null) {
      return new Intl.NumberFormat(undefined, {
        minimumFractionDigits: decimals,
        maximumFractionDigits: decimals
      }).format(n)
    }
    return numberFmt.format(n)
  }
  if (kind === 'date') {
    const d = toDate(value)
    if (d === null) return String(value)
    return dateFmt.format(d)
  }
  if (typeof value === 'number') return numberFmt.format(value)
  return String(value)
}

const colIndex = (cols: string[], name?: string | null): number =>
  name ? cols.indexOf(name) : -1

/**
 * Build Carbon Charts `data` for line/bar/area/scatter from x/y(/series) encoding.
 * Falls back to first/second columns when encoding is absent.
 */
export function buildXYData(
  chart: Chart,
  res: DashboardQueryResponse
): { data: CarbonChartDatum[]; isTimeSeries: boolean } {
  const { columns, rows } = res
  const enc = chart.encoding ?? {}
  let xIdx = colIndex(columns, enc.x)
  let yIdx = colIndex(columns, enc.y)
  if (xIdx === -1) xIdx = 0
  if (yIdx === -1) yIdx = columns.length > 1 ? 1 : 0
  const sIdx = colIndex(columns, enc.series)
  const groupName = enc.y ?? columns[yIdx] ?? 'value'

  const sample = rows.find((r) => r[xIdx] != null)?.[xIdx]
  const isTimeSeries =
    chart.format?.x === 'date' || looksLikeDate(sample) || sample instanceof Date

  const data: CarbonChartDatum[] = []
  for (const row of rows) {
    const y = toNumber(row[yIdx])
    if (y === null) continue
    const group = sIdx === -1 ? groupName : String(row[sIdx] ?? '—')
    if (isTimeSeries) {
      const d = toDate(row[xIdx])
      if (!d) continue
      data.push({ group, date: d, key: d.toISOString(), value: y })
    } else {
      data.push({ group, key: String(row[xIdx] ?? ''), value: y })
    }
  }
  return { data, isTimeSeries }
}

/** Build Carbon Charts `data` for pie/donut: `{ group, value }` per row. */
export function buildCategoryData(
  chart: Chart,
  res: DashboardQueryResponse
): CarbonChartDatum[] {
  const { columns, rows } = res
  const enc = chart.encoding ?? {}
  let labelIdx = colIndex(columns, enc.label ?? enc.x)
  let valueIdx = colIndex(columns, enc.value ?? enc.y)
  if (labelIdx === -1) labelIdx = 0
  if (valueIdx === -1) valueIdx = columns.length > 1 ? 1 : 0

  const data: CarbonChartDatum[] = []
  for (const row of rows) {
    const v = toNumber(row[valueIdx])
    if (v === null) continue
    data.push({ group: String(row[labelIdx] ?? '—'), value: v })
  }
  return data
}

interface BuildOptionsArgs {
  chart: Chart
  isTimeSeries: boolean
  theme: 'white' | 'g100'
  height: string
  hasSeries: boolean
}

export function buildXYOptions({
  chart,
  isTimeSeries,
  theme,
  height,
  hasSeries
}: BuildOptionsArgs): CarbonChartOptions {
  const enc = chart.encoding ?? {}
  return {
    title: chart.title ?? undefined,
    theme,
    height,
    resizable: true,
    axes: {
      bottom: {
        mapsTo: isTimeSeries ? 'date' : 'key',
        title: enc.x ?? undefined,
        scaleType: isTimeSeries ? 'time' : 'labels'
      },
      left: {
        mapsTo: 'value',
        title: enc.y ?? undefined,
        scaleType: 'linear'
      }
    },
    legend: { enabled: hasSeries }
  }
}

export function buildPieOptions(
  chart: Chart,
  theme: 'white' | 'g100',
  height: string
): CarbonChartOptions {
  const fmt: FormatHints | null | undefined = chart.format
  return {
    title: chart.title ?? undefined,
    theme,
    height,
    resizable: true,
    legend: { enabled: true },
    pie: {
      labels: {
        formatter: ({ value }) =>
          formatValue(value, fmt?.value ?? 'number', fmt?.value_decimals)
      }
    }
  }
}
