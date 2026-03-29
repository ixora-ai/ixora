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
        overflow: 'hidden'
      }}
    >
      {/* Scrollable message area */}
      <div
        style={{
          flex: 1,
          overflowY: 'auto',
          padding: '1rem 1rem 0.5rem'
        }}
      >
        <div
          style={{
            maxWidth: '672px',
            margin: '0 auto',
            display: 'flex',
            flexDirection: 'column',
            gap: '1.5rem',
            minHeight: '100%'
          }}
        >
          <MessageList />
        </div>
      </div>

      {/* Sticky input at bottom */}
      <div
        style={{
          padding: '0 1rem',
          borderTop: '1px solid var(--cds-border-subtle-01, #e0e0e0)'
        }}
      >
        <ChatInput />
      </div>
    </Layer>
  )
}

export default ChatArea
