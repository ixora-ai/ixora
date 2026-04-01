'use client'
import { useEffect, useCallback, useRef, useState, useMemo } from 'react'
import { useStore } from '@/store'
import { getAgentsAPI, getTeamsAPI } from '@/api/os'
import { constructEndpointUrl } from '@/lib/constructEndpointUrl'
import AgentGraph from './AgentGraph'
import StudioChat from './StudioChat'
import { useStudioStream } from '@/hooks/useStudioStream'
import { ReactFlowProvider } from '@xyflow/react'
import { useQueryState } from 'nuqs'

export default function StudioPage() {
  const selectedEndpoint = useStore((s) => s.selectedEndpoint)
  const authToken = useStore((s) => s.authToken)
  const setAgents = useStore((s) => s.setAgents)
  const setTeams = useStore((s) => s.setTeams)

  const [studioAgentId] = useQueryState('studio_agent')
  const [studioTeamId] = useQueryState('studio_team')
  const [studioModeParam] = useQueryState('studio_mode')
  const mode = (studioModeParam === 'team' ? 'team' : 'agent') as 'agent' | 'team'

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
    sendMessage,
    reset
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
      } catch {
        // Endpoint not reachable — user can configure in settings
      }
    }
    load()
  }, [selectedEndpoint, authToken, setAgents, setTeams])

  const handleSend = useCallback(
    (message: string) => {
      sendMessage(message, studioAgentId, studioTeamId, mode)
    },
    [sendMessage, studioAgentId, studioTeamId, mode]
  )

  const currentId = mode === 'agent' ? studioAgentId : studioTeamId

  const agents = useStore((s) => s.agents)
  const teams = useStore((s) => s.teams)

  const agentDisplayName = useMemo(() => {
    if (mode === 'agent' && studioAgentId) {
      const match = agents.find((a) => a.id === studioAgentId)
      return match?.name || studioAgentId
    }
    if (mode === 'team' && studioTeamId) {
      const match = teams.find((t) => t.id === studioTeamId)
      return match?.name || studioTeamId
    }
    return undefined
  }, [mode, studioAgentId, studioTeamId, agents, teams])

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
        background: 'transparent',
        overflow: 'hidden'
      }}
    >
      {/* Resizable split pane */}
      <div
        ref={containerRef}
        style={{ display: 'flex', flex: 1, overflow: 'hidden', minHeight: 0 }}
      >
        {/* Left: Graph */}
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
              toolCallHistory={toolCallHistory}
              activeEdge={activeEdge}
              completedEdges={completedEdges}
              agentName={agentDisplayName}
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
          onMouseEnter={(e) => { e.currentTarget.style.background = 'var(--cds-interactive)' }}
          onMouseLeave={(e) => { e.currentTarget.style.background = 'var(--cds-border-subtle-01)' }}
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
            onNewSession={reset}
            disabled={!currentId}
          />
        </div>
      </div>
    </div>
  )
}


