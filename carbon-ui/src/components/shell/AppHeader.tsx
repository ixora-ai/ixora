'use client'

import { useState } from 'react'
import {
  Header,
  HeaderMenuButton,
  HeaderName,
  HeaderGlobalBar,
  SkipToContent
} from '@carbon/react'
import { usePathname } from 'next/navigation'
import { useQueryState } from 'nuqs'
import AgentOSDropdown from './AgentOSDropdown'
import ChatHeaderControls from './ChatHeaderControls'
import StudioHeaderControls from './StudioHeaderControls'
import AgentConfigModal from './AgentConfigModal'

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
 * - `EndpointDropdown` — manage AgentOS backend connections (Home page only)
 */
export default function AppHeader({
  isSideNavExpanded,
  onClickSideNavExpand
}: AppHeaderProps) {
  const pathname = usePathname()
  const isHomePage = pathname === '/'
  const isChatPage = pathname === '/chat'
  const isStudioPage = pathname === '/studio'
  const isSessionsPage = pathname === '/sessions'
  const isTracesPage = pathname === '/traces'
  const isKnowledgePage = pathname === '/knowledge'
  
  const [agentId] = useQueryState('agent')
  const [teamId] = useQueryState('team')
  const [configModalOpen, setConfigModalOpen] = useState(false)

  // Determine if we should show chat controls (on chat page when agent or team is selected)
  const showChatControls = isChatPage && !!(agentId || teamId)

  return (
    <>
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
          {showChatControls ? (
            <ChatHeaderControls onOpenConfigModal={() => setConfigModalOpen(true)} />
          ) : isStudioPage ? (
            <StudioHeaderControls />
          ) : (isHomePage || isSessionsPage || isTracesPage || isKnowledgePage) ? (
            <div style={{ display: 'flex', alignItems: 'center', padding: '0 1rem' }}>
              <AgentOSDropdown />
            </div>
          ) : null}
        </HeaderGlobalBar>
      </Header>

      {/* Backdrop with blur effect when modal is open */}
      {configModalOpen && (
        <div
          style={{
            position: 'fixed',
            top: 0,
            left: 0,
            right: 0,
            bottom: 0,
            backgroundColor: 'rgba(0, 0, 0, 0.5)',
            backdropFilter: 'blur(8px)',
            WebkitBackdropFilter: 'blur(8px)',
            zIndex: 8999,
            transition: 'all 0.2s ease-in-out'
          }}
          onClick={() => setConfigModalOpen(false)}
        />
      )}

      {/* Agent Configuration Modal */}
      <AgentConfigModal
        open={configModalOpen}
        onClose={() => setConfigModalOpen(false)}
      />
    </>
  )
}
