'use client'

import React from 'react'
import { Button, Pagination } from '@carbon/react'
import { Add, Renew } from '@carbon/icons-react'
import { useStore } from '@/store'
import { getKnowledgeConfigAPI, listKnowledgeContentAPI } from '@/api/knowledge'
import { KnowledgeFilterBar } from './KnowledgeFilterBar'
import { KnowledgeTable } from './KnowledgeTable'
import { KnowledgeDetailPanel } from './KnowledgeDetailPanel'
import { AddContentModal } from './AddContentModal'
import type { KnowledgeContent, KnowledgeDatabaseConfig } from '@/types/knowledge'
import type { PaginationInfo } from '@/types/os'

const ITEMS_PER_PAGE = 20

const SORT_MAP: Record<string, { sort_by: string; sort_order: string }> = {
  date_desc: { sort_by: 'updated_at', sort_order: 'desc' },
  date_asc: { sort_by: 'updated_at', sort_order: 'asc' },
  name_asc: { sort_by: 'name', sort_order: 'asc' },
  name_desc: { sort_by: 'name', sort_order: 'desc' }
}

export function KnowledgePage() {
  const selectedEndpoint = useStore((state) => state.selectedEndpoint)
  const authToken = useStore((state) => state.authToken)
  const knowledgeSortOrder = useStore((state) => state.knowledgeSortOrder)

  const [databases, setDatabases] = React.useState<KnowledgeDatabaseConfig[]>([])
  const [selectedDbId, setSelectedDbId] = React.useState<string>('')
  const [currentPage, setCurrentPage] = React.useState(1)
  const [content, setContent] = React.useState<KnowledgeContent[]>([])
  const [paginationMeta, setPaginationMeta] = React.useState<PaginationInfo | null>(null)
  const [loading, setLoading] = React.useState(false)
  const [configLoaded, setConfigLoaded] = React.useState(false)
  const [addModalOpen, setAddModalOpen] = React.useState(false)

  // Fetch databases on mount
  React.useEffect(() => {
    const fetchConfig = async () => {
      const dbs = await getKnowledgeConfigAPI(selectedEndpoint, authToken)
      if (dbs && dbs.length > 0) {
        setDatabases(dbs)
        setSelectedDbId(dbs[0].db_id)
      }
      setConfigLoaded(true)
    }
    fetchConfig()
  }, [selectedEndpoint, authToken])

  // Fetch content list
  const fetchContent = React.useCallback(async () => {
    if (!selectedDbId) {
      setContent([])
      setPaginationMeta(null)
      return
    }

    setLoading(true)
    const sortParams = SORT_MAP[knowledgeSortOrder] ?? SORT_MAP.date_desc

    const result = await listKnowledgeContentAPI(
      selectedEndpoint,
      {
        db_id: selectedDbId,
        page: currentPage,
        limit: ITEMS_PER_PAGE,
        ...sortParams
      },
      authToken
    )

    if (result) {
      setContent(result.data)
      setPaginationMeta(result.meta)
    } else {
      setContent([])
      setPaginationMeta(null)
    }
    setLoading(false)
  }, [selectedDbId, currentPage, knowledgeSortOrder, selectedEndpoint, authToken])

  // Only fetch content once config is loaded and we have a dbId
  React.useEffect(() => {
    if (configLoaded) {
      fetchContent()
    }
  }, [configLoaded, fetchContent])

  // Reset page to 1 when db or sort changes
  React.useEffect(() => {
    setCurrentPage(1)
  }, [selectedDbId, knowledgeSortOrder])

  const totalItems = paginationMeta?.total_count ?? content.length

  const handleDeleteComplete = () => {
    fetchContent()
  }

  return (
    <div style={{ display: 'flex', height: '100%' }}>
      {/* Main content */}
      <div
        style={{
          display: 'flex',
          flexDirection: 'column',
          flex: 1,
          minWidth: 0,
          overflow: 'hidden'
        }}
      >
        {/* Header */}
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            padding: '1.5rem 2rem 1rem',
            flexShrink: 0,
            borderBottom: '1px solid var(--cds-border-subtle-01)'
          }}
        >
          <h1 className="cds--heading-04" style={{ margin: 0 }}>
            Knowledge
          </h1>
          <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
            <Button
              kind="ghost"
              size="sm"
              renderIcon={Add}
              iconDescription="Add content"
              onClick={() => setAddModalOpen(true)}
              disabled={!selectedDbId}
            >
              Add Content
            </Button>
            <Button
              kind="ghost"
              size="sm"
              renderIcon={Renew}
              iconDescription="Refresh"
              onClick={fetchContent}
              disabled={loading}
            >
              Refresh
            </Button>
          </div>
        </div>

        {/* Scrollable content area */}
        <div
          style={{
            flex: 1,
            overflowY: 'auto',
            padding: '1.5rem 2rem',
            display: 'flex',
            flexDirection: 'column',
            gap: '1rem'
          }}
        >
          <KnowledgeFilterBar
            databases={databases}
            selectedDbId={selectedDbId}
            onDbChange={setSelectedDbId}
          />

          <KnowledgeTable
            content={content}
            loading={loading}
            totalCount={totalItems}
            dbId={selectedDbId}
            onDeleteComplete={handleDeleteComplete}
          />

          {totalItems > ITEMS_PER_PAGE && (
            <Pagination
              totalItems={totalItems}
              pageSize={ITEMS_PER_PAGE}
              page={currentPage}
              pageSizes={[20, 50, 100]}
              onChange={({ page }) => setCurrentPage(page)}
              style={{ marginTop: '1rem' }}
            />
          )}
        </div>
      </div>

      {/* Detail panel */}
      <KnowledgeDetailPanel
        dbId={selectedDbId}
        onDeleteComplete={handleDeleteComplete}
        onSaveComplete={fetchContent}
      />

      {/* Add content modal */}
      <AddContentModal
        open={addModalOpen}
        onClose={() => setAddModalOpen(false)}
        dbId={selectedDbId}
        onUploadComplete={fetchContent}
      />
    </div>
  )
}
