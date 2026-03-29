'use client'

import { useStore } from '@/store'
import { AgentMessage, UserMessage } from './MessageItem'
import ChatBlankState from './ChatBlankState'

const MessageList = () => {
  const { messages } = useStore()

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
        const key = `${message.role}-${index}`
        if (message.role === 'user') {
          return <UserMessage key={key} message={message} />
        }
        if (message.role === 'agent') {
          return <AgentMessage key={key} message={message} />
        }
        return null
      })}
    </>
  )
}

export default MessageList
