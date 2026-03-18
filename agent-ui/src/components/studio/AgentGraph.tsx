'use client'
import { useMemo } from 'react'
import {
  ReactFlow,
  type Node,
  type Edge,
  Position,
  type NodeProps,
  Handle,
  MarkerType
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import type { NodeId, NodeState, EdgeId } from './useStudioStream'

interface AgentGraphProps {
  nodeStates: Record<NodeId, NodeState>
  activeEdge: EdgeId | null
  completedEdges: Set<EdgeId>
}

// --- Custom node components ---

function PillNode({ data }: NodeProps) {
  const { label, state } = data as { label: string; state: NodeState }
  const isActive = state === 'active'
  const isCompleted = state === 'completed'

  return (
    <div
      className={`flex items-center justify-center rounded-full border-2 px-6 py-2 font-dmmono text-xs transition-all duration-300 ${
        isActive
          ? 'border-primary/60 bg-background-secondary text-primary shadow-[0_0_15px_rgb(var(--primary)/0.2)]'
          : isCompleted
            ? 'border-positive/50 bg-positive/10 text-positive'
            : 'border-border bg-background-secondary text-muted'
      }`}
    >
      {isCompleted && <span className="mr-1.5">&#10003;</span>}
      {label}
      <Handle
        type="source"
        position={Position.Bottom}
        className="!bg-transparent"
      />
      <Handle
        type="target"
        position={Position.Top}
        className="!bg-transparent"
      />
    </div>
  )
}

function AgentNode({ data }: NodeProps) {
  const { label, state } = data as { label: string; state: NodeState }
  const isActive = state === 'active'
  const isCompleted = state === 'completed'

  return (
    <div
      className={`flex items-center justify-center rounded-lg border-2 px-10 py-4 font-dmmono text-sm transition-all duration-300 ${
        isActive
          ? 'border-purple-500 bg-purple-500/10 text-purple-300 shadow-[0_0_20px_rgba(168,85,247,0.4)]'
          : isCompleted
            ? 'border-purple-500/50 bg-purple-500/15 text-purple-300'
            : 'border-border bg-background-secondary text-muted'
      } ${isActive ? 'animate-pulse' : ''}`}
    >
      {isCompleted && <span className="mr-1.5 text-positive">&#10003;</span>}
      {label}
      <Handle
        type="target"
        position={Position.Top}
        className="!bg-transparent"
      />
      {/* Left side — agent→tools */}
      <Handle
        type="source"
        position={Position.Left}
        id="to-tools"
        className="!bg-transparent"
      />
      {/* Right side top — tools→agent return */}
      <Handle
        type="target"
        position={Position.Right}
        id="from-tools"
        className="!bg-transparent"
      />
      {/* Bottom — agent→__end__ */}
      <Handle
        type="source"
        position={Position.Bottom}
        id="to-end"
        className="!bg-transparent"
      />
    </div>
  )
}

function ToolsNode({ data }: NodeProps) {
  const { label, state } = data as { label: string; state: NodeState }
  const isActive = state === 'active'
  const isCompleted = state === 'completed'

  return (
    <div
      className={`flex items-center justify-center rounded-lg border-2 px-10 py-4 font-dmmono text-sm transition-all duration-300 ${
        isActive
          ? 'border-amber-500 bg-amber-500/10 text-amber-300 shadow-[0_0_20px_rgba(245,158,11,0.4)]'
          : isCompleted
            ? 'border-amber-500/50 bg-amber-500/15 text-amber-300'
            : 'border-border bg-background-secondary text-muted'
      } ${isActive ? 'animate-pulse' : ''}`}
    >
      {isCompleted && <span className="mr-1.5 text-positive">&#10003;</span>}
      {label}
      {/* Left side — receives from agent */}
      <Handle
        type="target"
        position={Position.Left}
        id="from-agent"
        className="!bg-transparent"
      />
      {/* Right side — returns to agent */}
      <Handle
        type="source"
        position={Position.Right}
        id="to-agent"
        className="!bg-transparent"
      />
    </div>
  )
}

const nodeTypes = {
  pill: PillNode,
  agentNode: AgentNode,
  toolsNode: ToolsNode
}

/*
 * Layout — LangGraph Studio style:
 *
 *       __start__
 *           |
 *         agent ---------> __end__
 *        /     ^
 *       v       \
 *      tools ---+
 *
 * The agent↔tools loop runs on the left side.
 * __end__ branches off to the right from agent.
 */

export default function AgentGraph({
  nodeStates,
  activeEdge,
  completedEdges
}: AgentGraphProps) {
  const nodes: Node[] = useMemo(
    () => [
      {
        id: '__start__',
        type: 'pill',
        position: { x: 150, y: 0 },
        data: { label: '__start__', state: nodeStates.__start__ },
        draggable: false,
        selectable: false
      },
      {
        id: 'agent',
        type: 'agentNode',
        position: { x: 135, y: 80 },
        data: { label: 'agent', state: nodeStates.agent },
        draggable: false,
        selectable: false
      },
      {
        id: 'tools',
        type: 'toolsNode',
        position: { x: 135, y: 185 },
        data: { label: 'tools', state: nodeStates.tools },
        draggable: false,
        selectable: false
      },
      {
        id: '__end__',
        type: 'pill',
        position: { x: 310, y: 205 },
        data: { label: '__end__', state: nodeStates.__end__ },
        draggable: false,
        selectable: false
      }
    ],
    [nodeStates]
  )

  const edges: Edge[] = useMemo(() => {
    const isEdgeActive = (id: EdgeId) => activeEdge === id
    const isEdgeDone = (id: EdgeId) => completedEdges.has(id)

    return [
      // __start__ → agent
      {
        id: 'start-agent',
        source: '__start__',
        target: 'agent',
        type: 'default',
        animated: isEdgeActive('start-agent'),
        style: {
          stroke: isEdgeActive('start-agent')
            ? '#a855f7'
            : isEdgeDone('start-agent')
              ? '#a855f7'
              : '#A1A1AA',
          strokeWidth: isEdgeActive('start-agent') ? 2.5 : 1.5,
          opacity:
            isEdgeActive('start-agent') || isEdgeDone('start-agent') ? 1 : 0.5
        }
      },
      // agent → tools  (left side down)
      {
        id: 'agent-tools',
        source: 'agent',
        sourceHandle: 'to-tools',
        target: 'tools',
        targetHandle: 'from-agent',
        type: 'smoothstep',
        animated: isEdgeActive('agent-tools'),
        style: {
          stroke: isEdgeActive('agent-tools')
            ? '#f59e0b'
            : isEdgeDone('agent-tools')
              ? '#f59e0b'
              : '#A1A1AA',
          strokeWidth: isEdgeActive('agent-tools') ? 2.5 : 1.5,
          strokeDasharray: isEdgeActive('agent-tools') ? undefined : '5 5',
          opacity:
            isEdgeActive('agent-tools') || isEdgeDone('agent-tools') ? 1 : 0.4
        },
        markerEnd: { type: MarkerType.ArrowClosed, width: 15, height: 15 }
      },
      // tools → agent  (right side back up)
      {
        id: 'tools-agent',
        source: 'tools',
        sourceHandle: 'to-agent',
        target: 'agent',
        targetHandle: 'from-tools',
        type: 'smoothstep',
        animated: isEdgeActive('tools-agent'),
        style: {
          stroke: isEdgeActive('tools-agent')
            ? '#a855f7'
            : isEdgeDone('tools-agent')
              ? '#a855f7'
              : '#A1A1AA',
          strokeWidth: isEdgeActive('tools-agent') ? 2.5 : 1.5,
          strokeDasharray: isEdgeActive('tools-agent') ? undefined : '5 5',
          opacity:
            isEdgeActive('tools-agent') || isEdgeDone('tools-agent') ? 1 : 0.4
        },
        markerEnd: { type: MarkerType.ArrowClosed, width: 15, height: 15 }
      },
      // agent → __end__  (routes right, avoiding tools)
      {
        id: 'agent-end',
        source: 'agent',
        sourceHandle: 'to-end',
        target: '__end__',
        type: 'smoothstep',
        animated: isEdgeActive('agent-end'),
        style: {
          stroke: isEdgeActive('agent-end')
            ? '#22C55E'
            : isEdgeDone('agent-end')
              ? '#22C55E'
              : '#A1A1AA',
          strokeWidth: isEdgeActive('agent-end') ? 2.5 : 1.5,
          opacity:
            isEdgeActive('agent-end') || isEdgeDone('agent-end') ? 1 : 0.5
        }
      }
    ]
  }, [activeEdge, completedEdges])

  return (
    <div className="h-full w-full">
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        fitView
        fitViewOptions={{ padding: 0.4 }}
        proOptions={{ hideAttribution: true }}
        panOnDrag={false}
        zoomOnScroll={false}
        zoomOnPinch={false}
        zoomOnDoubleClick={false}
        nodesDraggable={false}
        nodesConnectable={false}
        elementsSelectable={false}
        minZoom={0.5}
        maxZoom={2}
      />
    </div>
  )
}
