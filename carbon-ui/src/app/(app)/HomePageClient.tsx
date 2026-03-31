'use client'

import { useEffect } from 'react'
import { SkeletonText, Tile, Layer } from '@carbon/react'
import { useStore } from '@/store'
import useChatActions from '@/hooks/useChatActions'
import { CollapsibleSection } from '@/components/home/CollapsibleSection'
import { EntityTile } from '@/components/home/EntityTile'

export default function HomePageClient() {
  const { agents, teams, hydrated, selectedEndpoint, isEndpointLoading, isEndpointActive } = useStore()
  const { initialize } = useChatActions()

  useEffect(() => {
    if (hydrated) initialize()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedEndpoint, hydrated])

  if (isEndpointLoading) {
    return (
      <div style={{ height: '100%', overflowY: 'auto', padding: '2rem' }}>
        <SkeletonSection count={3} />
        <div style={{ marginTop: '1.5rem' }}>
          <SkeletonSection count={2} />
        </div>
      </div>
    )
  }

  const hasAgents = agents.length > 0
  const hasTeams = teams.length > 0

  // Show blank state if endpoint is disconnected or no agents/teams found
  if (!isEndpointActive || (!hasAgents && !hasTeams)) {
    return (
      <Layer>
        <div
          style={{
            display: 'flex',
            height: '100%',
            alignItems: 'center',
            justifyContent: 'center',
            flexDirection: 'column',
            gap: '0.5rem',
            textAlign: 'center',
            padding: '2rem'
          }}
        >
          <p className="cds--heading-03">Welcome to iXora</p>
          <p className="cds--body-01" style={{ color: 'var(--cds-text-secondary)' }}>
            {!isEndpointActive
              ? 'AgentOS is disconnected. Please connect to an endpoint to get started.'
              : 'No agents or teams found. Connect an AgentOS endpoint to get started.'}
          </p>
        </div>
      </Layer>
    )
  }

  return (
    <div style={{ height: '100%', overflowY: 'auto', padding: '2rem' }}>
      <div style={{ display: 'flex', flexDirection: 'column', gap: '1.5rem' }}>
        {hasAgents && (
          <CollapsibleSection title="Agents" count={agents.length} defaultOpen>
            <div style={{
              display: 'flex',
              flexWrap: 'wrap',
              gap: '1rem',
              marginTop: '0.5rem',
            }}>
              {agents.map((agent) => (
                <div key={agent.id} style={{ flex: '1 1 16rem', maxWidth: '24rem' }}>
                  <EntityTile entity={agent} entityType="agent" />
                </div>
              ))}
            </div>
          </CollapsibleSection>
        )}

        {hasTeams && (
          <CollapsibleSection title="Teams" count={teams.length} defaultOpen>
            <div style={{
              display: 'flex',
              flexWrap: 'wrap',
              gap: '1rem',
              marginTop: '0.5rem',
            }}>
              {teams.map((team) => (
                <div key={team.id} style={{ flex: '1 1 16rem', maxWidth: '24rem' }}>
                  <EntityTile entity={team} entityType="team" />
                </div>
              ))}
            </div>
          </CollapsibleSection>
        )}
      </div>
    </div>
  )
}

function SkeletonSection({ count }: { count: number }) {
  return (
    <div>
      <div style={{ marginBottom: '1rem' }}>
        <SkeletonText heading width="8rem" />
      </div>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: '1rem' }}>
        {Array.from({ length: count }).map((_, i) => (
          <div key={i} style={{ flex: '1 1 16rem', maxWidth: '24rem' }}>
            <Tile style={{ height: '6rem' }}>
              <SkeletonText />
            </Tile>
          </div>
        ))}
      </div>
    </div>
  )
}
