'use client'

import * as React from 'react'
import { useQueryState, parseAsStringLiteral } from 'nuqs'
import { Tabs, type TabItem } from '@/components/ui/tabs'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue
} from '@/components/ui/select'

const TYPE_TABS: TabItem[] = [
  { id: 'agent', label: 'AGENT' },
  { id: 'team', label: 'TEAM' },
  { id: 'workflow', label: 'WORKFLOW' }
]

const SORT_OPTIONS_LIST = [
  { value: 'date_desc', label: 'Date descending' },
  { value: 'date_asc', label: 'Date ascending' },
  { value: 'name_asc', label: 'Name A-Z' },
  { value: 'name_desc', label: 'Name Z-A' }
] as const

const SORT_VALUES = ['date_desc', 'date_asc', 'name_asc', 'name_desc'] as const
const TYPE_VALUES = ['agent', 'team', 'workflow'] as const

export function SessionsFilterBar() {
  const [sortBy, setSortBy] = useQueryState(
    'sort_by',
    parseAsStringLiteral(SORT_VALUES).withDefault('date_desc')
  )
  const [filterType, setFilterType] = useQueryState(
    'type',
    parseAsStringLiteral(TYPE_VALUES).withDefault('agent')
  )

  return (
    <div className="flex items-center justify-between pb-4">
      <div className="flex items-center gap-2">
        <span className="text-xs text-muted-foreground">Sort by:</span>
        <Select
          value={sortBy}
          onValueChange={(value) =>
            setSortBy(value as (typeof SORT_VALUES)[number])
          }
        >
          <SelectTrigger className="w-[180px]">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {SORT_OPTIONS_LIST.map((option) => (
              <SelectItem key={option.value} value={option.value}>
                {option.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      <Tabs
        tabs={TYPE_TABS}
        activeTab={filterType}
        onTabChange={(id) => setFilterType(id as (typeof TYPE_VALUES)[number])}
      />
    </div>
  )
}
