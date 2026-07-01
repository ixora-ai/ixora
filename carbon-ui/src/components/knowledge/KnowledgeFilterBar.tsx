'use client'

import React from 'react'
import { Dropdown } from '@carbon/react'
import { useStore } from '@/store'
import type { KnowledgeInstance } from '@/types/knowledge'

const SORT_OPTIONS = [
  { id: 'date_desc', label: 'Date Newest' },
  { id: 'date_asc', label: 'Date Oldest' },
  { id: 'name_asc', label: 'Name A-Z' },
  { id: 'name_desc', label: 'Name Z-A' }
] as const

type SortOption = (typeof SORT_OPTIONS)[number]

const kbLabel = (item: KnowledgeInstance) => item.name ?? item.id

/** Menu entry for the knowledge base picker: name + Db Id / Table detail lines */
function KnowledgeBaseMenuItem(item: KnowledgeInstance) {
  return (
    <div style={{ padding: '0.375rem 0' }}>
      <div style={{ fontWeight: 600, lineHeight: 1.3 }}>{kbLabel(item)}</div>
      <div
        style={{
          fontSize: '0.75rem',
          color: 'var(--cds-text-secondary)',
          lineHeight: 1.4
        }}
      >
        Db Id: {item.db_id}
      </div>
      {item.table && (
        <div
          style={{
            fontSize: '0.75rem',
            color: 'var(--cds-text-secondary)',
            lineHeight: 1.4
          }}
        >
          Table: {item.table}
        </div>
      )}
    </div>
  )
}

interface KnowledgeFilterBarProps {
  knowledgeBases: KnowledgeInstance[]
  selectedKnowledgeId: string
  onKnowledgeChange: (knowledgeId: string) => void
}

export function KnowledgeFilterBar({
  knowledgeBases,
  selectedKnowledgeId,
  onKnowledgeChange
}: KnowledgeFilterBarProps) {
  const knowledgeSortOrder = useStore((state) => state.knowledgeSortOrder)
  const setKnowledgeSortOrder = useStore((state) => state.setKnowledgeSortOrder)

  const selectedKb = knowledgeBases.find((kb) => kb.id === selectedKnowledgeId)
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
      {knowledgeBases.length > 0 && (
        <Dropdown<KnowledgeInstance>
          id="knowledge-base-selector"
          className="knowledge-base-picker"
          titleText="Knowledge base"
          label="Select knowledge base"
          items={knowledgeBases}
          itemToString={(item) => (item ? kbLabel(item) : '')}
          itemToElement={KnowledgeBaseMenuItem}
          selectedItem={selectedKb}
          onChange={({ selectedItem }) => {
            if (selectedItem) onKnowledgeChange(selectedItem.id)
          }}
          style={{ minWidth: '320px' }}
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
