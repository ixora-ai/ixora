'use client'

import { useState, useEffect } from 'react'
import { ToolCall } from '@/types/os'
import { cn } from '@/lib/utils'
import Icon from '@/components/ui/icon'
import { Button } from '@/components/ui/button'

type ToolStatus = 'pending' | 'running' | 'done' | 'error' | 'awaiting_approval'

interface InlineToolCallCardProps {
  toolCall: ToolCall
  isInProgress?: boolean
  isPendingConfirmation?: boolean
  onApprove?: (toolCall: ToolCall) => void
  onReject?: (toolCall: ToolCall) => void
}

function getToolStatus(
  toolCall: ToolCall,
  isInProgress: boolean,
  isPendingConfirmation: boolean
): ToolStatus {
  if (isPendingConfirmation) return 'awaiting_approval'
  if (toolCall.tool_call_error) return 'error'
  if (isInProgress) return 'running'
  if (toolCall.result || toolCall.content) return 'done'
  return 'pending'
}

const STATUS_CONFIG: Record<
  ToolStatus,
  {
    dot: string
    badge: string
    badgeText: string
    border: string
    responseBorder: string
  }
> = {
  pending: {
    dot: 'animate-pulse bg-muted-foreground',
    badge: 'bg-muted/30 text-muted-foreground',
    badgeText: 'Pending',
    border: 'border-border bg-background-secondary/50',
    responseBorder: 'border-border bg-background text-primary'
  },
  running: {
    dot: 'animate-pulse bg-warning',
    badge: 'bg-warning/20 text-warning',
    badgeText: 'Running',
    border: 'border-warning/50 bg-warning/10',
    responseBorder: 'border-warning/30 bg-warning/5 text-primary'
  },
  done: {
    dot: 'bg-positive',
    badge: 'bg-positive/20 text-positive',
    badgeText: 'Done',
    border: 'border-border bg-background-secondary/50',
    responseBorder: 'border-border bg-background text-primary'
  },
  error: {
    dot: 'bg-destructive',
    badge: 'bg-destructive/20 text-destructive',
    badgeText: 'Error',
    border: 'border-destructive/50 bg-destructive/10',
    responseBorder: 'border-destructive/30 bg-destructive/10 text-destructive'
  },
  awaiting_approval: {
    dot: 'animate-pulse bg-info',
    badge: 'bg-info/20 text-info',
    badgeText: 'Awaiting Approval',
    border: 'border-info/50 bg-info/5',
    responseBorder: 'border-info/30 bg-info/5 text-primary'
  }
}

export function InlineToolCallCard({
  toolCall,
  isInProgress = false,
  isPendingConfirmation = false,
  onApprove,
  onReject
}: InlineToolCallCardProps) {
  const [isExpanded, setIsExpanded] = useState(isPendingConfirmation)
  const [isSubmitting, setIsSubmitting] = useState(false)

  useEffect(() => {
    if (isPendingConfirmation) setIsExpanded(true)
  }, [isPendingConfirmation])

  const status = getToolStatus(toolCall, isInProgress, isPendingConfirmation)
  const config = STATUS_CONFIG[status]

  const duration = toolCall.metrics?.duration ?? toolCall.metrics?.time
  const hasDuration = typeof duration === 'number'
  const executionTime = hasDuration ? `${duration.toFixed(2)}s` : null

  return (
    <div className={cn('rounded-lg border transition-colors', config.border)}>
      {/* Header */}
      <button
        onClick={() => setIsExpanded(!isExpanded)}
        aria-expanded={isExpanded}
        className="flex w-full items-center justify-between px-3 py-2 text-left transition-colors hover:bg-background-secondary/80"
      >
        <div className="flex min-w-0 items-center gap-2">
          <span className={cn('h-2 w-2 shrink-0 rounded-full', config.dot)} />
          <span className="truncate font-dmmono text-xs font-medium uppercase text-primary">
            {toolCall.tool_name}
          </span>
          {executionTime && (
            <span className="shrink-0 text-xs text-secondary">
              {executionTime}
            </span>
          )}
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <span
            className={cn('rounded-full px-2 py-0.5 text-[10px]', config.badge)}
          >
            {config.badgeText}
          </span>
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
                'max-h-64 min-h-[1.5rem] overflow-auto whitespace-pre-wrap break-words rounded border p-2 font-dmmono text-xs',
                config.responseBorder
              )}
            >
              {(() => {
                if (status === 'awaiting_approval' || status === 'pending') {
                  return (
                    <span className="italic text-secondary/50">Pending...</span>
                  )
                }
                if (status === 'running') {
                  return (
                    <span className="flex items-center gap-2 text-warning">
                      <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-warning" />
                      Executing...
                    </span>
                  )
                }
                const response = toolCall.result || toolCall.content
                if (!response) {
                  return (
                    <span className="italic text-secondary/50">Pending...</span>
                  )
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

          {/* Approve / Reject buttons */}
          {status === 'awaiting_approval' && onApprove && onReject && (
            <div className="mt-3 flex items-center gap-2">
              <Button
                size="sm"
                disabled={isSubmitting}
                onClick={(e) => {
                  e.stopPropagation()
                  setIsSubmitting(true)
                  onApprove(toolCall)
                }}
                className="h-7 gap-1.5 bg-positive/90 text-xs font-medium uppercase text-primary hover:bg-positive disabled:opacity-50"
              >
                <Icon type="check" size="xxs" />
                Approve
              </Button>
              <Button
                size="sm"
                variant="outline"
                disabled={isSubmitting}
                onClick={(e) => {
                  e.stopPropagation()
                  setIsSubmitting(true)
                  onReject(toolCall)
                }}
                className="h-7 gap-1.5 border-destructive/50 text-xs font-medium uppercase text-destructive hover:bg-destructive/10 disabled:opacity-50"
              >
                <Icon type="x" size="xxs" />
                Reject
              </Button>
            </div>
          )}
        </div>
      )}
    </div>
  )
}
