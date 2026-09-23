import { describe, expect, it } from 'vitest'

import {
  ADMIN_SCOPE,
  REFRESH_LEAD_MS,
  endpointBase,
  holds,
  isSignInKey,
  parseLoginLink,
  redeemsSilently,
  refreshDelay
} from './auth'

describe('isSignInKey', () => {
  it('matches only the ixp_ prefix', () => {
    expect(isSignInKey('ixp_abc')).toBe(true)
    expect(isSignInKey('agno_pat_abc')).toBe(false)
    expect(isSignInKey('eyJhbGciOiJIUzI1NiJ9.e30.x')).toBe(false)
  })
})

describe('refreshDelay', () => {
  it('refreshes REFRESH_LEAD_MS before the token expires', () => {
    expect(refreshDelay(1_000_000, 100_000)).toBe(1_000_000 - REFRESH_LEAD_MS - 100_000)
  })

  it('refreshes at once inside the lead', () => {
    expect(refreshDelay(130_000, 100_000)).toBe(0)
  })

  it('never refreshes a credential without an expiry', () => {
    expect(refreshDelay(null)).toBeNull()
  })
})

describe('holds', () => {
  const scopes = ['knowledge:read', 'agents:*:run', 'teams:ops:run']

  it('holds a listed scope', () => {
    expect(holds(scopes, 'knowledge:read')).toBe(true)
  })

  it('does not hold an unlisted scope', () => {
    expect(holds(scopes, 'knowledge:write')).toBe(false)
  })

  it('holds a global scope through its wildcard form', () => {
    expect(holds(scopes, 'agents:run')).toBe(true)
  })

  it('does not hold a global scope through a per-resource scope', () => {
    expect(holds(scopes, 'teams:run')).toBe(false)
  })

  it('holds everything with the admin scope', () => {
    expect(holds([ADMIN_SCOPE], 'vault:delete')).toBe(true)
  })
})

describe('parseLoginLink', () => {
  it('reads the code and the endpoint, without a trailing slash', () => {
    expect(parseLoginLink('#code=ixc_abc&endpoint=http://localhost:8000/')).toEqual({
      code: 'ixc_abc',
      endpoint: 'http://localhost:8000'
    })
  })

  it('reads an encoded endpoint with a mount path', () => {
    expect(
      parseLoginLink('#code=ixc_abc&endpoint=https%3A%2F%2Fixora.example.com%2Ffull')
    ).toEqual({ code: 'ixc_abc', endpoint: 'https://ixora.example.com/full' })
  })

  it('is null without a code', () => {
    expect(parseLoginLink('')).toBeNull()
    expect(parseLoginLink('#endpoint=http://localhost:8000')).toBeNull()
  })

  it('drops an endpoint that is absent or not http(s)', () => {
    expect(parseLoginLink('#code=ixc_abc')).toEqual({ code: 'ixc_abc', endpoint: null })
    expect(parseLoginLink('#code=ixc_abc&endpoint=javascript:alert(1)')).toEqual({
      code: 'ixc_abc',
      endpoint: null
    })
  })
})

describe('endpointBase', () => {
  it('adds the scheme and drops trailing slashes', () => {
    expect(endpointBase(' localhost:8000/ ')).toBe('http://localhost:8000')
    expect(endpointBase('https://ixora.example.com//')).toBe('https://ixora.example.com')
  })
})

describe('redeemsSilently (login links)', () => {
  const LOCAL = 'http://localhost:8000'

  it('redeems a link for the selected endpoint on a fresh browser', () => {
    expect(redeemsSilently(LOCAL, 'localhost:8000', [])).toBe(true)
  })

  it('redeems a link for a saved endpoint with no sign-in', () => {
    const saved = [{ url: 'https://ixora.example.com/', credential: null }]
    expect(redeemsSilently('https://ixora.example.com', LOCAL, saved)).toBe(true)
  })

  it('asks before pointing the UI at an endpoint it does not use', () => {
    expect(redeemsSilently('https://evil.example', LOCAL, [])).toBe(false)
  })

  it('asks before replacing a sign-in the browser holds', () => {
    const saved = [{ url: LOCAL, credential: 'ixp_mine' }]
    expect(redeemsSilently(LOCAL, LOCAL, saved)).toBe(false)
  })
})
