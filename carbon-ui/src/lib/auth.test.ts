import { describe, expect, it } from 'vitest'

import {
  ADMIN_SCOPE,
  REFRESH_LEAD_MS,
  effectiveRole,
  endpointBase,
  holds,
  isSignInKey,
  parseLoginLink,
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

describe('effectiveRole', () => {
  const account = (role: string | null) => ({
    id: 'a1',
    name: 'ci',
    expires_at: null,
    role
  })

  it('is the person\'s role for a person, whatever its name', () => {
    expect(effectiveRole({ role: 'admin', service_account: null })).toBe('admin')
    expect(effectiveRole({ role: 'probe-only', service_account: null })).toBe('probe-only')
  })

  it('is the account\'s own role, not its owner\'s', () => {
    expect(effectiveRole({ role: 'admin', service_account: account('probe-only') })).toBe(
      'probe-only'
    )
  })

  it('falls back to the owner\'s role for an account minted before roles', () => {
    expect(effectiveRole({ role: 'member', service_account: account(null) })).toBe('member')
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
