'use client'
import { useEffect, useState, useCallback, useRef } from 'react'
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

  return (
    <div className="flex h-full flex-col">
      {/* Header bar */}
      <div className="flex items-center gap-3 border-b border-border px-4 py-2">
        <span className="font-dmmono text-xs text-muted">Studio</span>

        {/* Mode toggle */}
        <div className="flex rounded border border-border">
          <button
            className={`px-3 py-1 font-dmmono text-xs transition-colors ${
              mode === 'agent'
                ? 'bg-primary/10 text-primary'
                : 'text-muted hover:text-primary'
            }`}
            onClick={() => {
              setMode('agent')
              setSelectedTeamId(null)
              if (agents.length > 0) setSelectedAgentId(agents[0].id)
            }}
          >
            Agent
          </button>
          <button
            className={`px-3 py-1 font-dmmono text-xs transition-colors ${
              mode === 'team'
                ? 'bg-primary/10 text-primary'
                : 'text-muted hover:text-primary'
            }`}
            onClick={() => {
              setMode('team')
              setSelectedAgentId(null)
              if (teams.length > 0) setSelectedTeamId(teams[0].id)
            }}
          >
            Team
          </button>
        </div>

        {/* Entity selector */}
        <select
          value={currentId || ''}
          onChange={(e) => {
            if (mode === 'agent') setSelectedAgentId(e.target.value)
            else setSelectedTeamId(e.target.value)
          }}
          className="rounded border border-border bg-background-secondary px-3 py-1 font-dmmono text-xs text-primary outline-none"
        >
          {entityList.map((entity) => (
            <option key={entity.id} value={entity.id}>
              {entity.name || entity.id}
            </option>
          ))}
          {entityList.length === 0 && (
            <option value="" disabled>
              No {mode}s available
            </option>
          )}
        </select>
      </div>

      {/* Resizable split pane */}
      <div ref={containerRef} className="flex flex-1 overflow-hidden">
        {/* Left: Graph */}
        <div className="flex flex-col" style={{ width: `${graphPct}%` }}>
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
          className="group flex w-1.5 shrink-0 cursor-col-resize items-center justify-center hover:bg-primary/5"
        >
          <div className="h-8 w-0.5 rounded-full bg-primary/20 transition-colors group-hover:bg-primary/40 group-active:bg-purple-500" />
        </div>

        {/* Right: Chat */}
        <div
          className="flex flex-col overflow-hidden"
          style={{ width: `${100 - graphPct}%` }}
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
