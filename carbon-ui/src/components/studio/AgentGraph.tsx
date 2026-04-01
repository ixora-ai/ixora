'use client'
import { useCallback, useState, useEffect, useRef, useMemo } from 'react'
import {
  ReactFlow,
  type Node,
  type Edge,
  type NodeChange,
  Position,
  type NodeProps,
  Handle,
  MarkerType,
  applyNodeChanges,
  useReactFlow
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { Tag, Tile } from '@carbon/react'
import type { NodeState, ToolNode, ToolCallEntry } from '@/hooks/useStudioStream'

// ─── Types ───────────────────────────────────────────────────────────────────

interface AgentGraphProps {
  nodeStates: Record<'__start__' | 'agent' | '__end__', NodeState>
  toolNodes: ToolNode[]
  toolCallHistory: ToolCallEntry[]
  activeEdge: string | null
  completedEdges: Set<string>
  agentName?: string
}

// ─── Invisible handle helper ──────────────────────────────────────────────────

const INVISIBLE: React.CSSProperties = {
  background: 'transparent',
  border: 'none',
  width: 8,
  height: 8
}

// ─── Status dot ───────────────────────────────────────────────────────────────

function StatusDot({ color }: { color: string }) {
  return (
    <span
      style={{
        position: 'relative',
        display: 'inline-flex',
        width: 8,
        height: 8,
        flexShrink: 0
      }}
    >
      <span
        style={{
          position: 'absolute',
          inset: 0,
          borderRadius: '50%',
          background: color,
          opacity: 0.6,
          animation: 'ping 1s cubic-bezier(0,0,0.2,1) infinite'
        }}
      />
      <span
        style={{
          position: 'relative',
          borderRadius: '50%',
          width: 8,
          height: 8,
          background: color
        }}
      />
      <style>{`@keyframes ping{75%,to{transform:scale(2);opacity:0}}`}</style>
    </span>
  )
}

// ─── PillNode (__start__ / __end__) — Carbon Tag ──────────────────────────────

function PillNode({ data }: NodeProps) {
  const { label, state } = data as { label: string; state: NodeState }
  const isActive = state === 'active'
  const isCompleted = state === 'completed'

  const tagType = isActive ? 'blue' : isCompleted ? 'green' : 'gray'

  return (
    <div style={{ position: 'relative', display: 'inline-flex' }}>
      <Tag
        type={tagType}
        size="md"
        style={{
          fontFamily: 'IBM Plex Mono, monospace',
          fontSize: 11,
          fontWeight: 500,
          gap: 6,
          userSelect: 'none',
          ...(isActive
            ? { boxShadow: '0 0 0 3px rgba(15,98,254,0.15), 0 0 18px rgba(15,98,254,0.20)' }
            : {})
        }}
      >
        {isActive && <StatusDot color="#0f62fe" />}
        {isCompleted && (
          <span style={{ fontWeight: 700, fontSize: 12, marginRight: 2 }}>✓</span>
        )}
        {label}
      </Tag>
      <Handle type="source" position={Position.Bottom} style={INVISIBLE} />
      <Handle type="target" position={Position.Top} style={INVISIBLE} />
    </div>
  )
}

// ─── AgentNode — Carbon Tile ──────────────────────────────────────────────────

function AgentNode({ data }: NodeProps) {
  const { state, name } = data as { state: NodeState; name?: string }
  const isActive = state === 'active'
  const isCompleted = state === 'completed'

  const borderColor = isActive
    ? '#8a3ffc'
    : isCompleted
      ? '#24a148'
      : 'var(--cds-border-subtle-01)'

  const labelColor = isActive ? '#8a3ffc' : isCompleted ? '#24a148' : 'var(--cds-text-secondary)'
  const nameColor = isActive ? '#a56eff' : isCompleted ? '#42be65' : 'var(--cds-text-primary)'

  return (
    <Tile
      style={{
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        gap: 4,
        padding: '14px 28px',
        minWidth: 130,
        textAlign: 'center',
        fontFamily: 'IBM Plex Mono, monospace',
        border: `2px solid ${borderColor}`,
        borderRadius: 4,
        transition: 'all 0.25s ease',
        ...(isActive
          ? {
              background: 'rgba(138,63,252,0.09)',
              boxShadow: '0 0 0 3px rgba(138,63,252,0.18), 0 0 24px rgba(138,63,252,0.25)'
            }
          : isCompleted
            ? { background: 'rgba(36,161,72,0.09)' }
            : {})
      }}
    >
      <span
        style={{
          fontSize: 9,
          fontWeight: 600,
          letterSpacing: '0.08em',
          color: labelColor,
          opacity: 0.8
        }}
      >
        AGENT
      </span>
      <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
        {isActive && <StatusDot color="#8a3ffc" />}
        {isCompleted && <span style={{ color: '#24a148', fontWeight: 700 }}>✓</span>}
        <span style={{ fontSize: 15, fontWeight: 600, color: nameColor }}>{name || 'agent'}</span>
      </div>
      <Handle type="target" position={Position.Top} style={INVISIBLE} />
      <Handle type="source" position={Position.Right} id="to-tools" style={INVISIBLE} />
      <Handle type="source" position={Position.Bottom} id="to-end" style={INVISIBLE} />
    </Tile>
  )
}

// ─── ToolCallNode — Carbon Tile with expandable details ──────────────────────

const DETAIL_LABEL: React.CSSProperties = {
  fontSize: 9,
  fontWeight: 600,
  letterSpacing: '0.06em',
  color: 'var(--cds-text-secondary)',
  textTransform: 'uppercase'
}

const DETAIL_PRE: React.CSSProperties = {
  maxHeight: 120,
  overflowY: 'auto',
  background: 'var(--cds-layer-02)',
  padding: '6px 8px',
  borderRadius: 2,
  fontSize: 10,
  color: 'var(--cds-text-primary)',
  whiteSpace: 'pre-wrap',
  wordBreak: 'break-word',
  margin: '3px 0 0 0'
}

function ToolCallNode({ data }: NodeProps) {
  const { toolName, state, toolCall, isExpanded } = data as {
    toolName: string
    state: NodeState
    toolCall?: ToolCallEntry
    isExpanded: boolean
  }
  const isActive = state === 'active'
  const isCompleted = state === 'completed'

  const borderColor = isActive
    ? '#ff832b'
    : isCompleted
      ? '#24a148'
      : 'var(--cds-border-subtle-01)'

  const labelColor = isActive ? '#ff832b' : isCompleted ? '#24a148' : 'var(--cds-text-secondary)'
  const nameColor = isActive ? '#ffb784' : isCompleted ? '#42be65' : 'var(--cds-text-primary)'

  const displayName =
    isExpanded ? toolName : toolName.length > 22 ? toolName.slice(0, 20) + '…' : toolName

  const formatJson = (val: string | null | Record<string, string>) => {
    if (!val) return null
    if (typeof val === 'object') return JSON.stringify(val, null, 2)
    try {
      return JSON.stringify(JSON.parse(val), null, 2)
    } catch {
      return val
    }
  }

  return (
    <Tile
      style={{
        display: 'flex',
        flexDirection: 'column',
        alignItems: isExpanded ? 'stretch' : 'center',
        gap: 3,
        padding: isExpanded ? '10px 14px 12px' : '10px 20px',
        minWidth: 140,
        maxWidth: isExpanded ? 380 : 220,
        width: isExpanded ? 360 : undefined,
        textAlign: isExpanded ? 'left' : 'center',
        fontFamily: 'IBM Plex Mono, monospace',
        border: `1.5px solid ${borderColor}`,
        borderRadius: 4,
        cursor: 'pointer',
        transition: 'border-color 0.25s ease, background 0.25s ease',
        ...(isActive
          ? {
              background: 'rgba(255,131,43,0.10)',
              boxShadow: '0 0 0 2px rgba(255,131,43,0.18), 0 0 18px rgba(255,131,43,0.22)'
            }
          : isCompleted
            ? { background: 'rgba(36,161,72,0.08)' }
            : {}),
        ...(isExpanded && !isActive
          ? { boxShadow: '0 4px 20px rgba(0,0,0,0.25)' }
          : {})
      }}
    >
      {/* Header */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: isExpanded ? 'space-between' : 'center',
          width: '100%'
        }}
      >
        <div
          style={{
            display: 'flex',
            flexDirection: 'column',
            alignItems: isExpanded ? 'flex-start' : 'center',
            gap: 2
          }}
        >
          <span
            style={{
              fontSize: 9,
              fontWeight: 600,
              letterSpacing: '0.08em',
              color: labelColor,
              opacity: 0.8
            }}
          >
            TOOL
          </span>
          <div style={{ display: 'flex', alignItems: 'center', gap: 5 }}>
            {isActive && <StatusDot color="#ff832b" />}
            {isCompleted && <span style={{ color: '#24a148', fontWeight: 700 }}>✓</span>}
            <span style={{ fontSize: 12, fontWeight: 500, color: nameColor }}>{displayName}</span>
          </div>
        </div>
        {isCompleted && (
          <span
            style={{
              fontSize: 10,
              color: 'var(--cds-text-secondary)',
              transition: 'transform 0.15s',
              transform: isExpanded ? 'rotate(180deg)' : 'none'
            }}
          >
            ▾
          </span>
        )}
      </div>

      {/* Expanded details */}
      {isExpanded && toolCall && (
        <div
          style={{
            marginTop: 8,
            borderTop: '1px solid var(--cds-border-subtle-01)',
            paddingTop: 8,
            display: 'flex',
            flexDirection: 'column',
            gap: 8
          }}
        >
          {/* Arguments */}
          {toolCall.args && Object.keys(toolCall.args).length > 0 && (
            <div>
              <span style={DETAIL_LABEL}>Arguments</span>
              <pre className="nowheel" style={DETAIL_PRE}>
                {formatJson(toolCall.args)}
              </pre>
            </div>
          )}

          {/* Duration */}
          {typeof toolCall.duration === 'number' && (
            <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <span style={DETAIL_LABEL}>Duration</span>
              <span style={{ fontSize: 10, color: 'var(--cds-text-primary)' }}>
                {toolCall.duration.toFixed(3)}s ({(toolCall.duration * 1000).toFixed(0)}ms)
              </span>
            </div>
          )}

          {/* Response / Error */}
          <div>
            <span
              style={{
                ...DETAIL_LABEL,
                color: toolCall.error ? 'var(--cds-support-error)' : 'var(--cds-text-secondary)'
              }}
            >
              {toolCall.error ? 'Error' : 'Response'}
            </span>
            <pre
              className="nowheel"
              style={{
                ...DETAIL_PRE,
                maxHeight: 180,
                ...(toolCall.error
                  ? {
                      background: 'rgba(218,30,40,0.08)',
                      border: '1px solid var(--cds-support-error)',
                      color: 'var(--cds-support-error)'
                    }
                  : {})
              }}
            >
              {toolCall.status === 'running'
                ? 'Executing...'
                : formatJson(toolCall.result) || 'No response'}
            </pre>
          </div>
        </div>
      )}

      <Handle
        type="target"
        position={Position.Left}
        id="from-agent"
        style={{ ...INVISIBLE, top: 22, transform: 'translateX(-50%)' }}
      />
    </Tile>
  )
}

