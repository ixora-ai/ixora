'use client'

import { useEffect } from 'react'
import { useStore } from '@/store'
import useChatActions from '@/hooks/useChatActions'
import { useChatSessions } from '@/hooks/useChatSessions'
import ChatArea from './ChatArea'
import { ToolCallPanel } from './ToolCallPanel'
import { SessionsPanel } from './SessionsPanel'
import ChatNavBar from './ChatNavBar'

export default function ChatPage() {
  const hasEnvToken = !!process.env.NEXT_PUBLIC_OS_SECURITY_KEY
  const envToken = process.env.NEXT_PUBLIC_OS_SECURITY_KEY || ''

  const {
    selectedEndpoint,
    hydrated,
    mode,
    authToken,
    setAuthToken,
    savedEndpoints,
    setSavedEndpoints,
    activeEndpointId,
    setChatSessionsPanelOpen,
    chatSessionsPanelOpen
  } = useStore()

  const { initialize, clearChat } = useChatActions()

  // Initialize endpoint on mount/change
  useEffect(() => {
    if (hydrated) initialize()
  }, [selectedEndpoint, initialize, hydrated, mode])

  // Handle env token initialization
  useEffect(() => {
    if (hasEnvToken && envToken && !authToken) {
      setAuthToken(envToken)
      if (activeEndpointId && savedEndpoints.length > 0) {
        const updated = savedEndpoints.map((ep) =>
          ep.id === activeEndpointId ? { ...ep, authToken: envToken } : ep
        )
        setSavedEndpoints(updated)
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hasEnvToken, envToken])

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
        height: '100%',
        overflow: 'hidden'
      }}
    >
      <ChatNavBar
        onNewSession={handleNewSession}
        onOpenSessions={handleOpenSessions}
        onOpenConfig={handleOpenConfig}
      />
      <div
        style={{
          display: 'flex',
          flex: 1,
          overflow: 'hidden'
        }}
      >
        <ChatArea />
        <ToolCallPanel />
        <SessionsPanel />
      </div>
    </div>
  )
}
