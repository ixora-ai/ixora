'use client'

import { useEffect, useRef } from 'react'
import { useStore } from '@/store'
import { AgentMessage, UserMessage } from './MessageItem'
import ChatBlankState from './ChatBlankState'

/**
 * MessageList
 *
 * Renders the full list of chat messages from the Zustand `messages` array.
 * Delegates to `UserMessage` or `AgentMessage` based on `message.role`.
 *
 * Auto-scroll: a sentinel `<div ref={bottomRef}>` is placed after the last
 * message. A `useEffect` on `messages` calls `scrollIntoView({ behavior: 'smooth' })`
 * so new messages scroll into view automatically.
 *
 * When `messages` is empty, renders `ChatBlankState` centred in the viewport.
 */
const MessageList = () => {
  const { messages } = useStore()
  const bottomRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages])

  if (!messages || messages.length === 0) {
    return (
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          height: '100%',
          minHeight: '200px'
        }}
      >
        <ChatBlankState />
      </div>
    )
  }

  return (
    <>
      {messages.map((message, index) => {
        const key = `${message.role}-${message.created_at}-${index}`
        if (message.role === 'user') {
          return <UserMessage key={key} message={message} />
        }
        if (message.role === 'agent') {
          return <AgentMessage key={key} message={message} />
        }
        return null
      })}
      <div ref={bottomRef} />
    </>
  )
}

export default MessageList
