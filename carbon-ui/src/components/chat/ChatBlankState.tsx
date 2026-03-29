'use client'

import { Bot } from '@carbon/icons-react'
import { Tile } from '@carbon/react'

/**
 * ChatBlankState
 *
 * Empty state shown in the `MessageList` when no messages have been sent in
 * the current chat session. Renders a centred Carbon `Tile` with a `Bot`
 * icon and instructional copy to guide new users.
 *
 * Displayed when `messages` array in the Zustand store is empty.
 */
const ChatBlankState = () => {
  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        height: '100%',
        padding: '2rem'
      }}
    >
      <Tile
        style={{
          textAlign: 'center',
          padding: '3rem 4rem',
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          gap: '1rem',
          background: 'transparent',
          border: 'none'
        }}
      >
        <Bot size={48} style={{ opacity: 0.5 }} />
        <h2
          style={{
            fontSize: '1.5rem',
            fontWeight: 600,
            margin: 0
          }}
        >
          New Session
        </h2>
        <p
          style={{
            color: 'var(--cds-text-secondary, #525252)',
            margin: 0,
            fontSize: '0.875rem'
          }}
        >
          Enter your input to get started with your agent.
        </p>
      </Tile>
    </div>
  )
}

export default ChatBlankState
