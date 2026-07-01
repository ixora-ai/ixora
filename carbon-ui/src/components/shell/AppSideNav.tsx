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
import { MEMORY_PAGE_ENABLED, STUDIO_PAGE_ENABLED } from '@/lib/features'

/*
 * IBM Cloud sidebar anatomy (from DOM inspection):
 *
 * Rail width: 48px (3rem)
 * Hamburger: 48×48 button, SVG 20×20 centered → icon center at x=24
 * Nav link:  display:flex, align-items:center, padding: 5px 16px
 *            SVG 20×20 direct child with margin-right:8px
 *            → icon left edge at 16px, center at 16+10=26px
 *
 * IBM Cloud has a ~2px offset between hamburger (24) and nav icons (26).
 * They accept this tradeoff. We'll match their approach: use the same
 * padding for all items, and center the hamburger icon the same way.
 */

const ICON_SIZE = 20
const RAIL_WIDTH = '3rem'      // 48px
const EXPANDED_WIDTH = '16rem' // 256px
const ITEM_HEIGHT = '2.5rem'   // 40px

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
].filter((item) => {
  if (item.href === '/studio') return STUDIO_PAGE_ENABLED
  if (item.href === '/memory') return MEMORY_PAGE_ENABLED
  return true
})

function hoverIn(e: React.MouseEvent<HTMLElement>) {
  e.currentTarget.style.backgroundColor = 'var(--cds-layer-hover-01, #353535)'
}
function hoverOut(e: React.MouseEvent<HTMLElement>) {
  e.currentTarget.style.backgroundColor = 'transparent'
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
        {/* Hamburger row */}
        <SidebarItem
          as="button"
          onClick={onToggle}
          icon={isSideNavExpanded ? Close : Menu}
          label={isSideNavExpanded ? 'iXora' : undefined}
          showLabel={isSideNavExpanded}
          iconColor="#ffffff"
          labelColor="#ffffff"
          labelWeight={600}
          style={{ height: '3rem', borderBottom: '1px solid #393939' }}
        />

        {/* Nav links */}
        <div style={{ flex: 1, paddingTop: '0.25rem' }}>
          {NAV_ITEMS.map((item) => {
            const isActive = item.href === '/'
              ? pathname === '/'
              : pathname?.startsWith(item.href)

            return (
              <SidebarItem
                key={item.href}
                as="link"
                href={item.href}
                onClick={isSideNavExpanded ? onClose : undefined}
                icon={item.icon}
                label={item.label}
                showLabel={isSideNavExpanded}
                active={isActive}
              />
            )
          })}
        </div>

        {/* Theme toggle */}
        <SidebarItem
          as="button"
          onClick={() => setTheme(isDark ? 'light' : 'dark')}
          icon={mounted ? (isDark ? Light : Moon) : Moon}
          label={isDark ? 'Light' : 'Dark'}
          showLabel={isSideNavExpanded}
          style={{ marginBottom: '0.5rem' }}
        />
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

/**
 * SidebarItem — single reusable row for the entire sidebar.
 *
 * Every item renders as:
 *   [3px border zone][icon centered in remaining space][label]
 *
 * The icon is always placed inside a 48px-wide cell (the rail width).
 * When active, a 3px left border appears but the icon stays put because
 * padding adjusts by the same 3px.
 */
interface SidebarItemProps {
  as: 'button' | 'link'
  href?: string
  onClick?: () => void
  icon: CarbonIconType
  label?: string
  showLabel: boolean
  active?: boolean
  iconColor?: string
  labelColor?: string
  labelWeight?: number
  style?: React.CSSProperties
}

function SidebarItem({
  as,
  href,
  onClick,
  icon: Icon,
  label,
  showLabel,
  active = false,
  iconColor,
  labelColor,
  labelWeight,
  style: extraStyle,
}: SidebarItemProps) {
  const defaultIconColor = active
    ? 'var(--cds-icon-primary, #f4f4f4)'
    : 'var(--cds-icon-secondary, #c6c6c6)'
  const defaultLabelColor = active
    ? 'var(--cds-text-primary, #f4f4f4)'
    : 'var(--cds-text-secondary, #c6c6c6)'

  // Active items get a 3px border; reduce left padding by 3px to keep icon in place
  const leftPadding = active ? '11px' : '14px'

  const sharedStyle: React.CSSProperties = {
    display: 'flex',
    alignItems: 'center',
    height: ITEM_HEIGHT,
    width: '100%',
    paddingTop: 0,
    paddingBottom: 0,
    paddingInlineStart: leftPadding,
    paddingInlineEnd: '14px',
    fontSize: '0.875rem',
    whiteSpace: 'nowrap',
    textDecoration: 'none',
    backgroundColor: 'transparent',
    border: 'none',
    borderInlineStart: active ? '3px solid var(--cds-border-interactive, #4589ff)' : 'none',
    cursor: 'pointer',
    transition: 'background-color 0.11s',
    color: labelColor ?? defaultLabelColor,
    boxSizing: 'border-box',
    ...extraStyle,
  }

  const iconEl = (
    <Icon
      size={ICON_SIZE}
      style={{
        flexShrink: 0,
        fill: iconColor ?? defaultIconColor,
        marginInlineEnd: showLabel ? '12px' : '0',
      }}
    />
  )

  const labelEl = showLabel && label ? (
    <span style={{ fontWeight: labelWeight ?? (active ? 600 : 400) }}>
      {label}
    </span>
  ) : null

  if (as === 'link' && href) {
    return (
      <Link
        href={href}
        onClick={onClick}
        onMouseEnter={hoverIn}
        onMouseLeave={hoverOut}
        style={sharedStyle}
      >
        {iconEl}
        {labelEl}
      </Link>
    )
  }

  return (
    <button
      onClick={onClick}
      onMouseEnter={hoverIn}
      onMouseLeave={hoverOut}
      style={sharedStyle}
      aria-label={label}
    >
      {iconEl}
      {labelEl}
    </button>
  )
}
