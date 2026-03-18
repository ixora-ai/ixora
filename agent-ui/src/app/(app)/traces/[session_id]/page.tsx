'use client'

import { use, useEffect } from 'react'
import { useStore } from '@/store'
import TracesPage from '@/components/pages/TracesPage'

export default function TraceDetailRoute({
  params
}: {
  params: Promise<{ session_id: string }>
}) {
  const { session_id } = use(params)
  const setTracesActiveSessionId = useStore(
    (state) => state.setTracesActiveSessionId
  )
  const setTracesView = useStore((state) => state.setTracesView)

  useEffect(() => {
    setTracesActiveSessionId(session_id)
    setTracesView('detail')
  }, [session_id, setTracesActiveSessionId, setTracesView])

  return <TracesPage />
}
