'use client'

import { useEffect, useRef, useCallback } from 'react'
import { Layer } from '@carbon/react'
import { useStore } from '@/store'
import MessageList from './MessageList'
import ChatInput from './ChatInput'

const NEAR_BOTTOM_THRESHOLD = 80

const ChatArea = () => {
  const { messages, isStreaming } = useStore()
  const scrollRef = useRef<HTMLDivElement>(null)
  const userScrolledUpRef = useRef(false)
  const prevMessageLengthRef = useRef(0)

  const isNearBottom = useCallback(() => {
    const el = scrollRef.current
    if (!el) return true
    return el.scrollHeight - el.scrollTop - el.clientHeight < NEAR_BOTTOM_THRESHOLD
  }, [])

  const scrollToBottom = useCallback((smooth = true) => {
    const el = scrollRef.current
    if (!el) return
    el.scrollTo({ top: el.scrollHeight, behavior: smooth ? 'smooth' : 'instant' })
  }, [])

  // When a new message is added, always scroll to bottom and re-engage auto-scroll
  useEffect(() => {
    if (messages.length > prevMessageLengthRef.current) {
      prevMessageLengthRef.current = messages.length
      userScrolledUpRef.current = false
      scrollToBottom()
    }
  }, [messages.length, scrollToBottom])

  // During streaming, scroll to bottom only if user hasn't scrolled away
  useEffect(() => {
    if (isStreaming && !userScrolledUpRef.current) {
      scrollToBottom(false)
    }
  }, [messages, isStreaming, scrollToBottom])

  const handleScroll = useCallback(() => {
    userScrolledUpRef.current = !isNearBottom()
  }, [isNearBottom])

  return (
    <Layer
      style={{
        flex: 1,
        display: 'flex',
        flexDirection: 'column',
        minWidth: 0,
        minHeight: 0,
        overflow: 'hidden',
        background: 'var(--cds-layer-01, #f4f4f4)'
      }}
    >
      {/* Scrollable message area */}
      <div
        ref={scrollRef}
        onScroll={handleScroll}
        style={{
          flex: 1,
          overflowY: 'auto',
          overflowX: 'hidden',
          padding: '1.5rem 1rem 0.5rem',
          paddingBottom: '100px',
          minHeight: 0
        }}
      >
        <div
          className="chat-messages"
          style={{
            maxWidth: '1100px',
            margin: '0 auto',
            display: 'flex',
            flexDirection: 'column'
          }}
        >
          <MessageList />
        </div>
      </div>

      {/* Fixed input at bottom */}
      <div
        style={{
          position: 'fixed',
          bottom: 0,
          left: '48px',
          right: 0,
          padding: '0 1rem 1.5rem',
          zIndex: 100
        }}
      >
        <ChatInput />
      </div>
    </Layer>
  )
}

export default ChatArea
