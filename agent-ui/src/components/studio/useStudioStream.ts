'use client'
import { useCallback, useState, useRef } from 'react'
import { useStore } from '@/store'
import { APIRoutes } from '@/api/routes'
import { RunEvent, type RunResponse } from '@/types/os'
import { constructEndpointUrl } from '@/lib/constructEndpointUrl'
import useAIResponseStream from '@/hooks/useAIResponseStream'

export type NodeId = '__start__' | 'agent' | 'tools' | '__end__'
export type EdgeId = 'start-agent' | 'agent-tools' | 'tools-agent' | 'agent-end'
export type NodeState = 'idle' | 'active' | 'completed'
export type StudioStatus =
  | 'idle'
  | 'thinking'
  | 'calling_tool'
  | 'complete'
  | 'error'

export interface ToolCallEntry {
  id: string
  name: string
  args: Record<string, string>
  result: string | null
  error: boolean
  duration: number | null
  status: 'running' | 'completed' | 'error'
}

interface StudioStreamState {
  nodeStates: Record<NodeId, NodeState>
  activeEdge: EdgeId | null
  completedEdges: Set<EdgeId>
  toolCallHistory: ToolCallEntry[]
  content: string
  status: StudioStatus
  statusDetail: string
  error: string | null
}

const initialNodeStates: Record<NodeId, NodeState> = {
  __start__: 'idle',
  agent: 'idle',
  tools: 'idle',
  __end__: 'idle'
}

const initialState: StudioStreamState = {
  nodeStates: { ...initialNodeStates },
  activeEdge: null,
  completedEdges: new Set(),
  toolCallHistory: [],
  content: '',
  status: 'idle',
  statusDetail: '',
  error: null
}

