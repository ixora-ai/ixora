'use client'

import React from 'react'
import { Button, Dropdown, Pagination, Tag } from '@carbon/react'
import { Renew } from '@carbon/icons-react'
import { useQueryState, parseAsInteger } from 'nuqs'
import { useStore } from '@/store'
import { getOSConfigAPI, getTraceSessionStatsAPI } from '@/api/traces'
import { TracesTable } from './TracesTable'
import { TraceDetailView } from './TraceDetailView'
import type { TraceSessionStats, TracesDatabaseConfig } from '@/types/traces'
import type { PaginationInfo } from '@/types/os'

type TimeRange = 'all' | '24h' | '7d' | '30d'

interface TimeRangeItem {
  id: TimeRange
  label: string
}

const TIME_RANGE_ITEMS: TimeRangeItem[] = [
  { id: 'all', label: 'All Time' },
  { id: '24h', label: 'Last 24h' },
  { id: '7d', label: 'Last 7 days' },
  { id: '30d', label: 'Last 30 days' }
]

function getTimeRangeParams(range: TimeRange) {
  if (range === 'all') return {}
  const now = new Date()
  const start = new Date()
  switch (range) {
    case '24h':
      start.setHours(start.getHours() - 24)
      break
    case '7d':
      start.setDate(start.getDate() - 7)
      break
    case '30d':
      start.setDate(start.getDate() - 30)
      break
  }
  return {
    start_time: start.toISOString(),
    end_time: now.toISOString()
  }
}

interface DbItem {
  id: string
  label: string
}

const ITEMS_PER_PAGE = 20

