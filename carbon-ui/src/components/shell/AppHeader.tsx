'use client'

import {
  Header,
  HeaderMenuButton,
  HeaderName,
  HeaderGlobalBar,
  SkipToContent
} from '@carbon/react'
import { usePathname } from 'next/navigation'
import AgentOSDropdown from './AgentOSDropdown'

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
        {/* AgentOSDropdown — only on Home page */}
        {isHomePage && (
          <div style={{ display: 'flex', alignItems: 'center', padding: '0 1rem' }}>
            <AgentOSDropdown />
          </div>
        )}
      </HeaderGlobalBar>
    </Header>
  )
}
