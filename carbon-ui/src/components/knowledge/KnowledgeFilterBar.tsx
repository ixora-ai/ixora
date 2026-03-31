'use client'

import React from 'react'
import { Dropdown } from '@carbon/react'
import { useStore } from '@/store'
import type { KnowledgeDatabaseConfig } from '@/types/knowledge'

const SORT_OPTIONS = [
  { id: 'date_desc', label: 'Date Newest' },
  { id: 'date_asc', label: 'Date Oldest' },
  { id: 'name_asc', label: 'Name A-Z' },
  { id: 'name_desc', label: 'Name Z-A' }
] as const

type SortOption = (typeof SORT_OPTIONS)[number]

interface KnowledgeFilterBarProps {
  databases: KnowledgeDatabaseConfig[]
  selectedDbId: string
  onDbChange: (dbId: string) => void
}

export function KnowledgeFilterBar({
  databases,
  selectedDbId,
  onDbChange
}: KnowledgeFilterBarProps) {
  const knowledgeSortOrder = useStore((state) => state.knowledgeSortOrder)
  const setKnowledgeSortOrder = useStore((state) => state.setKnowledgeSortOrder)

  const selectedDb = databases.find((db) => db.db_id === selectedDbId) ?? null
  const selectedSort = SORT_OPTIONS.find((o) => o.id === knowledgeSortOrder) ?? SORT_OPTIONS[0]

  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'flex-end',
        gap: '1rem',
        paddingBottom: '1rem'
      }}
    >
      {databases.length > 0 && (
        <Dropdown
          id="knowledge-db-selector"
          titleText="Database"
          label="Select database"
          items={databases}
          itemToString={(item) =>
            item
              ? (item.domain_config?.display_name ?? item.db_id)
              : ''
          }
          selectedItem={selectedDb}
          onChange={({ selectedItem }) => {
            if (selectedItem) onDbChange(selectedItem.db_id)
          }}
          style={{ minWidth: '200px' }}
        />
      )}

      <Dropdown<SortOption>
        id="knowledge-sort-selector"
        titleText="Sort by"
        label="Select sort order"
        items={SORT_OPTIONS as unknown as SortOption[]}
        itemToString={(item) => (item ? item.label : '')}
        selectedItem={selectedSort as SortOption}
        onChange={({ selectedItem }) => {
          if (selectedItem) {
            setKnowledgeSortOrder(selectedItem.id as 'date_desc' | 'date_asc' | 'name_asc' | 'name_desc')
          }
        }}
        style={{ minWidth: '180px' }}
      />
    </div>
  )
}
