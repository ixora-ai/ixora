import { useEffect } from 'react'
import { toast } from 'sonner'

import { setBearerRefresh } from '@/api/authFetch'
import { useStore } from '@/store'
import { startAuthSession } from '@/lib/authSession'
import { constructEndpointUrl } from '@/lib/constructEndpointUrl'

/**
 * Keep the active endpoint's bearer (`authToken`) resolved from its stored
 * credential: on load, on an endpoint or credential change, before each JWT
 * expires, when a tab that slept past the refresh point becomes visible, and
 * when an API call is refused with 401 (`authFetch`). A sign-in key the server
 * refuses (401) is cleared, which signs the endpoint out.
 */
export function useAuthSession() {
  const hydrated = useStore((s) => s.hydrated)
  const endpointId = useStore((s) => s.activeEndpointId)
  const endpoint = useStore((s) => s.selectedEndpoint)
  const credential = useStore(
    (s) =>
      s.savedEndpoints.find((e) => e.id === s.activeEndpointId)?.credential ||
      null
  )

  useEffect(() => {
    if (!hydrated) return
    const store = useStore.getState()
    store.setAuthToken('', null)
    store.setAuthMe(null)
    store.setAuthStatus('pending')

    const session = startAuthSession(constructEndpointUrl(endpoint), credential, {
      onMode: store.setAuthMode,
      onToken: store.setAuthToken,
      onMe: store.setAuthMe,
      onStatus: store.setAuthStatus,
      onSignInExpired: () => {
        toast.error('Your sign-in is no longer valid. Sign in again.')
        if (endpointId) store.setEndpointCredential(endpointId, null)
      }
    })
    setBearerRefresh(session.refreshNow)
    const onVisibilityChange = () => {
      if (document.visibilityState === 'visible') session.refreshIfDue()
    }
    document.addEventListener('visibilitychange', onVisibilityChange)
    return () => {
      setBearerRefresh(null)
      session.stop()
      document.removeEventListener('visibilitychange', onVisibilityChange)
    }
  }, [hydrated, endpointId, endpoint, credential])
}
