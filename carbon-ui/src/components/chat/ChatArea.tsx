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
        minHeight: 0,
        overflow: 'hidden',
        background: 'var(--cds-layer-01, #f4f4f4)'
      }}
    >
      {/* Scrollable message area */}
      <div
        style={{
          flex: 1,
          overflowY: 'auto',
          overflowX: 'hidden',
          padding: '1.5rem 1rem 0.5rem',
          paddingBottom: '120px',
          minHeight: 0
        }}
      >
        <div
          className="chat-messages"
          style={{
            maxWidth: '672px',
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
