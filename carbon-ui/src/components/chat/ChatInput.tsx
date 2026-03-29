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
      className="chat-input-container"
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: '0.75rem',
        width: '100%',
        padding: '0.25rem 0.25rem',
        borderRadius: '8px',
        maxWidth: '1000px',
        margin: '0 auto'
      }}
    >
      {/* Menu Icon */}
      <button
        className="chat-input-icon-btn"
        style={{
          background: 'none',
          border: 'none',
          padding: '0.5rem',
          cursor: 'pointer',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          transition: 'color 0.2s'
        }}
      >
        <Menu size={20} />
      </button>

      {/* Input Field */}
      <input
        id="chat-input"
        type="text"
        className="chat-input-field"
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
          fontSize: '0.875rem',
          padding: '0.5rem',
          fontFamily: 'inherit'
        }}
      />

      {/* Right Icons */}
      <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
        {/* Up Arrow Icon */}
        <button
          className="chat-input-icon-btn"
          style={{
            background: 'none',
            border: 'none',
            padding: '0.5rem',
            cursor: 'pointer',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            transition: 'color 0.2s'
          }}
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
            className="chat-input-icon-btn"
            style={{
              background: 'none',
              border: 'none',
              padding: '0.5rem',
              cursor: isDisabled || !inputMessage.trim() ? 'not-allowed' : 'pointer',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              transition: 'color 0.2s',
              opacity: isDisabled || !inputMessage.trim() ? 0.5 : 1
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
