/** Re-exchanges the active endpoint's sign-in key; set by useAuthSession. */
let refreshBearer: (() => Promise<string | null>) | null = null

export function setBearerRefresh(
  refresh: (() => Promise<string | null>) | null
): void {
  refreshBearer = refresh
}

/**
 * `fetch` for API calls. A 401 means the access token is stale (a role
 * change), revoked (sign-out, disable) or expired: the active sign-in key is
 * exchanged once and the request retried with the new bearer. When the
 * exchange itself is refused, the session clears the credential, which routes
 * to /login, and the 401 is returned.
 */
export async function authFetch(
  url: string,
  init: RequestInit = {}
): Promise<Response> {
  const response = await fetch(url, init)
  if (response.status !== 401 || !refreshBearer) return response
  const token = await refreshBearer()
  if (!token) return response
  const headers = new Headers(init.headers)
  headers.set('Authorization', `Bearer ${token}`)
  return fetch(url, { ...init, headers })
}

/** JSON request headers, with the bearer when one is given. */
export const createHeaders = (authToken?: string): HeadersInit => {
  const headers: HeadersInit = {
    'Content-Type': 'application/json'
  }
  if (authToken) {
    headers['Authorization'] = `Bearer ${authToken}`
  }
  return headers
}
