'use client'

import { useTheme } from 'next-themes'
import { Theme } from '@carbon/react'
import { useEffect, useState } from 'react'

/**
 * CarbonThemeWrapper
 *
 * Bridges `next-themes` resolved theme to IBM Carbon's `<Theme>` component.
 * Wraps the entire application shell so all Carbon components pick up the
 * correct design-token values for the active theme.
 *
 * Theme mapping:
 *   next-themes 'dark'  → Carbon 'g100' + 'dark-mode' body class
 *   next-themes 'light' → Carbon 'white'
 *
 * A `mounted` guard prevents SSR hydration mismatch: the component defaults
 * to `'white'` on the server and switches to the user's persisted preference
 * after the first client-side render.
 *
 * The 'dark-mode' class is applied to document.body to enable custom dark mode
 * styles defined in globals.css, matching the reference implementation pattern.
 *
 * @param children - React subtree to render inside the Carbon theme context.
 */
export default function CarbonThemeWrapper({
  children
}: {
  children: React.ReactNode
}) {
  const { resolvedTheme } = useTheme()
  const [mounted, setMounted] = useState(false)

  useEffect(() => {
    setMounted(true)
  }, [])

  // Apply dark-mode class to body element
  useEffect(() => {
    if (!mounted) return

    const isDark = resolvedTheme === 'dark'
    if (isDark) {
      document.body.classList.add('dark-mode')
    } else {
      document.body.classList.remove('dark-mode')
    }

    // Cleanup on unmount
    return () => {
      document.body.classList.remove('dark-mode')
    }
  }, [mounted, resolvedTheme])

  // Avoid hydration mismatch — render with default theme until mounted
  const carbonTheme = mounted
    ? resolvedTheme === 'dark'
      ? 'g100'
      : 'white'
    : 'white'

  return (
    <Theme theme={carbonTheme} style={{ minHeight: '100vh' }}>
      {children}
    </Theme>
  )
}
