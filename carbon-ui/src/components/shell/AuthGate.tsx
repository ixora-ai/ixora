'use client'

import { useEffect } from 'react'
import { useRouter } from 'next/navigation'
import { Loading } from '@carbon/react'
import { useStore } from '@/store'
import { useAuthSession } from '@/hooks/useAuthSession'

/**
 * AuthGate
 *
 * Runs the sign-in refresher for the active endpoint and renders the page
 * only once its bearer is resolved, so no page fetches without one. An
 * endpoint that requires sign-in and has no credential goes to `/login`.
 */
export default function AuthGate({ children }: { children: React.ReactNode }) {
  useAuthSession()
  const status = useStore((s) => s.authStatus)
  const router = useRouter()

  useEffect(() => {
    if (status === 'signed_out') router.replace('/login')
  }, [status, router])

  if (status !== 'ready') {
    return (
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          height: 'calc(100vh - 48px)'
        }}
      >
        <Loading withOverlay={false} description="Signing in" />
      </div>
    )
  }
  return <>{children}</>
}
