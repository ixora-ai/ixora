'use client'

import { useState, useCallback } from 'react'
import { Content } from '@carbon/react'
import AppHeader from '@/components/shell/AppHeader'
import AppSideNav from '@/components/shell/AppSideNav'

export default function AppLayout({
  children
}: {
  children: React.ReactNode
}) {
  const [isSideNavExpanded, setIsSideNavExpanded] = useState(false)

  const handleSideNavToggle = useCallback(() => {
    setIsSideNavExpanded((prev) => !prev)
  }, [])

  const handleSideNavClose = useCallback(() => {
    setIsSideNavExpanded(false)
  }, [])

  return (
    <>
      <AppHeader
        isSideNavExpanded={isSideNavExpanded}
        onClickSideNavExpand={handleSideNavToggle}
      />
      <AppSideNav
        isSideNavExpanded={isSideNavExpanded}
        onClose={handleSideNavClose}
      />
      <Content id="main-content">
        {children}
      </Content>
    </>
  )
}
