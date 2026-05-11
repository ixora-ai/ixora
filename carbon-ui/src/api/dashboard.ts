import { APIRoutes } from './routes'

import type { Dashboard, DashboardQueryResponse } from '@/types/dashboard'
import type { ChatMessage, ToolCall } from '@/types/os'

/** Team id that owns the dashboard-authoring flow on the backend. */
export const DASHBOARD_TEAM_ID = 'ibmi-dashboard'

const jsonHeaders = (authToken?: string): Record<string, string> => {
  const headers: Record<string, string> = { 'Content-Type': 'application/json' }
  if (authToken) headers['Authorization'] = `Bearer ${authToken}`
  return headers
}

/**
 * Fetch the session and pull out `session_state.dashboard`. Returns `null` when
 * the agent has not authored a dashboard yet (or the field is absent).
 */
export const fetchSessionDashboard = async (
  endpoint: string,
  sessionId: string,
  authToken?: string
): Promise<Dashboard | null> => {
  const url = new URL(APIRoutes.GetSessionDetail(endpoint, sessionId))
  url.searchParams.set('type', 'team')
  const response = await fetch(url.toString(), {
    method: 'GET',
    headers: jsonHeaders(authToken)
  })
  if (!response.ok) {
    throw new Error(`Failed to fetch session: ${response.statusText}`)
  }
  const data = await response.json()
  const sessionState =
    (data?.session_state as Record<string, unknown> | undefined) ??
    (data?.session_data?.session_state as Record<string, unknown> | undefined)
  const dashboard = sessionState?.dashboard
  return (dashboard as Dashboard | null) ?? null
}

// Key by SQL: charts with identical SQL share a single in-flight/resolved fetch.
const queryCache = new Map<string, Promise<DashboardQueryResponse>>()

interface DashboardQueryOpts {
  sessionId?: string | null
  chartId?: string
  limit?: number
}

/**
 * POST a chart's SQL to `/dashboard/query`. Throws an Error carrying the
 * backend `error` message on HTTP 400.
 */
export const fetchDashboardQuery = (
  endpoint: string,
  sql: string,
  opts: DashboardQueryOpts = {},
  authToken?: string
): Promise<DashboardQueryResponse> => {
  const cached = queryCache.get(sql)
  if (cached) return cached

  const promise = (async () => {
    const body: Record<string, unknown> = { sql }
    if (opts.sessionId) body.session_id = opts.sessionId
    if (opts.chartId) body.chart_id = opts.chartId
    if (opts.limit != null) body.limit = opts.limit

    const response = await fetch(APIRoutes.DashboardQuery(endpoint), {
      method: 'POST',
      headers: jsonHeaders(authToken),
      body: JSON.stringify(body)
    })
    if (!response.ok) {
      let message = response.statusText
      try {
        const err = await response.json()
        if (err?.error) message = String(err.error)
      } catch {
        /* non-JSON error body — keep statusText */
      }
      throw new Error(message)
    }
    return (await response.json()) as DashboardQueryResponse
  })()

  // Don't cache rejections — let the next attempt retry.
  promise.catch(() => queryCache.delete(sql))
  queryCache.set(sql, promise)
  return promise
}

/** Drop all cached query results — call before a forced dashboard refresh. */
export const clearDashboardQueryCache = (): void => {
  queryCache.clear()
}

// Raw shapes from the AgentOS responses we read here.
interface RawToolCall {
  id?: unknown
  function?: { name?: unknown; arguments?: unknown }
}

interface RawChatHistoryEntry {
  role?: unknown
  content?: unknown
  created_at?: unknown
  tool_calls?: unknown
}

interface RawRunTool {
  tool_call_id?: unknown
  tool_name?: unknown
  tool_args?: unknown
  result?: unknown
  tool_call_error?: unknown
  created_at?: unknown
  requires_confirmation?: unknown
  confirmed?: unknown
  approval_id?: unknown
  confirmation_note?: unknown
  external_execution_required?: unknown
}

const asString = (v: unknown): string =>
  typeof v === 'string' ? v : v == null ? '' : JSON.stringify(v)

const parseArgs = (raw: unknown): Record<string, string> => {
  if (raw == null) return {}
  if (typeof raw === 'object') return raw as Record<string, string>
  if (typeof raw === 'string') {
    try {
      const parsed = JSON.parse(raw)
      if (parsed && typeof parsed === 'object') {
        return parsed as Record<string, string>
      }
    } catch {
      /* keep empty */
    }
  }
  return {}
}

