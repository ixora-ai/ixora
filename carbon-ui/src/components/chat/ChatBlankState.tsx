'use client'

import { useEffect, useState } from 'react'
import { ArrowRight, Sun } from '@carbon/icons-react'
import { Tile } from '@carbon/react'
import { useQueryState } from 'nuqs'
import useAIChatStreamHandler from '@/hooks/useAIStreamHandler'
import { useStore } from '@/store'
import { getQuickPromptsAPI } from '@/api/os'
import { toast } from 'sonner'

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

interface ExamplePrompt {
  title?: string
  description: string
}

const fallbackPrompts: ExamplePrompt[] = [
  {
    title: 'Security Analysis',
    description: 'Analyze security configurations and user permissions on my IBM i system'
  },
  {
    title: 'Database Query',
    description: 'What are the best practices for indexing in Db2 for i?'
  },
  {
    title: 'SQL Services',
    description: 'Show me how to use SQL services to monitor system performance'
  }
]

const ChatBlankState = () => {
  const { handleStreamResponse } = useAIChatStreamHandler()
  const [agentId] = useQueryState('agent')
  const [teamId] = useQueryState('team')
  const selectedEndpoint = useStore((state) => state.selectedEndpoint)
  const authToken = useStore((state) => state.authToken)
  const [quickPrompts, setQuickPrompts] = useState<Record<string, string[]> | null>(null)

  useEffect(() => {
    const fetchPrompts = async () => {
      setQuickPrompts(await getQuickPromptsAPI(selectedEndpoint, authToken))
    }
    fetchPrompts()
  }, [selectedEndpoint, authToken])

  const entityId = agentId ?? teamId
  const configPrompts = entityId ? quickPrompts?.[entityId] : undefined
  const examplePrompts: ExamplePrompt[] = configPrompts?.length
    ? configPrompts.map((prompt) => ({ description: prompt }))
    : fallbackPrompts

  const handleCardClick = async (description: string) => {
    try {
      await handleStreamResponse(description)
    } catch (error) {
      toast.error(
        `Error: ${error instanceof Error ? error.message : String(error)}`
      )
    }
  }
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
        Hi, I am iXora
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
        Your dedicated IBM i AI Operations Platform. iXora features specialized agents including IBMi Security Assistant, IBMi Knowledge Assistant, and IBMi SQL Services Assistant, along with collaborative teams like IBMi Team and Multi-Session Security Team to provide comprehensive, intelligent assistance for your IBM i environment.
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
            onClick={() => handleCardClick(prompt.description)}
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
            {prompt.title && (
              <div
                className="blank-state-card-title"
                style={{
                  fontSize: '0.875rem',
                  fontWeight: 600
                }}
              >
                {prompt.title}
              </div>
            )}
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
