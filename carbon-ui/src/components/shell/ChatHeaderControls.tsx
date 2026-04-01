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

/* Shared dropdown menu styles */
const dropdownMenuStyle: React.CSSProperties = {
  position: 'absolute',
  top: 'calc(100% + 4px)',
  left: 0,
  backgroundColor: 'var(--cds-layer-01)',
  border: '1px solid var(--cds-border-subtle-01)',
  borderRadius: '4px',
  boxShadow: '0 2px 6px rgba(0, 0, 0, 0.3)',
  zIndex: 9999,
  minWidth: '200px',
  maxHeight: '400px',
  overflowY: 'auto',
}

/* Shared dropdown item styles */
function dropdownItemStyle(isActive: boolean): React.CSSProperties {
  return {
    display: 'flex',
    alignItems: 'center',
    gap: '0.5rem',
    padding: '0.625rem 0.75rem',
    cursor: 'pointer',
    backgroundColor: isActive ? 'var(--cds-layer-selected-01)' : 'transparent',
    transition: 'background-color 0.11s',
    fontSize: '0.875rem',
    color: 'var(--cds-text-primary)',
  }
}

/* Shared header button styles */
const headerBtnStyle: React.CSSProperties = {
  display: 'flex',
  alignItems: 'center',
  gap: '0.5rem',
  padding: '0.375rem 0.625rem',
  backgroundColor: 'transparent',
  border: 'none',
  borderRadius: '4px',
  color: 'var(--cds-text-primary)',
  cursor: 'pointer',
  fontSize: '0.8125rem',
  fontFamily: 'IBM Plex Sans, sans-serif',
  whiteSpace: 'nowrap',
  transition: 'background-color 0.11s',
  height: '2rem',
}

