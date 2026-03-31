'use client'

import { useState, useEffect } from 'react'
import { Content } from '@carbon/react'
import AppHeader from '@/components/shell/AppHeader'
import AppSideNav from '@/components/shell/AppSideNav'
import ThemeToggle from '@/components/shell/ThemeToggle'

export default function AppLayout({
  children
}: {
  children: React.ReactNode
}) {
  const [isSideNavExpanded, setIsSideNavExpanded] = useState(false)

  useEffect(() => {
    function handleWindowFocus() {
      setIsSideNavExpanded(false)
    }
    window.addEventListener('focus', handleWindowFocus)
    return () => window.removeEventListener('focus', handleWindowFocus)
  }, [])

  function handleSideNavToggle() {
    setIsSideNavExpanded((prev) => !prev)
  }

  function handleSideNavBlur() {
    setIsSideNavExpanded(false)
  }

  return (
    <>
      <AppHeader
        isSideNavExpanded={isSideNavExpanded}
        onClickSideNavExpand={handleSideNavToggle}
      />
      <AppSideNav
        isSideNavExpanded={isSideNavExpanded}
        onSideNavBlur={handleSideNavBlur}
      />
      <ThemeToggle />
      <Content id="main-content">
        {children}
      </Content>
    </>
  )
}
