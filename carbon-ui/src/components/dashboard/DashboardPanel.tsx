'use client'

import { useCallback, useEffect, useRef, useState } from 'react'
import {
  Tag,
  Button,
  ContentSwitcher,
  Switch,
  CodeSnippet
} from '@carbon/react'
import { Renew, ChartLineData } from '@carbon/icons-react'

import { useStore } from '@/store'
import { constructEndpointUrl } from '@/lib/constructEndpointUrl'
import {
  clearDashboardQueryCache,
  fetchSessionDashboard
} from '@/api/dashboard'
import type { Chart, Dashboard } from '@/types/dashboard'
import ChartCard from './ChartCard'

const ROW_UNIT_PX = 68 // px per layout.h unit
const MIN_BODY_PX = 220
const STAT_BODY_PX = 150

interface DashboardPanelProps {
  sessionId: string | null
  /** Bump to force a re-fetch of the session dashboard (e.g. after a run). */
  refreshSignal?: number
}

function clamp(n: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, n))
}

function bodyHeightFor(kind: string, h: number): number {
  if (kind === 'stat') return STAT_BODY_PX
  if (kind === 'markdown') return Math.max(clamp(h, 1, 12) * ROW_UNIT_PX, 120)
  return Math.max(clamp(h, 1, 12) * ROW_UNIT_PX, MIN_BODY_PX)
}

export default function DashboardPanel({
  sessionId,
  refreshSignal = 0
}: DashboardPanelProps) {
  const endpoint = useStore((s) => s.selectedEndpoint)
  const authToken = useStore((s) => s.authToken)
  const [dashboard, setDashboard] = useState<Dashboard | null>(null)
  const [, setLoading] = useState(false)
  const [reloadKey, setReloadKey] = useState(0)
  const [view, setView] = useState<'charts' | 'sql'>('charts')
  const lastVersion = useRef<number | null>(null)

  useEffect(() => {
    if (!sessionId) {
      setDashboard(null)
      return
    }
    let cancelled = false
    setLoading(true)
    fetchSessionDashboard(constructEndpointUrl(endpoint), sessionId, authToken)
      .then((d) => {
        if (!cancelled) setDashboard(d)
      })
      .catch(() => {
        if (!cancelled) setDashboard(null)
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [sessionId, endpoint, authToken, refreshSignal])

  // When the dashboard version changes, drop cached query results so charts re-fetch.
  useEffect(() => {
    if (dashboard && lastVersion.current !== dashboard.version) {
      lastVersion.current = dashboard.version
      clearDashboardQueryCache()
      setReloadKey((k) => k + 1)
    }
  }, [dashboard])

  const handleManualRefresh = useCallback(() => {
    clearDashboardQueryCache()
    setReloadKey((k) => k + 1)
  }, [])

  if (!dashboard || dashboard.charts.length === 0) {
    return <EmptyState />
  }

  return (
    <div
      style={{
        display: 'flex',
        flexDirection: 'column',
        height: '100%',
        overflow: 'hidden',
        background: 'var(--cds-background)'
      }}
    >
      <header
        style={{
          padding: '0.75rem 1.25rem',
          borderBottom: '1px solid var(--cds-border-subtle)',
          display: 'flex',
          alignItems: 'flex-start',
          justifyContent: 'space-between',
          gap: '1rem'
        }}
      >
        <div style={{ minWidth: 0 }}>
          <div style={{ display: 'flex', alignItems: 'baseline', gap: '0.75rem' }}>
            <h3 className="cds--heading-03" style={{ margin: 0 }}>
              {dashboard.title ?? 'Dashboard'}
            </h3>
            <Tag size="sm" type="cool-gray">
              {dashboard.charts.length}{' '}
              {dashboard.charts.length === 1 ? 'chart' : 'charts'}
            </Tag>
          </div>
          {dashboard.subtitle ? (
            <p
              className="cds--body-compact-01"
              style={{ margin: '0.25rem 0 0', color: 'var(--cds-text-secondary)' }}
            >
              {dashboard.subtitle}
            </p>
          ) : null}
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', flexShrink: 0 }}>
          <ContentSwitcher
            size="sm"
            selectedIndex={view === 'charts' ? 0 : 1}
            onChange={({ index }) => setView(index === 0 ? 'charts' : 'sql')}
            aria-label="Dashboard view"
            style={{ maxWidth: 180 }}
          >
            <Switch name="charts" text="Charts" />
            <Switch name="sql" text="SQL" />
          </ContentSwitcher>
          <Button
            kind="ghost"
            size="sm"
            hasIconOnly
            iconDescription="Refresh data"
            renderIcon={Renew}
            onClick={handleManualRefresh}
          />
        </div>
      </header>

      <div style={{ flex: 1, overflow: 'auto', padding: '1.25rem' }}>
        {view === 'charts' ? (
          <div
            style={{
              display: 'grid',
              gridTemplateColumns: 'repeat(12, 1fr)',
              gap: '1.25rem',
              gridAutoRows: 'min-content'
            }}
          >
            {dashboard.charts.map((chart) => {
              const colSpan = clamp(chart.layout?.w ?? 12, 1, 12)
              const body = bodyHeightFor(chart.kind, chart.layout?.h ?? 4)
              return (
                <div
                  key={chart.id}
                  style={{
                    gridColumn: `span ${colSpan} / span ${colSpan}`,
                    minHeight: body + (chart.kind === 'markdown' ? 16 : 56)
                  }}
                >
                  <ChartCard
                    key={`${chart.id}:${reloadKey}`}
                    chart={chart}
                    sessionId={sessionId}
                    bodyHeight={body}
                  />
                </div>
              )
            })}
          </div>
        ) : (
          <SqlView charts={dashboard.charts} />
        )}
        <footer
          style={{
            marginTop: '1.5rem',
            paddingTop: '0.75rem',
            borderTop: '1px solid var(--cds-border-subtle)',
            display: 'flex',
            justifyContent: 'flex-end'
          }}
        >
          <span
            className="cds--label-01"
            style={{ color: 'var(--cds-text-secondary)', fontVariantNumeric: 'tabular-nums' }}
          >
            v{dashboard.version}
          </span>
        </footer>
      </div>
    </div>
  )
}

/** Inspector view: every chart's title + the SQL the agent wrote for it. */
function SqlView({ charts }: { charts: Chart[] }) {
  const withSql = charts.filter((c) => c.sql?.trim())
  if (withSql.length === 0) {
    return (
      <div
        className="cds--body-compact-01"
        style={{
          padding: '1.5rem',
          border: '1px dashed var(--cds-border-subtle)',
          borderRadius: 4,
          color: 'var(--cds-text-secondary)'
        }}
      >
        No SQL queries in this dashboard — the charts here render from content,
        not a query.
      </div>
    )
  }
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '1.25rem' }}>
      {withSql.map((chart, i) => (
        <section
          key={chart.id}
          style={{
            border: '1px solid var(--cds-border-subtle)',
            borderRadius: 4,
            padding: '0.75rem 1rem'
          }}
        >
          <div
            style={{
              display: 'flex',
              alignItems: 'baseline',
              gap: '0.75rem',
              marginBottom: '0.5rem'
            }}
          >
            <span
              className="cds--label-01"
              style={{
                fontFamily: 'var(--cds-code-02-font-family, monospace)',
                color: 'var(--cds-text-secondary)'
              }}
            >
              {String(i + 1).padStart(2, '0')}
            </span>
            <h4 className="cds--heading-compact-02" style={{ margin: 0 }}>
              {chart.title ?? chart.id}
            </h4>
            <Tag size="sm" type="outline">
              {chart.kind}
            </Tag>
          </div>
          <CodeSnippet type="multi" feedback="Copied" wrapText>
            {(chart.sql ?? '').trim()}
          </CodeSnippet>
        </section>
      ))}
    </div>
  )
}

