import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  AuthAPIError,
  getAuthModeAPI,
  getMeAPI,
  loginAPI,
  logoutAPI,
  resolveBearer
} from './auth'

const BASE = 'http://api.test'

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' }
  })

function mockFetch(...responses: Response[]) {
  const fetch = vi.fn()
  for (const response of responses) fetch.mockResolvedValueOnce(response)
  vi.stubGlobal('fetch', fetch)
  return fetch
}

afterEach(() => {
  vi.useRealTimers()
})

describe('resolveBearer (the credential rule)', () => {
  it('exchanges a sign-in key at POST /auth/token', async () => {
    vi.useFakeTimers()
    vi.setSystemTime(1_000_000)
    const fetch = mockFetch(
      json(200, {
        access_token: 'jwt',
        token_type: 'bearer',
        expires_in: 900,
        user: { name: 'admin', role: 'admin' }
      })
    )

    await expect(resolveBearer(BASE, 'ixp_key')).resolves.toEqual({
      token: 'jwt',
      expiresAt: 1_000_000 + 900_000
    })
    expect(fetch).toHaveBeenCalledWith(`${BASE}/auth/token`, {
      method: 'POST',
      headers: { Authorization: 'Bearer ixp_key' }
    })
  })

  it('sends any other credential as the bearer, unexchanged', async () => {
    const fetch = mockFetch()

    await expect(resolveBearer(BASE, 'agno_pat_abc')).resolves.toEqual({
      token: 'agno_pat_abc',
      expiresAt: null
    })
    expect(fetch).not.toHaveBeenCalled()
  })

  it('surfaces a refused exchange with its status, error id and detail', async () => {
    mockFetch(
      json(401, { detail: 'Invalid credentials', error_id: 'invalid_credentials' })
    )

    const error = await resolveBearer(BASE, 'ixp_old').catch((e: unknown) => e)
    expect(error).toBeInstanceOf(AuthAPIError)
    expect(error).toMatchObject({
      status: 401,
      errorId: 'invalid_credentials',
      message: 'Invalid credentials'
    })
  })
})

describe('loginAPI', () => {
  it('signs in as the browser client', async () => {
    const body = {
      access_token: 'jwt',
      token_type: 'bearer',
      expires_in: 900,
      sign_in_key: 'ixp_browser',
      sign_in_key_id: 'k1',
      sign_in_key_expires_at: '2026-09-30T00:00:00Z',
      user: { name: 'admin', role: 'admin' }
    }
    const fetch = mockFetch(json(200, body))

    await expect(loginAPI(BASE, { name: 'admin', password: 'pw' })).resolves.toEqual(body)
    const [url, init] = fetch.mock.calls[0]
    expect(url).toBe(`${BASE}/auth/login`)
    expect(init.method).toBe('POST')
    expect(JSON.parse(init.body)).toEqual({
      name: 'admin',
      password: 'pw',
      client: 'browser',
      label: 'browser'
    })
  })

  it('keeps the fields of a password_required refusal', async () => {
    mockFetch(
      json(400, {
        detail: 'Set a password to redeem this code.',
        error_id: 'password_required',
        name: 'bob',
        role: 'member',
        purpose: 'invite'
      })
    )

    const error = await loginAPI(BASE, { code: 'ixc_abc' }).catch((e: unknown) => e)
    expect(error).toMatchObject({
      status: 400,
      errorId: 'password_required',
      body: { name: 'bob', role: 'member', purpose: 'invite' }
    })
  })

  it('falls back to the status line when the error is not JSON', async () => {
    mockFetch(new Response('upstream down', { status: 502, statusText: 'Bad Gateway' }))

    await expect(loginAPI(BASE, { name: 'admin', password: 'pw' })).rejects.toMatchObject({
      status: 502,
      errorId: null,
      message: 'Bad Gateway'
    })
  })
})

describe('logoutAPI', () => {
  it('revokes a sign-in key at POST /auth/logout', async () => {
    const fetch = mockFetch(new Response(null, { status: 204 }))

    await logoutAPI(BASE, 'ixp_key')
    expect(fetch).toHaveBeenCalledWith(`${BASE}/auth/logout`, {
      method: 'POST',
      headers: { Authorization: 'Bearer ixp_key' }
    })
  })

  it('never sends a service-account token there', async () => {
    const fetch = mockFetch()

    await logoutAPI(BASE, 'agno_pat_abc')
    expect(fetch).not.toHaveBeenCalled()
  })
})

describe('getAuthModeAPI', () => {
  it('reads auth_mode from GET /info', async () => {
    const fetch = mockFetch(json(200, { os_id: 'ixora', auth_mode: 'jwt' }))

    await expect(getAuthModeAPI(BASE)).resolves.toBe('jwt')
    expect(fetch).toHaveBeenCalledWith(`${BASE}/info`)
  })

  it('throws when /info fails', async () => {
    mockFetch(json(503, { detail: 'Service unavailable' }))

    await expect(getAuthModeAPI(BASE)).rejects.toBeInstanceOf(AuthAPIError)
  })
})

describe('getMeAPI', () => {
  it('sends the bearer and returns the caller', async () => {
    const me = { user_id: 'admin', name: 'admin', role: 'admin', scopes: ['agent_os:admin'] }
    const fetch = mockFetch(json(200, me))

    await expect(getMeAPI(BASE, 'jwt')).resolves.toEqual(me)
    expect(fetch).toHaveBeenCalledWith(`${BASE}/auth/me`, {
      headers: { Authorization: 'Bearer jwt' }
    })
  })

  it('is null when the endpoint does not answer it', async () => {
    mockFetch(json(404, { detail: 'Not Found' }))
    await expect(getMeAPI(BASE, '')).resolves.toBeNull()

    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('fetch failed')))
    await expect(getMeAPI(BASE, '')).resolves.toBeNull()
  })
})
