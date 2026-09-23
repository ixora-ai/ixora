import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import {
  AuthAPIError,
  getAuthModeAPI,
  getMeAPI,
  resolveBearer
} from '@/api/auth'
import type { AuthMe } from '@/types/auth'
import { REFRESH_LEAD_MS, RETRY_MS } from './auth'
import { startAuthSession, type AuthSession } from './authSession'

vi.mock('@/api/auth', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/auth')>()),
  getAuthModeAPI: vi.fn(),
  getMeAPI: vi.fn(),
  resolveBearer: vi.fn()
}))

const BASE = 'http://api.test'
const ME: AuthMe = {
  user_id: 'admin',
  name: 'admin',
  kind: 'user',
  role: 'admin',
  scopes: ['agent_os:admin'],
  service_account: null,
  sign_in_key: null,
  default_connection: null
}

const mode = vi.mocked(getAuthModeAPI)
const me = vi.mocked(getMeAPI)
const bearer = vi.mocked(resolveBearer)

function handlers() {
  return {
    onMode: vi.fn(),
    onToken: vi.fn(),
    onMe: vi.fn(),
    onStatus: vi.fn(),
    onSignInExpired: vi.fn()
  }
}

const flush = () => vi.advanceTimersByTimeAsync(0)

let session: AuthSession | undefined

beforeEach(() => {
  vi.useFakeTimers()
  vi.setSystemTime(0)
  me.mockResolvedValue(ME)
})

afterEach(() => {
  session?.stop()
  session = undefined
  vi.useRealTimers()
})

