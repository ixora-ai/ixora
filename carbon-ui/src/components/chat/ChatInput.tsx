'use client'

import { useState, useEffect, useRef } from 'react'
import { Menu, SendAlt, StopOutline } from '@carbon/icons-react'
import { useStore } from '@/store'
import useAIChatStreamHandler from '@/hooks/useAIStreamHandler'
import { useQueryState } from 'nuqs'
import { toast } from 'sonner'

const examplePrompts = [
  { label: 'User profiles', text: 'Show all enabled user profiles and their special authorities' },
  { label: 'CPU usage', text: 'What are the top 5 jobs currently consuming the most CPU?' },
  { label: 'PTF status', text: 'Check PTF status and list any missing security patches' },
  { label: 'Active jobs', text: 'Query all active jobs running in the QINTER subsystem' },
  { label: 'Sign-on failures', text: 'Analyze failed sign-on attempts from the last 24 hours' },
  { label: 'Library tables', text: 'List all tables in the QIWS library with their row counts' },
  { label: 'System values', text: 'Show critical security-related system values and their current settings' },
  { label: 'Journal analysis', text: 'Show recent journal entries for the QAUDJRN audit journal' },
]

const ChatInput = () => {
  const { chatInputRef } = useStore()
  const { handleStreamResponse, cancelRun, continueRun } = useAIChatStreamHandler()

  useEffect(() => {
    useStore.getState().setContinueRunFn(continueRun)
    return () => {
      useStore.getState().setContinueRunFn(null)
    }
  }, [continueRun])

  const [selectedAgent] = useQueryState('agent')
  const [teamId] = useQueryState('team')
  const [inputMessage, setInputMessage] = useState('')
  const [showExamples, setShowExamples] = useState(false)
  const isStreaming = useStore((state) => state.isStreaming)
  const wrapperRef = useRef<HTMLDivElement>(null)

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
    if (e.key === 'Enter' && !e.nativeEvent.isComposing && !isStreaming) {
      e.preventDefault()
      handleSubmit()
    }
  }

  const handleExampleClick = (text: string) => {
    setInputMessage(text)
    setShowExamples(false)
    if (chatInputRef?.current) {
      chatInputRef.current.focus()
    }
  }

  useEffect(() => {
    const handleClickOutside = (e: MouseEvent) => {
      if (wrapperRef.current && !wrapperRef.current.contains(e.target as Node)) {
        setShowExamples(false)
      }
    }
    if (showExamples) {
      document.addEventListener('mousedown', handleClickOutside)
    }
    return () => document.removeEventListener('mousedown', handleClickOutside)
  }, [showExamples])

  return (
    <div
      ref={wrapperRef}
      style={{ position: 'relative', maxWidth: '1000px', margin: '0 auto', width: '100%' }}
    >
      {/* Examples popup — opens upward when Menu icon is clicked */}
      {showExamples && (
        <div className="examples-popup">
          <p className="examples-popup-heading">Try asking about</p>
          <div className="examples-popup-grid">
            {examplePrompts.map((p) => (
              <button
                key={p.label}
                className="examples-popup-chip"
                onClick={() => handleExampleClick(p.text)}
              >
                <span className="examples-chip-label">{p.label}</span>
                <span className="examples-chip-text">{p.text}</span>
              </button>
            ))}
          </div>
        </div>
      )}

      {/* Main input row */}
      <div
        className="chat-input-container"
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: '0.75rem',
          width: '100%',
          padding: '0.25rem 0.25rem',
          borderRadius: '8px'
        }}
      >
        {/* Menu Icon — toggles examples popup */}
        <button
          className={`chat-input-icon-btn${showExamples ? ' active' : ''}`}
          aria-label="Show example prompts"
          aria-expanded={showExamples}
          onClick={() => setShowExamples(!showExamples)}
          style={{
            background: 'none',
            border: 'none',
            padding: '0.5rem',
            cursor: 'pointer',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            transition: 'color 0.2s',
            color: showExamples ? '#0f62fe' : undefined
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
              : 'Ask about security analysis, database queries, or SQL services...'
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
            fontFamily: "'IBM Plex Sans', sans-serif"
          }}
        />

        {/* Send / Stop button */}
        <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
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
              onMouseEnter={(e) => (e.currentTarget.style.color = '#ff6b6b')}
              onMouseLeave={(e) => (e.currentTarget.style.color = '#da1e28')}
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
                opacity: isDisabled || !inputMessage.trim() ? 0.5 : 1,
                color: isDisabled || !inputMessage.trim() ? 'inherit' : '#0f62fe'
              }}
            >
              <SendAlt size={20} />
            </button>
          )}
        </div>
      </div>
    </div>
  )
}

export default ChatInput
