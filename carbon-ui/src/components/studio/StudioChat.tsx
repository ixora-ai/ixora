'use client'
import { useState, useRef, useEffect } from 'react'
import {
  TextArea,
  Button,
  InlineLoading,
  InlineNotification,
  StructuredListWrapper,
  StructuredListHead,
  StructuredListRow,
  StructuredListCell,
  StructuredListBody
} from '@carbon/react'
import { SendAlt } from '@carbon/icons-react'
import type { StudioStatus, ToolCallEntry } from './useStudioStream'

/** Props for StudioChat */
interface StudioChatProps {
  /** Accumulated streaming response text from the agent */
  content: string
  /** Current run lifecycle status from `useStudioStream` */
  status: StudioStatus
  /** Optional human-readable detail for the current status (e.g. agent name) */
  statusDetail: string | null
  /** Simplified tool call history — one entry per tool invocation */
  toolCallHistory: Array<{ tool: string; args: Record<string, unknown>; result?: string }>
  /** Error message to display, or `null` */
  error: string | null
  /** Callback to submit a message; called with the trimmed input string */
  onSend: (message: string) => void
  /** Disables input when no agent/team is selected */
  disabled: boolean
}

function getInlineLoadingStatus(status: StudioStatus): 'active' | 'finished' | 'error' | 'inactive' {
  switch (status) {
    case 'thinking':
    case 'calling_tool':
      return 'active'
    case 'complete':
      return 'finished'
    case 'error':
      return 'error'
    default:
      return 'inactive'
  }
}

// Adapter: StudioChat receives a simplified toolCallHistory shape from StudioPage
// but internally we also support ToolCallEntry from useStudioStream directly
type SimpleTool = { tool: string; args: Record<string, unknown>; result?: string }
type RichTool = ToolCallEntry

function isRichTool(t: SimpleTool | RichTool): t is RichTool {
  return 'name' in t
}

function getToolName(t: SimpleTool | RichTool): string {
  return isRichTool(t) ? t.name : t.tool
}

function getToolArgs(t: SimpleTool | RichTool): Record<string, unknown> {
  return isRichTool(t) ? t.args : t.args
}

function getToolResult(t: SimpleTool | RichTool): string | null {
  if (isRichTool(t)) return t.result
  return t.result ?? null
}

function getToolStatus(t: SimpleTool | RichTool): string {
  if (isRichTool(t)) return t.status
  return t.result !== undefined ? 'completed' : 'running'
}

