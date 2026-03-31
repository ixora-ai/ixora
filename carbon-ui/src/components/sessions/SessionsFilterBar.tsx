'use client'

import React from 'react'
import { ContentSwitcher, Switch, Dropdown } from '@carbon/react'
import { useQueryState, parseAsStringLiteral } from 'nuqs'

const SORT_OPTIONS = [
  { id: 'date_desc', label: 'Date (Newest)' },
  { id: 'date_asc', label: 'Date (Oldest)' },
  { id: 'name_asc', label: 'Name A–Z' },
  { id: 'name_desc', label: 'Name Z–A' }
] as const

type SortOption = (typeof SORT_OPTIONS)[number]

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

  const selectedSort = SORT_OPTIONS.find((o) => o.id === sortBy) ?? SORT_OPTIONS[0]

  const selectedIndex = TYPE_VALUES.indexOf(filterType)

  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'flex-end',
        justifyContent: 'space-between',
        paddingBottom: '1rem',
        gap: '1rem',
        flexWrap: 'wrap'
      }}
    >
      <ContentSwitcher
        selectedIndex={selectedIndex}
        onChange={({ index }) => {
          setFilterType(TYPE_VALUES[index as number])
        }}
        size="sm"
      >
        <Switch name="agent" text="Agent" />
        <Switch name="team" text="Team" />
        <Switch name="workflow" text="Workflow" />
      </ContentSwitcher>

      <Dropdown<SortOption>
        id="sessions-sort-selector"
        titleText=""
        label="Sort by"
        items={SORT_OPTIONS as unknown as SortOption[]}
        itemToString={(item) => (item ? item.label : '')}
        selectedItem={selectedSort as SortOption}
        onChange={({ selectedItem }) => {
          if (selectedItem) {
            setSortBy(selectedItem.id as (typeof SORT_VALUES)[number])
          }
        }}
        style={{ minWidth: '180px' }}
        size="sm"
      />
    </div>
  )
}
