import { describe, expect, it, vi } from 'vitest'

import { DEFAULT_ENDPOINT, useStore } from './store'

describe('default endpoint', () => {
  it("is the release compose file's API port when the page sets none", () => {
    expect(DEFAULT_ENDPOINT).toBe('http://localhost:18000')
    expect(useStore.getState().selectedEndpoint).toBe(DEFAULT_ENDPOINT)
  })

  it('is the API port the UI server was started with', async () => {
    vi.resetModules()
    vi.stubGlobal('window', { __IXORA_API_PORT__: '28000' })
    try {
      const store = await import('./store')
      expect(store.DEFAULT_ENDPOINT).toBe('http://localhost:28000')
    } finally {
      vi.unstubAllGlobals()
      vi.resetModules()
    }
  })
})

/** A Web Storage stand-in: node has no localStorage or sessionStorage. */
function memoryStorage(): Storage {
  const items = new Map<string, string>()
  return {
    get length() {
      return items.size
    },
    clear: () => items.clear(),
    getItem: (key) => items.get(key) ?? null,
    key: (index) => [...items.keys()][index] ?? null,
    removeItem: (key) => void items.delete(key),
    setItem: (key, value) => void items.set(key, String(value))
  }
}

describe('credential persistence', () => {
  const URL_A = 'https://ixora.example.com'

  /** A fresh store module in a "browser" with the given storages. */
  async function loadStore(local: Storage, session: Storage) {
    vi.stubGlobal('window', {})
    vi.stubGlobal('localStorage', local)
    vi.stubGlobal('sessionStorage', session)
    vi.resetModules()
    return import('./store')
  }

  it('keeps credentials out of localStorage and in sessionStorage', async () => {
    const local = memoryStorage()
    const session = memoryStorage()
    const { useStore, CREDENTIALS_KEY } = await loadStore(local, session)

    useStore.getState().signIn(URL_A, 'ixp_secret')

    const stored = local.getItem('endpoint-storage') ?? ''
    expect(stored).toContain(URL_A)
    expect(stored).not.toContain('ixp_secret')
    const { activeEndpointId } = useStore.getState()
    expect(JSON.parse(session.getItem(CREDENTIALS_KEY) ?? '')).toEqual({
      [activeEndpointId!]: 'ixp_secret'
    })
  })

  it('restores the credential on reload in the same tab only', async () => {
    const local = memoryStorage()
    const session = memoryStorage()
    const first = await loadStore(local, session)
    first.useStore.getState().signIn(URL_A, 'ixp_secret')

    const reloaded = await loadStore(local, session)
    expect(reloaded.useStore.getState().savedEndpoints[0]).toMatchObject({
      url: URL_A,
      credential: 'ixp_secret'
    })

    // A new tab or a restarted browser: same localStorage, empty sessionStorage.
    const fresh = await loadStore(local, memoryStorage())
    expect(fresh.useStore.getState().savedEndpoints[0]).toMatchObject({
      url: URL_A,
      credential: null
    })
  })

  it('forgets the credential everywhere on sign-out', async () => {
    const local = memoryStorage()
    const session = memoryStorage()
    const { useStore, CREDENTIALS_KEY } = await loadStore(local, session)
    useStore.getState().signIn(URL_A, 'ixp_secret')

    const { activeEndpointId } = useStore.getState()
    useStore.getState().setEndpointCredential(activeEndpointId!, null)

    expect(session.getItem(CREDENTIALS_KEY)).toBe('{}')
    expect(local.getItem('endpoint-storage')).not.toContain('ixp_secret')
  })

  it('drops a credential an earlier build left in localStorage', async () => {
    const local = memoryStorage()
    local.setItem(
      'endpoint-storage',
      JSON.stringify({
        state: {
          selectedEndpoint: URL_A,
          activeEndpointId: 'a1',
          savedEndpoints: [
            { id: 'a1', name: 'a', url: URL_A, credential: 'ixp_plain' }
          ]
        },
        version: 0
      })
    )
    const { useStore } = await loadStore(local, memoryStorage())

    expect(useStore.getState().savedEndpoints[0].credential).toBeNull()
    expect(local.getItem('endpoint-storage')).not.toContain('ixp_plain')
  })
})