const SUGGESTIONS = [
  'Build a dashboard of active jobs by subsystem',
  'Show CPU usage trends over the last hour',
  'Chart the top 10 tables in QIWS by row count',
  'Summarize failed sign-on attempts as a bar chart'
]

function EmptyState() {
  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        height: '100%',
        padding: '2rem',
        background: 'var(--cds-background)'
      }}
    >
      <div style={{ maxWidth: 460, textAlign: 'center' }}>
        <ChartLineData size={48} style={{ color: 'var(--cds-icon-secondary)' }} />
        <h3 className="cds--heading-03" style={{ margin: '1rem 0 0.5rem' }}>
          Your dashboard will appear here
        </h3>
        <p
          className="cds--body-compact-01"
          style={{ color: 'var(--cds-text-secondary)', margin: '0 0 1rem' }}
        >
          Ask the assistant to build one. Try:
        </p>
        <ul
          style={{
            listStyle: 'none',
            padding: 0,
            margin: 0,
            display: 'flex',
            flexDirection: 'column',
            gap: '0.5rem'
          }}
        >
          {SUGGESTIONS.map((s) => (
            <li
              key={s}
              className="cds--body-compact-01"
              style={{
                padding: '0.5rem 0.75rem',
                border: '1px solid var(--cds-border-subtle)',
                borderRadius: 4,
                color: 'var(--cds-text-primary)'
              }}
            >
              {s}
            </li>
          ))}
        </ul>
      </div>
    </div>
  )
}
