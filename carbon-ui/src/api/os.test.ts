import { describe, expect, it, vi } from 'vitest'

vi.mock('sonner', () => ({ toast: { error: vi.fn() } }))

import { getAllSessionsAPI } from './os'

const page = (ids: string[], totalPages: number) =>
  new Response(
    JSON.stringify({
      data: ids.map((session_id) => ({ session_id })),
      meta: { page: 1, limit: 100, total_pages: totalPages, total_count: 0 }
    }),
    { status: 200 }
  )

describe('getAllSessionsAPI', () => {
  it('follows meta.total_pages past the first page', async () => {
    const fetch = vi
      .fn()
      .mockResolvedValueOnce(page(['s1', 's2'], 2))
      .mockResolvedValueOnce(page(['s3'], 2))
    vi.stubGlobal('fetch', fetch)

    const result = await getAllSessionsAPI('http://api.test', 'agent', 'a1', 'db1')

    expect(result.data.map((s) => s.session_id)).toEqual(['s1', 's2', 's3'])
    const urls = fetch.mock.calls.map(([url]) => new URL(url))
    expect(urls.map((u) => u.searchParams.get('page'))).toEqual(['1', '2'])
    expect(urls[0].searchParams.get('limit')).toBe('100')
    expect(urls[0].searchParams.get('component_id')).toBe('a1')
  })
})
