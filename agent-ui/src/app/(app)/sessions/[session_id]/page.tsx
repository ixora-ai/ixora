'use client'

import { use, useEffect } from 'react'
import { useStore } from '@/store'
import SessionsPage from '@/components/pages/SessionsPage'

export default function SessionDetailRoute({
  params
}: {
  params: Promise<{ session_id: string }>
}) {
  const { session_id } = use(params)
  const setActiveSessionId = useStore((state) => state.setActiveSessionId)
  const setSessionDetailOpen = useStore((state) => state.setSessionDetailOpen)

  useEffect(() => {
    setActiveSessionId(session_id)
    setSessionDetailOpen(true)
  }, [session_id, setActiveSessionId, setSessionDetailOpen])

  return <SessionsPage />
}
