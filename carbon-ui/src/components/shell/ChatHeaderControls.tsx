'use client'

import { useState, useRef, useEffect } from 'react'
import { Button } from '@carbon/react'
import { Screen, UserMultiple, User, Settings, Time, Add, ChevronDown, Checkmark, GroupPresentation } from '@carbon/icons-react'
import { getEntityIcon } from '@/lib/entityIcons'
import { useStore } from '@/store'
import { useQueryState } from 'nuqs'
import useChatActions from '@/hooks/useChatActions'

interface ChatHeaderControlsProps {
  onOpenConfigModal: () => void
}

/**
 * ChatHeaderControls
 *
 * Chat-specific header controls including endpoint selector, mode selector,
 * agent/team selector, and action buttons.
 */
export default function ChatHeaderControls({ onOpenConfigModal }: ChatHeaderControlsProps) {
  const {
    savedEndpoints,
    activeEndpointId,
    setActiveEndpointId,
    isEndpointActive,
    agents,
    teams,
    mode,
    setMode,
    chatSessionsPanelOpen,
    setChatSessionsPanelOpen
  } = useStore()

  const [agentId, setAgentId] = useQueryState('agent')
  const [teamId, setTeamId] = useQueryState('team')
  const { clearChat } = useChatActions()

  const [endpointDropdownOpen, setEndpointDropdownOpen] = useState(false)
  const [modeDropdownOpen, setModeDropdownOpen] = useState(false)
  const [agentDropdownOpen, setAgentDropdownOpen] = useState(false)

  const endpointDropdownRef = useRef<HTMLDivElement>(null)
  const modeDropdownRef = useRef<HTMLDivElement>(null)
  const agentDropdownRef = useRef<HTMLDivElement>(null)

  const activeEndpoint = savedEndpoints.find((e) => e.id === activeEndpointId)
  const selectedAgent = agents.find((a) => a.id === agentId)
  const selectedTeam = teams.find((t) => t.id === teamId)
  const selectedEntity = mode === 'agent' ? selectedAgent : selectedTeam

  // Close dropdowns when clicking outside
  useEffect(() => {
    function handleClickOutside(event: MouseEvent) {
      if (endpointDropdownRef.current && !endpointDropdownRef.current.contains(event.target as Node)) {
        setEndpointDropdownOpen(false)
      }
      if (modeDropdownRef.current && !modeDropdownRef.current.contains(event.target as Node)) {
        setModeDropdownOpen(false)
      }
      if (agentDropdownRef.current && !agentDropdownRef.current.contains(event.target as Node)) {
        setAgentDropdownOpen(false)
      }
    }

    document.addEventListener('mousedown', handleClickOutside)
    return () => document.removeEventListener('mousedown', handleClickOutside)
  }, [])

  const handleEndpointSelect = (id: string) => {
    setActiveEndpointId(id)
    setEndpointDropdownOpen(false)
  }

  const handleModeSelect = (newMode: 'agent' | 'team') => {
    setMode(newMode)
    setModeDropdownOpen(false)
    // Clear the previous mode's selection so initialize() doesn't revert mode
    if (newMode === 'team') {
      setAgentId(null)
    } else {
      setTeamId(null)
    }
    // Open the agent/team dropdown after mode selection
    setAgentDropdownOpen(true)
  }

  const handleNewSession = () => {
    clearChat()
  }

  const handleToggleSessions = () => {
    setChatSessionsPanelOpen(!chatSessionsPanelOpen)
  }

  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: '1rem', padding: '0 1rem', width: '100%' }}>
      {/* Endpoint Selector */}
      <div ref={endpointDropdownRef} style={{ position: 'relative' }}>
        <button
          onClick={() => setEndpointDropdownOpen(!endpointDropdownOpen)}
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: '0.5rem',
            padding: '0.5rem 0.75rem',
            backgroundColor: 'var(--cds-layer-01)',
            border: '1px solid var(--cds-border-subtle-01)',
            borderRadius: '4px',
            color: 'var(--cds-text-primary)',
            cursor: 'pointer',
            fontSize: '0.875rem',
            fontFamily: 'IBM Plex Sans, sans-serif',
            minWidth: '140px',
            transition: 'background-color 0.11s'
          }}
          onMouseEnter={(e) => {
            e.currentTarget.style.setProperty('background-color', 'var(--cds-layer-hover-01)')
          }}
          onMouseLeave={(e) => {
            e.currentTarget.style.setProperty('background-color', 'var(--cds-layer-01)')
          }}
        >
          <Screen size={20} style={{ flexShrink: 0 }} />
          <span style={{ flex: 1, textAlign: 'left' }}>
            {activeEndpoint?.name || 'Default'}
          </span>
          <div
            style={{
              width: 8,
              height: 8,
              borderRadius: '50%',
              backgroundColor: isEndpointActive ? '#24a148' : '#da1e28',
              flexShrink: 0
            }}
          />
          <ChevronDown
            size={16}
            style={{
              flexShrink: 0,
              transform: endpointDropdownOpen ? 'rotate(180deg)' : 'rotate(0deg)',
              transition: 'transform 0.11s'
            }}
          />
        </button>

        {endpointDropdownOpen && (
          <div
            style={{
              position: 'absolute',
              top: 'calc(100% + 4px)',
              left: 0,
              backgroundColor: 'var(--cds-layer-01)',
              border: '1px solid var(--cds-border-subtle-01)',
              borderRadius: '4px',
              boxShadow: '0 2px 6px rgba(0, 0, 0, 0.3)',
              zIndex: 9999,
              minWidth: '200px',
              overflow: 'hidden'
            }}
          >
            {savedEndpoints.map((endpoint) => {
              const isActive = endpoint.id === activeEndpointId
              return (
                <div
                  key={endpoint.id}
                  onClick={() => handleEndpointSelect(endpoint.id)}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: '0.5rem',
                    padding: '0.75rem 1rem',
                    cursor: 'pointer',
                    backgroundColor: isActive ? 'var(--cds-layer-selected-01)' : 'transparent',
                    transition: 'background-color 0.11s'
                  }}
                  onMouseEnter={(e) => {
                    if (!isActive) {
                      e.currentTarget.style.setProperty('background-color', 'var(--cds-layer-hover-01)')
                    }
                  }}
                  onMouseLeave={(e) => {
                    if (!isActive) {
                      e.currentTarget.style.setProperty('background-color', 'transparent')
                    }
                  }}
                >
                  <Screen size={16} style={{ flexShrink: 0, color: 'var(--cds-text-secondary)' }} />
                  <span style={{ flex: 1, fontSize: '0.875rem', color: 'var(--cds-text-primary)' }}>
                    {endpoint.name}
                  </span>
                  {isActive && <Checkmark size={16} style={{ flexShrink: 0, color: '#24a148' }} />}
                </div>
              )
            })}
          </div>
        )}
      </div>

      <div style={{ width: '1px', height: '24px', backgroundColor: 'var(--cds-border-subtle-01)' }} />

      {/* Mode Selector (AGENTS/TEAMS) */}
      <div ref={modeDropdownRef} style={{ position: 'relative' }}>
        <button
          onClick={() => setModeDropdownOpen(!modeDropdownOpen)}
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: '0.5rem',
            padding: '0.5rem 0.75rem',
            backgroundColor: 'transparent',
            border: 'none',
            color: 'var(--cds-text-primary)',
            cursor: 'pointer',
            fontSize: '0.875rem',
            fontFamily: 'IBM Plex Sans, sans-serif',
            textTransform: 'uppercase',
            letterSpacing: '0.32px',
            transition: 'background-color 0.11s',
            borderRadius: '4px'
          }}
          onMouseEnter={(e) => {
            e.currentTarget.style.setProperty('background-color', 'var(--cds-layer-hover-01)')
          }}
          onMouseLeave={(e) => {
            e.currentTarget.style.setProperty('background-color', 'transparent')
          }}
        >
          {mode === 'agent' ? <User size={16} /> : <UserMultiple size={16} />}
          <span>{mode === 'agent' ? 'Agents' : 'Teams'}</span>
          <ChevronDown
            size={16}
            style={{
              transform: modeDropdownOpen ? 'rotate(180deg)' : 'rotate(0deg)',
              transition: 'transform 0.11s'
            }}
          />
        </button>

        {modeDropdownOpen && (
          <div
            style={{
              position: 'absolute',
              top: 'calc(100% + 4px)',
              left: 0,
              backgroundColor: 'var(--cds-layer-01)',
              border: '1px solid var(--cds-border-subtle-01)',
              borderRadius: '4px',
              boxShadow: '0 2px 6px rgba(0, 0, 0, 0.3)',
              zIndex: 9999,
              minWidth: '160px',
              overflow: 'hidden'
            }}
          >
            <div
              onClick={() => handleModeSelect('agent')}
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: '0.5rem',
                padding: '0.75rem 1rem',
                cursor: 'pointer',
                backgroundColor: mode === 'agent' ? 'var(--cds-layer-selected-01)' : 'transparent',
                transition: 'background-color 0.11s'
              }}
              onMouseEnter={(e) => {
                if (mode !== 'agent') {
                  e.currentTarget.style.setProperty('background-color', 'var(--cds-layer-hover-01)')
                }
              }}
              onMouseLeave={(e) => {
                if (mode !== 'agent') {
                  e.currentTarget.style.setProperty('background-color', 'transparent')
                }
              }}
            >
              <span style={{ flex: 1, fontSize: '0.875rem', color: 'var(--cds-text-primary)', textTransform: 'uppercase' }}>
                Agents
              </span>
              {mode === 'agent' && <Checkmark size={16} style={{ flexShrink: 0, color: '#24a148' }} />}
            </div>
            <div
              onClick={() => handleModeSelect('team')}
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: '0.5rem',
                padding: '0.75rem 1rem',
                cursor: 'pointer',
                backgroundColor: mode === 'team' ? 'var(--cds-layer-selected-01)' : 'transparent',
                transition: 'background-color 0.11s'
              }}
              onMouseEnter={(e) => {
                if (mode !== 'team') {
                  e.currentTarget.style.setProperty('background-color', 'var(--cds-layer-hover-01)')
                }
              }}
              onMouseLeave={(e) => {
                if (mode !== 'team') {
                  e.currentTarget.style.setProperty('background-color', 'transparent')
                }
              }}
            >
              <span style={{ flex: 1, fontSize: '0.875rem', color: 'var(--cds-text-primary)', textTransform: 'uppercase' }}>
                Teams
              </span>
              {mode === 'team' && <Checkmark size={16} style={{ flexShrink: 0, color: '#24a148' }} />}
            </div>
          </div>
        )}
      </div>

      <div style={{ width: '1px', height: '24px', backgroundColor: 'var(--cds-border-subtle-01)' }} />

      {/* Agent/Team Selector */}
      <div ref={agentDropdownRef} style={{ position: 'relative' }}>
        <button
          onClick={() => setAgentDropdownOpen(!agentDropdownOpen)}
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: '0.5rem',
            padding: '0.5rem 0.75rem',
            backgroundColor: 'transparent',
            border: 'none',
            color: 'var(--cds-text-primary)',
            cursor: 'pointer',
            fontSize: '0.875rem',
            fontFamily: 'IBM Plex Mono, monospace',
            textTransform: 'uppercase',
            letterSpacing: '0.32px',
            transition: 'background-color 0.11s',
            borderRadius: '4px',
            minWidth: '200px'
          }}
          onMouseEnter={(e) => {
            e.currentTarget.style.setProperty('background-color', 'var(--cds-layer-hover-01)')
          }}
          onMouseLeave={(e) => {
            e.currentTarget.style.setProperty('background-color', 'transparent')
          }}
        >
          {selectedEntity && (() => {
            const EntityIcon = getEntityIcon(selectedEntity.name || selectedEntity.id, mode as 'agent' | 'team')
            return <EntityIcon size={16} style={{ flexShrink: 0, fill: 'var(--cds-icon-secondary)' }} />
          })()}
          <span style={{ flex: 1, textAlign: 'left' }}>
            {selectedEntity?.name || `Select ${mode}`}
          </span>
          <ChevronDown
            size={16}
            style={{
              transform: agentDropdownOpen ? 'rotate(180deg)' : 'rotate(0deg)',
              transition: 'transform 0.11s'
            }}
          />
        </button>

        {agentDropdownOpen && (
          <div
            style={{
              position: 'absolute',
              top: 'calc(100% + 4px)',
              left: '-1px',
              backgroundColor: 'var(--cds-layer-01)',
              border: '1px solid var(--cds-border-subtle-01)',
              borderRadius: '4px',
              boxShadow: '0 2px 6px rgba(0, 0, 0, 0.3)',
              zIndex: 9999,
              minWidth: '300px',
              maxHeight: '400px',
              overflowY: 'auto'
            }}
          >
            {mode === 'agent'
              ? agents.map((agent) => {
                  const isSelected = agent.id === agentId
                  return (
                    <div
                      key={agent.id}
                      onClick={() => {
                        setAgentId(agent.id)
                        setTeamId(null)
                        setAgentDropdownOpen(false)
                      }}
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        gap: '0.5rem',
                        padding: '0.75rem 0.75rem',
                        cursor: 'pointer',
                        backgroundColor: isSelected ? 'var(--cds-layer-selected-01)' : 'transparent',
                        transition: 'background-color 0.11s'
                      }}
                      onMouseEnter={(e) => {
                        if (!isSelected) {
                          e.currentTarget.style.setProperty('background-color', 'var(--cds-layer-hover-01)')
                        }
                      }}
                      onMouseLeave={(e) => {
                        if (!isSelected) {
                          e.currentTarget.style.setProperty('background-color', 'transparent')
                        }
                      }}
                    >
                      {(() => { const AgentIcon = getEntityIcon(agent.name || agent.id, 'agent'); return <AgentIcon size={16} style={{ flexShrink: 0, color: 'var(--cds-text-secondary)' }} /> })()}
                      <span style={{ flex: 1, fontSize: '0.875rem', color: 'var(--cds-text-primary)', textTransform: 'uppercase' }}>
                        {agent.name}
                      </span>
                      {isSelected && <Checkmark size={16} style={{ flexShrink: 0, color: '#24a148' }} />}
                    </div>
                  )
                })
              : teams.map((team) => {
                  const isSelected = team.id === teamId
                  return (
                    <div
                      key={team.id}
                      onClick={() => {
                        setTeamId(team.id)
                        setAgentId(null)
                        setAgentDropdownOpen(false)
                      }}
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        gap: '0.5rem',
                        padding: '0.75rem 0.75rem',
                        cursor: 'pointer',
                        backgroundColor: isSelected ? 'var(--cds-layer-selected-01)' : 'transparent',
                        transition: 'background-color 0.11s'
                      }}
                      onMouseEnter={(e) => {
                        if (!isSelected) {
                          e.currentTarget.style.setProperty('background-color', 'var(--cds-layer-hover-01)')
                        }
                      }}
                      onMouseLeave={(e) => {
                        if (!isSelected) {
                          e.currentTarget.style.setProperty('background-color', 'transparent')
                        }
                      }}
                    >
                      <GroupPresentation size={16} style={{ flexShrink: 0, color: 'var(--cds-text-secondary)' }} />
                      <span style={{ flex: 1, fontSize: '0.875rem', color: 'var(--cds-text-primary)', textTransform: 'uppercase' }}>
                        {team.name}
                      </span>
                      {isSelected && <Checkmark size={16} style={{ flexShrink: 0, color: '#24a148' }} />}
                    </div>
                  )
                })}
          </div>
        )}
      </div>

      <div style={{ flex: 1 }} />

      {/* Right side buttons */}
      <Button
        kind="ghost"
        size="sm"
        renderIcon={Settings}
        onClick={onOpenConfigModal}
        disabled={!selectedEntity}
      >
        See Config
      </Button>

      <Button
        kind="ghost"
        size="sm"
        renderIcon={Time}
        onClick={handleToggleSessions}
      >
        Sessions
      </Button>

      <Button
        kind="primary"
        size="sm"
        renderIcon={Add}
        onClick={handleNewSession}
        disabled={!selectedEntity}
      >
        New Session
      </Button>
    </div>
  )
}


