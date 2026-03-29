'use client'

import { useEffect, useState } from 'react'
import { useTheme } from 'next-themes'
import { Light, Moon } from '@carbon/icons-react'

/**
 * ThemeToggle
 *
 * A floating theme toggle button positioned at the bottom left of the viewport,
 * aligned with the side navigation rail. Switches between light and dark themes.
 */
export default function ThemeToggle() {
  const { resolvedTheme, setTheme } = useTheme()
  const [mounted, setMounted] = useState(false)

  // Only render theme-sensitive UI after client mount to avoid SSR hydration mismatch
  useEffect(() => {
    setMounted(true)
  }, [])

  function toggleTheme() {
    setTheme(resolvedTheme === 'dark' ? 'light' : 'dark')
  }

  const isDark = mounted && resolvedTheme === 'dark'

  return (
    <button
      onClick={toggleTheme}
      aria-label={isDark ? 'Switch to light mode' : 'Switch to dark mode'}
      className="theme-toggle"
      style={{
        position: 'fixed',
        bottom: '1rem',
        left: '1rem',
        display: 'flex',
        alignItems: 'center',
        gap: '0.5rem',
        padding: '0.5rem 0.75rem',
        backgroundColor: 'transparent',
        border: 'none',
        cursor: 'pointer',
        zIndex: 8000,
        color: 'var(--cds-text-primary)',
        fontFamily: 'IBM Plex Sans, sans-serif',
        fontSize: '0.875rem',
        fontWeight: 400,
      }}
    >
      {mounted ? (
        isDark ? <Light size={20} /> : <Moon size={20} />
      ) : (
        <Moon size={20} />
      )}
      <span>{isDark ? 'Light' : 'Dark'}</span>
    </button>
  )
}

// Made with Bob
