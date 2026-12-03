import {
  AuthAPIError,
  getAuthModeAPI,
  getMeAPI,
  resolveBearer
} from '@/api/auth'
import {
  REFRESH_LEAD_MS,
  RETRY_MS,
  isSignInKey,
  refreshDelay
} from '@/lib/auth'
import type { AuthMe, AuthMode, AuthStatus } from '@/types/auth'

export interface AuthSessionHandlers {
  onMode: (mode: AuthMode) => void
  onToken: (token: string, expiresAt: number | null) => void
  onMe: (me: AuthMe | null) => void
  onStatus: (status: AuthStatus) => void
  /** The exchange answered 401: the stored credential is no longer valid. */
  onSignInExpired: () => void
}

export interface AuthSession {
  /** Exchange now if the token is already inside the refresh lead (a tab that slept). */
  refreshIfDue: () => void
  /**
   * Exchange the sign-in key now (a request was refused with 401) and resolve
   * to the new bearer; null when the credential is not a sign-in key or the
   * exchange failed. Concurrent calls share one exchange.
   */
  refreshNow: () => Promise<string | null>
  stop: () => void
}

/**
 * The refresher for one endpoint and its stored credential.
 *
 * On start it reads `GET /info`: `none` needs no bearer, any other mode needs
 * the credential. The credential is resolved by the credential rule, and a
 * sign-in key is exchanged again REFRESH_LEAD_MS before each JWT expires.
 * An unreachable endpoint or a failed exchange other than 401 is retried
 * after RETRY_MS.
 */
export function startAuthSession(
  base: string,
  credential: string | null,
  handlers: AuthSessionHandlers
): AuthSession {
  let stopped = false
  let timer: ReturnType<typeof setTimeout> | undefined
  let expiresAt: number | null = null
  let pending: Promise<string | null> | null = null

  const later = (step: () => Promise<unknown>, ms: number) => {
    clearTimeout(timer)
    timer = setTimeout(() => void step(), ms)
  }

  async function exchange(key: string): Promise<string | null> {
    try {
      const bearer = await resolveBearer(base, key)
      if (stopped) return null
      expiresAt = bearer.expiresAt
      handlers.onToken(bearer.token, bearer.expiresAt)
      const me = await getMeAPI(base, bearer.token)
      if (stopped) return null
      handlers.onMe(me)
      handlers.onStatus('ready')
      const delay = refreshDelay(bearer.expiresAt)
      if (delay !== null) later(() => exchange(key), delay)
      return bearer.token
    } catch (error) {
      if (stopped) return null
      if (error instanceof AuthAPIError && error.status === 401) {
        handlers.onSignInExpired()
        return null
      }
      handlers.onStatus('ready')
      later(() => exchange(key), RETRY_MS)
      return null
    }
  }

  async function start(): Promise<void> {
    let mode: AuthMode
    try {
      mode = await getAuthModeAPI(base)
    } catch {
      if (stopped) return
      // Unreachable: the pages show the endpoint as disconnected meanwhile.
      handlers.onStatus('ready')
      later(start, RETRY_MS)
      return
    }
    if (stopped) return
    handlers.onMode(mode)
    if (mode === 'none') {
      handlers.onToken('', null)
      const me = await getMeAPI(base, '')
      if (stopped) return
      handlers.onMe(me)
      handlers.onStatus('ready')
    } else if (!credential) {
      handlers.onToken('', null)
      handlers.onMe(null)
      handlers.onStatus('signed_out')
    } else {
      await exchange(credential)
    }
  }

  void start()

  return {
    refreshIfDue: () => {
      if (
        !stopped &&
        credential &&
        expiresAt !== null &&
        Date.now() >= expiresAt - REFRESH_LEAD_MS
      ) {
        clearTimeout(timer)
        void exchange(credential)
      }
    },
    refreshNow: () => {
      if (stopped || !credential || !isSignInKey(credential)) {
        return Promise.resolve(null)
      }
      if (!pending) {
        clearTimeout(timer)
        pending = exchange(credential).finally(() => {
          pending = null
        })
      }
      return pending
    },
    stop: () => {
      stopped = true
      clearTimeout(timer)
    }
  }
}
