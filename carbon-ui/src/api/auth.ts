import { APIRoutes } from './routes'

import { isSignInKey } from '@/lib/auth'
import type {
  AuthMe,
  AuthMode,
  LoginRequest,
  LoginResponse,
  TokenResponse
} from '@/types/auth'

/** A refused auth call; `message` is the server's `detail`. */
export class AuthAPIError extends Error {
  constructor(
    readonly status: number,
    message: string,
    readonly errorId: string | null,
    readonly body: Record<string, unknown>
  ) {
    super(message)
  }
}

async function toError(response: Response): Promise<AuthAPIError> {
  let body: Record<string, unknown> = {}
  try {
    body = await response.json()
  } catch {
    // Not JSON: fall back to the status line.
  }
  const detail =
    typeof body.detail === 'string'
      ? body.detail
      : response.statusText || `HTTP ${response.status}`
  const errorId = typeof body.error_id === 'string' ? body.error_id : null
  return new AuthAPIError(response.status, detail, errorId, body)
}

const bearer = (token: string): Record<string, string> =>
  token ? { Authorization: `Bearer ${token}` } : {}

/** `GET /info`: whether the endpoint requires sign-in. */
export async function getAuthModeAPI(base: string): Promise<AuthMode> {
  const response = await fetch(APIRoutes.Info(base))
  if (!response.ok) throw await toError(response)
  const info: { auth_mode?: AuthMode } = await response.json()
  return info.auth_mode ?? 'none'
}

/**
 * Turn a stored credential into the bearer to send, by the credential rule:
 * an `ixp_` sign-in key is exchanged at `POST /auth/token`; anything else is
 * the bearer itself and never expires here. Throws `AuthAPIError` when the
 * exchange is refused (401 means the key is no longer valid).
 */
export async function resolveBearer(
  base: string,
  credential: string
): Promise<{ token: string; expiresAt: number | null }> {
  if (!isSignInKey(credential)) return { token: credential, expiresAt: null }
  const response = await fetch(APIRoutes.AuthToken(base), {
    method: 'POST',
    headers: bearer(credential)
  })
  if (!response.ok) throw await toError(response)
  const body: TokenResponse = await response.json()
  return {
    token: body.access_token,
    expiresAt: Date.now() + body.expires_in * 1000
  }
}

/** `POST /auth/login` as the browser client. */
export async function loginAPI(
  base: string,
  request: LoginRequest
): Promise<LoginResponse> {
  const response = await fetch(APIRoutes.AuthLogin(base), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...request, client: 'browser', label: 'browser' })
  })
  if (!response.ok) throw await toError(response)
  return response.json()
}

/** `POST /auth/logout`: revoke a sign-in key. Other credentials are only forgotten. */
export async function logoutAPI(base: string, credential: string): Promise<void> {
  if (!isSignInKey(credential)) return
  await fetch(APIRoutes.AuthLogout(base), {
    method: 'POST',
    headers: bearer(credential)
  })
}

/** `GET /auth/me`; null when the endpoint does not answer it. */
export async function getMeAPI(
  base: string,
  authToken: string
): Promise<AuthMe | null> {
  try {
    const response = await fetch(APIRoutes.AuthMe(base), {
      headers: bearer(authToken)
    })
    return response.ok ? await response.json() : null
  } catch {
    return null
  }
}
