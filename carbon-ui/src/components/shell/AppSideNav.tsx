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
  Moon,
  Menu,
  Close,
} from '@carbon/icons-react'
import { usePathname } from 'next/navigation'
import { useTheme } from 'next-themes'
import Link from 'next/link'

const ICON_SIZE = 20
const ROW_HEIGHT = '3rem'
const RAIL_WIDTH = '3rem'
const EXPANDED_WIDTH = '16rem'

interface NavItem {
  label: string
  href: string
  icon: CarbonIconType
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

/** Shared icon cell — keeps every icon centered in the same column */
function IconCell({ children }: { children: React.ReactNode }) {
  return (
    <div style={{
      width: RAIL_WIDTH,
      height: ROW_HEIGHT,
      display: 'flex',
      alignItems: 'center',
      justifyContent: 'center',
      flexShrink: 0,
    }}>
      {children}
    </div>
  )
}

interface AppSideNavProps {
  isSideNavExpanded: boolean
  onToggle: () => void
  onClose: () => void
}

export default function AppSideNav({ isSideNavExpanded, onToggle, onClose }: AppSideNavProps) {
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
          top: 0,
          left: 0,
          bottom: 0,
          width: isSideNavExpanded ? EXPANDED_WIDTH : RAIL_WIDTH,
          backgroundColor: isSideNavExpanded
            ? (isDark ? '#161616' : '#ffffff')
            : '#161616',
          zIndex: 8001,
          display: 'flex',
          flexDirection: 'column',
          transition: 'width 0.15s ease',
          overflow: 'hidden',
        }}
      >
        {/* Header row — hamburger + brand, same grid as nav items */}
        <div style={{
          display: 'flex',
          alignItems: 'center',
          height: ROW_HEIGHT,
          borderBottom: '1px solid #393939',
        }}>
          <button
            onClick={onToggle}
            aria-label={isSideNavExpanded ? 'Close menu' : 'Open menu'}
            style={{
              background: 'none',
              border: 'none',
              cursor: 'pointer',
              padding: 0,
              color: '#ffffff',
            }}
          >
            <IconCell>
              {isSideNavExpanded ? <Close size={ICON_SIZE} /> : <Menu size={ICON_SIZE} />}
            </IconCell>
          </button>
          {isSideNavExpanded && (
            <span style={{
              fontSize: '0.875rem',
              fontWeight: 600,
              color: '#ffffff',
              whiteSpace: 'nowrap',
            }}>
              iXora
            </span>
          )}
        </div>

        {/* Nav items */}
        <div style={{ flex: 1, paddingTop: '0.25rem' }}>
          {NAV_ITEMS.map((item) => {
            const isActive = item.href === '/'
              ? pathname === '/'
              : pathname?.startsWith(item.href)
            const NavIcon = item.icon

            return (
              <Link
                key={item.href}
                href={item.href}
                onClick={() => { if (isSideNavExpanded) onClose() }}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  height: ROW_HEIGHT,
                  color: 'var(--cds-text-secondary, #c6c6c6)',
                  textDecoration: 'none',
                  fontSize: '0.875rem',
                  whiteSpace: 'nowrap',
                  backgroundColor: 'transparent',
                  transition: 'background-color 0.11s',
                  borderInlineStart: isActive ? '3px solid var(--cds-border-interactive, #4589ff)' : '3px solid transparent',
                }}
                onMouseEnter={(e) => {
                  e.currentTarget.style.backgroundColor = 'var(--cds-layer-hover-01, #353535)'
                }}
                onMouseLeave={(e) => {
                  e.currentTarget.style.backgroundColor = 'transparent'
                }}
              >
                <IconCell>
                  <NavIcon size={ICON_SIZE} style={{
                    fill: isActive ? 'var(--cds-icon-primary, #f4f4f4)' : 'var(--cds-icon-secondary, #c6c6c6)',
                  }} />
                </IconCell>
                {isSideNavExpanded && (
                  <span style={{
                    color: isActive ? 'var(--cds-text-primary, #f4f4f4)' : 'var(--cds-text-secondary, #c6c6c6)',
                    fontWeight: isActive ? 600 : 400,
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
          style={{
            display: 'flex',
            alignItems: 'center',
            height: ROW_HEIGHT,
            marginBottom: '0.5rem',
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
          <IconCell>
            {mounted ? (isDark ? <Light size={ICON_SIZE} /> : <Moon size={ICON_SIZE} />) : <Moon size={ICON_SIZE} />}
          </IconCell>
          {isSideNavExpanded && <span>{isDark ? 'Light' : 'Dark'}</span>}
        </button>
      </nav>

      {/* Overlay */}
      {isSideNavExpanded && (
        <div
          onClick={onClose}
          style={{
            position: 'fixed',
            top: 0,
            left: EXPANDED_WIDTH,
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
