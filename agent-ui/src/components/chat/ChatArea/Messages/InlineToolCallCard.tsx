'use client'

import { useState } from 'react'
import { ToolCall } from '@/types/os'
import { cn } from '@/lib/utils'
import Icon from '@/components/ui/icon'

interface InlineToolCallCardProps {
  toolCall: ToolCall
  isInProgress?: boolean
}

export function InlineToolCallCard({ toolCall, isInProgress = false }: InlineToolCallCardProps) {
  const [isExpanded, setIsExpanded] = useState(false)

  const hasError = toolCall.tool_call_error
  const duration = toolCall.metrics?.duration ?? toolCall.metrics?.time
  const hasDuration = typeof duration === 'number'
  const executionTime = hasDuration ? `${duration.toFixed(2)}s` : null

  return (
    <div
      className={cn(
        'rounded-lg border transition-colors',
        hasError
          ? 'border-destructive/50 bg-destructive/10'
          : isInProgress
            ? 'border-warning/50 bg-warning/10'
            : 'border-border bg-background-secondary/50'
      )}
    >
      {/* Header */}
      <button
        onClick={() => setIsExpanded(!isExpanded)}
        className="flex w-full items-center justify-between px-3 py-2 text-left transition-colors hover:bg-background-secondary/80"
      >
        <div className="flex min-w-0 items-center gap-2">
          {/* Status dot */}
          <span
            className={cn(
              'h-2 w-2 shrink-0 rounded-full',
              hasError
                ? 'bg-destructive'
                : isInProgress
                  ? 'animate-pulse bg-warning'
                  : 'bg-positive'
            )}
          />
          <span className="truncate font-dmmono text-xs font-medium uppercase text-primary">
            {toolCall.tool_name}
          </span>
          {executionTime && (
            <span className="shrink-0 text-xs text-secondary">{executionTime}</span>
          )}
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {hasError ? (
            <span className="rounded-full bg-destructive/20 px-2 py-0.5 text-[10px] text-destructive">
              Error
            </span>
          ) : isInProgress ? (
            <span className="rounded-full bg-warning/20 px-2 py-0.5 text-[10px] text-warning">
              Running
            </span>
          ) : (toolCall.result || toolCall.content) ? (
            <span className="rounded-full bg-positive/20 px-2 py-0.5 text-[10px] text-positive">
              Done
            </span>
          ) : null}
          <Icon
            type={isExpanded ? 'chevron-up' : 'chevron-down'}
            size="xs"
            className="text-secondary"
          />
        </div>
      </button>

      {/* Expanded Content */}
      {isExpanded && (
        <div className="border-t border-border px-3 py-2">
          {/* Arguments */}
          <div className="mb-2">
            <p className="mb-1 text-[10px] font-medium uppercase text-secondary">
              Arguments
            </p>
            <pre className="max-h-48 overflow-auto rounded bg-background p-2 font-dmmono text-xs text-primary/80">
              {JSON.stringify(toolCall.tool_args, null, 2)}
            </pre>
          </div>

          {/* Response */}
          <div>
            <p className="mb-1 text-[10px] font-medium uppercase text-secondary">
              Response
            </p>
            <pre
              className={cn(
                'max-h-64 min-h-[1.5rem] overflow-auto rounded border p-2 font-dmmono text-xs whitespace-pre-wrap break-words',
                hasError
                  ? 'border-destructive/30 bg-destructive/10 text-destructive'
                  : isInProgress
                    ? 'border-warning/30 bg-warning/5 text-primary'
                    : 'border-border bg-[#1a1a1c] text-primary'
              )}
            >
              {(() => {
                if (isInProgress) {
                  return (
                    <span className="flex items-center gap-2 text-warning">
                      <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-warning" />
                      Executing...
                    </span>
                  )
                }
                const response = toolCall.result || toolCall.content
                if (!response) {
                  return <span className="text-secondary/50 italic">Pending...</span>
                }
                if (typeof response === 'string') {
                  try {
                    const parsed = JSON.parse(response)
                    return JSON.stringify(parsed, null, 2)
                  } catch {
                    return response
                  }
                }
                return String(response)
              })()}
            </pre>
          </div>
        </div>
      )}
    </div>
  )
}
