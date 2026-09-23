import { toast } from 'sonner'

import { authFetch } from './authFetch'
import { APIRoutes } from './routes'

import {
  AgentDetails,
  AgentFullConfig,
  SessionEntry,
  SessionType,
  Sessions,
  TeamDetails
} from '@/types/os'

// Helper function to create headers with optional auth token
const createHeaders = (authToken?: string): HeadersInit => {
  const headers: HeadersInit = {
    'Content-Type': 'application/json'
  }

  if (authToken) {
    headers['Authorization'] = `Bearer ${authToken}`
  }

  return headers
}

export const getAgentsAPI = async (
  endpoint: string,
  authToken?: string
): Promise<AgentDetails[]> => {
  const url = APIRoutes.GetAgents(endpoint)
  try {
    const response = await authFetch(url, {
      method: 'GET',
      headers: createHeaders(authToken)
    })
    if (!response.ok) {
      toast.error(`Failed to fetch agents: ${response.statusText}`)
      return []
    }
    const data = await response.json()
    return data
  } catch {
    toast.error('Error fetching agents')
    return []
  }
}

export const getAgentConfigAPI = async (
  endpoint: string,
  agentId: string,
  authToken?: string
): Promise<AgentFullConfig | null> => {
  const url = APIRoutes.GetAgent(endpoint, agentId)
  try {
    const response = await authFetch(url, {
      method: 'GET',
      headers: createHeaders(authToken)
    })
    if (!response.ok) {
      toast.error(`Failed to fetch agent config: ${response.statusText}`)
      return null
    }
    return await response.json()
  } catch {
    toast.error('Error fetching agent config')
    return null
  }
}

/**
 * Fetch the per-agent/team starter prompts from the AgentOS config
 * (`chat.quick_prompts`, keyed by agent/team id). Fails silently — quick
 * prompts are a progressive enhancement and callers fall back to defaults.
 */
export const getQuickPromptsAPI = async (
  endpoint: string,
  authToken?: string
): Promise<Record<string, string[]> | null> => {
  try {
    const response = await authFetch(APIRoutes.GetConfig(endpoint), {
      method: 'GET',
      headers: createHeaders(authToken)
    })
    if (!response.ok) {
      return null
    }
    const config = await response.json()
    return config?.chat?.quick_prompts ?? null
  } catch {
    return null
  }
}

export const getStatusAPI = async (
  base: string,
  authToken?: string
): Promise<number> => {
  const response = await authFetch(APIRoutes.Status(base), {
    method: 'GET',
    headers: createHeaders(authToken)
  })
  return response.status
}

export const getAllSessionsAPI = async (
  base: string,
  type: 'agent' | 'team',
  componentId: string,
  dbId: string,
  authToken?: string
): Promise<Sessions | { data: [] }> => {
  try {
    const url = new URL(APIRoutes.GetSessions(base))
    url.searchParams.set('type', type)
    url.searchParams.set('component_id', componentId)
    url.searchParams.set('db_id', dbId)

    const response = await authFetch(url.toString(), {
      method: 'GET',
      headers: createHeaders(authToken)
    })

    if (!response.ok) {
      if (response.status === 404) {
        return { data: [] }
      }
      throw new Error(`Failed to fetch sessions: ${response.statusText}`)
    }
    return response.json()
  } catch {
    return { data: [] }
  }
}

export const getSessionAPI = async (
  base: string,
  type: 'agent' | 'team',
  sessionId: string,
  dbId?: string,
  authToken?: string
) => {
  // build query string
  const queryParams = new URLSearchParams({ type })
  if (dbId) queryParams.append('db_id', dbId)

  const response = await authFetch(
    `${APIRoutes.GetSession(base, sessionId)}?${queryParams.toString()}`,
    {
      method: 'GET',
      headers: createHeaders(authToken)
    }
  )

  if (!response.ok) {
    throw new Error(`Failed to fetch session: ${response.statusText}`)
  }

  return response.json()
}

export const deleteSessionAPI = async (
  base: string,
  dbId: string,
  sessionId: string,
  authToken?: string
) => {
  const queryParams = new URLSearchParams()
  if (dbId) queryParams.append('db_id', dbId)
  const response = await authFetch(
    `${APIRoutes.DeleteSession(base, sessionId)}?${queryParams.toString()}`,
    {
      method: 'DELETE',
      headers: createHeaders(authToken)
    }
  )
  return response
}

export const getTeamsAPI = async (
  endpoint: string,
  authToken?: string
): Promise<TeamDetails[]> => {
  const url = APIRoutes.GetTeams(endpoint)
  try {
    const response = await authFetch(url, {
      method: 'GET',
      headers: createHeaders(authToken)
    })
    if (!response.ok) {
      toast.error(`Failed to fetch teams: ${response.statusText}`)
      return []
    }
    const data = await response.json()

    return data
  } catch {
    toast.error('Error fetching teams')
    return []
  }
}