/**
 * Fetch the session's curated team `chat_history` and map it to `ChatMessage`s
 * — including tool calls with results merged in from `/sessions/{id}/runs`.
 *
 * We prefer `chat_history` for ordering and content (it's the team thread,
 * with sub-agent runs collapsed and empty/abandoned prompts omitted). `/runs`
 * is the only place tool *results* live, so we fetch both in parallel and
 * stitch results onto chat_history's tool_calls by `tool_call_id`. Since IDs
 * are unique per call, /runs entries from abandoned prompts never match and
 * are dropped.
 */
export const fetchSessionChatHistory = async (
  endpoint: string,
  sessionId: string,
  authToken?: string,
  dbId?: string
): Promise<ChatMessage[]> => {
  const detailUrl = new URL(APIRoutes.GetSessionDetail(endpoint, sessionId))
  detailUrl.searchParams.set('type', 'team')

  const runsUrl = new URL(APIRoutes.GetSession(endpoint, sessionId))
  runsUrl.searchParams.set('type', 'team')
  if (dbId) runsUrl.searchParams.set('db_id', dbId)

  const [detailRes, runsRes] = await Promise.all([
    fetch(detailUrl.toString(), {
      method: 'GET',
      headers: jsonHeaders(authToken)
    }),
    fetch(runsUrl.toString(), {
      method: 'GET',
      headers: jsonHeaders(authToken)
    }).catch(() => null)
  ])

  if (!detailRes.ok) {
    throw new Error(`Failed to fetch session: ${detailRes.statusText}`)
  }
  const detail = (await detailRes.json()) as { chat_history?: unknown }
  const history = Array.isArray(detail?.chat_history)
    ? (detail.chat_history as RawChatHistoryEntry[])
    : []

  // Build a tool_call_id → RawRunTool index from /runs. Index by id only —
  // abandoned-prompt tool entries have different ids and won't collide.
  const toolResults = new Map<string, RawRunTool>()
  if (runsRes && runsRes.ok) {
    try {
      const runs = (await runsRes.json()) as Array<{ tools?: unknown }>
      if (Array.isArray(runs)) {
        for (const run of runs) {
          const tools = Array.isArray(run?.tools)
            ? (run.tools as RawRunTool[])
            : []
          for (const t of tools) {
            const id = typeof t?.tool_call_id === 'string' ? t.tool_call_id : ''
            if (id) toolResults.set(id, t)
          }
        }
      }
    } catch {
      /* ignore — render without results */
    }
  }

  const out: ChatMessage[] = []
  for (const e of history) {
    if (!e || typeof e !== 'object') continue

    const content = typeof e.content === 'string' ? e.content : ''
    const created_at =
      typeof e.created_at === 'number'
        ? e.created_at
        : Math.floor(Date.now() / 1000)

    const rawCalls = Array.isArray(e.tool_calls)
      ? (e.tool_calls as RawToolCall[])
      : []

    const toolCalls: ToolCall[] = rawCalls.map((tc) => {
      const id = typeof tc?.id === 'string' ? tc.id : ''
      const fn = tc?.function ?? {}
      const name = typeof fn.name === 'string' ? fn.name : ''
      const enrich = id ? toolResults.get(id) : undefined
      const tool_name =
        typeof enrich?.tool_name === 'string' ? enrich.tool_name : name
      const tool_args = enrich
        ? parseArgs(enrich.tool_args)
        : parseArgs(fn.arguments)
      const result = enrich ? asString(enrich.result) : ''
      return {
        role: 'tool',
        content: result || null,
        result: result || null,
        tool_call_id: id,
        tool_name,
        tool_args,
        tool_call_error: !!enrich?.tool_call_error,
        created_at:
          typeof enrich?.created_at === 'number'
            ? enrich.created_at
            : created_at,
        requires_confirmation: !!enrich?.requires_confirmation,
        confirmed: !!enrich?.confirmed,
        approval_id:
          typeof enrich?.approval_id === 'string' ? enrich.approval_id : '',
        confirmation_note:
          typeof enrich?.confirmation_note === 'string'
            ? enrich.confirmation_note
            : '',
        external_execution_required: !!enrich?.external_execution_required
      }
    })

    // Skip purely-empty intermediate assistant turns (no content, no tools).
    if (e.role !== 'user' && !content.trim() && toolCalls.length === 0) continue

    const msg: ChatMessage = {
      role: e.role === 'user' ? 'user' : 'agent',
      content,
      created_at
    }
    if (toolCalls.length > 0) msg.tool_calls = toolCalls
    out.push(msg)
  }
  return out
}
