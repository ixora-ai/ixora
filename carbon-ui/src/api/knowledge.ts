import { toast } from 'sonner'

import { authFetch, createHeaders } from './authFetch'
import { APIRoutes } from './routes'

import type { PaginatedResponse } from '@/types/os'
import type {
  KnowledgeContent,
  KnowledgeInstance
} from '@/types/knowledge'

const createAuthHeaders = (authToken?: string): HeadersInit => {
  const headers: HeadersInit = {}
  if (authToken) {
    headers['Authorization'] = `Bearer ${authToken}`
  }
  return headers
}

export const getKnowledgeInstancesAPI = async (
  endpoint: string,
  authToken?: string
): Promise<KnowledgeInstance[] | null> => {
  try {
    const response = await authFetch(APIRoutes.GetConfig(endpoint), {
      method: 'GET',
      headers: createHeaders(authToken)
    })
    if (!response.ok) {
      toast.error(`Failed to fetch config: ${response.statusText}`)
      return null
    }
    const config = await response.json()
    return config?.knowledge?.knowledge_instances ?? null
  } catch {
    toast.error('Error fetching knowledge config')
    return null
  }
}

export const listKnowledgeContentAPI = async (
  endpoint: string,
  params: {
    knowledge_id: string
    page?: number
    limit?: number
    sort_by?: string
    sort_order?: string
  },
  authToken?: string
): Promise<PaginatedResponse<KnowledgeContent> | null> => {
  try {
    const url = new URL(APIRoutes.ListKnowledgeContent(endpoint))
    url.searchParams.set('knowledge_id', params.knowledge_id)
    if (params.page) url.searchParams.set('page', String(params.page))
    if (params.limit) url.searchParams.set('limit', String(params.limit))
    if (params.sort_by) url.searchParams.set('sort_by', params.sort_by)
    if (params.sort_order) url.searchParams.set('sort_order', params.sort_order)

    const response = await authFetch(url.toString(), {
      method: 'GET',
      headers: createHeaders(authToken)
    })
    if (!response.ok) {
      toast.error(`Failed to fetch knowledge content: ${response.statusText}`)
      return null
    }
    return await response.json()
  } catch {
    toast.error('Error fetching knowledge content')
    return null
  }
}

export const getKnowledgeContentAPI = async (
  endpoint: string,
  contentId: string,
  knowledgeId: string,
  authToken?: string
): Promise<KnowledgeContent | null> => {
  try {
    const url = new URL(APIRoutes.GetKnowledgeContent(endpoint, contentId))
    url.searchParams.set('knowledge_id', knowledgeId)

    const response = await authFetch(url.toString(), {
      method: 'GET',
      headers: createHeaders(authToken)
    })
    if (!response.ok) {
      toast.error(`Failed to fetch content: ${response.statusText}`)
      return null
    }
    return await response.json()
  } catch {
    toast.error('Error fetching content')
    return null
  }
}

export const uploadKnowledgeContentAPI = async (
  endpoint: string,
  knowledgeId: string,
  formData: FormData,
  authToken?: string
): Promise<KnowledgeContent | null> => {
  try {
    const url = new URL(APIRoutes.ListKnowledgeContent(endpoint))
    url.searchParams.set('knowledge_id', knowledgeId)

    const response = await authFetch(url.toString(), {
      method: 'POST',
      headers: createAuthHeaders(authToken),
      body: formData
    })
    if (!response.ok) {
      toast.error(`Failed to upload content: ${response.statusText}`)
      return null
    }
    return await response.json()
  } catch {
    toast.error('Error uploading content')
    return null
  }
}

export const updateKnowledgeContentAPI = async (
  endpoint: string,
  contentId: string,
  knowledgeId: string,
  data: {
    name?: string
    description?: string
    metadata?: Record<string, unknown>
  },
  authToken?: string
): Promise<KnowledgeContent | null> => {
  try {
    const url = new URL(APIRoutes.GetKnowledgeContent(endpoint, contentId))
    url.searchParams.set('knowledge_id', knowledgeId)

    // The server reads form fields, with metadata as a JSON string.
    const form = new URLSearchParams()
    if (data.name !== undefined) form.set('name', data.name)
    if (data.description !== undefined) form.set('description', data.description)
    if (data.metadata) form.set('metadata', JSON.stringify(data.metadata))

    const response = await authFetch(url.toString(), {
      method: 'PATCH',
      headers: createAuthHeaders(authToken),
      body: form
    })
    if (!response.ok) {
      toast.error(`Failed to update content: ${response.statusText}`)
      return null
    }
    return await response.json()
  } catch {
    toast.error('Error updating content')
    return null
  }
}

export const deleteKnowledgeContentAPI = async (
  endpoint: string,
  contentId: string,
  knowledgeId: string,
  authToken?: string
): Promise<Response | null> => {
  try {
    const url = new URL(APIRoutes.DeleteKnowledgeContent(endpoint, contentId))
    url.searchParams.set('knowledge_id', knowledgeId)

    const response = await authFetch(url.toString(), {
      method: 'DELETE',
      headers: createHeaders(authToken)
    })
    if (!response.ok) {
      toast.error(`Failed to delete content: ${response.statusText}`)
      return null
    }
    return response
  } catch {
    toast.error('Error deleting content')
    return null
  }
}

/**
 * Deletes each item through its own route and returns the ids that failed.
 * `DELETE /knowledge/content` without an id clears the whole knowledge base,
 * so it is never called.
 */
export const bulkDeleteKnowledgeContentAPI = async (
  endpoint: string,
  contentIds: string[],
  knowledgeId: string,
  authToken?: string
): Promise<string[]> => {
  const results = await Promise.all(
    contentIds.map((id) =>
      deleteKnowledgeContentAPI(endpoint, id, knowledgeId, authToken)
    )
  )
  // Each failed delete has already shown its own error toast.
  return contentIds.filter((_, i) => results[i] === null)
}
