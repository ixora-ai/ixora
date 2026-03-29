'use client'

import { useState, useEffect, useRef } from 'react'
import { TextArea, Button } from '@carbon/react'
import { SendAlt, StopOutline } from '@carbon/icons-react'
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

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (
      e.key === 'Enter' &&
      !e.nativeEvent.isComposing &&
      !e.shiftKey &&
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
        alignItems: 'flex-end',
        gap: '0.5rem',
        maxWidth: '672px',
        margin: '0 auto',
        width: '100%',
        paddingBottom: '0.5rem'
      }}
    >
      <div style={{ flex: 1 }}>
        <TextArea
          id="chat-input"
          labelText=""
          hideLabel
          placeholder={isDisabled ? 'Select an agent or team to start chatting' : 'Ask anything'}
          value={inputMessage}
          onChange={(e) => setInputMessage(e.target.value)}
          onKeyDown={handleKeyDown}
          disabled={isDisabled || isStreaming}
          rows={2}
          ref={chatInputRef as React.Ref<HTMLTextAreaElement>}
          style={{ resize: 'none' }}
        />
      </div>
      {isStreaming ? (
        <Button
          kind="danger--ghost"
          renderIcon={StopOutline}
          iconDescription="Stop"
          hasIconOnly
          onClick={cancelRun}
          size="md"
          style={{ marginBottom: '0.25rem' }}
        />
      ) : (
        <Button
          kind="primary"
          renderIcon={SendAlt}
          iconDescription="Send"
          hasIconOnly
          onClick={handleSubmit}
          disabled={isDisabled || !inputMessage.trim()}
          size="md"
          style={{ marginBottom: '0.25rem' }}
        />
      )}
    </div>
  )
}

export default ChatInput
