'use client'
import AppSidebar from '@/components/Sidebar/AppSidebar'
import { TopBar } from '@/components/TopBar/TopBar'
import { Suspense } from 'react'

export default function AppShellLayout({
  children
}: {
  children: React.ReactNode
}) {
  return (
    <Suspense fallback={<div className="flex h-screen bg-background" />}>
      <div className="flex h-screen bg-background py-3 pr-3">
        <AppSidebar />
        <div className="flex flex-1 flex-col overflow-hidden rounded-lg border border-border bg-primaryAccent shadow-sm">
          <TopBar />
          <main className="flex-1 overflow-hidden">{children}</main>
        </div>
      </div>
    </Suspense>
  )
}
