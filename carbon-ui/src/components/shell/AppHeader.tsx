'use client'

import {
  Header,
  HeaderMenuButton,
  HeaderName,
  HeaderGlobalBar,
  HeaderGlobalAction,
  SkipToContent
} from '@carbon/react'
import { ToolsAlt, Events } from '@carbon/icons-react'
import { usePathname } from 'next/navigation'
import { useStore } from '@/store'
import EndpointSelector from './EndpointSelector'

/** Props for AppHeader */
interface AppHeaderProps {
  /** Whether the side navigation rail is currently expanded */
  isSideNavExpanded: boolean
  /** Callback to toggle side navigation expand/collapse */
  onClickSideNavExpand: () => void
}

/**
 * AppHeader
 *
 * Top navigation bar rendered via Carbon `Header`. Contains:
 *
 * - `HeaderMenuButton` — hamburger that drives `AppSideNav` expand state
 * - `HeaderName` — app title / logo area linking to "/"
 * - `EndpointSelector` — manage AgentOS backend connections
 * - Chat-specific toggles (tool call panel, sessions panel) — only on `/chat`
 */
export default function AppHeader({
  isSideNavExpanded,
  onClickSideNavExpand
}: AppHeaderProps) {
  const pathname = usePathname()
  const isChat = pathname?.startsWith('/chat')

  const {
    toolCallPanelOpen,
    setToolCallPanelOpen,
    chatSessionsPanelOpen,
    setChatSessionsPanelOpen
  } = useStore()

  return (
    <Header aria-label="iXora">
      <SkipToContent />
      <HeaderMenuButton
        aria-label={isSideNavExpanded ? 'Close menu' : 'Open menu'}
        onClick={onClickSideNavExpand}
        isActive={isSideNavExpanded}
        aria-expanded={isSideNavExpanded}
      />
      <HeaderName href="/" prefix="">
        iXora
      </HeaderName>

      <HeaderGlobalBar>
        <EndpointSelector />

        {/* Tool call panel toggle — only on /chat */}
        {isChat && (
          <HeaderGlobalAction
            aria-label={toolCallPanelOpen ? 'Close tool calls' : 'Open tool calls'}
            isActive={toolCallPanelOpen}
            onClick={() => setToolCallPanelOpen(!toolCallPanelOpen)}
          >
            <ToolsAlt size={20} />
          </HeaderGlobalAction>
        )}

        {/* Sessions panel toggle — only on /chat */}
        {isChat && (
          <HeaderGlobalAction
            aria-label={chatSessionsPanelOpen ? 'Close sessions' : 'Open sessions'}
            isActive={chatSessionsPanelOpen}
            onClick={() => setChatSessionsPanelOpen(!chatSessionsPanelOpen)}
          >
            <Events size={20} />
          </HeaderGlobalAction>
        )}
      </HeaderGlobalBar>
    </Header>
  )
}