/**
 * Fetch a team's full configuration. The `/teams/{id}` payload has the same
 * shape as `/agents/{id}` (plus `mode` / `members`), so it is typed as
 * `AgentFullConfig` and rendered by the same config sections.
 */
export const getTeamConfigAPI = async (
  endpoint: string,
  teamId: string,
  authToken?: string
): Promise<AgentFullConfig | null> => {
  const url = APIRoutes.GetTeam(endpoint, teamId)
  try {
    const response = await authFetch(url, {
      method: 'GET',
      headers: createHeaders(authToken)
    })
    if (!response.ok) {
      toast.error(`Failed to fetch team config: ${response.statusText}`)
      return null
    }
    return await response.json()
  } catch {
    toast.error('Error fetching team config')
    return null
  }
}

export const deleteTeamSessionAPI = async (
  base: string,
  teamId: string,
  sessionId: string,
  authToken?: string
) => {
  const response = await authFetch(
    APIRoutes.DeleteTeamSession(base, teamId, sessionId),
    {
      method: 'DELETE',
      headers: createHeaders(authToken)
    }
  )

  if (!response.ok) {
    throw new Error(`Failed to delete team session: ${response.statusText}`)
  }
  return response
}

export const createSessionAPI = async (
  base: string,
  body: {
    session_name?: string
    agent_id?: string
    team_id?: string
    metadata?: Record<string, unknown>
  },
  authToken?: string
): Promise<SessionEntry> => {
  try {
    const response = await authFetch(APIRoutes.CreateSession(base), {
      method: 'POST',
      headers: createHeaders(authToken),
      body: JSON.stringify(body)
    })

    if (!response.ok) {
      toast.error(`Failed to create session: ${response.statusText}`)
      throw new Error(`Failed to create session: ${response.statusText}`)
    }

    return response.json()
  } catch (error) {
    toast.error('Error creating session')
    throw error
  }
}

export const renameSessionAPI = async (
  base: string,
  sessionId: string,
  newName: string,
  authToken?: string
): Promise<void> => {
  try {
    const response = await authFetch(APIRoutes.RenameSession(base, sessionId), {
      method: 'PATCH',
      headers: createHeaders(authToken),
      body: JSON.stringify({ session_name: newName })
    })

    if (!response.ok) {
      toast.error(`Failed to rename session: ${response.statusText}`)
      throw new Error(`Failed to rename session: ${response.statusText}`)
    }
  } catch (error) {
    toast.error('Error renaming session')
    throw error
  }
}

export const updateSessionMetadataAPI = async (
  base: string,
  sessionId: string,
  metadata: Record<string, unknown>,
  authToken?: string
): Promise<void> => {
  try {
    const response = await authFetch(
      APIRoutes.UpdateSessionMetadata(base, sessionId),
      {
        method: 'PATCH',
        headers: createHeaders(authToken),
        body: JSON.stringify(metadata)
      }
    )

    if (!response.ok) {
      toast.error(`Failed to update session metadata: ${response.statusText}`)
      throw new Error(
        `Failed to update session metadata: ${response.statusText}`
      )
    }
  } catch (error) {
    toast.error('Error updating session metadata')
    throw error
  }
}

export const bulkDeleteSessionsAPI = async (
  base: string,
  sessions: Array<{ id: string; type: SessionType }>,
  dbId: string,
  authToken?: string
): Promise<Response> => {
  const queryParams = new URLSearchParams()
  if (dbId) queryParams.append('db_id', dbId)

  const response = await authFetch(
    `${APIRoutes.BulkDeleteSessions(base)}?${queryParams.toString()}`,
    {
      method: 'DELETE',
      headers: createHeaders(authToken),
      body: JSON.stringify({
        session_ids: sessions.map((s) => s.id),
        session_types: sessions.map((s) => s.type)
      })
    }
  )

  if (!response.ok) {
    toast.error(`Failed to delete sessions: ${response.statusText}`)
  }

  return response
}

// A non-admin caller must name the run's session (agno user isolation).
const withSessionId = (url: string, sessionId: string | null) =>
  sessionId ? `${url}?session_id=${encodeURIComponent(sessionId)}` : url

export const cancelAgentRunAPI = async (
  base: string,
  agentId: string,
  runId: string,
  sessionId: string | null,
  authToken?: string
): Promise<Response> => {
  const response = await authFetch(
    withSessionId(APIRoutes.CancelAgentRun(base, agentId, runId), sessionId),
    {
      method: 'POST',
      headers: createHeaders(authToken)
    }
  )

  return response
}

export const cancelTeamRunAPI = async (
  base: string,
  teamId: string,
  runId: string,
  sessionId: string | null,
  authToken?: string
): Promise<Response> => {
  const response = await authFetch(
    withSessionId(APIRoutes.CancelTeamRun(base, teamId, runId), sessionId),
    {
      method: 'POST',
      headers: createHeaders(authToken)
    }
  )

  return response
}
