'use client'

import { useEffect, useRef, useState } from 'react'
import { SendAlt, StopOutline } from '@carbon/icons-react'
import { toast } from 'sonner'

import { useStore } from '@/store'
import useAIChatStreamHandler from '@/hooks/useAIStreamHandler'
import MessageList from '@/components/chat/MessageList'

const NEAR_BOTTOM_THRESHOLD = 80

/**
 * Minimal chat surface for the dashboard route — reuses the shared message
 * store + stream handler (`useAIChatStreamHandler`), which targets whatever
 * `mode`/`team` is set; the dashboard page pins those to the `ibmi-dashboard`
 * team. Self-contained (no global fixed positioning) so it fits inside a pane.
 */
export default function DashboardChat({ disabled }: { disabled?: boolean }) {
  const { chatInputRef } = useStore()
  const { handleStreamResponse, cancelRun } = useAIChatStreamHandler()
  const isStreaming = useStore((s) => s.isStreaming)
  const messages = useStore((s) => s.messages)

  const [input, setInput] = useState('')
  const scrollRef = useRef<HTMLDivElement>(null)
  const userScrolledUp = useRef(false)
  const prevLen = useRef(0)

  useEffect(() => {
    const el = scrollRef.current
    if (!el) return
    if (messages.length > prevLen.current) {
      prevLen.current = messages.length
      userScrolledUp.current = false
    }
    if (!userScrolledUp.current) {
      el.scrollTo({ top: el.scrollHeight })
    }
  }, [messages])

  const handleScroll = () => {
    const el = scrollRef.current
    if (!el) return
    userScrolledUp.current =
      el.scrollHeight - el.scrollTop - el.clientHeight >= NEAR_BOTTOM_THRESHOLD
  }

  const submit = async () => {
    if (!input.trim() || isStreaming) return
    const msg = input
    setInput('')
    try {
      await handleStreamResponse(msg)
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e))
    }
  }

  // Auto-grow the textarea with its content, up to a max height. Only show a
  // scrollbar once we hit that cap — otherwise it fits exactly, no gutter.
  const MAX_INPUT_HEIGHT = 160
  useEffect(() => {
    const el = (chatInputRef as unknown as React.RefObject<HTMLTextAreaElement>)
      .current
    if (!el) return
    el.style.height = 'auto'
    const full = el.scrollHeight
    el.style.height = `${Math.min(full, MAX_INPUT_HEIGHT)}px`
    el.style.overflowY = full > MAX_INPUT_HEIGHT ? 'auto' : 'hidden'
  }, [input, chatInputRef])

  return (
    <div
      style={{
        display: 'flex',
        flexDirection: 'column',
        height: '100%',
        minWidth: 0,
        background: 'var(--cds-layer-01)'
      }}
    >
      <div
        ref={scrollRef}
        onScroll={handleScroll}
        style={{ flex: 1, overflowY: 'auto', padding: '1rem' }}
      >
        <div
          className="chat-messages"
          style={{ maxWidth: 760, margin: '0 auto', display: 'flex', flexDirection: 'column' }}
        >
          <MessageList />
        </div>
      </div>
      <div
        style={{
          borderTop: '1px solid var(--cds-border-subtle)',
          padding: '0.75rem 1rem',
          display: 'flex',
          alignItems: 'flex-end',
          gap: '0.5rem',
          background: 'var(--cds-layer-01)'
        }}
      >
        <textarea
          ref={chatInputRef as unknown as React.RefObject<HTMLTextAreaElement>}
          rows={1}
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => {
            if (
              e.key === 'Enter' &&
              !e.shiftKey &&
              !e.nativeEvent.isComposing
            ) {
              e.preventDefault()
              submit()
            }
          }}
          disabled={disabled || isStreaming}
          placeholder={
            disabled
              ? 'Connecting…'
              : 'Ask for a dashboard — Enter to send, Shift+Enter for a new line'
          }
          style={{
            flex: 1,
            resize: 'none',
            overflowY: 'hidden',
            maxHeight: 160,
            background: 'var(--cds-field-01)',
            border: '1px solid var(--cds-border-strong)',
            borderRadius: 4,
            outline: 'none',
            fontSize: '0.875rem',
            lineHeight: 1.4,
            padding: '0.625rem 0.75rem',
            color: 'var(--cds-text-primary)',
            fontFamily: "'IBM Plex Sans', sans-serif"
          }}
        />
        {isStreaming ? (
          <button
            onClick={cancelRun}
            aria-label="Stop"
            style={{
              background: 'none',
              border: 'none',
              padding: '0.5rem',
              cursor: 'pointer',
              color: 'var(--cds-support-error)',
              display: 'flex'
            }}
          >
            <StopOutline size={20} />
          </button>
        ) : (
          <button
            onClick={submit}
            disabled={disabled || !input.trim()}
            aria-label="Send"
            style={{
              background: 'none',
              border: 'none',
              padding: '0.5rem',
              cursor: disabled || !input.trim() ? 'not-allowed' : 'pointer',
              opacity: disabled || !input.trim() ? 0.4 : 1,
              color: 'var(--cds-link-primary)',
              display: 'flex'
            }}
          >
            <SendAlt size={20} />
          </button>
        )}
      </div>
    </div>
  )
}
