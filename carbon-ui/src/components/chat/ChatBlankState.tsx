'use client'

import { ArrowRight, Sun } from '@carbon/icons-react'
import { Tile } from '@carbon/react'

/**
 * ChatBlankState
 *
 * Empty state shown in the `MessageList` when no messages have been sent in
 * the current chat session. Displays a welcome message with example prompts
 * in a card layout similar to AskIBMi.
 *
 * Displayed when `messages` array in the Zustand store is empty.
 */

const getGreeting = () => {
  const hour = new Date().getHours()
  if (hour < 12) return 'Good morning'
  if (hour < 18) return 'Good afternoon'
  return 'Good evening'
}

const getTimeString = () => {
  return new Date().toLocaleTimeString('en-US', {
    hour: 'numeric',
    minute: '2-digit',
    hour12: true
  })
}

const examplePrompts = [
  {
    title: 'Example 1',
    description: 'Give me a detailed report of my IBM i System health'
  },
  {
    title: 'Example 2',
    description: 'What is SELF in Db2 for i?'
  },
  {
    title: 'Example 3',
    description: 'Explain me how abc and xyz tables are related in TESTLIB?'
  }
]

const ChatBlankState = () => {
  return (
    <div
      style={{
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'flex-start',
        justifyContent: 'flex-start',
        width: '100%',
        maxWidth: '1200px',
        margin: '0 auto',
        padding: '3rem 2rem'
      }}
    >
      {/* Greeting */}
      <div
        className="blank-state-greeting"
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: '0.5rem',
          marginBottom: '1.5rem',
          fontSize: '0.875rem'
        }}
      >
        <Sun size={16} />
        <span>{getGreeting()} {getTimeString()}</span>
      </div>

      {/* Main Heading */}
      <h1
        className="blank-state-heading"
        style={{
          fontSize: '2.5rem',
          fontWeight: 300,
          margin: '0 0 1rem 0',
          lineHeight: 1.2
        }}
      >
        Hi, I am the new iXora
      </h1>

      {/* Subtitle */}
      <p
        className="blank-state-subtitle"
        style={{
          margin: '0 0 2.5rem 0',
          fontSize: '0.875rem',
          lineHeight: 1.5,
          maxWidth: '700px'
        }}
      >
        Your dedicated IBM i Agentic Ecosystem. iXora integrates a suite of specialized agents designed to master specific domains. From general knowledge consultation to complex CL command generation and Db2 database management, our agents collaborate to provide seamless, professional assistance.
      </p>

      {/* Example Cards */}
      <div
        style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fit, minmax(250px, 1fr))',
          gap: '1rem',
          width: '100%'
        }}
      >
        {examplePrompts.map((prompt, index) => (
          <Tile
            key={index}
            className="blank-state-card"
            style={{
              padding: '1.25rem',
              cursor: 'pointer',
              transition: 'all 0.2s ease',
              borderRadius: '8px',
              display: 'flex',
              flexDirection: 'column',
              gap: '0.75rem',
              position: 'relative'
            }}
          >
            <div
              className="blank-state-card-title"
              style={{
                fontSize: '0.875rem',
                fontWeight: 600
              }}
            >
              {prompt.title}
            </div>
            <div
              className="blank-state-card-description"
              style={{
                fontSize: '0.875rem',
                lineHeight: 1.4,
                flex: 1
              }}
            >
              {prompt.description}
            </div>
            <div
              style={{
                display: 'flex',
                justifyContent: 'flex-end',
                marginTop: '0.5rem'
              }}
            >
              <ArrowRight size={16} className="blank-state-card-icon" />
            </div>
          </Tile>
        ))}
      </div>
    </div>
  )
}

export default ChatBlankState
