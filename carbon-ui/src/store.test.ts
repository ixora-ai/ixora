import { describe, expect, it } from 'vitest'

import { DEFAULT_ENDPOINT, useStore } from './store'

describe('default endpoint', () => {
  it("is a CLI stack's first API port", () => {
    expect(DEFAULT_ENDPOINT).toBe('http://localhost:18000')
    expect(useStore.getState().selectedEndpoint).toBe(DEFAULT_ENDPOINT)
  })
})
