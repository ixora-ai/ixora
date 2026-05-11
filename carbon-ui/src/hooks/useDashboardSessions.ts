'use client'

import { useEffect } from 'react'
import { useQueryState } from 'nuqs'

import { useStore } from '@/store'
import useSessionLoader from '@/hooks/useSessionLoader'
import { fetchSessionChatHistory } from '@/api/dashboard'
import { constructEndpointUrl } from '@/lib/constructEndpointUrl'

/**
 * Sessions wiring for the /dashboard route. Mirrors `useChatSessions` in two
 * effects:
 *   1. Fetch the sidebar's session list when team/endpoint changes.
 *   2. When the URL's `?session=<id>` changes, hydrate the chat panel.
 *
 * The second effect is the only meaningful difference: `useChatSessions` builds
 * messages from `/sessions/{id}/runs` (the raw run log — includes sub-agent
 * runs and abandoned/incomplete prompts), which leaks unrelated "Thinking…"
 * bubbles into the panel for any session that had a failed or cancelled run.
 * We instead read the team's curated `chat_history` from
 * `/sessions/{id}?type=team`, which collapses sub-runs and omits empty
 * intermediate turns.
 */
export function useDashboardSessions() {
  const [teamId] = useQueryState('team')
  const [dbId] = useQueryState('db_id')
  const [sessionId] = useQueryState('session')

  const selectedEndpoint = useStore((s) => s.selectedEndpoint)
  const authToken = useStore((s) => s.authToken)
  const hydrated = useStore((s) => s.hydrated)
  const isEndpointLoading = useStore((s) => s.isEndpointLoading)
  const mode = useStore((s) => s.mode)
  const setSessionsData = useStore((s) => s.setSessionsData)
  const setMessages = useStore((s) => s.setMessages)

  const { getSessions } = useSessionLoader()

  // 1. Sessions list — fires when the pinned team/db/endpoint changes.
  useEffect(() => {
    if (!selectedEndpoint || isEndpointLoading) return
    if (!(teamId || dbId)) {
      setSessionsData([])
      return
    }
    setSessionsData([])
    getSessions({ entityType: mode, teamId, dbId })
  }, [
    selectedEndpoint,
    teamId,
    dbId,
    mode,
    isEndpointLoading,
    getSessions,
    setSessionsData
  ])

  // 2. Hydrate the chat panel from `chat_history` when ?session=<id> changes.
  //    Also fetches /runs to merge tool results onto chat_history's tool_calls
  //    by id — gives MessageList the same tool-call display as /chat.
  useEffect(() => {
    if (!hydrated || !sessionId || !selectedEndpoint) return
    let cancelled = false
    fetchSessionChatHistory(
      constructEndpointUrl(selectedEndpoint),
      sessionId,
      authToken,
      dbId ?? undefined
    )
      .then((msgs) => {
        if (!cancelled) setMessages(msgs)
      })
      .catch(() => {
        /* leave existing messages in place */
      })
    return () => {
      cancelled = true
    }
  }, [hydrated, sessionId, selectedEndpoint, authToken, dbId, setMessages])
}
