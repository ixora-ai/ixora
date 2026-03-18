'use client'
import { usePathname } from 'next/navigation'
import { AgentOSSelector } from './AgentOSSelector'
import { Breadcrumb } from './Breadcrumb'
import { ChatBreadcrumb } from './ChatBreadcrumb'
import { ChatActions } from './ChatActions'
import { ConfigBreadcrumb } from '@/components/config/ConfigBreadcrumb'

export function TopBar() {
  const pathname = usePathname()
  const section = pathname === '/' ? 'home' : pathname.split('/')[1]

  return (
    <div className="flex h-12 items-center justify-between border-b border-border px-4">
      <div className="flex items-center gap-2">
        <AgentOSSelector />
        {section === 'chat' ? (
          <>
            <span className="text-muted/50">/</span>
            <ChatBreadcrumb />
          </>
        ) : section === 'config' ? (
          <>
            <span className="text-muted/50">/</span>
            <ConfigBreadcrumb />
          </>
        ) : (
          <Breadcrumb />
        )}
      </div>
      {section === 'chat' && <ChatActions />}
    </div>
  )
}
