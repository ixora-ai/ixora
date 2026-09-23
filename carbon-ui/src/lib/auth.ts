import { constructEndpointUrl } from '@/lib/constructEndpointUrl'

/** A sign-in key: exchanged at `POST /auth/token`, never sent as a bearer. */
export const SIGN_IN_KEY_PREFIX = 'ixp_'

/** agno's admin scope; it holds every other scope. */
export const ADMIN_SCOPE = 'agent_os:admin'

/** Refresh the access token this long before it expires. */
export const REFRESH_LEAD_MS = 60_000

/** Retry a failed sign-in step after this long. */
export const RETRY_MS = 30_000

/**
 * The credential rule, shared with the CLI: a value starting with `ixp_` is
 * exchanged for a JWT; any other value (an `agno_pat_` token, say) is sent as
 * the bearer as-is.
 */
export function isSignInKey(credential: string): boolean {
  return credential.startsWith(SIGN_IN_KEY_PREFIX)
}

/** Milliseconds until the token should be refreshed; null when it never expires. */
export function refreshDelay(
  expiresAt: number | null,
  now: number = Date.now()
): number | null {
  return expiresAt === null
    ? null
    : Math.max(0, expiresAt - REFRESH_LEAD_MS - now)
}

/**
 * Whether `scopes` hold the global scope `resource:action`, as agno matches
 * it: the admin scope, the scope itself, or its wildcard `resource:*:action`.
 * A per-resource scope such as `agents:x:run` does not hold `agents:run`.
 */
export function holds(scopes: readonly string[], scope: string): boolean {
  const [resource, action] = scope.split(':')
  return (
    scopes.includes(ADMIN_SCOPE) ||
    scopes.includes(scope) ||
    scopes.includes(`${resource}:*:${action}`)
  )
}

/**
 * Read a login link's fragment, `#code=…&endpoint=…` (from `ixora ui`).
 * `endpoint` is null when it is absent or not an http(s) URL.
 */
export function parseLoginLink(
  hash: string
): { code: string; endpoint: string | null } | null {
  const params = new URLSearchParams(hash.replace(/^#/, ''))
  const code = params.get('code')
  if (!code) return null
  const endpoint = params.get('endpoint')
  return {
    code,
    endpoint:
      endpoint && isHttpUrl(endpoint) ? endpoint.replace(/\/+$/, '') : null
  }
}

/** An endpoint URL as the store compares them: with a scheme, no trailing slash. */
export function endpointBase(value: string): string {
  return constructEndpointUrl(value.trim()).replace(/\/+$/, '')
}

/**
 * Whether a login link for `base` may be redeemed without asking: the browser
 * already uses that endpoint (it is selected or saved) and holds no sign-in
 * for it. Any other link could point the UI at a server the user never chose,
 * or replace their sign-in with someone else's.
 */
export function redeemsSilently(
  base: string,
  selected: string,
  saved: readonly { url: string; credential: string | null }[]
): boolean {
  const known = saved.find((e) => endpointBase(e.url) === base)
  if (known) return !known.credential
  return endpointBase(selected) === base
}

function isHttpUrl(value: string): boolean {
  try {
    const { protocol } = new URL(value)
    return protocol === 'http:' || protocol === 'https:'
  } catch {
    return false
  }
}
