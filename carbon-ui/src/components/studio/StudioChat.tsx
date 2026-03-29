'use client'
import { useState, useRef, useEffect } from 'react'
import { TextArea, Button, Tag } from '@carbon/react'
import { Send, ChevronDown, Add } from '@carbon/icons-react'
import type { StudioStatus, ToolCallEntry } from '@/hooks/useStudioStream'
import MarkdownRenderer from '@/components/chat/MarkdownRenderer'

interface StudioChatProps {
  content: string
  status: StudioStatus
  statusDetail: string
  toolCallHistory: ToolCallEntry[]
  error: string | null
  onSend: (message: string) => void
  onNewSession: () => void
  disabled: boolean
}

function StatusBadge({
  status,
  detail
}: {
  status: StudioStatus
  detail: string
}) {
  const colors: Record<StudioStatus, 'gray' | 'purple' | 'magenta' | 'green' | 'red'> = {
    idle: 'gray',
    thinking: 'purple',
    calling_tool: 'magenta',
    complete: 'green',
    error: 'red'
  }

  const showPulse = status === 'thinking' || status === 'calling_tool'

  return (
    <div className="flex items-center gap-2">
      {showPulse && (
        <span className="relative flex h-2 w-2">
          <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-current opacity-75" />
          <span className="relative inline-flex h-2 w-2 rounded-full bg-current" />
        </span>
      )}
      <Tag type={colors[status]} size="sm">
        {detail || 'Idle'}
      </Tag>
    </div>
  )
}

