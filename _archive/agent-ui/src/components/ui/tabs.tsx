import * as React from 'react'

import { cn } from '@/lib/utils'

export interface TabItem {
  id: string
  label: string
}

export interface TabsProps {
  tabs: TabItem[]
  activeTab: string
  onTabChange: (tabId: string) => void
  variant?: 'pill' | 'underline'
  className?: string
}

export function Tabs({
  tabs,
  activeTab,
  onTabChange,
  variant = 'pill',
  className
}: TabsProps) {
  if (variant === 'underline') {
    return (
      <div className={cn('inline-flex h-9 items-center', className)}>
        {tabs.map((tab) => (
          <button
            key={tab.id}
            onClick={() => onTabChange(tab.id)}
            className={cn(
              'px-5 py-2 font-dmmono text-xs font-normal uppercase transition-colors hover:text-primary',
              activeTab === tab.id
                ? 'border-b border-primary text-primary'
                : 'text-muted'
            )}
          >
            {tab.label}
          </button>
        ))}
      </div>
    )
  }

  return (
    <div
      className={cn(
        'inline-flex h-9 items-center gap-1 rounded-[10px] bg-accent p-1',
        className
      )}
    >
      {tabs.map((tab) => (
        <button
          key={tab.id}
          onClick={() => onTabChange(tab.id)}
          className={cn(
            'rounded-lg px-4 py-1.5 font-dmmono text-xs font-medium uppercase transition-colors',
            activeTab === tab.id
              ? 'bg-background text-primary shadow-sm'
              : 'bg-transparent text-primary/80 hover:text-primary'
          )}
        >
          {tab.label}
        </button>
      ))}
    </div>
  )
}