/**
 * StudioChat
 *
 * Chat panel rendered on the right side of `StudioPage`. Unlike the main
 * `ChatArea`, this component is standalone and receives all its data as props
 * from `useStudioStream` (not from the Zustand store).
 *
 * Layout (top to bottom):
 * 1. **Status bar** — "Output" label + `InlineLoading` with `statusDetail`
 *    (visible during `thinking`, `calling_tool`, and `complete` states)
 * 2. **Scrollable output area**
 *    - Empty state message when idle
 *    - `StructuredList` of tool calls (tool name, args, status, result)
 *    - Plain `<pre>` block for the streamed response text
 *    - `InlineNotification kind="error"` when `error` is set
 * 3. **Input area** — `TextArea` + Send button (disabled while running)
 *
 * Keyboard: `Enter` submits (unless `Shift+Enter` or IME composing).
 * Auto-scrolls to bottom when `content` or `toolCallHistory` updates.
 */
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

  const inlineLoadingStatus = getInlineLoadingStatus(status)
  const showLoading = status === 'thinking' || status === 'calling_tool' || status === 'complete'

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%' }}>
      {/* Status bar */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          padding: '0.5rem 1rem',
          borderBottom: '1px solid var(--cds-border-subtle-01)',
          flexShrink: 0,
          minHeight: '2.5rem'
        }}
      >
        <span className="cds--label" style={{ margin: 0 }}>Output</span>
        {showLoading && (
          <InlineLoading
            status={inlineLoadingStatus}
            description={statusDetail || undefined}
            style={{ width: 'auto' }}
          />
        )}
      </div>

      {/* Scrollable output area */}
      <div
        ref={scrollRef}
        style={{
          flex: 1,
          overflowY: 'auto',
          padding: '1rem',
          display: 'flex',
          flexDirection: 'column',
          gap: '1rem'
        }}
      >
        {/* Empty state */}
        {status === 'idle' && !content && toolCallHistory.length === 0 && (
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              height: '100%'
            }}
          >
            <p className="cds--body-short-01" style={{ color: 'var(--cds-text-secondary)' }}>
              Select an agent and send a message to begin
            </p>
          </div>
        )}

        {/* Tool calls structured list */}
        {toolCallHistory.length > 0 && (
          <div>
            <p
              className="cds--label"
              style={{ marginBottom: '0.5rem', color: 'var(--cds-text-secondary)' }}
            >
              Tool Calls
            </p>
            <StructuredListWrapper>
              <StructuredListHead>
                <StructuredListRow head>
                  <StructuredListCell head>#</StructuredListCell>
                  <StructuredListCell head>Tool</StructuredListCell>
                  <StructuredListCell head>Status</StructuredListCell>
                  <StructuredListCell head>Result</StructuredListCell>
                </StructuredListRow>
              </StructuredListHead>
              <StructuredListBody>
                {toolCallHistory.map((tool, i) => {
                  const toolStatus = getToolStatus(tool as SimpleTool | RichTool)
                  const result = getToolResult(tool as SimpleTool | RichTool)
                  const args = getToolArgs(tool as SimpleTool | RichTool)
                  const name = getToolName(tool as SimpleTool | RichTool)
                  const isError = toolStatus === 'error'
                  const isRunningTool = toolStatus === 'running'

                  return (
                    <StructuredListRow key={`tool-${i}`}>
                      <StructuredListCell>{i + 1}</StructuredListCell>
                      <StructuredListCell>
                        <div>
                          <span
                            className="cds--label"
                            style={{ color: 'var(--cds-support-warning)' }}
                          >
                            {name}
                          </span>
                          <pre
                            style={{
                              fontSize: '0.625rem',
                              marginTop: '0.25rem',
                              color: 'var(--cds-text-secondary)',
                              whiteSpace: 'pre-wrap',
                              wordBreak: 'break-all',
                              maxWidth: '200px'
                            }}
                          >
                            {JSON.stringify(args, null, 2)}
                          </pre>
                        </div>
                      </StructuredListCell>
                      <StructuredListCell>
                        {isRunningTool ? (
                          <InlineLoading status="active" description="Running" style={{ width: 'auto' }} />
                        ) : isError ? (
                          <span style={{ color: 'var(--cds-support-error)', fontSize: '0.75rem' }}>Error</span>
                        ) : (
                          <span style={{ color: 'var(--cds-support-success)', fontSize: '0.75rem' }}>Done</span>
                        )}
                      </StructuredListCell>
                      <StructuredListCell>
                        {result ? (
                          <pre
                            style={{
                              fontSize: '0.625rem',
                              color: isError
                                ? 'var(--cds-support-error)'
                                : 'var(--cds-text-secondary)',
                              whiteSpace: 'pre-wrap',
                              wordBreak: 'break-all',
                              maxWidth: '200px',
                              maxHeight: '80px',
                              overflow: 'auto'
                            }}
                          >
                            {(() => {
                              try {
                                return JSON.stringify(JSON.parse(result), null, 2)
                              } catch {
                                return result
                              }
                            })()}
                          </pre>
                        ) : (
                          <span style={{ color: 'var(--cds-text-placeholder)', fontSize: '0.75rem' }}>—</span>
                        )}
                      </StructuredListCell>
                    </StructuredListRow>
                  )
                })}
              </StructuredListBody>
            </StructuredListWrapper>
          </div>
        )}

        {/* Streamed content — plain text */}
        {content && (
          <div>
            <p
              className="cds--label"
              style={{ marginBottom: '0.5rem', color: 'var(--cds-text-secondary)' }}
            >
              Response
            </p>
            <pre
              style={{
                fontFamily: 'var(--cds-body-short-01-font-family, inherit)',
                fontSize: '0.875rem',
                color: 'var(--cds-text-primary)',
                whiteSpace: 'pre-wrap',
                wordBreak: 'break-word',
                background: 'var(--cds-layer-01)',
                padding: '1rem',
                borderRadius: '0',
                border: '1px solid var(--cds-border-subtle-01)'
              }}
            >
              {content}
            </pre>
          </div>
        )}

        {/* Error display */}
        {error && (
          <InlineNotification
            kind="error"
            title="Error"
            subtitle={error}
            hideCloseButton
          />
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
        <div style={{ display: 'flex', alignItems: 'flex-end', gap: '0.5rem' }}>
          <div style={{ flex: 1 }}>
            <TextArea
              id="studio-chat-input"
              labelText=""
              hideLabel
              placeholder={disabled ? 'Select an agent or team to start' : 'Ask anything...'}
              value={input}
              onChange={(e: React.ChangeEvent<HTMLTextAreaElement>) => setInput(e.target.value)}
              onKeyDown={(e: React.KeyboardEvent<HTMLTextAreaElement>) => {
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
              disabled={disabled || isRunning}
              rows={2}
              style={{ resize: 'none' }}
            />
          </div>
          <Button
            kind="primary"
            renderIcon={SendAlt}
            iconDescription="Send"
            hasIconOnly
            onClick={handleSubmit}
            disabled={disabled || !input.trim() || isRunning}
            size="md"
            style={{ marginBottom: '0.25rem' }}
          />
        </div>
      </div>
    </div>
  )
}
