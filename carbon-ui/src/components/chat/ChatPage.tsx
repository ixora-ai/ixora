'use client'

import { useEffect } from 'react'
import { useStore } from '@/store'
import useChatActions from '@/hooks/useChatActions'
import { useChatSessions } from '@/hooks/useChatSessions'
import ChatArea from './ChatArea'
import { ToolCallPanel } from './ToolCallPanel'
import { SessionsPanel } from './SessionsPanel'

export default function ChatPage() {
  const {
    selectedEndpoint,
    hydrated,
    mode,
    setChatSessionsPanelOpen,
    chatSessionsPanelOpen
  } = useStore()

  const { initialize, clearChat } = useChatActions()

  // Initialize endpoint on mount/change
  useEffect(() => {
    if (hydrated) initialize()
  }, [selectedEndpoint, initialize, hydrated, mode])

  // Load sessions
  useChatSessions()

  const handleNewSession = () => {
    clearChat()
  }

  const handleOpenSessions = () => {
    setChatSessionsPanelOpen(!chatSessionsPanelOpen)
  }

  const handleOpenConfig = () => {
    // TODO: Implement config panel
    console.log('Open config')
  }

  return (
    <div
      style={{
        display: 'flex',
        flexDirection: 'column',
        height: 'calc(100vh - 48px)',
        maxHeight: 'calc(100vh - 48px)',
        overflow: 'hidden',
        position: 'fixed',
        top: '48px',
        left: '48px',
        right: 0,
        bottom: 0
      }}
    >
      <div
        style={{
          display: 'flex',
          flex: 1,
          overflow: 'hidden',
          minHeight: 0
        }}
      >
        <ChatArea />
        <ToolCallPanel />
        <SessionsPanel />
      </div>
    </div>
  )
}
