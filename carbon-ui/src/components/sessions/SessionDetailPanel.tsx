'use client'

import React from 'react'
import { Button, Tabs, TabList, Tab, TabPanels, TabPanel, Modal } from '@carbon/react'
import { Close, TrashCan } from '@carbon/icons-react'
import { useStore } from '@/store'
import { useHasScope } from '@/hooks/useHasScope'
import { useSessionDetail } from '@/hooks/useSessionDetail'
import { deleteSessionAPI } from '@/api/os'
import { DetailsTab } from './tabs/DetailsTab'
import { RunsTab } from './tabs/RunsTab'
import { MetricsTab } from './tabs/MetricsTab'
import type { SessionEntry } from '@/types/os'

// deleteSessionAPI signature: (base, dbId, sessionId, authToken)

/** Props for SessionDetailPanel */
interface SessionDetailPanelProps {
  /** Full list of session entries (used to resolve the active session entry by ID) */
  sessions: SessionEntry[]
  /** Called after a successful delete to trigger parent data refresh */
  onDeleteComplete: () => void
}

/**
 * SessionDetailPanel
 *
 * Right-side 480px flex-sibling panel that appears when a session row is
 * clicked in `SessionsTable`. Visibility driven by `sessionDetailOpen` in the
 * Zustand store.
 *
 * Features a Carbon `Tabs` layout with three panels:
 * - **Details** — session metadata as `StructuredList` (via `DetailsTab`)
 * - **Runs** — run history with messages as `Accordion` (via `RunsTab`)
 * - **Metrics** — aggregate token counts and duration (via `MetricsTab`)
 *
 * Includes a Delete button in the panel header that opens a Carbon danger
 * `Modal` with confirm / cancel actions.
 *
 * Session data is fetched via `useSessionDetail` hook when `activeSessionId`
 * changes. The `db_id` is resolved at delete-time from the agent or team
 * linked to the session.
 *
 * Returns `null` when `sessionDetailOpen` is `false`.
 */
export function SessionDetailPanel({
  sessions,
  onDeleteComplete
}: SessionDetailPanelProps) {
  const sessionDetailOpen = useStore((state) => state.sessionDetailOpen)
  const setSessionDetailOpen = useStore((state) => state.setSessionDetailOpen)
  const activeSessionId = useStore((state) => state.activeSessionId)
  const setActiveSessionId = useStore((state) => state.setActiveSessionId)
  const selectedEndpoint = useStore((state) => state.selectedEndpoint)
  const authToken = useStore((state) => state.authToken)
  const canDelete = useHasScope('sessions:delete')

  const agents = useStore((state) => state.agents)
  const teams = useStore((state) => state.teams)

  const [deleteModalOpen, setDeleteModalOpen] = React.useState(false)
  const [isDeleting, setIsDeleting] = React.useState(false)

  // Look up the active session entry from the sessions list
  const activeSessionEntry = React.useMemo(
    () => sessions.find((s) => s.session_id === activeSessionId) ?? null,
    [sessions, activeSessionId]
  )

  const { sessionData, loading } = useSessionDetail(
    activeSessionId,
    activeSessionEntry
  )

  const handleClose = () => {
    setSessionDetailOpen(false)
    setActiveSessionId(null)
  }

  const handleDelete = async () => {
    if (!activeSessionId) return
    setIsDeleting(true)
    try {
      // Resolve dbId from agent or team
      const agent = activeSessionEntry?.agent_id
        ? agents.find((a) => a.id === activeSessionEntry.agent_id)
        : undefined
      const team = activeSessionEntry?.team_id
        ? teams.find((t) => t.id === activeSessionEntry.team_id)
        : undefined
      const dbId = agent?.db_id || team?.db_id || ''
      await deleteSessionAPI(selectedEndpoint, dbId, activeSessionId, authToken)
      setDeleteModalOpen(false)
      setSessionDetailOpen(false)
      setActiveSessionId(null)
      onDeleteComplete()
    } catch (err) {
      console.error('Error deleting session:', err)
    } finally {
      setIsDeleting(false)
    }
  }

  if (!sessionDetailOpen) return null

  const sessionName =
    sessionData?.session_name ||
    activeSessionEntry?.session_name ||
    'Session Details'

  return (
    <>
      <div
        style={{
          width: '480px',
          flexShrink: 0,
          display: 'flex',
          flexDirection: 'column',
          height: '100%',
          borderLeft: '1px solid var(--cds-border-subtle-01)',
          background: 'var(--cds-layer-01)'
        }}
      >
        {/* Header */}
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            padding: '0.75rem 1rem',
            borderBottom: '1px solid var(--cds-border-subtle-01)',
            flexShrink: 0,
            gap: '0.5rem'
          }}
        >
          <span
            style={{
              fontWeight: 500,
              fontSize: '0.875rem',
              flex: 1,
              overflow: 'hidden',
              textOverflow: 'ellipsis',
              whiteSpace: 'nowrap'
            }}
          >
            {sessionName}
          </span>
          <div style={{ display: 'flex', alignItems: 'center', gap: '0.25rem', flexShrink: 0 }}>
            {canDelete && (
              <Button
                kind="danger--ghost"
                renderIcon={TrashCan}
                iconDescription="Delete session"
                hasIconOnly
                size="sm"
                onClick={() => setDeleteModalOpen(true)}
                disabled={!activeSessionId}
              />
            )}
            <Button
              kind="ghost"
              renderIcon={Close}
              iconDescription="Close panel"
              hasIconOnly
              size="sm"
              onClick={handleClose}
            />
          </div>
        </div>

        {/* Tabs */}
        <div style={{ flex: 1, display: 'flex', flexDirection: 'column', overflow: 'hidden' }}>
          <Tabs>
            <TabList aria-label="Session detail tabs">
              <Tab>Details</Tab>
              <Tab>Runs</Tab>
              <Tab>Metrics</Tab>
            </TabList>
            <div style={{ flex: 1, overflowY: 'auto' }}>
              <TabPanels>
                <TabPanel style={{ padding: 0 }}>
                  <DetailsTab sessionData={sessionData} />
                </TabPanel>
                <TabPanel style={{ padding: 0 }}>
                  <RunsTab sessionData={sessionData} loading={loading} />
                </TabPanel>
                <TabPanel style={{ padding: 0 }}>
                  <MetricsTab sessionData={sessionData} />
                </TabPanel>
              </TabPanels>
            </div>
          </Tabs>
        </div>
      </div>

      {/* Delete confirmation modal */}
      <Modal
        open={deleteModalOpen}
        danger
        modalHeading="Delete Session"
        primaryButtonText={isDeleting ? 'Deleting...' : 'Delete'}
        secondaryButtonText="Cancel"
        onRequestClose={() => setDeleteModalOpen(false)}
        onRequestSubmit={handleDelete}
        primaryButtonDisabled={isDeleting}
      >
        <p>
          Are you sure you want to delete{' '}
          <strong>&quot;{sessionName}&quot;</strong>? This action cannot be
          undone.
        </p>
      </Modal>
    </>
  )
}