// ─── Node type registry ───────────────────────────────────────────────────────

const nodeTypes = {
  pill: PillNode,
  agentNode: AgentNode,
  toolCallNode: ToolCallNode
}

// ─── Layout constants ─────────────────────────────────────────────────────────

const AGENT_X = 155
const AGENT_Y = 90
const START_X = AGENT_X + 15 // roughly centred above agent
const TOOL_X = AGENT_X + 240 // tools to the right of agent
const TOOL_Y_START = AGENT_Y - 15 // first tool aligns with agent
const TOOL_SPACING = 78 // vertical gap between tool nodes
const END_OFFSET = 100 // __end__ sits this far below agent (or last tool)

// ─── Main component ───────────────────────────────────────────────────────────

export default function AgentGraph({
  nodeStates,
  toolNodes,
  toolCallHistory,
  activeEdge,
  completedEdges,
  agentName
}: AgentGraphProps) {
  const [nodes, setNodes] = useState<Node[]>([])
  const [selectedToolId, setSelectedToolId] = useState<string | null>(null)
  const prevNodeCountRef = useRef(0)
  const isDraggingRef = useRef(false)
  const { fitView } = useReactFlow()

  const isEdgeActive = (id: string) => activeEdge === id
  const isEdgeDone = (id: string) => completedEdges.has(id)

  // Build tool call lookup: tool node id → ToolCallEntry
  const toolCallMap = useMemo(() => {
    const map = new Map<string, ToolCallEntry>()
    toolCallHistory.forEach((tc) => {
      map.set(`tool-${tc.id}`, tc)
    })
    return map
  }, [toolCallHistory])

  // Clear selection when session resets
  useEffect(() => {
    if (toolNodes.length === 0) setSelectedToolId(null)
  }, [toolNodes.length])

  // Sync nodes from props, preserving user-dragged positions
  useEffect(() => {
    setNodes((prev) => {
      const isReset =
        nodeStates.__start__ === 'idle' &&
        nodeStates.agent === 'idle' &&
        nodeStates.__end__ === 'idle' &&
        toolNodes.length === 0

      // On reset, discard saved positions so nodes return to defaults
      const posMap = isReset
        ? new Map<string, { x: number; y: number }>()
        : new Map(prev.map((n) => [n.id, n.position]))

      const toolCount = toolNodes.length
      const endYPos =
        toolCount > 0
          ? TOOL_Y_START + (toolCount - 1) * TOOL_SPACING + END_OFFSET
          : AGENT_Y + END_OFFSET

      return [
        {
          id: '__start__',
          type: 'pill',
          position: posMap.get('__start__') ?? { x: START_X, y: 0 },
          data: { label: '__start__', state: nodeStates.__start__ }
        },
        {
          id: 'agent',
          type: 'agentNode',
          position: posMap.get('agent') ?? { x: AGENT_X, y: AGENT_Y },
          data: { state: nodeStates.agent, name: agentName }
        },
        ...toolNodes.map((tool, i) => ({
          id: tool.id,
          type: 'toolCallNode',
          position: posMap.get(tool.id) ?? { x: TOOL_X, y: TOOL_Y_START + i * TOOL_SPACING },
          data: {
            toolName: tool.name,
            state: tool.state,
            toolCall: toolCallMap.get(tool.id),
            isExpanded: selectedToolId === tool.id
          }
        })),
        {
          id: '__end__',
          type: 'pill',
          position: posMap.get('__end__') ?? { x: START_X, y: endYPos },
          data: { label: '__end__', state: nodeStates.__end__ }
        }
      ]
    })

    // Fit view when node count changes (skip during active drag)
    const newCount = 3 + toolNodes.length
    if (newCount !== prevNodeCountRef.current && !isDraggingRef.current) {
      prevNodeCountRef.current = newCount
      setTimeout(() => fitView({ padding: 0.35, duration: 200 }), 50)
    }
  }, [nodeStates, toolNodes, agentName, selectedToolId, toolCallMap, fitView])

  // Handle node position changes from dragging
  const onNodesChange = useCallback((changes: NodeChange[]) => {
    for (const change of changes) {
      if (change.type === 'position') {
        isDraggingRef.current = !!('dragging' in change && change.dragging)
      }
    }
    setNodes((nds) => applyNodeChanges(changes, nds))
  }, [])

  // Toggle tool node expansion on click
  const onNodeClick = useCallback((_: React.MouseEvent, node: Node) => {
    if (node.type === 'toolCallNode') {
      setSelectedToolId((prev) => (prev === node.id ? null : node.id))
    }
  }, [])

  // Deselect on background click
  const onPaneClick = useCallback(() => {
    setSelectedToolId(null)
  }, [])

  // Edges (memo'd — not draggable)
  const edges: Edge[] = useMemo(() => {
    const edgeList: Edge[] = []

    edgeList.push({
      id: 'start-agent',
      source: '__start__',
      target: 'agent',
      type: 'default',
      animated: isEdgeActive('start-agent'),
      style: {
        stroke:
          isEdgeActive('start-agent') || isEdgeDone('start-agent')
            ? '#8a3ffc'
            : 'var(--cds-border-subtle-02, #8d8d8d)',
        strokeWidth: isEdgeActive('start-agent') ? 2.5 : 1.5,
        opacity: isEdgeActive('start-agent') || isEdgeDone('start-agent') ? 1 : 0.45
      }
    })

    toolNodes.forEach((tool) => {
      const edgeId = `agent-tool-${tool.id}`
      const active = isEdgeActive(edgeId)
      const done = isEdgeDone(edgeId)
      edgeList.push({
        id: edgeId,
        source: 'agent',
        sourceHandle: 'to-tools',
        target: tool.id,
        targetHandle: 'from-agent',
        type: 'smoothstep',
        animated: active,
        markerEnd: {
          type: MarkerType.ArrowClosed,
          width: 14,
          height: 14,
          color: active || done ? '#ff832b' : 'var(--cds-border-subtle-02, #8d8d8d)'
        },
        style: {
          stroke: active || done ? '#ff832b' : 'var(--cds-border-subtle-02, #8d8d8d)',
          strokeWidth: active ? 2.5 : 1.5,
          strokeDasharray: active || done ? undefined : '5 4',
          opacity: active || done ? 1 : 0.4
        }
      })
    })

    edgeList.push({
      id: 'agent-end',
      source: 'agent',
      sourceHandle: 'to-end',
      target: '__end__',
      type: 'smoothstep',
      animated: isEdgeActive('agent-end'),
      style: {
        stroke:
          isEdgeActive('agent-end') || isEdgeDone('agent-end')
            ? '#24a148'
            : 'var(--cds-border-subtle-02, #8d8d8d)',
        strokeWidth: isEdgeActive('agent-end') ? 2.5 : 1.5,
        opacity: isEdgeActive('agent-end') || isEdgeDone('agent-end') ? 1 : 0.45
      }
    })

    return edgeList
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [nodeStates, toolNodes, activeEdge, completedEdges])

  return (
    <div style={{ height: '100%', width: '100%', background: 'transparent' }}>
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        onNodesChange={onNodesChange}
        onNodeClick={onNodeClick}
        onPaneClick={onPaneClick}
        fitViewOptions={{ padding: 0.35 }}
        proOptions={{ hideAttribution: true }}
        panOnDrag
        zoomOnScroll
        zoomOnPinch
        zoomOnDoubleClick={false}
        nodesDraggable
        nodesConnectable={false}
        elementsSelectable
        minZoom={0.4}
        maxZoom={2}
      />
    </div>
  )
}
