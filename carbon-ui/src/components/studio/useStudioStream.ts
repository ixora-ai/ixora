'use client'
import { useCallback, useState, useRef } from 'react'
import { useStore } from '@/store'
import { APIRoutes } from '@/api/routes'
import { RunEvent, type RunResponse } from '@/types/os'
import { constructEndpointUrl } from '@/lib/constructEndpointUrl'
import useAIResponseStream from '@/hooks/useAIResponseStream'

/** Graph node identifiers in the Studio ReactFlow graph */
export type NodeId = '__start__' | 'agent' | 'tools' | '__end__'

/** Graph edge identifiers between nodes */
export type EdgeId = 'start-agent' | 'agent-tools' | 'tools-agent' | 'agent-end'

/** Lifecycle state of a single graph node */
export type NodeState = 'idle' | 'active' | 'completed'

/**
 * Run lifecycle status for the Studio chat panel.
 * Drives `InlineLoading` status and input disabled state.
 */
export type StudioStatus =
  | 'idle'
  | 'thinking'
  | 'calling_tool'
  | 'complete'
  | 'error'

/** A single tool call record tracked during a Studio run */
export interface ToolCallEntry {
  /** Unique ID derived from `tool_call_id` or a generated key */
  id: string
  /** Tool function name */
  name: string
  /** Tool arguments as a key-value map */
  args: Record<string, string>
  /** Tool result string, or `null` while running */
  result: string | null
  /** Whether the tool call returned an error */
  error: boolean
  /** Execution duration in seconds, or `null` if not available */
  duration: number | null
  /** Current lifecycle state of this tool call */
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

/**
 * useStudioStream
 *
 * Custom hook that manages the entire SSE streaming lifecycle for the Studio
 * page. Wraps `useAIResponseStream` and maps AgentOS `RunEvent` types onto
 * a visual graph state (`nodeStates`, `activeEdge`, `completedEdges`) plus a
 * simplified tool call history and response content.
 *
 * **Graph animation sequence:**
 * 1. `__start__` → active (300ms visual delay)
 * 2. `__start__` → completed, `agent` → active, edge `start-agent` animates
 * 3. On `ToolCallStarted`: `agent` → completed, `tools` → active, edge `agent-tools`
 * 4. On `ToolCallCompleted`: `tools` → completed, `agent` → active, edge `tools-agent`
 * 5. On `RunCompleted`: `agent` → completed, `__end__` → active, edge `agent-end`
 * 6. After 600ms: `__end__` → completed, `activeEdge` → null
 *
 * **Returned values:**
 * - `nodeStates` — per-node `idle | active | completed` state
 * - `activeEdge` — currently animating edge ID
 * - `completedEdges` — set of edges that have finished animating
 * - `toolCallHistory` — array of `ToolCallEntry` records (updated in-place on completion)
 * - `content` — accumulated response text
 * - `status` — `StudioStatus` enum value
 * - `statusDetail` — human-readable description of current status
 * - `error` — error message or `null`
 * - `sendMessage(message, agentId, teamId, mode)` — starts a new SSE run
 * - `reset()` — resets all state to initial values
 */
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
