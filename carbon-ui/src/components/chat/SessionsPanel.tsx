'use client'

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useQueryState } from 'nuqs'
import { useStore } from '@/store'
import useSessionLoader from '@/hooks/useSessionLoader'
import SessionItem from './SessionItem'
import { Button } from '@carbon/react'
import { Close, Time, Renew } from '@carbon/icons-react'

/**
 * SessionBlankState
 *
 * Empty state shown in the sessions panel when no sessions have been created
 * or when the endpoint is not connected.
 */
function SessionBlankState() {
  return (
    <div
      style={{
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        justifyContent: 'center',
        height: '100%',
        textAlign: 'center',
        gap: '1rem',
        padding: '2rem 1rem',
        color: 'var(--cds-text-secondary, #525252)'
      }}
    >
      <Time size={48} style={{ opacity: 0.3 }} />
      <div>
        <p style={{ fontSize: '0.875rem', margin: 0, fontWeight: 500 }}>
          No sessions yet
        </p>
        <p
          style={{
            fontSize: '0.75rem',
            margin: '0.5rem 0 0 0',
            opacity: 0.7,
            lineHeight: '1.4'
          }}
        >
          Start a conversation to create your first session
        </p>
      </div>
    </div>
  )
}

/**
 * SessionsPanel
 *
 * Right-side 320px flex-sibling panel listing all chat sessions for the
 * currently selected agent or team. Visibility controlled by
 * `chatSessionsPanelOpen` in the Zustand store.
 *
 * Features:
 * - Skeleton loading rows while sessions are being fetched
 * - Refresh button to re-fetch sessions via `useSessionLoader.getSessions()`
 * - `SessionItem` rows — clicking loads the session into the chat view
 * - `SessionBlankState` when no sessions exist or endpoint is disconnected
 *
 * URL query state (`nuqs`): reads `?agent`, `?team`, `?db_id`, `?session` to
 * pass the correct context to the session loader.
 *
 * Returns `null` when `chatSessionsPanelOpen` is `false`.
 */
export function SessionsPanel() {
  const chatSessionsPanelOpen = useStore((s) => s.chatSessionsPanelOpen)
  const setChatSessionsPanelOpen = useStore((s) => s.setChatSessionsPanelOpen)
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

  const [selectedSessionId, setSelectedSessionId] = useState<string | null>(null)

  useEffect(() => {
    if (sessionId) setSelectedSessionId(sessionId)
  }, [sessionId])

  const handleRefresh = () => {
    if (!(agentId || teamId || dbId)) return
    getSessions({ entityType: mode, agentId, teamId, dbId })
  }

  const handleSessionClick = useCallback(
    (id: string) => () => setSelectedSessionId(id),
    []
  )

  if (!chatSessionsPanelOpen) return null

  const loading = isSessionsLoading || isEndpointLoading

  return (
    <div
      style={{
        width: '320px',
        flexShrink: 0,
        display: 'flex',
        flexDirection: 'column',
        height: '100%',
        borderLeft: '1px solid var(--cds-border-subtle-01, #e0e0e0)',
        background: 'var(--cds-layer-01, #f4f4f4)'
      }}
    >
      {/* Header */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          padding: '1rem',
          borderBottom: '1px solid var(--cds-border-subtle-01, #e0e0e0)'
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
          <Time size={20} />
          <span
            style={{
              fontSize: '0.875rem',
              fontWeight: 500,
              textTransform: 'uppercase'
            }}
          >
            Sessions
          </span>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: '0.25rem' }}>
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
            renderIcon={Close}
            iconDescription="Close sessions panel"
            hasIconOnly
            size="sm"
            onClick={() => setChatSessionsPanelOpen(false)}
          />
        </div>
      </div>

      {/* Content */}
      <div
        style={{
          flex: 1,
          overflowY: 'auto',
          padding: '0.75rem'
        }}
      >
        {loading ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
            {[1, 2, 3, 4, 5].map((i) => (
              <div
                key={i}
                style={{
                  height: '2.75rem',
                  borderRadius: '4px',
                  background: 'var(--cds-skeleton-element, #e0e0e0)',
                  animation: 'pulse 1.5s infinite'
                }}
              />
            ))}
          </div>
        ) : !isEndpointActive ||
          (!isSessionsLoading && (!sessionsData || sessionsData.length === 0)) ? (
          <SessionBlankState />
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
            {sessionsData?.map((entry, idx) => (
              <SessionItem
                key={`${entry?.session_id}-${idx}`}
                currentSessionId={selectedSessionId}
                isSelected={selectedSessionId === entry?.session_id}
                onSessionClick={handleSessionClick(entry?.session_id)}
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
