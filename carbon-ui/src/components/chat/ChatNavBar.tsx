'use client'

import { useEffect, useMemo } from 'react'
import { Dropdown, Button } from '@carbon/react'
import { Settings, Time, Chat } from '@carbon/icons-react'
import { useStore } from '@/store'
import { useQueryState } from 'nuqs'

interface ChatNavBarProps {
  onNewSession?: () => void
  onOpenSessions?: () => void
  onOpenConfig?: () => void
}

export default function ChatNavBar({
  onNewSession,
  onOpenSessions,
  onOpenConfig
}: ChatNavBarProps) {
  const agents = useStore((state) => state.agents)
  const teams = useStore((state) => state.teams)
  const mode = useStore((state) => state.mode)
  const isEndpointActive = useStore((state) => state.isEndpointActive)
  
  const [agentId, setAgentId] = useQueryState('agent')
  const [teamId, setTeamId] = useQueryState('team')

  // Build dropdown items based on mode
  const dropdownItems = useMemo(() => {
    if (mode === 'agent') {
      return agents.map((agent) => ({
        id: agent.id,
        text: agent.name || agent.id
      }))
    } else {
      return teams.map((team) => ({
        id: team.id,
        text: team.name || team.id
      }))
    }
  }, [mode, agents, teams])

  // Get current selection
  const currentSelection = useMemo(() => {
    const currentId = mode === 'agent' ? agentId : teamId
    const item = dropdownItems.find((item) => item.id === currentId)
    return item?.text || 'Select an agent or team'
  }, [mode, agentId, teamId, dropdownItems])

  const handleSelectionChange = ({ selectedItem }: { selectedItem: any }) => {
    if (selectedItem) {
      if (mode === 'agent') {
        setAgentId(selectedItem.id)
      } else {
        setTeamId(selectedItem.id)
      }
    }
  }

  return (
    <div
      className="chat-nav-bar"
      style={{
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'space-between',
        padding: '0.75rem 1.5rem',
        minHeight: '56px',
        gap: '1.5rem',
        backgroundColor: 'transparent',
        borderBottom: '1px solid var(--cds-border-subtle-01, #e0e0e0)',
        position: 'relative',
        zIndex: 1,
        overflow: 'hidden'
      }}
    >
      {/* Left section - Status indicator */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: '0.625rem',
          minWidth: '140px'
        }}
      >
        <div
          style={{
            width: '10px',
            height: '10px',
            borderRadius: '50%',
            backgroundColor: isEndpointActive ? '#24a148' : '#da1e28',
            boxShadow: isEndpointActive
              ? '0 0 0 2px rgba(36, 161, 72, 0.2)'
              : '0 0 0 2px rgba(218, 30, 40, 0.2)',
            transition: 'all 0.2s ease'
          }}
        />
        <span
          style={{
            fontSize: '0.875rem',
            fontWeight: 500,
            color: 'var(--cds-text-primary, #161616)',
            letterSpacing: '0.01em'
          }}
        >
          {isEndpointActive ? 'Connected' : 'Disconnected'}
        </span>
      </div>

      {/* Center section - Agent/Team selector */}
      <div
        style={{
          flex: 1,
          display: 'flex',
          justifyContent: 'center',
          maxWidth: '450px'
        }}
      >
        <Dropdown
          id="agent-team-selector"
          titleText=""
          label={currentSelection}
          items={dropdownItems}
          itemToString={(item) => (item ? item.text : '')}
          onChange={handleSelectionChange}
          size="lg"
          disabled={!isEndpointActive || dropdownItems.length === 0}
          style={{ width: '100%', minWidth: '300px' }}
        />
      </div>

      {/* Right section - Action buttons */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: '0.5rem'
        }}
      >
        <Button
          kind="ghost"
          size="md"
          renderIcon={Settings}
          iconDescription="Configuration"
          hasIconOnly
          onClick={onOpenConfig}
          tooltipPosition="bottom"
        />
        <Button
          kind="ghost"
          size="md"
          renderIcon={Time}
          iconDescription="View sessions"
          hasIconOnly
          onClick={onOpenSessions}
          tooltipPosition="bottom"
        />
        <Button
          kind="primary"
          size="md"
          onClick={onNewSession}
          style={{
            paddingLeft: '1rem',
            paddingRight: '1rem',
            display: 'flex',
            alignItems: 'center',
            gap: '0.5rem'
          }}
        >
          <Chat size={16} />
          New Session
        </Button>
      </div>
    </div>
  )
}

// Made with Bob
