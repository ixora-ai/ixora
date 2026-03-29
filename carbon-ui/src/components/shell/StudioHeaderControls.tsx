'use client'

import { useState, useRef, useEffect } from 'react'
import { Screen, UserMultiple, User, ChevronDown, Checkmark } from '@carbon/icons-react'
import { useStore } from '@/store'
import { useQueryState } from 'nuqs'

/**
 * StudioHeaderControls
 *
 * Header controls for the Studio page — endpoint selector, mode selector
 * (Agents / Teams), and agent/team selector. Mirrors the pattern used in
 * ChatHeaderControls but without session/config buttons.
 */
export default function StudioHeaderControls() {
  const {
    savedEndpoints,
    activeEndpointId,
    setActiveEndpointId,
    isEndpointActive,
    agents,
    teams
  } = useStore()

  const [studioAgentId, setStudioAgentId] = useQueryState('studio_agent')
  const [studioTeamId, setStudioTeamId] = useQueryState('studio_team')
  const [studioModeParam, setStudioModeParam] = useQueryState('studio_mode')
  const mode = (studioModeParam === 'team' ? 'team' : 'agent') as 'agent' | 'team'

  const [endpointDropdownOpen, setEndpointDropdownOpen] = useState(false)
  const [modeDropdownOpen, setModeDropdownOpen] = useState(false)
  const [entityDropdownOpen, setEntityDropdownOpen] = useState(false)

  const endpointDropdownRef = useRef<HTMLDivElement>(null)
  const modeDropdownRef = useRef<HTMLDivElement>(null)
  const entityDropdownRef = useRef<HTMLDivElement>(null)

  const activeEndpoint = savedEndpoints.find((e) => e.id === activeEndpointId)
  const selectedAgent = agents.find((a) => a.id === studioAgentId)
  const selectedTeam = teams.find((t) => t.id === studioTeamId)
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
      if (entityDropdownRef.current && !entityDropdownRef.current.contains(event.target as Node)) {
        setEntityDropdownOpen(false)
      }
    }
    document.addEventListener('mousedown', handleClickOutside)
    return () => document.removeEventListener('mousedown', handleClickOutside)
  }, [])

  const handleModeSelect = (newMode: 'agent' | 'team') => {
    setStudioModeParam(newMode === 'agent' ? null : 'team')
    setModeDropdownOpen(false)
    if (newMode === 'team') {
      setStudioAgentId(null)
    } else {
      setStudioTeamId(null)
    }
    setEntityDropdownOpen(true)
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
          onMouseEnter={(e) => { e.currentTarget.style.setProperty('background-color', 'var(--cds-layer-hover-01)') }}
          onMouseLeave={(e) => { e.currentTarget.style.setProperty('background-color', 'var(--cds-layer-01)') }}
        >
          <Screen size={20} style={{ flexShrink: 0 }} />
          <span style={{ flex: 1, textAlign: 'left' }}>{activeEndpoint?.name || 'Default'}</span>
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
              boxShadow: '0 2px 6px rgba(0,0,0,0.3)',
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
                  onClick={() => { setActiveEndpointId(endpoint.id); setEndpointDropdownOpen(false) }}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: '0.5rem',
                    padding: '0.75rem 1rem',
                    cursor: 'pointer',
                    backgroundColor: isActive ? 'var(--cds-layer-selected-01)' : 'transparent',
                    transition: 'background-color 0.11s'
                  }}
                  onMouseEnter={(e) => { if (!isActive) e.currentTarget.style.setProperty('background-color', 'var(--cds-layer-hover-01)') }}
                  onMouseLeave={(e) => { if (!isActive) e.currentTarget.style.setProperty('background-color', 'transparent') }}
                >
                  <Screen size={16} style={{ flexShrink: 0, color: 'var(--cds-text-secondary)' }} />
                  <span style={{ flex: 1, fontSize: '0.875rem', color: 'var(--cds-text-primary)' }}>{endpoint.name}</span>
                  {isActive && <Checkmark size={16} style={{ flexShrink: 0, color: '#24a148' }} />}
                </div>
              )
            })}
          </div>
        )}
      </div>

      <div style={{ width: '1px', height: '24px', backgroundColor: 'var(--cds-border-subtle-01)' }} />

      {/* Mode Selector (AGENTS / TEAMS) */}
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
          onMouseEnter={(e) => { e.currentTarget.style.setProperty('background-color', 'var(--cds-layer-hover-01)') }}
          onMouseLeave={(e) => { e.currentTarget.style.setProperty('background-color', 'transparent') }}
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
              boxShadow: '0 2px 6px rgba(0,0,0,0.3)',
              zIndex: 9999,
              minWidth: '160px',
              overflow: 'hidden'
            }}
          >
            {(['agent', 'team'] as const).map((m) => (
              <div
                key={m}
                onClick={() => handleModeSelect(m)}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: '0.5rem',
                  padding: '0.75rem 1rem',
                  cursor: 'pointer',
                  backgroundColor: mode === m ? 'var(--cds-layer-selected-01)' : 'transparent',
                  transition: 'background-color 0.11s'
                }}
                onMouseEnter={(e) => { if (mode !== m) e.currentTarget.style.setProperty('background-color', 'var(--cds-layer-hover-01)') }}
                onMouseLeave={(e) => { if (mode !== m) e.currentTarget.style.setProperty('background-color', 'transparent') }}
              >
                <span style={{ flex: 1, fontSize: '0.875rem', color: 'var(--cds-text-primary)', textTransform: 'uppercase' }}>
                  {m === 'agent' ? 'Agents' : 'Teams'}
                </span>
                {mode === m && <Checkmark size={16} style={{ flexShrink: 0, color: '#24a148' }} />}
              </div>
            ))}
          </div>
        )}
      </div>

      <div style={{ width: '1px', height: '24px', backgroundColor: 'var(--cds-border-subtle-01)' }} />

      {/* Agent/Team Selector */}
      <div ref={entityDropdownRef} style={{ position: 'relative' }}>
        <button
          onClick={() => setEntityDropdownOpen(!entityDropdownOpen)}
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
          onMouseEnter={(e) => { e.currentTarget.style.setProperty('background-color', 'var(--cds-layer-hover-01)') }}
          onMouseLeave={(e) => { e.currentTarget.style.setProperty('background-color', 'transparent') }}
        >
          <span style={{ flex: 1, textAlign: 'left' }}>
            {selectedEntity?.name || `Select ${mode}`}
          </span>
          <ChevronDown
            size={16}
            style={{
              transform: entityDropdownOpen ? 'rotate(180deg)' : 'rotate(0deg)',
              transition: 'transform 0.11s'
            }}
          />
        </button>

        {entityDropdownOpen && (
          <div
            style={{
              position: 'absolute',
              top: 'calc(100% + 4px)',
              left: 0,
              backgroundColor: 'var(--cds-layer-01)',
              border: '1px solid var(--cds-border-subtle-01)',
              borderRadius: '4px',
              boxShadow: '0 2px 6px rgba(0,0,0,0.3)',
              zIndex: 9999,
              minWidth: '300px',
              maxHeight: '400px',
              overflowY: 'auto'
            }}
          >
            {mode === 'agent'
              ? agents.map((agent) => {
                  const isSelected = agent.id === studioAgentId
                  return (
                    <div
                      key={agent.id}
                      onClick={() => {
                        setStudioAgentId(agent.id)
                        setStudioTeamId(null)
                        setEntityDropdownOpen(false)
                      }}
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        gap: '0.5rem',
                        padding: '0.75rem 1rem',
                        cursor: 'pointer',
                        backgroundColor: isSelected ? 'var(--cds-layer-selected-01)' : 'transparent',
                        transition: 'background-color 0.11s'
                      }}
                      onMouseEnter={(e) => { if (!isSelected) e.currentTarget.style.setProperty('background-color', 'var(--cds-layer-hover-01)') }}
                      onMouseLeave={(e) => { if (!isSelected) e.currentTarget.style.setProperty('background-color', 'transparent') }}
                    >
                      <User size={16} style={{ flexShrink: 0, color: 'var(--cds-text-secondary)' }} />
                      <span style={{ flex: 1, fontSize: '0.875rem', color: 'var(--cds-text-primary)', textTransform: 'uppercase' }}>
                        {agent.name}
                      </span>
                      {isSelected && <Checkmark size={16} style={{ flexShrink: 0, color: '#24a148' }} />}
                    </div>
                  )
                })
              : teams.map((team) => {
                  const isSelected = team.id === studioTeamId
                  return (
                    <div
                      key={team.id}
                      onClick={() => {
                        setStudioTeamId(team.id)
                        setStudioAgentId(null)
                        setEntityDropdownOpen(false)
                      }}
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        gap: '0.5rem',
                        padding: '0.75rem 1rem',
                        cursor: 'pointer',
                        backgroundColor: isSelected ? 'var(--cds-layer-selected-01)' : 'transparent',
                        transition: 'background-color 0.11s'
                      }}
                      onMouseEnter={(e) => { if (!isSelected) e.currentTarget.style.setProperty('background-color', 'var(--cds-layer-hover-01)') }}
                      onMouseLeave={(e) => { if (!isSelected) e.currentTarget.style.setProperty('background-color', 'transparent') }}
                    >
                      <UserMultiple size={16} style={{ flexShrink: 0, color: 'var(--cds-text-secondary)' }} />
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
    </div>
  )
}

// Made with Bob
