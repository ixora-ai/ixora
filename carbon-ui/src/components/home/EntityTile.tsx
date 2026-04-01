'use client'

import { useRouter } from 'next/navigation'
import { ClickableTile, Tag } from '@carbon/react'
import { Chat } from '@carbon/icons-react'
import { getEntityIcon } from '@/lib/entityIcons'
import { useStore } from '@/store'
import type { AgentDetails, TeamDetails } from '@/types/os'

interface EntityTileProps {
  entity: AgentDetails | TeamDetails
  entityType: 'agent' | 'team'
}

export function EntityTile({ entity, entityType }: EntityTileProps) {
  const router = useRouter()
  const { setConfigEntityId, setConfigEntityType } = useStore()

  const param = entityType === 'team' ? 'team' : 'agent'
  const chatUrl = `/chat?${param}=${encodeURIComponent(entity.id)}`
  const Icon = getEntityIcon(entity.name || entity.id, entityType)

  function handleTileClick() {
    router.push(chatUrl)
  }

  function handleViewConfig(e: React.MouseEvent) {
    e.stopPropagation()
    setConfigEntityId(entity.id)
    setConfigEntityType(entityType)
    router.push('/config')
  }

  return (
    <ClickableTile
      id={`tile-${entityType}-${entity.id}`}
      onClick={handleTileClick}
      style={{
        display: 'flex',
        flexDirection: 'column',
        padding: '1.25rem',
        height: '100%',
        borderLeft: '3px solid var(--cds-border-interactive, #0f62fe)',
      }}
    >
      {/* Header: title + icon */}
      <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: '0.75rem' }}>
        <p style={{ fontSize: '0.875rem', fontWeight: 600, lineHeight: '1.25rem' }}>
          {entity.name || entity.id}
        </p>
        <Icon size={20} style={{ color: 'var(--cds-icon-secondary, #c6c6c6)', flexShrink: 0, marginTop: '0.125rem' }} />
      </div>

      {/* Description */}
      {entity.description && (
        <p style={{
          fontSize: '0.75rem',
          color: 'var(--cds-text-secondary, #c6c6c6)',
          lineHeight: '1.125rem',
          marginTop: '0.5rem',
          display: '-webkit-box',
          WebkitLineClamp: 2,
          WebkitBoxOrient: 'vertical',
          overflow: 'hidden',
        }}>
          {entity.description}
        </p>
      )}

      {/* Model tag */}
      {entity.model?.model && (
        <div style={{ marginTop: '0.75rem' }}>
          <Tag type="cool-gray" size="sm">{entity.model.model}</Tag>
        </div>
      )}

      {/* Footer */}
      <div style={{
        marginTop: 'auto',
        paddingTop: '1rem',
        borderTop: '1px solid var(--cds-border-subtle, #393939)',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'space-between',
      }}>
        <span
          role="button"
          tabIndex={0}
          onClick={handleViewConfig}
          onKeyDown={(e) => {
            if (e.key === 'Enter' || e.key === ' ') handleViewConfig(e as unknown as React.MouseEvent)
          }}
          style={{
            fontSize: '0.75rem',
            color: 'var(--cds-link-primary)',
            cursor: 'pointer',
          }}
        >
          View Config
        </span>
        <span
          role="button"
          tabIndex={0}
          onClick={(e) => {
            e.stopPropagation()
            router.push(chatUrl)
          }}
          onKeyDown={(e) => {
            if (e.key === 'Enter' || e.key === ' ') {
              e.stopPropagation()
              router.push(chatUrl)
            }
          }}
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: '0.25rem',
            fontSize: '0.75rem',
            color: 'var(--cds-link-primary)',
            cursor: 'pointer',
          }}
        >
          Chat
          <Chat size={16} />
        </span>
      </div>
    </ClickableTile>
  )
}
