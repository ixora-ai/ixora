'use client'

import { useCallback, useEffect, useState } from 'react'
import { useQueryState } from 'nuqs'
import { Button } from '@carbon/react'
import {
  Add,
  Renew,
  Time,
  SidePanelOpen,
  SidePanelClose
} from '@carbon/icons-react'

import { useStore } from '@/store'
import useChatActions from '@/hooks/useChatActions'
import useSessionLoader from '@/hooks/useSessionLoader'
import SessionItem from '@/components/chat/SessionItem'

const COLLAPSED_KEY = 'ixora.dashboard.sessions.collapsed'

/**
 * Persistent sessions sidebar for the /dashboard route.
 *
 * Lists past `ibmi-dashboard` team sessions (filtered by `useChatSessions`,
 * which keys on the pinned `team` URL param). Clicking a row sets
 * `?session=<id>`; `useChatSessions` then loads the run history and
 * `DashboardPanel` re-fetches the session to render its saved
 * `session_state.dashboard`.
 */
export default function DashboardSessionsSidebar() {
  const sessionsData = useStore((s) => s.sessionsData)
  const isSessionsLoading = useStore((s) => s.isSessionsLoading)
  const isEndpointActive = useStore((s) => s.isEndpointActive)
  const isEndpointLoading = useStore((s) => s.isEndpointLoading)
  const mode = useStore((s) => s.mode)

  const [agentId] = useQueryState('agent')
  const [teamId] = useQueryState('team')
  const [dbId] = useQueryState('db_id')
  const [sessionId] = useQueryState('session')

  const { getSessions } = useSessionLoader()
  const { clearChat } = useChatActions()

  const handleRefresh = useCallback(() => {
    if (!(agentId || teamId || dbId)) return
    getSessions({ entityType: mode, agentId, teamId, dbId })
  }, [agentId, teamId, dbId, mode, getSessions])

  const handleNew = useCallback(() => {
    clearChat()
  }, [clearChat])

  // Collapsed/expanded state — persisted to localStorage so the choice sticks
  // across reloads. Defaults to expanded.
  const [collapsed, setCollapsed] = useState(false)
  useEffect(() => {
    try {
      const v = window.localStorage.getItem(COLLAPSED_KEY)
      if (v === '1') setCollapsed(true)
    } catch {
      /* localStorage unavailable */
    }
  }, [])
  const toggleCollapsed = useCallback(() => {
    setCollapsed((prev) => {
      const next = !prev
      try {
        window.localStorage.setItem(COLLAPSED_KEY, next ? '1' : '0')
      } catch {
        /* ignore */
      }
      return next
    })
  }, [])

  const loading = isSessionsLoading || isEndpointLoading
  const empty =
    !isEndpointActive ||
    (!isSessionsLoading && (!sessionsData || sessionsData.length === 0))

  if (collapsed) {
    return (
      <div
        style={{
          width: 44,
          flexShrink: 0,
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          height: '100%',
          borderRight: '1px solid var(--cds-border-subtle-01, #e0e0e0)',
          background: 'var(--cds-layer-01)',
          padding: '0.5rem 0',
          gap: '0.25rem'
        }}
      >
        <Button
          kind="ghost"
          renderIcon={SidePanelOpen}
          iconDescription="Expand sessions"
          hasIconOnly
          size="sm"
          onClick={toggleCollapsed}
        />
        <Button
          kind="ghost"
          renderIcon={Add}
          iconDescription="New dashboard"
          hasIconOnly
          size="sm"
          onClick={handleNew}
        />
        <div
          style={{
            margin: '0.25rem 0',
            height: 1,
            width: 24,
            background: 'var(--cds-border-subtle-01, #e0e0e0)'
          }}
        />
        <Time size={16} style={{ color: 'var(--cds-icon-secondary)' }} />
      </div>
    )
  }

  return (
    <div
      style={{
        width: 280,
        flexShrink: 0,
        display: 'flex',
        flexDirection: 'column',
        height: '100%',
        borderRight: '1px solid var(--cds-border-subtle-01, #e0e0e0)',
        background: 'var(--cds-layer-01)'
      }}
    >
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          padding: '0.75rem 1rem',
          borderBottom: '1px solid var(--cds-border-subtle-01, #e0e0e0)'
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
          <Time size={16} />
          <span
            style={{
              fontSize: '0.75rem',
              fontWeight: 600,
              textTransform: 'uppercase',
              letterSpacing: '0.04em'
            }}
          >
            Dashboards
          </span>
        </div>
        <div style={{ display: 'flex', gap: '0.125rem' }}>
          <Button
            kind="ghost"
            renderIcon={Renew}
            iconDescription="Refresh sessions"
            hasIconOnly
            size="sm"
            onClick={handleRefresh}
          />
          <Button
            kind="ghost"
            renderIcon={SidePanelClose}
            iconDescription="Collapse sessions"
            hasIconOnly
            size="sm"
            onClick={toggleCollapsed}
          />
        </div>
      </div>

      <div style={{ padding: '0.5rem 0.75rem' }}>
        <Button
          kind="tertiary"
          renderIcon={Add}
          size="sm"
          onClick={handleNew}
          style={{ width: '100%', maxWidth: 'unset' }}
        >
          New dashboard
        </Button>
      </div>

      <div
        style={{
          flex: 1,
          overflowY: 'auto',
          padding: '0.5rem 0.75rem 1rem'
        }}
      >
        {loading ? (
          <div
            style={{
              display: 'flex',
              flexDirection: 'column',
              gap: '0.25rem'
            }}
          >
            {[1, 2, 3, 4, 5].map((i) => (
              <div
                key={i}
                style={{
                  height: '2.5rem',
                  borderRadius: 4,
                  background: 'var(--cds-skeleton-element, #e0e0e0)',
                  animation: 'pulse 1.5s infinite'
                }}
              />
            ))}
          </div>
        ) : empty ? (
          <div
            style={{
              padding: '1.5rem 0.5rem',
              textAlign: 'center',
              color: 'var(--cds-text-secondary)',
              fontSize: '0.8125rem',
              lineHeight: 1.4
            }}
          >
            No saved dashboards yet. Ask a question to build one — it'll
            show up here.
          </div>
        ) : (
          <div
            style={{
              display: 'flex',
              flexDirection: 'column',
              gap: '0.125rem'
            }}
          >
            {sessionsData?.map((entry, idx) => (
              <SessionItem
                key={`${entry?.session_id}-${idx}`}
                currentSessionId={sessionId}
                isSelected={sessionId === entry?.session_id}
                onSessionClick={() => {
                  /* SessionItem itself calls setSessionId(...) */
                }}
                session_name={entry?.session_name ?? '-'}
                session_id={entry?.session_id}
                created_at={entry?.created_at}
              />
            ))}
          </div>
        )}
      </div>
    </div>
  )
}
