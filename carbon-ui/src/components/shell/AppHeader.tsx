'use client'

import { useState } from 'react'
import {
  Header,
  HeaderName,
  HeaderGlobalBar,
  SkipToContent
} from '@carbon/react'
import { usePathname } from 'next/navigation'
import { useQueryState } from 'nuqs'
import { STUDIO_PAGE_ENABLED } from '@/lib/features'
import AgentOSDropdown from './AgentOSDropdown'
import ChatHeaderControls from './ChatHeaderControls'
import StudioHeaderControls from './StudioHeaderControls'
import AgentConfigModal from './AgentConfigModal'
import UserMenu from './UserMenu'

/** Props for AppHeader */
interface AppHeaderProps {}

/**
 * AppHeader
 *
 * Top navigation bar rendered via Carbon `Header`. Contains:
 *
 * - `HeaderMenuButton` — hamburger that drives `AppSideNav` expand state
 * - `HeaderName` — app title / logo area linking to "/"
 * - `EndpointDropdown` — manage AgentOS backend connections (Home page only)
 * - `UserMenu` — the signed-in caller and sign out
 */
export default function AppHeader({}: AppHeaderProps) {
  const pathname = usePathname()
  const isHomePage = pathname === '/'
  const isChatPage = pathname === '/chat'
  const isStudioPage = STUDIO_PAGE_ENABLED && pathname === '/studio'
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
      <Header aria-label="iXora" className="app-header--with-sidebar">
        <SkipToContent />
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
          <UserMenu />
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
