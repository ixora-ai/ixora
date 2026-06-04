'use client'

import { useEffect, useRef, useState } from 'react'
import { useQueryState } from 'nuqs'

import { useStore } from '@/store'
import useChatActions from '@/hooks/useChatActions'
import { useDashboardSessions } from '@/hooks/useDashboardSessions'
import { DASHBOARD_TEAM_ID } from '@/api/dashboard'
import DashboardChat from '@/components/dashboard/DashboardChat'
import DashboardPanel from '@/components/dashboard/DashboardPanel'
import DashboardSessionsSidebar from '@/components/dashboard/DashboardSessionsSidebar'

/**
 * The /dashboard route: chat (left) + agent-authored dashboard (right).
 *
 * Chat reuses the shared message store + `useAIChatStreamHandler`, which routes
 * a run to whatever `mode`/`team` is set. We pin those to the `ibmi-dashboard`
 * team here. After a run finishes (isStreaming true → false) we bump
 * `refreshSignal` so DashboardPanel re-fetches `GET /sessions/{id}` and picks
 * up the freshly written `session_state.dashboard`.
 */
export default function DashboardPageClient() {
  const hasEnvToken = !!process.env.NEXT_PUBLIC_OS_SECURITY_KEY
  const envToken = process.env.NEXT_PUBLIC_OS_SECURITY_KEY || ''

  const hydrated = useStore((s) => s.hydrated)
  const selectedEndpoint = useStore((s) => s.selectedEndpoint)
  const authToken = useStore((s) => s.authToken)
  const setAuthToken = useStore((s) => s.setAuthToken)
  const setMode = useStore((s) => s.setMode)
  const isStreaming = useStore((s) => s.isStreaming)
  const isEndpointActive = useStore((s) => s.isEndpointActive)
  const { initialize, clearChat } = useChatActions()

  const [sessionId] = useQueryState('session')
  const [teamId, setTeamId] = useQueryState('team')
  const [, setAgentId] = useQueryState('agent')

  const [refreshSignal, setRefreshSignal] = useState(0)
  const wasStreaming = useRef(false)

  // Fetch & track sessions for the pinned team. Loads chat history from the
  // team's curated `chat_history` (not the raw `/runs` log) so abandoned/
  // sub-agent turns don't leak into the panel.
  useDashboardSessions()

  // Keep the chat pinned to the dashboard team. `initialize()` re-selects the
  // first team and overwrites the `team` query param, so re-assert whenever it
  // drifts away from DASHBOARD_TEAM_ID.
  useEffect(() => {
    setMode('team')
    if (teamId !== DASHBOARD_TEAM_ID) {
      setTeamId(DASHBOARD_TEAM_ID)
      setAgentId(null)
    }
  }, [teamId, setMode, setTeamId, setAgentId])

  // Initialize endpoint / connectivity (also fetches teams so the team exists).
  useEffect(() => {
    if (hydrated) initialize()
  }, [hydrated, selectedEndpoint, initialize])

  // Adopt the env auth token if one is provided and none is set.
  useEffect(() => {
    if (hasEnvToken && envToken && !authToken) setAuthToken(envToken)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hasEnvToken, envToken])

  // Start with a clean conversation when first landing on the page.
  useEffect(() => {
    if (!sessionId) clearChat()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // When a run completes, re-fetch the session dashboard.
  useEffect(() => {
    if (wasStreaming.current && !isStreaming) {
      setRefreshSignal((n) => n + 1)
    }
    wasStreaming.current = isStreaming
  }, [isStreaming])

  return (
    <div
      style={{
        position: 'fixed',
        top: '48px',
        left: '48px',
        right: 0,
        bottom: 0,
        display: 'flex',
        overflow: 'hidden'
      }}
    >
      <DashboardSessionsSidebar />
      <div
        style={{
          width: '36%',
          minWidth: 320,
          maxWidth: 560,
          borderRight: '1px solid var(--cds-border-subtle)',
          display: 'flex',
          flexDirection: 'column',
          overflow: 'hidden'
        }}
      >
        <DashboardChat disabled={!isEndpointActive} />
      </div>
      <div style={{ flex: 1, overflow: 'hidden' }}>
        <DashboardPanel sessionId={sessionId} refreshSignal={refreshSignal} />
      </div>
    </div>
  )
}
