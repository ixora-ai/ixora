'use client'

import { Modal } from '@carbon/react'
import { useStore } from '@/store'
import { useQueryState } from 'nuqs'

interface AgentConfigModalProps {
  open: boolean
  onClose: () => void
}

/**
 * AgentConfigModal
 *
 * Modal displaying configuration details for the selected agent or team.
 */
export default function AgentConfigModal({ open, onClose }: AgentConfigModalProps) {
  const { agents, teams, mode } = useStore()
  const [agentId] = useQueryState('agent')
  const [teamId] = useQueryState('team')

  const selectedAgent = agents.find((a) => a.id === agentId)
  const selectedTeam = teams.find((t) => t.id === teamId)
  const selectedEntity = mode === 'agent' ? selectedAgent : selectedTeam

  return (
    <Modal
      open={open}
      onRequestClose={onClose}
      modalHeading="Agent Configuration"
      passiveModal
      size="sm"
    >
      {selectedEntity && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
          <p style={{ fontSize: '0.875rem', color: 'var(--cds-text-secondary)', marginBottom: '1rem' }}>
            Details for the selected {mode}.
          </p>

          <div style={{ display: 'grid', gridTemplateColumns: '120px 1fr', gap: '0.75rem', alignItems: 'center' }}>
            <span style={{ fontSize: '0.75rem', color: 'var(--cds-text-secondary)', textTransform: 'uppercase', letterSpacing: '0.32px' }}>
              Name
            </span>
            <span style={{ fontSize: '0.875rem', color: 'var(--cds-text-primary)' }}>
              {selectedEntity.name}
            </span>

            <span style={{ fontSize: '0.75rem', color: 'var(--cds-text-secondary)', textTransform: 'uppercase', letterSpacing: '0.32px' }}>
              ID
            </span>
            <span style={{ fontSize: '0.875rem', color: 'var(--cds-text-primary)', fontFamily: 'IBM Plex Mono, monospace' }}>
              {selectedEntity.id}
            </span>

            {mode === 'agent' && selectedAgent && (
              <>
                <span style={{ fontSize: '0.75rem', color: 'var(--cds-text-secondary)', textTransform: 'uppercase', letterSpacing: '0.32px' }}>
                  Model
                </span>
                <span style={{ fontSize: '0.875rem', color: 'var(--cds-text-primary)', fontFamily: 'IBM Plex Mono, monospace' }}>
                  {selectedAgent.model?.model || 'N/A'}
                </span>

                <span style={{ fontSize: '0.75rem', color: 'var(--cds-text-secondary)', textTransform: 'uppercase', letterSpacing: '0.32px' }}>
                  Provider
                </span>
                <span style={{ fontSize: '0.875rem', color: 'var(--cds-text-primary)' }}>
                  {selectedAgent.model?.provider || 'N/A'}
                </span>

                {selectedAgent.db_id && (
                  <>
                    <span style={{ fontSize: '0.75rem', color: 'var(--cds-text-secondary)', textTransform: 'uppercase', letterSpacing: '0.32px' }}>
                      Database ID
                    </span>
                    <span style={{ fontSize: '0.875rem', color: 'var(--cds-text-primary)', fontFamily: 'IBM Plex Mono, monospace' }}>
                      {selectedAgent.db_id}
                    </span>
                  </>
                )}
              </>
            )}
          </div>
        </div>
      )}
    </Modal>
  )
}

// Made with Bob
