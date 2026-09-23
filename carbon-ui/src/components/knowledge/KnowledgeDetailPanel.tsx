'use client'

import React from 'react'
import { Button, TextInput, TextArea, InlineNotification } from '@carbon/react'
import { Close, TrashCan, Save } from '@carbon/icons-react'
import { useStore } from '@/store'
import { useHasScope } from '@/hooks/useHasScope'
import {
  getKnowledgeContentAPI,
  updateKnowledgeContentAPI,
  deleteKnowledgeContentAPI
} from '@/api/knowledge'
import { KnowledgeDetailForm } from './KnowledgeDetailForm'
import type { KnowledgeContent } from '@/types/knowledge'

interface KnowledgeDetailPanelProps {
  knowledgeId: string
  onDeleteComplete: () => void
  onSaveComplete: () => void
}

export function KnowledgeDetailPanel({
  knowledgeId,
  onDeleteComplete,
  onSaveComplete
}: KnowledgeDetailPanelProps) {
  const knowledgeDetailOpen = useStore((state) => state.knowledgeDetailOpen)
  const setKnowledgeDetailOpen = useStore((state) => state.setKnowledgeDetailOpen)
  const activeKnowledgeId = useStore((state) => state.activeKnowledgeId)
  const setActiveKnowledgeId = useStore((state) => state.setActiveKnowledgeId)
  const selectedEndpoint = useStore((state) => state.selectedEndpoint)
  const authToken = useStore((state) => state.authToken)
  const canSave = useHasScope('knowledge:write')
  const canDelete = useHasScope('knowledge:delete')

  const [content, setContent] = React.useState<KnowledgeContent | null>(null)
  const [editedName, setEditedName] = React.useState('')
  const [editedDescription, setEditedDescription] = React.useState('')
  const [editedMetadata, setEditedMetadata] = React.useState<[string, string][]>([])
  const [isSaving, setIsSaving] = React.useState(false)
  const [isDeleting, setIsDeleting] = React.useState(false)
  const [notification, setNotification] = React.useState<{
    kind: 'success' | 'error'
    message: string
  } | null>(null)

  // Fetch content detail when activeKnowledgeId changes
  React.useEffect(() => {
    if (!activeKnowledgeId || !knowledgeId) {
      setContent(null)
      return
    }

    const fetchContent = async () => {
      const result = await getKnowledgeContentAPI(
        selectedEndpoint,
        activeKnowledgeId,
        knowledgeId,
        authToken
      )
      if (result) {
        setContent(result)
        setEditedName(result.name || '')
        setEditedDescription(result.description || '')
        const metaEntries: [string, string][] = result.metadata
          ? Object.entries(result.metadata).map(([k, v]) => [k, String(v)])
          : []
        setEditedMetadata(metaEntries)
      }
    }

    fetchContent()
  }, [activeKnowledgeId, knowledgeId, selectedEndpoint, authToken])

  const handleSave = async () => {
    if (!content || !activeKnowledgeId) return
    setIsSaving(true)
    setNotification(null)
    try {
      const metaObj = Object.fromEntries(
        editedMetadata.filter(([k]) => k.trim()).map(([k, v]) => [k, v])
      )
      const result = await updateKnowledgeContentAPI(
        selectedEndpoint,
        activeKnowledgeId,
        knowledgeId,
        { name: editedName, description: editedDescription, metadata: metaObj },
        authToken
      )
      if (result) {
        setContent(result)
        setNotification({ kind: 'success', message: 'Saved successfully' })
        onSaveComplete()
      }
    } catch {
      setNotification({ kind: 'error', message: 'Failed to save changes' })
    } finally {
      setIsSaving(false)
    }
  }

  const handleDelete = async () => {
    if (!content || !activeKnowledgeId) return
    setIsDeleting(true)
    setNotification(null)
    try {
      const result = await deleteKnowledgeContentAPI(
        selectedEndpoint,
        activeKnowledgeId,
        knowledgeId,
        authToken
      )
      if (result) {
        setKnowledgeDetailOpen(false)
        setActiveKnowledgeId(null)
        onDeleteComplete()
      }
    } catch {
      setNotification({ kind: 'error', message: 'Failed to delete content' })
    } finally {
      setIsDeleting(false)
    }
  }

  const handleClose = () => {
    setKnowledgeDetailOpen(false)
    setActiveKnowledgeId(null)
    setContent(null)
    setNotification(null)
  }

  if (!knowledgeDetailOpen) return null

  return (
    <div
      style={{
        width: '400px',
        flexShrink: 0,
        display: 'flex',
        flexDirection: 'column',
        height: '100%',
        borderLeft: '1px solid var(--cds-border-subtle-01)',
        background: 'var(--cds-layer-01)'
      }}
    >
      {/* Header */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          padding: '1rem',
          borderBottom: '1px solid var(--cds-border-subtle-01)',
          flexShrink: 0
        }}
      >
        <span style={{ fontWeight: 500, fontSize: '0.875rem' }}>
          {content?.name || 'Content Details'}
        </span>
        <Button
          kind="ghost"
          renderIcon={Close}
          iconDescription="Close panel"
          hasIconOnly
          size="sm"
          onClick={handleClose}
        />
      </div>

      {/* Notification */}
      {notification && (
        <InlineNotification
          kind={notification.kind}
          title={notification.message}
          onClose={() => setNotification(null)}
          lowContrast
        />
      )}

      {/* Form */}
      <div style={{ flex: 1, overflowY: 'auto' }}>
        {content ? (
          <KnowledgeDetailForm
            content={content}
            editedName={editedName}
            setEditedName={setEditedName}
            editedDescription={editedDescription}
            setEditedDescription={setEditedDescription}
            editedMetadata={editedMetadata}
            setEditedMetadata={setEditedMetadata}
          />
        ) : (
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              height: '100%',
              color: 'var(--cds-text-secondary)',
              fontSize: '0.875rem'
            }}
          >
            Loading...
          </div>
        )}
      </div>

      {/* Footer actions */}
      {content && (canSave || canDelete) && (
        <div
          style={{
            display: 'flex',
            gap: '0.5rem',
            padding: '1rem',
            borderTop: '1px solid var(--cds-border-subtle-01)',
            flexShrink: 0
          }}
        >
          {canSave && (
            <Button
              kind="primary"
              renderIcon={Save}
              size="sm"
              onClick={handleSave}
              disabled={isSaving}
            >
              {isSaving ? 'Saving...' : 'Save'}
            </Button>
          )}
          {canDelete && (
            <Button
              kind="danger--ghost"
              renderIcon={TrashCan}
              size="sm"
              onClick={handleDelete}
              disabled={isDeleting}
            >
              {isDeleting ? 'Deleting...' : 'Delete'}
            </Button>
          )}
        </div>
      )}
    </div>
  )
}
