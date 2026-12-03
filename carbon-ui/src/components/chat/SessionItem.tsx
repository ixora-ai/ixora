'use client'

import { useState } from 'react'
import { useQueryState } from 'nuqs'
import { Button } from '@carbon/react'
import { TrashCan } from '@carbon/icons-react'
import { useStore } from '@/store'
import { useHasScope } from '@/hooks/useHasScope'
import { deleteSessionAPI } from '@/api/os'
import useSessionLoader from '@/hooks/useSessionLoader'
import useChatActions from '@/hooks/useChatActions'
import DeleteSessionModal from './DeleteSessionModal'
import { toast } from 'sonner'
import type { SessionEntry } from '@/types/os'

/**
 * Props for SessionItem — extends `SessionEntry` with panel-specific state.
 */
type SessionItemProps = SessionEntry & {
  /** Whether this row is the currently active session */
  isSelected: boolean
  /** The currently loaded session ID (used to clear chat on delete) */
  currentSessionId: string | null
  /** Callback invoked when the row is clicked (sets selected state in parent) */
  onSessionClick: () => void
}

/**
 * SessionItem
 *
 * Single row in the `SessionsPanel` representing one chat session.
 *
 * Interactions:
 * - **Click row** — calls `useSessionLoader.getSession()` to load the session
 *   into the chat view and sets `?session=<id>` in the URL.
 * - **Delete button** (visible on hover) — opens `DeleteSessionModal`, then
 *   calls `deleteSessionAPI` and removes the session from the Zustand store.
 *   If the deleted session was active, clears the chat and resets `?session`.
 *
 * Visual state: background colour changes for selected, hovered, and default
 * states using Carbon layer tokens.
 */
const SessionItem = ({
  session_name: title,
  session_id,
  isSelected,
  currentSessionId,
  onSessionClick
}: SessionItemProps) => {
  const [agentId] = useQueryState('agent')
  const [teamId] = useQueryState('team')
  const [dbId] = useQueryState('db_id')
  const [, setSessionId] = useQueryState('session')
  const authToken = useStore((state) => state.authToken)
  const canDelete = useHasScope('sessions:delete')
  const { getSession } = useSessionLoader()
  const { selectedEndpoint, sessionsData, setSessionsData, mode } = useStore()
  const [isDeleteModalOpen, setIsDeleteModalOpen] = useState(false)
  const [isDeleting, setIsDeleting] = useState(false)
  const { clearChat } = useChatActions()
  const [isHovered, setIsHovered] = useState(false)

  const handleGetSession = async () => {
    if (!(agentId || teamId || dbId)) return
    onSessionClick()
    await getSession(
      { entityType: mode, agentId, teamId, dbId: dbId ?? '' },
      session_id
    )
    setSessionId(session_id)
  }

  const handleDeleteSession = async () => {
    if (!(agentId || teamId || dbId)) return
    setIsDeleting(true)
    try {
      const response = await deleteSessionAPI(
        selectedEndpoint,
        dbId ?? '',
        session_id,
        authToken
      )
      if (response?.ok && sessionsData) {
        setSessionsData(sessionsData.filter((s) => s.session_id !== session_id))
        if (currentSessionId === session_id) {
          setSessionId(null)
          clearChat()
        }
        toast.success('Session deleted')
      } else {
        const errorMsg = await response?.text()
        toast.error(
          `Failed to delete session: ${response?.statusText || 'Unknown error'} ${errorMsg || ''}`
        )
      }
    } catch (error) {
      toast.error(
        `Failed to delete session: ${error instanceof Error ? error.message : String(error)}`
      )
    } finally {
      setIsDeleteModalOpen(false)
      setIsDeleting(false)
    }
  }

  const truncate = (s: string, n: number) =>
    s && s.length > n ? `${s.substring(0, n)}…` : s

  return (
    <>
      <div
        onClick={handleGetSession}
        onMouseEnter={() => setIsHovered(true)}
        onMouseLeave={() => setIsHovered(false)}
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          height: '2.75rem',
          padding: '0 0.75rem',
          borderRadius: '4px',
          cursor: isSelected ? 'default' : 'pointer',
          background: isSelected
            ? 'var(--cds-layer-selected-01, #c6c6c6)'
            : isHovered
              ? 'var(--cds-layer-hover-01, #e8e8e8)'
              : 'var(--cds-layer-02, #e0e0e0)',
          transition: 'background 0.1s'
        }}
      >
        <span
          style={{
            fontSize: '0.875rem',
            fontWeight: isSelected ? 600 : 400,
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
            flex: 1
          }}
        >
          {truncate(title, 28)}
        </span>
        {canDelete && (
          <Button
            kind="ghost"
            size="sm"
            renderIcon={TrashCan}
            iconDescription="Delete session"
            hasIconOnly
            style={{
              opacity: isHovered ? 1 : 0,
              transition: 'opacity 0.2s',
              flexShrink: 0
            }}
            onClick={(e) => {
              e.stopPropagation()
              setIsDeleteModalOpen(true)
            }}
          />
        )}
      </div>
      <DeleteSessionModal
        isOpen={isDeleteModalOpen}
        onClose={() => setIsDeleteModalOpen(false)}
        onDelete={handleDeleteSession}
        isDeleting={isDeleting}
      />
    </>
  )
}

export default SessionItem
