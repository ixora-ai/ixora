'use client'

import { HeaderGlobalAction, Tag } from '@carbon/react'
import { Logout, UserAvatar } from '@carbon/icons-react'
import { useStore } from '@/store'
import { logoutAPI } from '@/api/auth'
import { effectiveRole } from '@/lib/auth'
import { constructEndpointUrl } from '@/lib/constructEndpointUrl'

/**
 * UserMenu
 *
 * The signed-in caller from `GET /auth/me` (name and role) and, when the
 * endpoint requires sign-in, a sign-out action: it revokes a sign-in key at
 * `POST /auth/logout`, forgets the credential, and reloads at `/login`, which
 * also drops everything the signed-in user loaded into memory.
 */
export default function UserMenu() {
  const me = useStore((s) => s.authMe)
  const authMode = useStore((s) => s.authMode)

  if (!me) return null
  const role = effectiveRole(me)

  async function signOut() {
    const store = useStore.getState()
    const endpointId = store.activeEndpointId
    const credential = store.savedEndpoints.find((e) => e.id === endpointId)?.credential
    if (credential) {
      try {
        await logoutAPI(constructEndpointUrl(store.selectedEndpoint), credential)
      } catch {
        // Unreachable: the key is still forgotten here and expires on its own.
      }
    }
    if (endpointId) store.setEndpointCredential(endpointId, null)
    // Unmount the page in the same update, before it can refetch without a bearer.
    store.setAuthStatus('pending')
    window.location.replace('/login')
  }

  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: '0.5rem',
        paddingInlineStart: '0.75rem',
        flexShrink: 0,
        color: 'var(--cds-text-primary)'
      }}
    >
      <UserAvatar size={20} />
      <span style={{ fontSize: '0.875rem', whiteSpace: 'nowrap' }}>
        {me.kind === 'service_account' ? me.user_id : me.name}
      </span>
      <Tag size="sm" type={role === 'admin' ? 'purple' : 'gray'}>
        {role}
      </Tag>
      {authMode !== 'none' && (
        <HeaderGlobalAction
          aria-label="Sign out"
          tooltipAlignment="end"
          onClick={signOut}
        >
          <Logout size={20} />
        </HeaderGlobalAction>
      )}
    </div>
  )
}
