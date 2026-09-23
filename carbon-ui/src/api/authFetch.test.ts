import { afterEach, describe, expect, it, vi } from 'vitest'

import { authFetch, setBearerRefresh } from './authFetch'

const URL_ = 'http://api.test/agents'

const status = (code: number) => new Response('{}', { status: code })

function mockFetch(...responses: Response[]) {
  const fetch = vi.fn()
  for (const response of responses) fetch.mockResolvedValueOnce(response)
  vi.stubGlobal('fetch', fetch)
  return fetch
}

afterEach(() => {
  setBearerRefresh(null)
})

describe('authFetch', () => {
  it('passes any answer but 401 through', async () => {
    const fetch = mockFetch(status(403))
    const refresh = vi.fn()
    setBearerRefresh(refresh)

    const response = await authFetch(URL_, { headers: { Authorization: 'Bearer jwt-1' } })

    expect(response.status).toBe(403)
    expect(refresh).not.toHaveBeenCalled()
    expect(fetch).toHaveBeenCalledTimes(1)
  })

  it('re-exchanges once on a 401 and retries with the new bearer', async () => {
    const fetch = mockFetch(status(401), status(200))
    const refresh = vi.fn().mockResolvedValue('jwt-2')
    setBearerRefresh(refresh)
    const body = new FormData()

    const response = await authFetch(URL_, {
      method: 'POST',
      headers: { Authorization: 'Bearer jwt-1', 'Content-Type': 'application/json' },
      body
    })

    expect(response.status).toBe(200)
    expect(refresh).toHaveBeenCalledTimes(1)
    const [url, init] = fetch.mock.calls[1]
    expect(url).toBe(URL_)
    expect(init.method).toBe('POST')
    expect(init.body).toBe(body)
    expect(init.headers.get('Authorization')).toBe('Bearer jwt-2')
    expect(init.headers.get('Content-Type')).toBe('application/json')
  })

  it('returns the second 401 without another exchange', async () => {
    const fetch = mockFetch(status(401), status(401))
    const refresh = vi.fn().mockResolvedValue('jwt-2')
    setBearerRefresh(refresh)

    const response = await authFetch(URL_)

    expect(response.status).toBe(401)
    expect(refresh).toHaveBeenCalledTimes(1)
    expect(fetch).toHaveBeenCalledTimes(2)
  })

  it('returns the 401 when no new bearer comes back', async () => {
    // A refused exchange (the session then signs the endpoint out), or a
    // credential that is not a sign-in key.
    const fetch = mockFetch(status(401))
    setBearerRefresh(vi.fn().mockResolvedValue(null))

    const response = await authFetch(URL_)

    expect(response.status).toBe(401)
    expect(fetch).toHaveBeenCalledTimes(1)
  })

  it('returns the 401 when no session is running', async () => {
    const fetch = mockFetch(status(401))

    expect((await authFetch(URL_)).status).toBe(401)
    expect(fetch).toHaveBeenCalledTimes(1)
  })
})