function ToolCallItem({ tool, index }: { tool: ToolCallEntry; index: number }) {
  const [isExpanded, setIsExpanded] = useState(false)
  const isRunning = tool.status === 'running'
  const hasError = tool.error
  const executionTime =
    typeof tool.duration === 'number' ? `${tool.duration.toFixed(2)}s` : null

  const formatResponse = (result: string | null) => {
    if (!result) return null
    try {
      return JSON.stringify(JSON.parse(result), null, 2)
    } catch {
      return result
    }
  }

  // State-dependent border/bg using Carbon semantic tokens
  const itemStyle: React.CSSProperties = hasError
    ? {
        border: '1px solid var(--cds-support-error)',
        background: 'var(--cds-support-error-background, #fff1f1)',
        borderRadius: '2px'
      }
    : isRunning
      ? {
          border: '1px solid var(--cds-support-warning)',
          background: 'var(--cds-support-warning-background, #fdf6dd)',
          borderRadius: '2px'
        }
      : {
          border: '1px solid var(--cds-border-subtle-01)',
          background: 'var(--cds-layer-01)',
          borderRadius: '2px'
        }

  return (
    <div style={itemStyle}>
      {/* Header — click to expand */}
      <button
        onClick={() => setIsExpanded(!isExpanded)}
        style={{
          display: 'flex',
          width: '100%',
          alignItems: 'center',
          justifyContent: 'space-between',
          padding: '0.75rem',
          textAlign: 'left',
          background: 'transparent',
          border: 'none',
          cursor: 'pointer',
          color: 'inherit'
        }}
      >
        <div className="flex items-center gap-3">
          <span
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              height: '1.25rem',
              width: '1.25rem',
              borderRadius: '2px',
              background: 'var(--cds-layer-02)',
              fontSize: '10px',
              fontWeight: 500,
              color: 'var(--cds-link-primary)',
              flexShrink: 0
            }}
          >
            {index + 1}
          </span>
          <div className="flex flex-col">
            <span
              style={{
                fontSize: '0.75rem',
                fontWeight: 500,
                color: 'var(--cds-support-warning-inverse, #8a3800)'
              }}
            >
              {tool.name}
            </span>
            {executionTime && (
              <span
                style={{ fontSize: '10px', color: 'var(--cds-text-secondary)' }}
              >
                {executionTime}
              </span>
            )}
          </div>
        </div>
        <div className="flex items-center gap-2">
          {hasError ? (
            <Tag type="red" size="sm">Error</Tag>
          ) : isRunning ? (
            <Tag type="magenta" size="sm">Running</Tag>
          ) : (
            <Tag type="green" size="sm">Success</Tag>
          )}
          <ChevronDown
            size={16}
            style={{
              color: 'var(--cds-text-secondary)',
              transform: isExpanded ? 'rotate(180deg)' : undefined,
              transition: 'transform 0.15s'
            }}
          />
        </div>
      </button>

      {/* Expanded detail */}
      {isExpanded && (
        <div
          style={{
            padding: '0.75rem',
            paddingTop: 0,
            borderTop: '1px solid var(--cds-border-subtle-01)',
            display: 'flex',
            flexDirection: 'column',
            gap: '0.75rem'
          }}
        >
          {/* Arguments */}
          <div>
            <p
              style={{
                marginBottom: '0.25rem',
                fontSize: '10px',
                fontWeight: 500,
                textTransform: 'uppercase',
                color: 'var(--cds-text-secondary)',
                letterSpacing: '0.05em'
              }}
            >
              Arguments
            </p>
            <pre
              style={{
                maxHeight: '12rem',
                overflowY: 'auto',
                borderRadius: '2px',
                background: 'var(--cds-layer-02)',
                padding: '0.5rem',
                fontSize: '11px',
                color: 'var(--cds-text-primary)',
                fontFamily: 'IBM Plex Mono, monospace',
                margin: 0
              }}
            >
              {JSON.stringify(tool.args, null, 2)}
            </pre>
          </div>

          {/* Duration */}
          {typeof tool.duration === 'number' && (
            <div>
              <p
                style={{
                  marginBottom: '0.25rem',
                  fontSize: '10px',
                  fontWeight: 500,
                  textTransform: 'uppercase',
                  color: 'var(--cds-text-secondary)',
                  letterSpacing: '0.05em'
                }}
              >
                Duration
              </p>
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: '0.5rem',
                  borderRadius: '2px',
                  background: 'var(--cds-layer-02)',
                  padding: '0.375rem 0.5rem'
                }}
              >
                <span style={{ fontSize: '0.75rem', color: 'var(--cds-text-primary)' }}>
                  {tool.duration.toFixed(3)}s
                </span>
                <span style={{ fontSize: '10px', color: 'var(--cds-text-secondary)' }}>
                  ({(tool.duration * 1000).toFixed(0)}ms)
                </span>
              </div>
            </div>
          )}

          {/* Response */}
          <div>
            <p
              style={{
                marginBottom: '0.25rem',
                fontSize: '10px',
                fontWeight: 500,
                textTransform: 'uppercase',
                color: 'var(--cds-text-secondary)',
                letterSpacing: '0.05em'
              }}
            >
              Response
            </p>
            <pre
              style={{
                maxHeight: '16rem',
                minHeight: '2rem',
                overflowY: 'auto',
                whiteSpace: 'pre-wrap',
                wordBreak: 'break-word',
                borderRadius: '2px',
                border: hasError
                  ? '1px solid var(--cds-support-error)'
                  : '1px solid var(--cds-border-subtle-01)',
                background: hasError
                  ? 'var(--cds-support-error-background, #fff1f1)'
                  : 'var(--cds-layer-02)',
                padding: '0.5rem',
                fontSize: '11px',
                color: hasError ? 'var(--cds-support-error)' : 'var(--cds-text-primary)',
                fontFamily: 'IBM Plex Mono, monospace',
                margin: 0
              }}
            >
              {isRunning ? (
                <span style={{ color: 'var(--cds-support-warning-inverse, #8a3800)' }}>
                  Executing tool...
                </span>
              ) : (
                formatResponse(tool.result) || (
                  <span style={{ fontStyle: 'italic', color: 'var(--cds-text-placeholder)' }}>
                    No response
                  </span>
                )
              )}
            </pre>
          </div>
        </div>
      )}
    </div>
  )
}

