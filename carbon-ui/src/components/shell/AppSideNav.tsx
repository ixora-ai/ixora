'use client'

import {
  SideNav,
  SideNavItems,
  SideNavLink
} from '@carbon/react'
import type { CarbonIconType } from '@carbon/icons-react'
import {
  Home,
  Chat,
  IbmWatsonStudio,
  DataBase,
  Cognitive,
  DataVolume,
  Activity,
  Dashboard
} from '@carbon/icons-react'
import { usePathname } from 'next/navigation'
import Link from 'next/link'

/** A single navigation item in the side rail */
interface NavItem {
  /** Display label shown on hover and when expanded */
  label: string
  /** Next.js route href */
  href: string
  /** Carbon icon component to render in the rail */
  icon: CarbonIconType
  /** When true, the item is hidden from the nav (page still exists) */
  hidden?: boolean
}

const NAV_ITEMS: NavItem[] = [
  { label: 'Home', href: '/', icon: Home },
  { label: 'Chat', href: '/chat', icon: Chat },
  { label: 'Studio', href: '/studio', icon: IbmWatsonStudio },
  { label: 'Knowledge', href: '/knowledge', icon: DataBase },
  { label: 'Memory', href: '/memory', icon: Cognitive, hidden: false },
  { label: 'Sessions', href: '/sessions', icon: DataVolume },
  { label: 'Traces', href: '/traces', icon: Activity },
  { label: 'Metrics', href: '/metrics', icon: Dashboard, hidden: true }
]

/** Props for AppSideNav */
interface AppSideNavProps {
  /** Controls whether the SideNav rail is expanded (showing labels) */
  isSideNavExpanded: boolean
  /**
   * Called when keyboard or pointer focus moves away from the nav.
   * Typically used to collapse the rail on blur.
   */
  onSideNavBlur?: () => void
}

/**
 * AppSideNav
 *
 * Carbon `SideNav` rendered in **rail mode** (`isRail`). Renders all 8
 * primary navigation destinations as `SideNavLink` items with Carbon icons.
 *
 * Active state detection:
 * - Exact match for "/" (Home)
 * - `startsWith` match for all other paths so sub-routes stay highlighted
 *
 * Uses Next.js `Link` as the link element to enable client-side navigation
 * without full page reloads.
 */
export default function AppSideNav({
  isSideNavExpanded,
  onSideNavBlur
}: AppSideNavProps) {
  const pathname = usePathname()

  return (
    <SideNav
      aria-label="Side navigation"
      expanded={isSideNavExpanded}
      isRail
      onSideNavBlur={onSideNavBlur}
    >
      <SideNavItems>
        {NAV_ITEMS.filter((item) => !item.hidden).map((item) => {
          const isActive =
            item.href === '/'
              ? pathname === '/'
              : pathname?.startsWith(item.href)

          return (
            <SideNavLink
              key={item.href}
              renderIcon={item.icon}
              href={item.href}
              isActive={isActive}
              element={Link}
            >
              {item.label}
            </SideNavLink>
          )
        })}
      </SideNavItems>
    </SideNav>
  )
}
