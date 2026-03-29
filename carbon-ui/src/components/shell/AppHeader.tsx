'use client'

import { useEffect, useState } from 'react'
import {
  Header,
  HeaderMenuButton,
  HeaderName,
  HeaderGlobalBar,
  HeaderGlobalAction,
  SkipToContent
} from '@carbon/react'
import { Light, Moon, ToolsAlt, Events } from '@carbon/icons-react'
import { useTheme } from 'next-themes'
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
 * - Theme toggle — switches between Carbon White and G90 (light / dark)
 *
 * **Hydration guard:** `resolvedTheme` from `next-themes` is `undefined` during
 * SSR. A `mounted` state is set after client mount so the theme icon (`Light`
 * or `Moon`) is never rendered server-side, preventing a React hydration
 * mismatch.
 */
export default function AppHeader({
  isSideNavExpanded,
  onClickSideNavExpand
}: AppHeaderProps) {
  const { resolvedTheme, setTheme } = useTheme()
  const pathname = usePathname()
  const isChat = pathname?.startsWith('/chat')
  const [mounted, setMounted] = useState(false)

  // Only render theme-sensitive UI after client mount to avoid SSR hydration mismatch
  useEffect(() => {
    setMounted(true)
  }, [])

  const {
    toolCallPanelOpen,
    setToolCallPanelOpen,
    chatSessionsPanelOpen,
    setChatSessionsPanelOpen
  } = useStore()

  function toggleTheme() {
    setTheme(resolvedTheme === 'dark' ? 'light' : 'dark')
  }

  const isDark = mounted && resolvedTheme === 'dark'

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

        {/* Theme toggle — suppress hydration mismatch by only rendering after mount */}
        <HeaderGlobalAction
          aria-label="Toggle theme"
          onClick={toggleTheme}
          tooltipAlignment="end"
        >
          {mounted ? (
            isDark ? <Light size={20} /> : <Moon size={20} />
          ) : (
            <Moon size={20} />
          )}
        </HeaderGlobalAction>
      </HeaderGlobalBar>
    </Header>
  )
}
