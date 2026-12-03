/** `GET /info` `auth_mode`: how the endpoint's REST plane authenticates. */
export type AuthMode = 'none' | 'security_key' | 'jwt'

/**
 * Where the active endpoint's sign-in stands: `pending` while it resolves,
 * `ready` once requests can go out, `signed_out` when sign-in is required
 * and no credential is stored.
 */
export type AuthStatus = 'pending' | 'ready' | 'signed_out'

/** A role's name: `admin`, `member`, or a role an admin created. */
export type Role = string

/** `POST /auth/token` 200. */
export interface TokenResponse {
  access_token: string
  token_type: 'bearer'
  expires_in: number
  user: { name: string; role: Role }
}

/** `POST /auth/login` 200. */
export interface LoginResponse extends TokenResponse {
  sign_in_key: string
  sign_in_key_id: string
  sign_in_key_expires_at: string | null
}

/** `POST /auth/login` body; the client adds `client` and `label`. */
export type LoginRequest =
  | { name: string; password: string }
  | { code: string; password?: string }

/** `GET /auth/me` 200. */
export interface AuthMe {
  user_id: string
  name: string
  kind: 'user' | 'service_account' | 'scheduler'
  role: Role
  scopes: string[]
  // `role`: the account's own; null for one minted before roles.
  service_account: {
    id: string
    name: string
    expires_at: string | null
    role: string | null
  } | null
  sign_in_key: {
    id: string
    kind: 'bootstrap' | 'cli' | 'browser'
    label: string
    prefix: string
    expires_at: string | null
  } | null
  default_connection: string | null
}
