'use client'

import { useRouter } from 'next/navigation'
import { ClickableTile, Tag } from '@carbon/react'
import { useStore } from '@/store'
import type { AgentDetails, TeamDetails } from '@/types/os'

/** Props for EntityTile */
interface EntityTileProps {
  /** The agent or team data to display */
  entity: AgentDetails | TeamDetails
  /** Whether this represents an agent or a team — drives the chat URL param */
  entityType: 'agent' | 'team'
}

/**
 * EntityTile
 *
 * Carbon `ClickableTile` representing a single agent or team on the Home page.
 *
 * Displays:
 * - Entity name (falls back to ID)
 * - Model name as a `Tag type="blue"` (when available)
 * - "View Config" link that navigates to `/config` for the entity
 *
 * Primary click action navigates to `/chat?agent=<id>` or `/chat?team=<id>`.
 * The "View Config" affordance uses `e.stopPropagation()` to prevent the tile
 * click from also firing.
 */
export function EntityTile({ entity, entityType }: EntityTileProps) {
  const router = useRouter()
  const { setConfigEntityId, setConfigEntityType } = useStore()

  const param = entityType === 'team' ? 'team' : 'agent'
  const chatUrl = `/chat?${param}=${encodeURIComponent(entity.id)}`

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
      style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem', padding: '1rem' }}
    >
      <p
        className="cds--label-01"
        style={{ fontWeight: 600, marginBottom: '0.25rem' }}
      >
        {entity.name || entity.id}
      </p>

      {entity.model?.model && (
        <Tag type="blue" size="sm">
          {entity.model.model}
        </Tag>
      )}

      {/* View Config link */}
      <span
        role="button"
        tabIndex={0}
        onClick={handleViewConfig}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ' ') handleViewConfig(e as unknown as React.MouseEvent)
        }}
        style={{
          marginTop: 'auto',
          paddingTop: '0.5rem',
          fontSize: '0.75rem',
          color: 'var(--cds-link-primary)',
          cursor: 'pointer',
          textDecoration: 'underline'
        }}
      >
        View Config
      </span>
    </ClickableTile>
  )
}