export function TracesPage() {
  const selectedEndpoint = useStore((state) => state.selectedEndpoint)
  const authToken = useStore((state) => state.authToken)
  const tracesView = useStore((state) => state.tracesView)

  const [currentPage, setCurrentPage] = useQueryState(
    'page',
    parseAsInteger.withDefault(1)
  )

  const [databases, setDatabases] = React.useState<TracesDatabaseConfig[]>([])
  const [selectedDbId, setSelectedDbId] = React.useState<string>('')
  const [timeRange, setTimeRange] = React.useState<TimeRange>('all')
  const [sessions, setSessions] = React.useState<TraceSessionStats[]>([])
  const [paginationMeta, setPaginationMeta] = React.useState<PaginationInfo | null>(null)
  const [loading, setLoading] = React.useState(true)

  // Fetch config to get available databases
  React.useEffect(() => {
    const fetchConfig = async () => {
      const config = await getOSConfigAPI(selectedEndpoint, authToken)
      if (config?.traces?.dbs && config.traces.dbs.length > 0) {
        setDatabases(config.traces.dbs)
        setSelectedDbId(config.traces.dbs[0].db_id)
      }
    }
    fetchConfig()
  }, [selectedEndpoint, authToken])

  // Fetch session stats
  const fetchSessions = React.useCallback(async () => {
    if (!selectedDbId) return

    setLoading(true)
    const timeParams = getTimeRangeParams(timeRange)
    const result = await getTraceSessionStatsAPI(
      selectedEndpoint,
      {
        db_id: selectedDbId,
        page: currentPage,
        limit: ITEMS_PER_PAGE,
        ...timeParams
      },
      authToken
    )

    if (result) {
      setSessions(result.data)
      setPaginationMeta(result.meta)
    } else {
      setSessions([])
      setPaginationMeta(null)
    }
    setLoading(false)
  }, [selectedDbId, currentPage, timeRange, selectedEndpoint, authToken])

  React.useEffect(() => {
    fetchSessions()
  }, [fetchSessions])

  // Reset page when filters change
  const dbIdRef = React.useRef(selectedDbId)
  const timeRangeRef = React.useRef(timeRange)
  React.useEffect(() => {
    if (dbIdRef.current !== selectedDbId || timeRangeRef.current !== timeRange) {
      dbIdRef.current = selectedDbId
      timeRangeRef.current = timeRange
      setCurrentPage(1)
    }
  }, [selectedDbId, timeRange, setCurrentPage])

  const totalItems = paginationMeta?.total_count ?? sessions.length

  // Build dropdown items for DBs
  const dbItems: DbItem[] = databases.map((db) => ({
    id: db.db_id,
    label: db.db_name || db.db_id
  }))
  const selectedDbItem = dbItems.find((d) => d.id === selectedDbId) ?? null
  const selectedTimeItem = TIME_RANGE_ITEMS.find((t) => t.id === timeRange) ?? TIME_RANGE_ITEMS[0]

  // Detail view
  if (tracesView === 'detail' && selectedDbId) {
    return (
      <div style={{ display: 'flex', height: '100%' }}>
        <div style={{ display: 'flex', flexDirection: 'column', flex: 1, minWidth: 0 }}>
          <TraceDetailView dbId={selectedDbId} />
        </div>
      </div>
    )
  }

  return (
    <div style={{ display: 'flex', height: '100%' }}>
      <div
        style={{
          display: 'flex',
          flexDirection: 'column',
          flex: 1,
          minWidth: 0,
          overflow: 'hidden'
        }}
      >
        {/* Header */}
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            padding: '1.5rem 2rem 1rem',
            flexShrink: 0,
            borderBottom: '1px solid var(--cds-border-subtle-01)',
            gap: '1rem',
            flexWrap: 'wrap'
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: '1rem', flexWrap: 'wrap' }}>
            <h1 className="cds--heading-04" style={{ margin: 0 }}>
              Traces
            </h1>

            {/* DB Dropdown */}
            {databases.length > 0 && (
              <Dropdown
                id="traces-db-dropdown"
                label="Select database"
                titleText=""
                hideLabel
                size="sm"
                items={dbItems}
                itemToString={(item: DbItem | null) => item?.label ?? ''}
                selectedItem={selectedDbItem}
                onChange={({ selectedItem }: { selectedItem: DbItem | null }) => {
                  if (selectedItem) setSelectedDbId(selectedItem.id)
                }}
                style={{ minWidth: '180px' }}
              />
            )}

            {/* Time Range Dropdown */}
            <Dropdown
              id="traces-time-dropdown"
              label="Time range"
              titleText=""
              hideLabel
              size="sm"
              items={TIME_RANGE_ITEMS}
              itemToString={(item: TimeRangeItem | null) => item?.label ?? ''}
              selectedItem={selectedTimeItem}
              onChange={({ selectedItem }: { selectedItem: TimeRangeItem | null }) => {
                if (selectedItem) setTimeRange(selectedItem.id)
              }}
              style={{ minWidth: '160px' }}
            />

            {/* Sessions tab pill */}
            <Tag type="blue" size="sm">
              Sessions
            </Tag>
          </div>

          <Button
            kind="ghost"
            size="sm"
            renderIcon={Renew}
            iconDescription="Refresh"
            onClick={fetchSessions}
            disabled={loading}
          >
            Refresh
          </Button>
        </div>

        {/* Content */}
        <div
          style={{
            flex: 1,
            overflowY: 'auto',
            padding: '1.5rem 2rem',
            display: 'flex',
            flexDirection: 'column',
            gap: '1rem'
          }}
        >
          <TracesTable
            sessions={sessions}
            loading={loading}
            totalCount={paginationMeta?.total_count}
          />

          {totalItems > ITEMS_PER_PAGE && (
            <Pagination
              totalItems={totalItems}
              pageSize={ITEMS_PER_PAGE}
              page={currentPage}
              pageSizes={[ITEMS_PER_PAGE]}
              onChange={({ page }: { page: number }) => setCurrentPage(page)}
              style={{ marginTop: '1rem' }}
            />
          )}
        </div>
      </div>
    </div>
  )
}