describe('startAuthSession', () => {
  it('sends no bearer when the endpoint runs without auth', async () => {
    mode.mockResolvedValue('none')
    const h = handlers()

    session = startAuthSession(BASE, 'ixp_key', h)
    await flush()

    expect(h.onMode).toHaveBeenCalledWith('none')
    expect(h.onToken).toHaveBeenCalledWith('', null)
    expect(me).toHaveBeenCalledWith(BASE, '')
    expect(h.onMe).toHaveBeenCalledWith(ME)
    expect(h.onStatus).toHaveBeenLastCalledWith('ready')
    expect(bearer).not.toHaveBeenCalled()
  })

  it('is signed out when sign-in is required and no credential is stored', async () => {
    mode.mockResolvedValue('jwt')
    const h = handlers()

    session = startAuthSession(BASE, null, h)
    await flush()

    expect(h.onStatus).toHaveBeenLastCalledWith('signed_out')
    expect(bearer).not.toHaveBeenCalled()
  })

  it('exchanges on start and again REFRESH_LEAD_MS before the JWT expires', async () => {
    mode.mockResolvedValue('jwt')
    bearer
      .mockResolvedValueOnce({ token: 'jwt-1', expiresAt: 900_000 })
      .mockResolvedValueOnce({ token: 'jwt-2', expiresAt: 1_740_000 })
    const h = handlers()

    session = startAuthSession(BASE, 'ixp_key', h)
    await flush()

    expect(bearer).toHaveBeenCalledWith(BASE, 'ixp_key')
    expect(h.onToken).toHaveBeenLastCalledWith('jwt-1', 900_000)
    expect(me).toHaveBeenCalledWith(BASE, 'jwt-1')
    expect(h.onStatus).toHaveBeenLastCalledWith('ready')

    await vi.advanceTimersByTimeAsync(900_000 - REFRESH_LEAD_MS - 1)
    expect(bearer).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(1)
    expect(bearer).toHaveBeenCalledTimes(2)
    expect(h.onToken).toHaveBeenLastCalledWith('jwt-2', 1_740_000)
  })

  it('never refreshes a bearer without an expiry', async () => {
    mode.mockResolvedValue('jwt')
    bearer.mockResolvedValue({ token: 'agno_pat_abc', expiresAt: null })
    const h = handlers()

    session = startAuthSession(BASE, 'agno_pat_abc', h)
    await flush()
    await vi.advanceTimersByTimeAsync(24 * 3600_000)

    expect(h.onToken).toHaveBeenCalledWith('agno_pat_abc', null)
    expect(bearer).toHaveBeenCalledTimes(1)
  })

  it('reports an exchange answered with 401 and stops', async () => {
    mode.mockResolvedValue('jwt')
    bearer.mockRejectedValue(
      new AuthAPIError(401, 'Invalid credentials', 'invalid_credentials', {})
    )
    const h = handlers()

    session = startAuthSession(BASE, 'ixp_revoked', h)
    await flush()
    await vi.advanceTimersByTimeAsync(RETRY_MS)

    expect(h.onSignInExpired).toHaveBeenCalledTimes(1)
    expect(h.onStatus).not.toHaveBeenCalledWith('ready')
    expect(bearer).toHaveBeenCalledTimes(1)
  })

  it('retries a failed exchange that is not a 401', async () => {
    mode.mockResolvedValue('jwt')
    bearer
      .mockRejectedValueOnce(new AuthAPIError(503, 'Unavailable', 'auth_unavailable', {}))
      .mockResolvedValueOnce({ token: 'jwt', expiresAt: 900_000 })
    const h = handlers()

    session = startAuthSession(BASE, 'ixp_key', h)
    await flush()
    expect(h.onToken).not.toHaveBeenCalled()
    expect(h.onSignInExpired).not.toHaveBeenCalled()

    await vi.advanceTimersByTimeAsync(RETRY_MS)
    expect(h.onToken).toHaveBeenCalledWith('jwt', 900_000)
  })

  it('shows an unreachable endpoint as ready and retries', async () => {
    mode.mockRejectedValueOnce(new TypeError('fetch failed')).mockResolvedValueOnce('none')
    const h = handlers()

    session = startAuthSession(BASE, null, h)
    await flush()
    expect(h.onStatus).toHaveBeenLastCalledWith('ready')
    expect(h.onMode).not.toHaveBeenCalled()

    await vi.advanceTimersByTimeAsync(RETRY_MS)
    expect(h.onMode).toHaveBeenCalledWith('none')
  })

  it('refreshes a slept tab only once inside the refresh lead', async () => {
    mode.mockResolvedValue('jwt')
    bearer
      .mockResolvedValueOnce({ token: 'jwt-1', expiresAt: 900_000 })
      .mockResolvedValueOnce({ token: 'jwt-2', expiresAt: 1_740_000 })

    session = startAuthSession(BASE, 'ixp_key', handlers())
    await flush()

    vi.setSystemTime(900_000 - REFRESH_LEAD_MS - 1)
    session.refreshIfDue()
    await flush()
    expect(bearer).toHaveBeenCalledTimes(1)

    vi.setSystemTime(900_000 - REFRESH_LEAD_MS)
    session.refreshIfDue()
    await flush()
    expect(bearer).toHaveBeenCalledTimes(2)
  })

  it('re-exchanges at once on refreshNow and shares one exchange', async () => {
    mode.mockResolvedValue('jwt')
    bearer
      .mockResolvedValueOnce({ token: 'jwt-1', expiresAt: 900_000 })
      .mockResolvedValueOnce({ token: 'jwt-2', expiresAt: 900_000 })
    const h = handlers()

    session = startAuthSession(BASE, 'ixp_key', h)
    await flush()
    const first = session.refreshNow()
    const second = session.refreshNow()

    await expect(first).resolves.toBe('jwt-2')
    await expect(second).resolves.toBe('jwt-2')
    expect(bearer).toHaveBeenCalledTimes(2)
    expect(h.onToken).toHaveBeenLastCalledWith('jwt-2', 900_000)
  })

  it('signs out when the re-exchange answers 401', async () => {
    mode.mockResolvedValue('jwt')
    bearer
      .mockResolvedValueOnce({ token: 'jwt-1', expiresAt: 900_000 })
      .mockRejectedValueOnce(
        new AuthAPIError(401, 'Invalid credentials', 'invalid_credentials', {})
      )
    const h = handlers()

    session = startAuthSession(BASE, 'ixp_revoked', h)
    await flush()

    await expect(session.refreshNow()).resolves.toBeNull()
    expect(h.onSignInExpired).toHaveBeenCalledTimes(1)
  })

  it('never re-exchanges a bearer that is not a sign-in key', async () => {
    mode.mockResolvedValue('jwt')
    bearer.mockResolvedValue({ token: 'agno_pat_abc', expiresAt: null })

    session = startAuthSession(BASE, 'agno_pat_abc', handlers())
    await flush()

    await expect(session.refreshNow()).resolves.toBeNull()
    expect(bearer).toHaveBeenCalledTimes(1)
  })

  it('does nothing after stop', async () => {
    mode.mockResolvedValue('jwt')
    bearer.mockResolvedValue({ token: 'jwt', expiresAt: 900_000 })
    const h = handlers()

    session = startAuthSession(BASE, 'ixp_key', h)
    session.stop()
    await flush()
    await vi.advanceTimersByTimeAsync(900_000)

    expect(h.onMode).not.toHaveBeenCalled()
    expect(h.onToken).not.toHaveBeenCalled()
    expect(bearer).not.toHaveBeenCalled()
  })
})
