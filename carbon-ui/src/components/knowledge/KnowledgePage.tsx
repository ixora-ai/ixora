'use client'

import React from 'react'
import { Button, Pagination } from '@carbon/react'
import { Add, Renew } from '@carbon/icons-react'
import { useStore } from '@/store'
import { useHasScope } from '@/hooks/useHasScope'
import { getKnowledgeInstancesAPI, listKnowledgeContentAPI } from '@/api/knowledge'
import { KnowledgeFilterBar } from './KnowledgeFilterBar'
import { KnowledgeTable } from './KnowledgeTable'
import { KnowledgeDetailPanel } from './KnowledgeDetailPanel'
import { AddContentModal } from './AddContentModal'
import type { KnowledgeContent, KnowledgeInstance } from '@/types/knowledge'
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
  const canAddContent = useHasScope('knowledge:write')

  const [knowledgeBases, setKnowledgeBases] = React.useState<KnowledgeInstance[]>([])
  const [selectedKnowledgeId, setSelectedKnowledgeId] = React.useState<string>('')
  const [currentPage, setCurrentPage] = React.useState(1)
  const [content, setContent] = React.useState<KnowledgeContent[]>([])
  const [paginationMeta, setPaginationMeta] = React.useState<PaginationInfo | null>(null)
  const [loading, setLoading] = React.useState(false)
  const [configLoaded, setConfigLoaded] = React.useState(false)
  const [addModalOpen, setAddModalOpen] = React.useState(false)

  // Fetch knowledge bases on mount
  React.useEffect(() => {
    const fetchConfig = async () => {
      const instances = await getKnowledgeInstancesAPI(selectedEndpoint, authToken)
      if (instances && instances.length > 0) {
        setKnowledgeBases(instances)
        setSelectedKnowledgeId(instances[0].id)
      }
      setConfigLoaded(true)
    }
    fetchConfig()
  }, [selectedEndpoint, authToken])

  // Fetch content list
  const fetchContent = React.useCallback(async () => {
    if (!selectedKnowledgeId) {
      setContent([])
      setPaginationMeta(null)
      return
    }

    setLoading(true)
    const sortParams = SORT_MAP[knowledgeSortOrder] ?? SORT_MAP.date_desc

    const result = await listKnowledgeContentAPI(
      selectedEndpoint,
      {
        knowledge_id: selectedKnowledgeId,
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
  }, [selectedKnowledgeId, currentPage, knowledgeSortOrder, selectedEndpoint, authToken])

  // Only fetch content once config is loaded and we have a knowledge base
  React.useEffect(() => {
    if (configLoaded) {
      fetchContent()
    }
  }, [configLoaded, fetchContent])

  // Reset page to 1 when knowledge base or sort changes
  React.useEffect(() => {
    setCurrentPage(1)
  }, [selectedKnowledgeId, knowledgeSortOrder])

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
            {canAddContent && (
              <Button
                kind="ghost"
                size="sm"
                renderIcon={Add}
                iconDescription="Add content"
                onClick={() => setAddModalOpen(true)}
                disabled={!selectedKnowledgeId}
              >
                Add Content
              </Button>
            )}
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
            knowledgeBases={knowledgeBases}
            selectedKnowledgeId={selectedKnowledgeId}
            onKnowledgeChange={setSelectedKnowledgeId}
          />

          <KnowledgeTable
            content={content}
            loading={loading}
            totalCount={totalItems}
            knowledgeId={selectedKnowledgeId}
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
        knowledgeId={selectedKnowledgeId}
        onDeleteComplete={handleDeleteComplete}
        onSaveComplete={fetchContent}
      />

      {/* Add content modal */}
      <AddContentModal
        open={addModalOpen}
        onClose={() => setAddModalOpen(false)}
        knowledgeId={selectedKnowledgeId}
        onUploadComplete={fetchContent}
      />
    </div>
  )
}
