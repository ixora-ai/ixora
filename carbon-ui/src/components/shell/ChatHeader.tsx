'use client'

import { useState, useRef, useEffect } from 'react'
import {
  Header,
  HeaderMenuButton,
  HeaderName,
  HeaderGlobalBar,
  SkipToContent,
  Button,
  Modal
} from '@carbon/react'
import { Screen, UserMultiple, User, Settings, Time, Add, ChevronDown, Checkmark } from '@carbon/icons-react'
import { useStore } from '@/store'
import { useQueryState } from 'nuqs'
import useChatActions from '@/hooks/useChatActions'

/** Props for ChatHeader */
interface ChatHeaderProps {
  /** Whether the side navigation rail is currently expanded */
  isSideNavExpanded: boolean
  /** Callback to toggle side navigation expand/collapse */
  onClickSideNavExpand: () => void
}

/**
 * ChatHeader
 *
 * Specialized header for the chat page with agent/team selection,
 * configuration modal, sessions panel toggle, and new session creation.
 */
export default function ChatHeader({
  isSideNavExpanded,
  onClickSideNavExpand
}: ChatHeaderProps) {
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

  const [agentId] = useQueryState('agent')
  const [teamId] = useQueryState('team')
  const { createNewSession } = useChatActions()

  const [endpointDropdownOpen, setEndpointDropdownOpen] = useState(false)
  const [modeDropdownOpen, setModeDropdownOpen] = useState(false)
  const [agentDropdownOpen, setAgentDropdownOpen] = useState(false)
  const [configModalOpen, setConfigModalOpen] = useState(false)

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
  }

  const handleNewSession = () => {
    createNewSession()
  }

  const handleToggleSessions = () => {
    setChatSessionsPanelOpen(!chatSessionsPanelOpen)
  }

  return (
    <>
      <Header aria-label="iXora Chat">
        <SkipToContent />
        <HeaderMenuButton
          aria-label={isSideNavExpanded ? 'Close menu' : 'Open menu'}
          onClick={onClickSideNavExpand}
          isActive={isSideNavExpanded}
          aria-expanded={isSideNavExpanded}
        />
        <HeaderName href="/" prefix="">
          iXora
        </HeaderName>

        <HeaderGlobalBar>
          <div style={{ display: 'flex', alignItems: 'center', gap: '1rem', padding: '0 1rem' }}>
            {/* Endpoint Selector */}
            <div ref={endpointDropdownRef} style={{ position: 'relative' }}>
              <button
                onClick={() => setEndpointDropdownOpen(!endpointDropdownOpen)}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: '0.5rem',
                  padding: '0.5rem 0.75rem',
                  backgroundColor: '#262626',
                  border: '1px solid #393939',
                  borderRadius: '4px',
                  color: '#f4f4f4',
                  cursor: 'pointer',
                  fontSize: '0.875rem',
                  fontFamily: 'IBM Plex Sans, sans-serif',
                  minWidth: '140px',
                  transition: 'background-color 0.11s'
                }}
                onMouseEnter={(e) => {
                  e.currentTarget.style.backgroundColor = '#333333'
                }}
                onMouseLeave={(e) => {
                  e.currentTarget.style.backgroundColor = '#262626'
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
                    backgroundColor: '#262626',
                    border: '1px solid #393939',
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
                          backgroundColor: isActive ? '#333333' : 'transparent',
                          transition: 'background-color 0.11s'
                        }}
                        onMouseEnter={(e) => {
                          if (!isActive) {
                            e.currentTarget.style.backgroundColor = '#2d2d2d'
                          }
                        }}
                        onMouseLeave={(e) => {
                          if (!isActive) {
                            e.currentTarget.style.backgroundColor = 'transparent'
                          }
                        }}
                      >
                        <Screen size={16} style={{ flexShrink: 0, color: '#8d8d8d' }} />
                        <span style={{ flex: 1, fontSize: '0.875rem', color: '#f4f4f4' }}>
                          {endpoint.name}
                        </span>
                        {isActive && <Checkmark size={16} style={{ flexShrink: 0, color: '#24a148' }} />}
                      </div>
                    )
                  })}
                </div>
              )}
            </div>

            <div style={{ width: '1px', height: '24px', backgroundColor: '#393939' }} />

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
                  color: '#f4f4f4',
                  cursor: 'pointer',
                  fontSize: '0.875rem',
                  fontFamily: 'IBM Plex Sans, sans-serif',
                  textTransform: 'uppercase',
                  letterSpacing: '0.32px',
                  transition: 'background-color 0.11s',
                  borderRadius: '4px'
                }}
                onMouseEnter={(e) => {
                  e.currentTarget.style.backgroundColor = '#333333'
                }}
                onMouseLeave={(e) => {
                  e.currentTarget.style.backgroundColor = 'transparent'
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
                    backgroundColor: '#262626',
                    border: '1px solid #393939',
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
                      backgroundColor: mode === 'agent' ? '#333333' : 'transparent',
                      transition: 'background-color 0.11s'
                    }}
                    onMouseEnter={(e) => {
                      if (mode !== 'agent') {
                        e.currentTarget.style.backgroundColor = '#2d2d2d'
                      }
                    }}
                    onMouseLeave={(e) => {
                      if (mode !== 'agent') {
                        e.currentTarget.style.backgroundColor = 'transparent'
                      }
                    }}
                  >
                    <span style={{ flex: 1, fontSize: '0.875rem', color: '#f4f4f4', textTransform: 'uppercase' }}>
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
                      backgroundColor: mode === 'team' ? '#333333' : 'transparent',
                      transition: 'background-color 0.11s'
                    }}
                    onMouseEnter={(e) => {
                      if (mode !== 'team') {
                        e.currentTarget.style.backgroundColor = '#2d2d2d'
                      }
                    }}
                    onMouseLeave={(e) => {
                      if (mode !== 'team') {
                        e.currentTarget.style.backgroundColor = 'transparent'
                      }
                    }}
                  >
                    <span style={{ flex: 1, fontSize: '0.875rem', color: '#f4f4f4', textTransform: 'uppercase' }}>
                      Teams
                    </span>
                    {mode === 'team' && <Checkmark size={16} style={{ flexShrink: 0, color: '#24a148' }} />}
                  </div>
                </div>
              )}
            </div>

            <div style={{ width: '1px', height: '24px', backgroundColor: '#393939' }} />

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
                  color: '#f4f4f4',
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
                  e.currentTarget.style.backgroundColor = '#333333'
                }}
                onMouseLeave={(e) => {
                  e.currentTarget.style.backgroundColor = 'transparent'
                }}
              >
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
                    left: 0,
                    backgroundColor: '#262626',
                    border: '1px solid #393939',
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
                              window.location.href = `/?agent=${agent.id}`
                              setAgentDropdownOpen(false)
                            }}
                            style={{
                              display: 'flex',
                              alignItems: 'center',
                              gap: '0.5rem',
                              padding: '0.75rem 1rem',
                              cursor: 'pointer',
                              backgroundColor: isSelected ? '#333333' : 'transparent',
                              transition: 'background-color 0.11s'
                            }}
                            onMouseEnter={(e) => {
                              if (!isSelected) {
                                e.currentTarget.style.backgroundColor = '#2d2d2d'
                              }
                            }}
                            onMouseLeave={(e) => {
                              if (!isSelected) {
                                e.currentTarget.style.backgroundColor = 'transparent'
                              }
                            }}
                          >
                            <User size={16} style={{ flexShrink: 0, color: '#8d8d8d' }} />
                            <span style={{ flex: 1, fontSize: '0.875rem', color: '#f4f4f4', textTransform: 'uppercase' }}>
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
                              window.location.href = `/?team=${team.id}`
                              setAgentDropdownOpen(false)
                            }}
                            style={{
                              display: 'flex',
                              alignItems: 'center',
                              gap: '0.5rem',
                              padding: '0.75rem 1rem',
                              cursor: 'pointer',
                              backgroundColor: isSelected ? '#333333' : 'transparent',
                              transition: 'background-color 0.11s'
                            }}
                            onMouseEnter={(e) => {
                              if (!isSelected) {
                                e.currentTarget.style.backgroundColor = '#2d2d2d'
                              }
                            }}
                            onMouseLeave={(e) => {
                              if (!isSelected) {
                                e.currentTarget.style.backgroundColor = 'transparent'
                              }
                            }}
                          >
                            <UserMultiple size={16} style={{ flexShrink: 0, color: '#8d8d8d' }} />
                            <span style={{ flex: 1, fontSize: '0.875rem', color: '#f4f4f4', textTransform: 'uppercase' }}>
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
              onClick={() => setConfigModalOpen(true)}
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
        </HeaderGlobalBar>
      </Header>

      {/* Agent Configuration Modal */}
      <Modal
        open={configModalOpen}
        onRequestClose={() => setConfigModalOpen(false)}
        modalHeading="Agent Configuration"
        passiveModal
        size="sm"
      >
        {selectedEntity && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
            <p style={{ fontSize: '0.875rem', color: '#8d8d8d', marginBottom: '1rem' }}>
              Details for the selected {mode}.
            </p>
            
            <div style={{ display: 'grid', gridTemplateColumns: '120px 1fr', gap: '0.75rem', alignItems: 'center' }}>
              <span style={{ fontSize: '0.75rem', color: '#8d8d8d', textTransform: 'uppercase', letterSpacing: '0.32px' }}>
                Name
              </span>
              <span style={{ fontSize: '0.875rem', color: '#f4f4f4' }}>
                {selectedEntity.name}
              </span>

              <span style={{ fontSize: '0.75rem', color: '#8d8d8d', textTransform: 'uppercase', letterSpacing: '0.32px' }}>
                ID
              </span>
              <span style={{ fontSize: '0.875rem', color: '#f4f4f4', fontFamily: 'IBM Plex Mono, monospace' }}>
                {selectedEntity.id}
              </span>

              {mode === 'agent' && selectedAgent && (
                <>
                  <span style={{ fontSize: '0.75rem', color: '#8d8d8d', textTransform: 'uppercase', letterSpacing: '0.32px' }}>
                    Model
                  </span>
                  <span style={{ fontSize: '0.875rem', color: '#f4f4f4', fontFamily: 'IBM Plex Mono, monospace' }}>
                    {selectedAgent.model || 'N/A'}
                  </span>

                  <span style={{ fontSize: '0.75rem', color: '#8d8d8d', textTransform: 'uppercase', letterSpacing: '0.32px' }}>
                    Provider
                  </span>
                  <span style={{ fontSize: '0.875rem', color: '#f4f4f4' }}>
                    {selectedAgent.provider || 'N/A'}
                  </span>

                  {selectedAgent.database_id && (
                    <>
                      <span style={{ fontSize: '0.75rem', color: '#8d8d8d', textTransform: 'uppercase', letterSpacing: '0.32px' }}>
                        Database ID
                      </span>
                      <span style={{ fontSize: '0.875rem', color: '#f4f4f4', fontFamily: 'IBM Plex Mono, monospace' }}>
                        {selectedAgent.database_id}
                      </span>
                    </>
                  )}
                </>
              )}
            </div>
          </div>
        )}
      </Modal>
    </>
  )
}


