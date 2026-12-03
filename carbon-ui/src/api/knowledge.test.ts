import { describe, expect, it, vi } from 'vitest'

vi.mock('sonner', () => ({ toast: { error: vi.fn() } }))

import {
  bulkDeleteKnowledgeContentAPI,
  updateKnowledgeContentAPI
} from './knowledge'

const BASE = 'http://api.test'

function mockFetch(...statuses: number[]) {
  const fetch = vi.fn()
  for (const status of statuses) {
    fetch.mockResolvedValueOnce(new Response(status === 204 ? null : '{}', { status }))
  }
  vi.stubGlobal('fetch', fetch)
  return fetch
}

describe('bulkDeleteKnowledgeContentAPI', () => {
  it('deletes each id through its own route, never the whole base', async () => {
    const fetch = mockFetch(204, 204)

    const failed = await bulkDeleteKnowledgeContentAPI(
      BASE,
      ['c1', 'c2'],
      'kb1',
      'jwt'
    )

    expect(failed).toEqual([])
    const urls = fetch.mock.calls.map(([url]) => new URL(url))
    expect(urls.map((u) => u.pathname)).toEqual([
      '/knowledge/content/c1',
      '/knowledge/content/c2'
    ])
    expect(urls.every((u) => u.searchParams.get('knowledge_id') === 'kb1')).toBe(
      true
    )
    for (const [, init] of fetch.mock.calls) {
      expect(init.method).toBe('DELETE')
      expect(init.body).toBeUndefined()
    }
  })

  it('returns the ids that failed', async () => {
    mockFetch(204, 500)

    const failed = await bulkDeleteKnowledgeContentAPI(BASE, ['c1', 'c2'], 'kb1')

    expect(failed).toEqual(['c2'])
  })
})

describe('updateKnowledgeContentAPI', () => {
  it('sends form fields, with metadata as a JSON string', async () => {
    const fetch = mockFetch(200)

    await updateKnowledgeContentAPI(
      BASE,
      'c1',
      'kb1',
      { name: 'Runbook', description: 'Nightly jobs', metadata: { team: 'ops' } },
      'jwt'
    )

    const [, init] = fetch.mock.calls[0]
    expect(init.method).toBe('PATCH')
    expect(init.body).toBeInstanceOf(URLSearchParams)
    const form = init.body as URLSearchParams
    expect(form.get('name')).toBe('Runbook')
    expect(form.get('description')).toBe('Nightly jobs')
    expect(JSON.parse(form.get('metadata') ?? '')).toEqual({ team: 'ops' })
    // No JSON content type: fetch sets the form encoding from the body.
    expect(new Headers(init.headers).get('Content-Type')).toBeNull()
    expect(new Headers(init.headers).get('Authorization')).toBe('Bearer jwt')
  })
})
