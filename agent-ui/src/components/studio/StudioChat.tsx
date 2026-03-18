'use client'
import { useState, useRef, useEffect } from 'react'
import { TextArea } from '@/components/ui/textarea'
import { Button } from '@/components/ui/button'
import Icon from '@/components/ui/icon'
import MarkdownRenderer from '@/components/ui/typography/MarkdownRenderer/MarkdownRenderer'
import type { StudioStatus, ToolCallEntry } from './useStudioStream'

interface StudioChatProps {
  content: string
  status: StudioStatus
  statusDetail: string
  toolCallHistory: ToolCallEntry[]
  error: string | null
  onSend: (message: string) => void
  disabled: boolean
}

function StatusBadge({
  status,
  detail
}: {
  status: StudioStatus
  detail: string
}) {
  const colors: Record<StudioStatus, string> = {
    idle: 'text-muted',
    thinking: 'text-purple-400',
    calling_tool: 'text-amber-400',
    complete: 'text-positive',
    error: 'text-destructive'
  }

  const dots: Record<StudioStatus, boolean> = {
    idle: false,
    thinking: true,
    calling_tool: true,
    complete: false,
    error: false
  }

  return (
    <div
      className={`flex items-center gap-2 font-dmmono text-xs ${colors[status]}`}
    >
      {dots[status] && (
        <span className="relative flex h-2 w-2">
          <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-current opacity-75" />
          <span className="relative inline-flex h-2 w-2 rounded-full bg-current" />
        </span>
      )}
      {detail || 'Idle'}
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

  return (
    <div
      className={`rounded-lg border transition-colors ${
        hasError
          ? 'border-destructive/50 bg-destructive/10'
          : isRunning
            ? 'border-amber-500/50 bg-amber-500/10'
            : 'border-border bg-background'
      }`}
    >
      {/* Header — click to expand */}
      <button
        onClick={() => setIsExpanded(!isExpanded)}
        className="flex w-full items-center justify-between p-3 text-left transition-colors hover:bg-primary/5"
      >
        <div className="flex items-center gap-3">
          <span className="flex h-5 w-5 items-center justify-center rounded bg-primary/10 font-dmmono text-[10px] text-muted">
            {index + 1}
          </span>
          <div className="flex flex-col">
            <span className="font-dmmono text-xs font-medium text-amber-300">
              {tool.name}
            </span>
            {executionTime && (
              <span className="text-[10px] text-muted">{executionTime}</span>
            )}
          </div>
        </div>
        <div className="flex items-center gap-2">
          {hasError ? (
            <span className="rounded-full bg-destructive/20 px-2 py-0.5 text-[10px] text-destructive">
              Error
            </span>
          ) : isRunning ? (
            <span className="flex items-center gap-1 rounded-full bg-amber-500/20 px-2 py-0.5 text-[10px] text-amber-400">
              <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-amber-400" />
              Running
            </span>
          ) : (
            <span className="rounded-full bg-positive/20 px-2 py-0.5 text-[10px] text-positive">
              Success
            </span>
          )}
          <svg
            className={`h-3 w-3 text-muted transition-transform ${isExpanded ? 'rotate-180' : ''}`}
            fill="none"
            viewBox="0 0 24 24"
            stroke="currentColor"
          >
            <path
              strokeLinecap="round"
              strokeLinejoin="round"
              strokeWidth={2}
              d="M19 9l-7 7-7-7"
            />
          </svg>
        </div>
      </button>

      {/* Expanded detail */}
      {isExpanded && (
        <div className="space-y-3 border-t border-border p-3">
          {/* Arguments */}
          <div>
            <p className="mb-1 font-dmmono text-[10px] font-medium uppercase text-muted">
              Arguments
            </p>
            <pre className="max-h-48 overflow-auto rounded bg-background-secondary p-2 font-dmmono text-[11px] text-primary/80">
              {JSON.stringify(tool.args, null, 2)}
            </pre>
          </div>

          {/* Duration */}
          {typeof tool.duration === 'number' && (
            <div>
              <p className="mb-1 font-dmmono text-[10px] font-medium uppercase text-muted">
                Duration
              </p>
              <div className="flex items-center gap-2 rounded bg-background-secondary px-2 py-1.5">
                <span className="text-xs text-primary">
                  {tool.duration.toFixed(3)}s
                </span>
                <span className="text-[10px] text-muted">
                  ({(tool.duration * 1000).toFixed(0)}ms)
                </span>
              </div>
            </div>
          )}

          {/* Response */}
          <div>
            <p className="mb-1 font-dmmono text-[10px] font-medium uppercase text-muted">
              Response
            </p>
            <pre
              className={`max-h-64 min-h-[2rem] overflow-auto whitespace-pre-wrap break-words rounded border p-2 font-dmmono text-[11px] ${
                hasError
                  ? 'border-destructive/30 bg-destructive/10 text-destructive'
                  : isRunning
                    ? 'border-amber-500/30 bg-amber-500/5 text-primary'
                    : 'border-border bg-background-secondary text-primary/80'
              }`}
            >
              {isRunning ? (
                <span className="flex items-center gap-2 text-amber-400">
                  <span className="h-2 w-2 animate-pulse rounded-full bg-amber-400" />
                  Executing tool...
                </span>
              ) : (
                formatResponse(tool.result) || (
                  <span className="italic text-muted/50">No response</span>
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
    <div className="flex h-full flex-col">
      {/* Status bar */}
      <div className="flex items-center justify-between border-b border-border px-4 py-2">
        <span className="text-xs font-medium text-muted">Output</span>
        <StatusBadge status={status} detail={statusDetail} />
      </div>

      {/* Scrollable output */}
      <div ref={scrollRef} className="flex-1 overflow-y-auto p-4">
        {status === 'idle' && !content && (
          <div className="flex h-full items-center justify-center">
            <p className="text-sm text-muted">
              Select an agent and send a message to begin
            </p>
          </div>
        )}

        {/* Tool calls timeline */}
        {toolCallHistory.length > 0 && (
          <div className="mb-4 space-y-2">
            <span className="font-dmmono text-xs text-muted">Tool Calls</span>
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
          <div className="prose dark:prose-invert max-w-none text-sm">
            <MarkdownRenderer>{content}</MarkdownRenderer>
          </div>
        )}

        {/* Error display */}
        {error && (
          <div className="mt-2 rounded border border-destructive/30 bg-destructive/10 p-3 text-sm text-destructive">
            {error}
          </div>
        )}
      </div>

      {/* Input area */}
      <div className="border-t border-border p-3">
        <div className="flex items-end gap-2">
          <TextArea
            placeholder="Ask anything..."
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (
                e.key === 'Enter' &&
                !e.nativeEvent.isComposing &&
                !e.shiftKey &&
                !isRunning
              ) {
                e.preventDefault()
                handleSubmit()
              }
            }}
            className="w-full border border-accent bg-primaryAccent px-4 text-sm text-primary focus:border-accent"
            disabled={disabled || isRunning}
          />
          <Button
            onClick={handleSubmit}
            disabled={disabled || !input.trim() || isRunning}
            size="icon"
            className="rounded-xl bg-primary p-5 text-primaryAccent"
          >
            <Icon type="send" color="primaryAccent" />
          </Button>
        </div>
      </div>
    </div>
  )
}
