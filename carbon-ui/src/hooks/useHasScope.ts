import { useStore } from '@/store'
import { holds } from '@/lib/auth'

/**
 * Whether the caller holds `scope` (from `GET /auth/me`), for hiding actions
 * the server would refuse. True when the scopes are unknown: the server
 * still enforces every route.
 */
export function useHasScope(scope: string): boolean {
  const scopes = useStore((s) => s.authMe?.scopes)
  return scopes === undefined || holds(scopes, scope)
}