function hoverIn(e: React.MouseEvent<HTMLElement>) {
  e.currentTarget.style.setProperty('background-color', 'var(--cds-layer-hover-01)')
}
function hoverOut(e: React.MouseEvent<HTMLElement>) {
  e.currentTarget.style.setProperty('background-color', 'transparent')
}
function hoverOutLayer(e: React.MouseEvent<HTMLElement>) {
  e.currentTarget.style.setProperty('background-color', 'var(--cds-layer-01)')
}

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

  const [endpointOpen, setEndpointOpen] = useState(false)
  const [modeOpen, setModeOpen] = useState(false)
  const [agentOpen, setAgentOpen] = useState(false)

  const endpointRef = useRef<HTMLDivElement>(null)
  const modeRef = useRef<HTMLDivElement>(null)
  const agentRef = useRef<HTMLDivElement>(null)

  const activeEndpoint = savedEndpoints.find((e) => e.id === activeEndpointId)
  const selectedAgent = agents.find((a) => a.id === agentId)
  const selectedTeam = teams.find((t) => t.id === teamId)
  const selectedEntity = mode === 'agent' ? selectedAgent : selectedTeam

  // Close all dropdowns on outside click
  useEffect(() => {
    function handleClickOutside(event: MouseEvent) {
      const target = event.target as Node
      if (endpointRef.current && !endpointRef.current.contains(target)) setEndpointOpen(false)
      if (modeRef.current && !modeRef.current.contains(target)) setModeOpen(false)
      if (agentRef.current && !agentRef.current.contains(target)) setAgentOpen(false)
    }
    document.addEventListener('mousedown', handleClickOutside)
    return () => document.removeEventListener('mousedown', handleClickOutside)
  }, [])

  return (
    <div className="chat-header-controls">
      {/* ── Left group: endpoint, mode, agent ── */}
      <div className="chat-header-left">
        {/* Endpoint */}
        <div ref={endpointRef} style={{ position: 'relative' }}>
          <button
            onClick={() => setEndpointOpen(!endpointOpen)}
            style={{
              ...headerBtnStyle,
              backgroundColor: 'var(--cds-layer-01)',
              border: '1px solid var(--cds-border-subtle-01)',
            }}
            onMouseEnter={(e) => e.currentTarget.style.setProperty('background-color', 'var(--cds-layer-hover-01)')}
            onMouseLeave={hoverOutLayer}
          >
            <Screen size={16} />
            <span className="endpoint-name-text">{activeEndpoint?.name || 'Default'}</span>
            <span style={{ width: 8, height: 8, borderRadius: '50%', backgroundColor: isEndpointActive ? '#24a148' : '#da1e28' }} />
            <ChevronDown size={14} style={{ transform: endpointOpen ? 'rotate(180deg)' : 'none', transition: 'transform 0.11s' }} />
          </button>

          {endpointOpen && (
            <div style={dropdownMenuStyle}>
              {savedEndpoints.map((ep) => {
                const active = ep.id === activeEndpointId
                return (
                  <div
                    key={ep.id}
                    onClick={() => { setActiveEndpointId(ep.id); setEndpointOpen(false) }}
                    style={dropdownItemStyle(active)}
                    onMouseEnter={(e) => { if (!active) hoverIn(e) }}
                    onMouseLeave={(e) => { if (!active) e.currentTarget.style.backgroundColor = 'transparent' }}
                  >
                    <Screen size={16} style={{ flexShrink: 0, color: 'var(--cds-text-secondary)' }} />
                    <span style={{ flex: 1 }}>{ep.name}</span>
                    {active && <Checkmark size={16} style={{ color: '#24a148' }} />}
                  </div>
                )
              })}
            </div>
          )}
        </div>

        <span className="chat-header-divider" />

        {/* Mode (Agents / Teams) */}
        <div ref={modeRef} style={{ position: 'relative' }}>
          <button
            onClick={() => setModeOpen(!modeOpen)}
            style={{ ...headerBtnStyle, textTransform: 'uppercase', letterSpacing: '0.32px' }}
            onMouseEnter={hoverIn}
            onMouseLeave={hoverOut}
          >
            {mode === 'agent' ? <User size={16} /> : <UserMultiple size={16} />}
            <span>{mode === 'agent' ? 'Agents' : 'Teams'}</span>
            <ChevronDown size={14} style={{ transform: modeOpen ? 'rotate(180deg)' : 'none', transition: 'transform 0.11s' }} />
          </button>

          {modeOpen && (
            <div style={{ ...dropdownMenuStyle, minWidth: '150px' }}>
              {(['agent', 'team'] as const).map((m) => {
                const active = mode === m
                return (
                  <div
                    key={m}
                    onClick={() => {
                      setMode(m)
                      setModeOpen(false)
                      if (m === 'team') setAgentId(null); else setTeamId(null)
                      setAgentOpen(true)
                    }}
                    style={{ ...dropdownItemStyle(active), textTransform: 'uppercase' }}
                    onMouseEnter={(e) => { if (!active) hoverIn(e) }}
                    onMouseLeave={(e) => { if (!active) e.currentTarget.style.backgroundColor = 'transparent' }}
                  >
                    <span style={{ flex: 1 }}>{m === 'agent' ? 'Agents' : 'Teams'}</span>
                    {active && <Checkmark size={16} style={{ color: '#24a148' }} />}
                  </div>
                )
              })}
            </div>
          )}
        </div>

        <span className="chat-header-divider" />

        {/* Agent / Team selector */}
        <div ref={agentRef} style={{ position: 'relative' }}>
          <button
            onClick={() => setAgentOpen(!agentOpen)}
            style={{
              ...headerBtnStyle,
              fontFamily: 'IBM Plex Mono, monospace',
              textTransform: 'uppercase',
              letterSpacing: '0.32px',
              maxWidth: '280px',
            }}
            onMouseEnter={hoverIn}
            onMouseLeave={hoverOut}
          >
            {selectedEntity && (() => {
              const Icon = getEntityIcon(selectedEntity.name || selectedEntity.id, mode as 'agent' | 'team')
              return <Icon size={16} style={{ flexShrink: 0, fill: 'var(--cds-icon-secondary)' }} />
            })()}
            <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', minWidth: 0 }}>
              {selectedEntity?.name || `Select ${mode}`}
            </span>
            <ChevronDown size={14} style={{ flexShrink: 0, transform: agentOpen ? 'rotate(180deg)' : 'none', transition: 'transform 0.11s' }} />
          </button>

          {agentOpen && (
            <div style={{ ...dropdownMenuStyle, minWidth: '300px' }}>
              {(mode === 'agent' ? agents : teams).map((entity) => {
                const isSelected = entity.id === (mode === 'agent' ? agentId : teamId)
                const Icon = mode === 'agent'
                  ? getEntityIcon(entity.name || entity.id, 'agent')
                  : GroupPresentation
                return (
                  <div
                    key={entity.id}
                    onClick={() => {
                      const currentId = mode === 'agent' ? agentId : teamId
                      if (entity.id !== currentId) clearChat()
                      if (mode === 'agent') { setAgentId(entity.id); setTeamId(null) }
                      else { setTeamId(entity.id); setAgentId(null) }
                      setAgentOpen(false)
                    }}
                    style={{ ...dropdownItemStyle(isSelected), textTransform: 'uppercase' }}
                    onMouseEnter={(e) => { if (!isSelected) hoverIn(e) }}
                    onMouseLeave={(e) => { if (!isSelected) e.currentTarget.style.backgroundColor = 'transparent' }}
                  >
                    <Icon size={16} style={{ flexShrink: 0, color: 'var(--cds-text-secondary)' }} />
                    <span style={{ flex: 1 }}>{entity.name}</span>
                    {isSelected && <Checkmark size={16} style={{ flexShrink: 0, color: '#24a148' }} />}
                  </div>
                )
              })}
            </div>
          )}
        </div>
      </div>

      {/* ── Right group: config, sessions, new ── */}
      <div className="chat-header-right">
        <Button kind="ghost" size="sm" renderIcon={Settings} onClick={onOpenConfigModal} disabled={!selectedEntity}>
          See Config
        </Button>
        <Button kind="ghost" size="sm" renderIcon={Time} onClick={() => setChatSessionsPanelOpen(!chatSessionsPanelOpen)}>
          Sessions
        </Button>
        <Button kind="primary" size="sm" renderIcon={Add} onClick={() => clearChat()} disabled={!selectedEntity}>
          New Session
        </Button>
      </div>
    </div>
  )
}
