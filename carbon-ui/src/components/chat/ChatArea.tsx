'use client'

import { Layer } from '@carbon/react'
import MessageList from './MessageList'
import ChatInput from './ChatInput'

const ChatArea = () => {
  return (
    <Layer
      style={{
        flex: 1,
        display: 'flex',
        flexDirection: 'column',
        minWidth: 0,
        overflow: 'hidden',
        background: 'var(--cds-layer-01, #f4f4f4)'
      }}
    >
      {/* Scrollable message area */}
      <div
        style={{
          flex: 1,
          overflowY: 'auto',
          padding: '1.5rem 1rem 0.5rem'
        }}
      >
        <div
          className="chat-messages"
          style={{
            maxWidth: '672px',
            margin: '0 auto',
            minHeight: '100%',
            display: 'flex',
            flexDirection: 'column'
          }}
        >
          <MessageList />
        </div>
      </div>

      {/* Sticky input at bottom */}
      <div
        style={{
          padding: '0 1rem'
        }}
      >
        <ChatInput />
      </div>
    </Layer>
  )
}

export default ChatArea
