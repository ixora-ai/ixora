'use client'

import { useEffect, useState } from 'react'
import type { CarbonIconType } from '@carbon/icons-react'
import {
  Home,
  Chat,
  IbmWatsonStudio,
  DataBase,
  Cognitive,
  DataVolume,
  Activity,
  Light,
  Moon
} from '@carbon/icons-react'
import { usePathname } from 'next/navigation'
import { useTheme } from 'next-themes'
import Link from 'next/link'

interface NavItem {
  label: string
  href: string
  icon: CarbonIconType
  hidden?: boolean
}

const NAV_ITEMS: NavItem[] = [
  { label: 'Home', href: '/', icon: Home },
  { label: 'Chat', href: '/chat', icon: Chat },
  { label: 'Studio', href: '/studio', icon: IbmWatsonStudio },
  { label: 'Knowledge', href: '/knowledge', icon: DataBase },
  { label: 'Memory', href: '/memory', icon: Cognitive },
  { label: 'Sessions', href: '/sessions', icon: DataVolume },
  { label: 'Traces', href: '/traces', icon: Activity },
]

interface AppSideNavProps {
  isSideNavExpanded: boolean
  onClose: () => void
}

export default function AppSideNav({ isSideNavExpanded, onClose }: AppSideNavProps) {
  const pathname = usePathname()
  const { resolvedTheme, setTheme } = useTheme()
  const [mounted, setMounted] = useState(false)

  useEffect(() => { setMounted(true) }, [])

  const isDark = mounted && resolvedTheme === 'dark'

  return (
    <>
      <nav
        aria-label="Side navigation"
        style={{
          position: 'fixed',
          top: '3rem',
          left: 0,
          bottom: 0,
          width: isSideNavExpanded ? '16rem' : '3rem',
          backgroundColor: isSideNavExpanded
            ? (isDark ? '#161616' : '#ffffff')
            : 'transparent',
          zIndex: 8001,
          display: 'flex',
          flexDirection: 'column',
          transition: 'width 0.15s ease',
          overflow: 'hidden',
        }}
      >
        {/* Nav items */}
        <div style={{ flex: 1, paddingTop: '0.5rem' }}>
          {NAV_ITEMS.map((item) => {
            const isActive = item.href === '/'
              ? pathname === '/'
              : pathname?.startsWith(item.href)
            const Icon = item.icon

            return (
              <Link
                key={item.href}
                href={item.href}
                onClick={() => { if (isSideNavExpanded) onClose() }}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  height: '2rem',
                  color: 'var(--cds-text-secondary, #c6c6c6)',
                  textDecoration: 'none',
                  fontSize: '0.875rem',
                  whiteSpace: 'nowrap',
                  backgroundColor: 'transparent',
                  transition: 'background-color 0.11s',
                }}
                onMouseEnter={(e) => {
                  e.currentTarget.style.backgroundColor = 'var(--cds-layer-hover-01, #353535)'
                }}
                onMouseLeave={(e) => {
                  e.currentTarget.style.backgroundColor = 'transparent'
                }}
              >
                {/* Icon container — same 3rem width as header hamburger */}
                <div style={{
                  width: '3rem',
                  height: '2rem',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  flexShrink: 0,
                  borderInlineStart: isActive ? '3px solid var(--cds-border-interactive, #4589ff)' : '3px solid transparent',
                }}>
                  <Icon size={20} style={{
                    fill: isActive ? 'var(--cds-icon-primary, #f4f4f4)' : 'var(--cds-icon-secondary, #c6c6c6)',
                  }} />
                </div>
                {isSideNavExpanded && (
                  <span style={{
                    color: isActive ? 'var(--cds-text-primary, #f4f4f4)' : 'var(--cds-text-secondary, #c6c6c6)',
                    fontWeight: isActive ? 600 : 400,
                    paddingInlineStart: '0.5rem',
                  }}>
                    {item.label}
                  </span>
                )}
              </Link>
            )
          })}
        </div>

        {/* Theme toggle */}
        <button
          onClick={() => setTheme(isDark ? 'light' : 'dark')}
          aria-label={isDark ? 'Switch to light mode' : 'Switch to dark mode'}
          className="side-nav-theme-toggle"
          style={{
            display: 'flex',
            alignItems: 'center',
            height: '2rem',
            marginBottom: '1rem',
            backgroundColor: 'transparent',
            border: 'none',
            cursor: 'pointer',
            color: 'var(--cds-text-secondary, #c6c6c6)',
            fontSize: '0.875rem',
            whiteSpace: 'nowrap',
            transition: 'background-color 0.11s',
            width: '100%',
          }}
          onMouseEnter={(e) => {
            e.currentTarget.style.backgroundColor = 'var(--cds-layer-hover-01, #353535)'
          }}
          onMouseLeave={(e) => {
            e.currentTarget.style.backgroundColor = 'transparent'
          }}
        >
          <div style={{
            width: '3rem',
            height: '2rem',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            flexShrink: 0,
          }}>
            {mounted ? (isDark ? <Light size={20} /> : <Moon size={20} />) : <Moon size={20} />}
          </div>
          {isSideNavExpanded && <span style={{ paddingInlineStart: '0.5rem' }}>{isDark ? 'Light' : 'Dark'}</span>}
        </button>
      </nav>

      {/* Overlay */}
      {isSideNavExpanded && (
        <div
          onClick={onClose}
          style={{
            position: 'fixed',
            top: '3rem',
            left: '16rem',
            right: 0,
            bottom: 0,
            zIndex: 8000,
            backgroundColor: 'rgba(0, 0, 0, 0.5)',
          }}
        />
      )}
    </>
  )
}
