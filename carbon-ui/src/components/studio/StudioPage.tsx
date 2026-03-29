'use client'
import { useEffect, useState, useCallback, useRef } from 'react'
import { ContentSwitcher, Switch, Select, SelectItem } from '@carbon/react'
import { useStore } from '@/store'
import { getAgentsAPI, getTeamsAPI } from '@/api/os'
import { constructEndpointUrl } from '@/lib/constructEndpointUrl'
import type { AgentDetails, TeamDetails } from '@/types/os'
import AgentGraph from './AgentGraph'
import StudioChat from './StudioChat'
import { useStudioStream } from './useStudioStream'
import { ReactFlowProvider } from '@xyflow/react'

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
    activeEdge,
    completedEdges,
    toolCallHistory,
    content,
    status,
    statusDetail,
    error,
    sendMessage
  } = useStudioStream()

  // Fetch agents and teams on mount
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
  const [graphPct, setGraphPct] = useState(60) // percent of width for graph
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
      // Clamp between 30% and 80%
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

  // Build tool call history in the shape StudioChat expects
  const simplifiedToolCallHistory = toolCallHistory.map((tc) => ({
    tool: tc.name,
    args: tc.args as Record<string, unknown>,
    result: tc.result ?? undefined
  }))

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%' }}>
      {/* Header bar */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: '1rem',
          padding: '0.5rem 1rem',
          borderBottom: '1px solid var(--cds-border-subtle-01)',
          flexShrink: 0,
          flexWrap: 'wrap'
        }}
      >
        <span className="cds--label" style={{ margin: 0, fontWeight: 600 }}>
          Studio
        </span>

        {/* Mode toggle — Carbon ContentSwitcher */}
        <ContentSwitcher
          onChange={(e: { name?: string | number }) => {
            const val = e.name as 'agent' | 'team'
            setMode(val)
            if (val === 'agent') {
              setSelectedTeamId(null)
              if (agents.length > 0) setSelectedAgentId(agents[0].id)
            } else {
              setSelectedAgentId(null)
              if (teams.length > 0) setSelectedTeamId(teams[0].id)
            }
          }}
          selectedIndex={mode === 'agent' ? 0 : 1}
          size="sm"
        >
          <Switch name="agent" text="Agent" />
          <Switch name="team" text="Team" />
        </ContentSwitcher>

        {/* Entity selector — Carbon Select */}
        <div style={{ minWidth: '200px' }}>
          <Select
            id="studio-entity-select"
            labelText=""
            hideLabel
            size="sm"
            value={currentId || ''}
            onChange={(e: React.ChangeEvent<HTMLSelectElement>) => {
              if (mode === 'agent') setSelectedAgentId(e.target.value)
              else setSelectedTeamId(e.target.value)
            }}
            disabled={entityList.length === 0}
          >
            {entityList.length === 0 ? (
              <SelectItem
                value=""
                text={`No ${mode}s available`}
                disabled
              />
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
      </div>

      {/* Resizable split pane */}
      <div
        ref={containerRef}
        style={{ display: 'flex', flex: 1, overflow: 'hidden' }}
      >
        {/* Left: Graph */}
        <div style={{ width: `${graphPct}%`, display: 'flex', flexDirection: 'column' }}>
          <ReactFlowProvider>
            <AgentGraph
              nodeStates={nodeStates}
              activeEdge={activeEdge}
              completedEdges={completedEdges}
            />
          </ReactFlowProvider>
        </div>

        {/* Drag handle */}
        <div
          onMouseDown={handleMouseDown}
          style={{
            width: '6px',
            flexShrink: 0,
            cursor: 'col-resize',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            background: 'transparent'
          }}
          onMouseEnter={(e) => {
            ;(e.currentTarget as HTMLDivElement).style.background =
              'var(--cds-border-subtle-01)'
          }}
          onMouseLeave={(e) => {
            ;(e.currentTarget as HTMLDivElement).style.background = 'transparent'
          }}
        >
          <div
            style={{
              width: '2px',
              height: '32px',
              borderRadius: '1px',
              background: 'var(--cds-border-subtle-02)'
            }}
          />
        </div>

        {/* Right: Chat */}
        <div
          style={{
            width: `${100 - graphPct}%`,
            display: 'flex',
            flexDirection: 'column',
            overflow: 'hidden'
          }}
        >
          <StudioChat
            content={content}
            status={status}
            statusDetail={statusDetail}
            toolCallHistory={simplifiedToolCallHistory}
            error={error}
            onSend={handleSend}
            disabled={!currentId}
          />
        </div>
      </div>
    </div>
  )
}
