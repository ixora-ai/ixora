'use client'

import React from 'react'
import { Button, Pagination } from '@carbon/react'
import { Renew } from '@carbon/icons-react'
import { useQueryState, parseAsInteger, parseAsStringLiteral } from 'nuqs'
import { useStore } from '@/store'
import useChatActions from '@/hooks/useChatActions'
import { getAllSessionsAPI } from '@/api/os'
import { SessionsFilterBar } from './SessionsFilterBar'
import { SessionsTable } from './SessionsTable'
import { SessionDetailPanel } from './SessionDetailPanel'
import type { SessionEntry } from '@/types/os'

const ITEMS_PER_PAGE = 25

const SORT_VALUES = ['date_desc', 'date_asc', 'name_asc', 'name_desc'] as const
const TYPE_VALUES = ['agent', 'team', 'workflow'] as const

export function SessionsPage() {
  const [sortBy] = useQueryState(
    'sort_by',
    parseAsStringLiteral(SORT_VALUES).withDefault('date_desc')
  )
  const [filterType] = useQueryState(
    'type',
    parseAsStringLiteral(TYPE_VALUES).withDefault('agent')
  )
  const [currentPage, setCurrentPage] = useQueryState(
    'page',
    parseAsInteger.withDefault(1)
  )

  const [allSessions, setAllSessions] = React.useState<SessionEntry[]>([])

  const sessionsPageLoading = useStore((state) => state.sessionsPageLoading)
  const setSessionsPageLoading = useStore((state) => state.setSessionsPageLoading)
  const selectedEndpoint = useStore((state) => state.selectedEndpoint)
  const authToken = useStore((state) => state.authToken)
  const agents = useStore((state) => state.agents)
  const teams = useStore((state) => state.teams)
  const hydrated = useStore((state) => state.hydrated)
  const isEndpointLoading = useStore((state) => state.isEndpointLoading)
  const { loadEntities } = useChatActions()

  // agents/teams are not persisted, so a direct load of this page starts with
  // empty arrays and nothing to list sessions for — load them here.
  React.useEffect(() => {
    if (hydrated) loadEntities()
  }, [hydrated, loadEntities])

  const fetchAllSessions = React.useCallback(async () => {
    setSessionsPageLoading(true)
    try {
      const allSessionsData: SessionEntry[] = []

      if (filterType === 'agent') {
        for (const agent of agents) {
          if (agent.id && agent.db_id) {
            const response = await getAllSessionsAPI(
              selectedEndpoint,
              'agent',
              agent.id,
              agent.db_id,
              authToken
            )
            if (response.data && Array.isArray(response.data)) {
              allSessionsData.push(
                ...response.data.map((s: SessionEntry) => ({
                  ...s,
                  agent_id: agent.id
                }))
              )
            }
          }
        }
      }

      if (filterType === 'team') {
        for (const team of teams) {
          if (team.id && team.db_id) {
            const response = await getAllSessionsAPI(
              selectedEndpoint,
              'team',
              team.id,
              team.db_id,
              authToken
            )
            if (response.data && Array.isArray(response.data)) {
              allSessionsData.push(
                ...response.data.map((s: SessionEntry) => ({
                  ...s,
                  team_id: team.id
                }))
              )
            }
          }
        }
      }

      setAllSessions(allSessionsData)
    } catch (error) {
      console.error('Error fetching sessions:', error)
      setAllSessions([])
    } finally {
      setSessionsPageLoading(false)
    }
  }, [
    selectedEndpoint,
    authToken,
    agents,
    teams,
    filterType,
    setSessionsPageLoading
  ])

  React.useEffect(() => {
    fetchAllSessions()
  }, [fetchAllSessions])

  // Normalize any timestamp to ms epoch
  const toMs = (ts: unknown): number => {
    if (!ts) return 0
    if (typeof ts === 'string') return new Date(ts).getTime() || 0
    if (typeof ts === 'number') return ts < 1e12 ? ts * 1000 : ts
    return 0
  }

  // Sort sessions
  const sortedSessions = React.useMemo(() => {
    const sessions = [...allSessions]
    const getDate = (s: SessionEntry) =>
      toMs(s.updated_at) || toMs(s.created_at)

    switch (sortBy) {
      case 'date_desc':
        return sessions.sort((a, b) => getDate(b) - getDate(a))
      case 'date_asc':
        return sessions.sort((a, b) => getDate(a) - getDate(b))
      case 'name_asc':
        return sessions.sort((a, b) =>
          (a.session_name || '').localeCompare(b.session_name || '')
        )
      case 'name_desc':
        return sessions.sort((a, b) =>
          (b.session_name || '').localeCompare(a.session_name || '')
        )
      default:
        return sessions
    }
  }, [allSessions, sortBy])

  // Paginate
  const totalItems = sortedSessions.length
  const totalPages = Math.ceil(totalItems / ITEMS_PER_PAGE)
  const paginatedSessions = sortedSessions.slice(
    (currentPage - 1) * ITEMS_PER_PAGE,
    currentPage * ITEMS_PER_PAGE
  )

  // Reset to page 1 when filter or sort changes
  const filterTypeRef = React.useRef(filterType)
  const sortByRef = React.useRef(sortBy)
  React.useEffect(() => {
    if (filterTypeRef.current !== filterType || sortByRef.current !== sortBy) {
      filterTypeRef.current = filterType
      sortByRef.current = sortBy
      setCurrentPage(1)
    }
  }, [filterType, sortBy, setCurrentPage])

  const handleDeleteComplete = () => {
    fetchAllSessions()
  }

  return (
    <div style={{ display: 'flex', height: '100%' }}>
      {/* Main content */}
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
            borderBottom: '1px solid var(--cds-border-subtle-01)'
          }}
        >
          <h1 className="cds--heading-04" style={{ margin: 0 }}>
            Sessions
          </h1>
          <Button
            kind="ghost"
            size="sm"
            renderIcon={Renew}
            iconDescription="Refresh"
            onClick={fetchAllSessions}
            disabled={sessionsPageLoading}
          >
            Refresh
          </Button>
        </div>

        {/* Scrollable content area */}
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
          <SessionsFilterBar />

          <SessionsTable
            sessions={paginatedSessions}
            loading={sessionsPageLoading || isEndpointLoading}
            totalCount={totalItems}
            onDeleteComplete={handleDeleteComplete}
          />

          {totalPages > 1 && (
            <Pagination
              totalItems={totalItems}
              pageSize={ITEMS_PER_PAGE}
              page={currentPage}
              pageSizes={[25]}
              onChange={({ page }) => setCurrentPage(page)}
              style={{ marginTop: '1rem' }}
            />
          )}
        </div>
      </div>

      {/* Detail panel */}
      <SessionDetailPanel
        sessions={allSessions}
        onDeleteComplete={handleDeleteComplete}
      />
    </div>
  )
}
