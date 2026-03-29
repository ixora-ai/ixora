'use client'

import { useState, useEffect } from 'react'
import { Menu, SendAlt, StopOutline, ArrowUp } from '@carbon/icons-react'
import { useStore } from '@/store'
import useAIChatStreamHandler from '@/hooks/useAIStreamHandler'
import { useQueryState } from 'nuqs'
import { toast } from 'sonner'

const ChatInput = () => {
  const { chatInputRef } = useStore()
  const { handleStreamResponse, cancelRun, continueRun } = useAIChatStreamHandler()

  // Register continueRun in store so InlineToolCalls can access it
  useEffect(() => {
    useStore.getState().setContinueRunFn(continueRun)
    return () => {
      useStore.getState().setContinueRunFn(null)
    }
  }, [continueRun])

  const [selectedAgent] = useQueryState('agent')
  const [teamId] = useQueryState('team')
  const [inputMessage, setInputMessage] = useState('')
  const isStreaming = useStore((state) => state.isStreaming)

  const isDisabled = !(selectedAgent || teamId)

  const handleSubmit = async () => {
    if (!inputMessage.trim()) return
    const currentMessage = inputMessage
    setInputMessage('')
    try {
      await handleStreamResponse(currentMessage)
    } catch (error) {
      toast.error(
        `Error: ${error instanceof Error ? error.message : String(error)}`
      )
    }
  }

  const handleKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (
      e.key === 'Enter' &&
      !e.nativeEvent.isComposing &&
      !isStreaming
    ) {
      e.preventDefault()
      handleSubmit()
    }
  }

  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: '0.75rem',
        width: '100%',
        padding: '0.75rem 1rem',
        backgroundColor: 'rgba(255, 255, 255, 0.08)',
        borderRadius: '8px',
        maxWidth: '1400px',
        margin: '0 auto'
      }}
    >
      {/* Menu Icon */}
      <button
        style={{
          background: 'none',
          border: 'none',
          padding: '0.5rem',
          cursor: 'pointer',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          color: 'rgba(255, 255, 255, 0.7)',
          transition: 'color 0.2s'
        }}
        onMouseEnter={(e) => e.currentTarget.style.color = 'rgba(255, 255, 255, 1)'}
        onMouseLeave={(e) => e.currentTarget.style.color = 'rgba(255, 255, 255, 0.7)'}
      >
        <Menu size={20} />
      </button>

      {/* Input Field */}
      <input
        id="chat-input"
        type="text"
        placeholder={
          isDisabled
            ? 'Select an agent or team to begin...'
            : 'Type something'
        }
        value={inputMessage}
        onChange={(e) => setInputMessage(e.target.value)}
        onKeyDown={handleKeyDown}
        disabled={isDisabled || isStreaming}
        ref={chatInputRef as any}
        style={{
          flex: 1,
          background: 'none',
          border: 'none',
          outline: 'none',
          color: 'rgba(255, 255, 255, 0.9)',
          fontSize: '0.875rem',
          padding: '0.5rem',
          fontFamily: 'inherit'
        }}
      />

      {/* Right Icons */}
      <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
        {/* Up Arrow Icon */}
        <button
          style={{
            background: 'none',
            border: 'none',
            padding: '0.5rem',
            cursor: 'pointer',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            color: 'rgba(255, 255, 255, 0.7)',
            transition: 'color 0.2s'
          }}
          onMouseEnter={(e) => e.currentTarget.style.color = 'rgba(255, 255, 255, 1)'}
          onMouseLeave={(e) => e.currentTarget.style.color = 'rgba(255, 255, 255, 0.7)'}
        >
          <ArrowUp size={20} />
        </button>

        {/* Send/Stop Button */}
        {isStreaming ? (
          <button
            onClick={cancelRun}
            style={{
              background: 'none',
              border: 'none',
              padding: '0.5rem',
              cursor: 'pointer',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              color: '#da1e28',
              transition: 'color 0.2s'
            }}
            onMouseEnter={(e) => e.currentTarget.style.color = '#ff6b6b'}
            onMouseLeave={(e) => e.currentTarget.style.color = '#da1e28'}
          >
            <StopOutline size={20} />
          </button>
        ) : (
          <button
            onClick={handleSubmit}
            disabled={isDisabled || !inputMessage.trim()}
            style={{
              background: 'none',
              border: 'none',
              padding: '0.5rem',
              cursor: isDisabled || !inputMessage.trim() ? 'not-allowed' : 'pointer',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              color: isDisabled || !inputMessage.trim() ? 'rgba(255, 255, 255, 0.3)' : 'rgba(255, 255, 255, 0.7)',
              transition: 'color 0.2s',
              opacity: isDisabled || !inputMessage.trim() ? 0.5 : 1
            }}
            onMouseEnter={(e) => {
              if (!isDisabled && inputMessage.trim()) {
                e.currentTarget.style.color = 'rgba(255, 255, 255, 1)'
              }
            }}
            onMouseLeave={(e) => {
              if (!isDisabled && inputMessage.trim()) {
                e.currentTarget.style.color = 'rgba(255, 255, 255, 0.7)'
              }
            }}
          >
            <SendAlt size={20} />
          </button>
        )}
      </div>
    </div>
  )
}

export default ChatInput