export function useStudioStream() {
  const [state, setState] = useState<StudioStreamState>({ ...initialState })
  const lastContentRef = useRef('')
  const selectedEndpoint = useStore((s) => s.selectedEndpoint)
  const authToken = useStore((s) => s.authToken)
  const { streamResponse } = useAIResponseStream()

  const reset = useCallback(() => {
    lastContentRef.current = ''
    setState({
      ...initialState,
      nodeStates: { ...initialNodeStates },
      completedEdges: new Set(),
      toolCallHistory: []
    })
  }, [])

  const sendMessage = useCallback(
    async (
      message: string,
      agentId: string | null,
      teamId: string | null,
      mode: 'agent' | 'team'
    ) => {
      reset()

      const endpointUrl = constructEndpointUrl(selectedEndpoint)
      let runUrl: string | null = null

      if (mode === 'team' && teamId) {
        runUrl = APIRoutes.TeamRun(endpointUrl, teamId)
      } else if (mode === 'agent' && agentId) {
        runUrl = APIRoutes.AgentRun(endpointUrl).replace('{agent_id}', agentId)
      }

      if (!runUrl) return

      const formData = new FormData()
      formData.append('message', message)
      formData.append('stream', 'true')

      const headers: Record<string, string> = {}
      if (authToken) {
        headers['Authorization'] = `Bearer ${authToken}`
      }

      // Transition: __start__ active, then to agent
      setState((prev) => ({
        ...prev,
        nodeStates: { ...prev.nodeStates, __start__: 'active' },
        status: 'thinking',
        statusDetail: 'Starting...'
      }))

      // Brief delay for visual start node, then move to agent
      await new Promise((r) => setTimeout(r, 300))

      setState((prev) => ({
        ...prev,
        nodeStates: {
          ...prev.nodeStates,
          __start__: 'completed',
          agent: 'active'
        },
        activeEdge: 'start-agent',
        completedEdges: new Set([...prev.completedEdges, 'start-agent']),
        status: 'thinking',
        statusDetail: 'Thinking...'
      }))

      await streamResponse({
        apiUrl: runUrl,
        headers,
        requestBody: formData,
        onChunk: (chunk: RunResponse) => {
          if (
            chunk.event === RunEvent.RunStarted ||
            chunk.event === RunEvent.TeamRunStarted ||
            chunk.event === RunEvent.ReasoningStarted ||
            chunk.event === RunEvent.TeamReasoningStarted
          ) {
            setState((prev) => ({
              ...prev,
              nodeStates: {
                ...prev.nodeStates,
                __start__: 'completed',
                agent: 'active'
              },
              activeEdge: 'start-agent',
              completedEdges: new Set([...prev.completedEdges, 'start-agent']),
              status: 'thinking',
              statusDetail: 'Thinking...'
            }))
          } else if (
            chunk.event === RunEvent.ToolCallStarted ||
            chunk.event === RunEvent.TeamToolCallStarted
          ) {
            const toolName = chunk.tool?.tool_name || 'unknown'
            const toolId =
              chunk.tool?.tool_call_id ||
              `${toolName}-${chunk.tool?.created_at || Date.now()}`
            setState((prev) => ({
              ...prev,
              nodeStates: {
                ...prev.nodeStates,
                agent: 'completed',
                tools: 'active'
              },
              activeEdge: 'agent-tools',
              status: 'calling_tool',
              statusDetail: `Calling: ${toolName}`,
              toolCallHistory: [
                ...prev.toolCallHistory,
                {
                  id: toolId,
                  name: toolName,
                  args: chunk.tool?.tool_args || {},
                  result: null,
                  error: false,
                  duration: null,
                  status: 'running'
                }
              ]
            }))
          } else if (
            chunk.event === RunEvent.ToolCallCompleted ||
            chunk.event === RunEvent.TeamToolCallCompleted
          ) {
            const toolName = chunk.tool?.tool_name || 'unknown'
            const toolId =
              chunk.tool?.tool_call_id ||
              `${toolName}-${chunk.tool?.created_at || 0}`
            const duration =
              chunk.tool?.metrics?.duration ?? chunk.tool?.metrics?.time ?? null
            const hasError = chunk.tool?.tool_call_error || false
            setState((prev) => {
              const updated = prev.toolCallHistory.map((tc) =>
                tc.id === toolId ||
                (tc.name === toolName && tc.status === 'running')
                  ? {
                      ...tc,
                      result: chunk.tool?.content || chunk.tool?.result || null,
                      error: hasError,
                      duration,
                      status: hasError
                        ? ('error' as const)
                        : ('completed' as const)
                    }
                  : tc
              )
              return {
                ...prev,
                nodeStates: {
                  ...prev.nodeStates,
                  tools: 'completed',
                  agent: 'active'
                },
                activeEdge: 'tools-agent',
                completedEdges: new Set([
                  ...prev.completedEdges,
                  'agent-tools',
                  'tools-agent'
                ]),
                status: 'thinking',
                statusDetail: 'Thinking...',
                toolCallHistory: updated
              }
            })
          } else if (
            chunk.event === RunEvent.RunContent ||
            chunk.event === RunEvent.TeamRunContent
          ) {
            if (typeof chunk.content === 'string') {
              const unique = chunk.content.replace(lastContentRef.current, '')
              lastContentRef.current = chunk.content
              setState((prev) => ({
                ...prev,
                nodeStates: { ...prev.nodeStates, agent: 'active' },
                content: prev.content + unique
              }))
            }
          } else if (
            chunk.event === RunEvent.RunCompleted ||
            chunk.event === RunEvent.TeamRunCompleted
          ) {
            const finalContent =
              typeof chunk.content === 'string'
                ? chunk.content
                : JSON.stringify(chunk.content)

            setState((prev) => ({
              ...prev,
              nodeStates: {
                __start__: 'completed',
                agent: 'completed',
                tools: prev.nodeStates.tools === 'idle' ? 'idle' : 'completed',
                __end__: 'active'
              },
              activeEdge: 'agent-end',
              completedEdges: new Set([...prev.completedEdges, 'agent-end']),
              content: finalContent,
              status: 'complete',
              statusDetail: 'Complete'
            }))

            // Mark __end__ as completed after a brief visual pause
            setTimeout(() => {
              setState((prev) => ({
                ...prev,
                nodeStates: { ...prev.nodeStates, __end__: 'completed' },
                activeEdge: null
              }))
            }, 600)
          } else if (
            chunk.event === RunEvent.RunError ||
            chunk.event === RunEvent.TeamRunError
          ) {
            const errorContent = (chunk.content as string) || 'Error during run'
            setState((prev) => ({
              ...prev,
              status: 'error',
              statusDetail: 'Error',
              error: errorContent
            }))
          }
        },
        onError: (error) => {
          setState((prev) => ({
            ...prev,
            status: 'error',
            statusDetail: 'Error',
            error: error.message
          }))
        },
        onComplete: () => {}
      })
    },
    [selectedEndpoint, authToken, streamResponse, reset]
  )

  return { ...state, sendMessage, reset }
}
