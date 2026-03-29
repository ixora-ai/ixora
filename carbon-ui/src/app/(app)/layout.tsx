'use client'

import { useState } from 'react'
import { Content } from '@carbon/react'
import AppHeader from '@/components/shell/AppHeader'
import AppSideNav from '@/components/shell/AppSideNav'

export default function AppLayout({
  children
}: {
  children: React.ReactNode
}) {
  const [isSideNavExpanded, setIsSideNavExpanded] = useState(false)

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
      <Content id="main-content">
        {children}
      </Content>
    </>
  )
}