export default function StudioChat({
  content,
  status,
  statusDetail,
  toolCallHistory,
  error,
  onSend,
  onNewSession,
  disabled
}: StudioChatProps) {
  const [input, setInput] = useState('')
  const scrollRef = useRef<HTMLDivElement>(null)
  const isRunning = status === 'thinking' || status === 'calling_tool'

  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight
    }
  }, [content, toolCallHistory])

  const handleSubmit = () => {
    if (!input.trim() || isRunning) return
    onSend(input.trim())
    setInput('')
  }

  return (
    <div
      style={{
        display: 'flex',
        flexDirection: 'column',
        height: '100%',
        background: 'var(--cds-background)'
      }}
    >
      {/* Status bar */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          borderBottom: '1px solid var(--cds-border-subtle-01)',
          padding: '0.5rem 1rem',
          flexShrink: 0,
          gap: '0.5rem'
        }}
      >
        <span style={{ fontSize: '0.75rem', fontWeight: 500, color: 'var(--cds-text-secondary)' }}>
          Output
        </span>
        <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem' }}>
          <StatusBadge status={status} detail={statusDetail} />
          <Button
            kind="ghost"
            size="sm"
            renderIcon={Add}
            onClick={onNewSession}
            disabled={isRunning}
          >
            New Session
          </Button>
        </div>
      </div>

      {/* Scrollable output */}
      <div
        ref={scrollRef}
        style={{
          flex: 1,
          overflowY: 'auto',
          padding: '1rem',
          minHeight: 0
        }}
      >
        {status === 'idle' && !content && (
          <div
            style={{
              display: 'flex',
              height: '100%',
              alignItems: 'center',
              justifyContent: 'center'
            }}
          >
            <p style={{ fontSize: '0.875rem', color: 'var(--cds-text-secondary)' }}>
              Select an agent and send a message to begin
            </p>
          </div>
        )}

        {/* Tool calls timeline */}
        {toolCallHistory.length > 0 && (
          <div style={{ marginBottom: '1rem', display: 'flex', flexDirection: 'column', gap: '0.5rem' }}>
            <span style={{ fontSize: '0.75rem', fontWeight: 500, color: 'var(--cds-text-secondary)' }}>
              Tool Calls
            </span>
            {toolCallHistory.map((tool, i) => (
              <ToolCallItem
                key={tool.id || `${tool.name}-${i}`}
                tool={tool}
                index={i}
              />
            ))}
          </div>
        )}

        {/* Streamed content */}
        {content && (
          <div style={{ fontSize: '0.875rem', color: 'var(--cds-text-primary)', lineHeight: '1.6' }}>
            <MarkdownRenderer>{content}</MarkdownRenderer>
          </div>
        )}

        {/* Error display */}
        {error && (
          <div
            style={{
              marginTop: '0.5rem',
              borderRadius: '2px',
              border: '1px solid var(--cds-support-error)',
              background: 'var(--cds-support-error-background, #fff1f1)',
              padding: '0.75rem',
              fontSize: '0.875rem',
              color: 'var(--cds-support-error)'
            }}
          >
            {error}
          </div>
        )}
      </div>

      {/* Input area */}
      <div
        style={{
          borderTop: '1px solid var(--cds-border-subtle-01)',
          padding: '0.75rem',
          flexShrink: 0
        }}
      >
        <div className="flex items-end gap-2">
          <TextArea
            labelText=""
            hideLabel
            placeholder="Ask anything..."
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey && !isRunning) {
                e.preventDefault()
                handleSubmit()
              }
            }}
            className="flex-1 !mb-0"
            disabled={disabled || isRunning}
            rows={3}
          />
          <Button
            onClick={handleSubmit}
            disabled={disabled || !input.trim() || isRunning}
            size="md"
            renderIcon={Send}
            iconDescription="Send message"
            hasIconOnly
          />
        </div>
      </div>
    </div>
  )
}

// Made with Bob
