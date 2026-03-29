'use client'
import { useEffect, useState, useCallback, useRef } from 'react'
import { useStore } from '@/store'
import { getAgentsAPI, getTeamsAPI } from '@/api/os'
import { constructEndpointUrl } from '@/lib/constructEndpointUrl'
import type { AgentDetails, TeamDetails } from '@/types/os'
import AgentGraph from './AgentGraph'
import StudioChat from './StudioChat'
import { useStudioStream } from '@/hooks/useStudioStream'
import { ReactFlowProvider } from '@xyflow/react'
import { Select, SelectItem, ContentSwitcher, Switch } from '@carbon/react'

export default function StudioPage() {
  const selectedEndpoint = useStore((s) => s.selectedEndpoint)
  const authToken = useStore((s) => s.authToken)

  const [agents, setAgents] = useState<AgentDetails[]>([])
  const [teams, setTeams] = useState<TeamDetails[]>([])
  const [selectedAgentId, setSelectedAgentId] = useState<string | null>(null)
  const [selectedTeamId, setSelectedTeamId] = useState<string | null>(null)
  const [mode, setMode] = useState<'agent' | 'team'>('agent')

  const {
    nodeStates,
    toolNodes,
    activeEdge,
    completedEdges,
    toolCallHistory,
    content,
    status,
    statusDetail,
    error,
    sendMessage
  } = useStudioStream()

  useEffect(() => {
    const load = async () => {
      const endpoint = constructEndpointUrl(selectedEndpoint)
      try {
        const [a, t] = await Promise.all([
          getAgentsAPI(endpoint, authToken),
          getTeamsAPI(endpoint, authToken)
        ])
        setAgents(a)
        setTeams(t)
        if (a.length > 0 && !selectedAgentId) {
          setSelectedAgentId(a[0].id)
        }
      } catch {
        // Endpoint not reachable — user can configure in settings
      }
    }
    load()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedEndpoint, authToken])

  const handleSend = useCallback(
    (message: string) => {
      sendMessage(message, selectedAgentId, selectedTeamId, mode)
    },
    [sendMessage, selectedAgentId, selectedTeamId, mode]
  )

  const currentId = mode === 'agent' ? selectedAgentId : selectedTeamId
  const entityList = mode === 'agent' ? agents : teams

  // --- Resizable split pane ---
  const containerRef = useRef<HTMLDivElement>(null)
  const [graphPct, setGraphPct] = useState(60)
  const isDragging = useRef(false)

  const handleMouseDown = useCallback(() => {
    isDragging.current = true
    document.body.style.cursor = 'col-resize'
    document.body.style.userSelect = 'none'
  }, [])

  useEffect(() => {
    const handleMouseMove = (e: MouseEvent) => {
      if (!isDragging.current || !containerRef.current) return
      const rect = containerRef.current.getBoundingClientRect()
      const pct = ((e.clientX - rect.left) / rect.width) * 100
      setGraphPct(Math.min(80, Math.max(30, pct)))
    }
    const handleMouseUp = () => {
      if (isDragging.current) {
        isDragging.current = false
        document.body.style.cursor = ''
        document.body.style.userSelect = ''
      }
    }
    window.addEventListener('mousemove', handleMouseMove)
    window.addEventListener('mouseup', handleMouseUp)
    return () => {
      window.removeEventListener('mousemove', handleMouseMove)
      window.removeEventListener('mouseup', handleMouseUp)
    }
  }, [])

  return (
    // Fixed layout matching ChatPage pattern — escapes Carbon Content's padding
    // height is explicit (not just bottom:0) to ensure the flex chain has a defined size
    <div
      style={{
        position: 'fixed',
        top: '48px',
        left: '48px',
        right: 0,
        bottom: 0,
        height: 'calc(100vh - 48px)',
        display: 'flex',
        flexDirection: 'column',
        background: 'var(--cds-background)',
        overflow: 'hidden'
      }}
    >
      {/* Header bar */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: '0.75rem',
          padding: '0 1rem',
          borderBottom: '1px solid var(--cds-border-subtle-01)',
          background: 'var(--cds-layer-01)',
          flexShrink: 0,
          minHeight: '3rem'
        }}
      >
        <span
          style={{
            fontSize: '0.875rem',
            fontWeight: 500,
            color: 'var(--cds-text-primary)',
            whiteSpace: 'nowrap'
          }}
        >
          Studio
        </span>

        {/* Carbon ContentSwitcher has width:100% in its CSS — wrap in a shrink div to constrain it */}
        <div style={{ flexShrink: 0 }}>
          <ContentSwitcher
            selectedIndex={mode === 'agent' ? 0 : 1}
            onChange={(e) => {
              const newMode = e.index === 0 ? 'agent' : 'team'
              setMode(newMode)
              if (newMode === 'agent') {
                setSelectedTeamId(null)
                if (agents.length > 0) setSelectedAgentId(agents[0].id)
              } else {
                setSelectedAgentId(null)
                if (teams.length > 0) setSelectedTeamId(teams[0].id)
              }
            }}
            size="sm"
            className="!w-auto"
          >
            <Switch name="agent" text="Agent" />
            <Switch name="team" text="Team" />
          </ContentSwitcher>
        </div>

        {/* inline Select — borderless toolbar variant, no form-item margin */}
        <Select
          id="entity-select"
          labelText="Entity"
          inline
          value={currentId || ''}
          onChange={(e) => {
            if (mode === 'agent') setSelectedAgentId(e.target.value)
            else setSelectedTeamId(e.target.value)
          }}
          size="sm"
        >
          {entityList.length === 0 ? (
            <SelectItem value="" text={`No ${mode}s available`} />
          ) : (
            entityList.map((entity) => (
              <SelectItem
                key={entity.id}
                value={entity.id}
                text={entity.name || entity.id}
              />
            ))
          )}
        </Select>
      </div>

      {/* Resizable split pane */}
      <div
        ref={containerRef}
        style={{ display: 'flex', flex: 1, overflow: 'hidden', minHeight: 0 }}
      >
        {/* Left: Graph — height:100% ensures ReactFlow fills the flex-row cell */}
        <div
          style={{
            display: 'flex',
            flexDirection: 'column',
            width: `${graphPct}%`,
            height: '100%',
            minWidth: 0
          }}
        >
          <ReactFlowProvider>
            <AgentGraph
              nodeStates={nodeStates}
              toolNodes={toolNodes}
              activeEdge={activeEdge}
              completedEdges={completedEdges}
            />
          </ReactFlowProvider>
        </div>

        {/* Drag handle */}
        <div
          onMouseDown={handleMouseDown}
          style={{
            width: '4px',
            flexShrink: 0,
            cursor: 'col-resize',
            background: 'var(--cds-border-subtle-01)',
            transition: 'background 0.15s'
          }}
          onMouseEnter={(e) => {
            e.currentTarget.style.background = 'var(--cds-interactive)'
          }}
          onMouseLeave={(e) => {
            e.currentTarget.style.background = 'var(--cds-border-subtle-01)'
          }}
        />

        {/* Right: Chat */}
        <div
          style={{
            display: 'flex',
            flexDirection: 'column',
            width: `${100 - graphPct}%`,
            height: '100%',
            overflow: 'hidden',
            minWidth: 0
          }}
        >
          <StudioChat
            content={content}
            status={status}
            statusDetail={statusDetail}
            toolCallHistory={toolCallHistory}
            error={error}
            onSend={handleSend}
            disabled={!currentId}
          />
        </div>
      </div>
    </div>
  )
}

// Made with Bob
