// Mirrors the backend `Dashboard` spec written into session_state["dashboard"].
// Keep in sync with the team's typed dashboard model.

export type ChartKind =
  | 'line'
  | 'bar'
  | 'area'
  | 'pie'
  | 'scatter'
  | 'stat'
  | 'table'
  | 'markdown'

export type FormatKind = 'currency' | 'percent' | 'number' | 'date'

export interface Encoding {
  x?: string | null
  y?: string | null
  series?: string | null
  value?: string | null
  label?: string | null
}

export interface FormatHints {
  x?: FormatKind | null
  y?: FormatKind | null
  value?: FormatKind | null
  y_decimals?: number | null
  value_decimals?: number | null
}

/** 12-col grid; h ~ 64px row units. */
export interface Layout {
  w: number
  h: number
}

export interface Chart {
  id: string
  title?: string | null
  kind: ChartKind
  sql?: string | null
  content?: string | null
  encoding?: Encoding | null
  format?: FormatHints | null
  layout: Layout
}

export interface Dashboard {
  title?: string | null
  subtitle?: string | null
  charts: Chart[]
  version: number
}

export interface DashboardQueryResponse {
  columns: string[]
  rows: unknown[][]
  row_count: number
  truncated: boolean
  elapsed_ms: number
}
