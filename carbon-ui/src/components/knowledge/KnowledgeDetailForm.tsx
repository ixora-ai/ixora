'use client'

import React from 'react'
import { TextInput, TextArea, Button } from '@carbon/react'
import { Add, TrashCan, Globe, DocumentAttachment, TextFont } from '@carbon/icons-react'
import type { KnowledgeContent } from '@/types/knowledge'

function formatDate(dateStr: string) {
  const date = new Date(dateStr)
  if (isNaN(date.getTime())) return '-'
  const month = date.toLocaleDateString('en-US', { month: 'short' })
  const day = date.getDate()
  const year = date.getFullYear()
  const time = date
    .toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', hour12: true })
    .toLowerCase()
  return `${month} ${day}, ${year}, ${time}`
}

function ContentTypeDisplay({ content }: { content: KnowledgeContent }) {
  if (content.linked_to) {
    return (
      <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
        <Globe size={16} />
        <span>Web</span>
        <span style={{ marginLeft: '0.5rem', fontSize: '0.75rem', color: 'var(--cds-text-secondary)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
          {content.linked_to}
        </span>
      </div>
    )
  }
  const t = (content.type || '').toLowerCase()
  if (t.includes('text') || t === 'text') {
    return (
      <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
        <TextFont size={16} />
        <span>Text</span>
      </div>
    )
  }
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
      <DocumentAttachment size={16} />
      <span>File</span>
      {content.type && (
        <span style={{ marginLeft: '0.5rem', fontSize: '0.75rem', color: 'var(--cds-text-secondary)' }}>
          {content.type}
        </span>
      )}
    </div>
  )
}

interface KnowledgeDetailFormProps {
  content: KnowledgeContent | null
  editedName: string
  setEditedName: (name: string) => void
  editedDescription: string
  setEditedDescription: (desc: string) => void
  editedMetadata: [string, string][]
  setEditedMetadata: (meta: [string, string][]) => void
}

export function KnowledgeDetailForm({
  content,
  editedName,
  setEditedName,
  editedDescription,
  setEditedDescription,
  editedMetadata,
  setEditedMetadata
}: KnowledgeDetailFormProps) {
  if (!content) return null

  const handleAddMetadataRow = () => {
    setEditedMetadata([...editedMetadata, ['', '']])
  }

  const handleRemoveMetadataRow = (index: number) => {
    setEditedMetadata(editedMetadata.filter((_, i) => i !== index))
  }

  const handleMetadataKeyChange = (index: number, key: string) => {
    const updated = [...editedMetadata] as [string, string][]
    updated[index] = [key, updated[index][1]]
    setEditedMetadata(updated)
  }

  const handleMetadataValueChange = (index: number, value: string) => {
    const updated = [...editedMetadata] as [string, string][]
    updated[index] = [updated[index][0], value]
    setEditedMetadata(updated)
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '1rem', padding: '1rem' }}>
      {/* Name */}
      <TextInput
        id="knowledge-name"
        labelText="Name"
        value={editedName}
        onChange={(e) => setEditedName(e.target.value)}
        placeholder="Content name"
      />

      {/* Description */}
      <TextArea
        id="knowledge-description"
        labelText="Description"
        value={editedDescription}
        onChange={(e) => setEditedDescription(e.target.value)}
        placeholder="Optional description"
        rows={3}
      />

      {/* Content Type (read-only) */}
      <div>
        <p className="cds--label">Content Type</p>
        <div
          style={{
            padding: '0.5rem 1rem',
            border: '1px solid var(--cds-border-subtle-01)',
            background: 'var(--cds-layer-01)',
            fontSize: '0.875rem'
          }}
        >
          <ContentTypeDisplay content={content} />
        </div>
      </div>

      {/* Updated At (read-only) */}
      <div>
        <p className="cds--label">Updated At</p>
        <div
          style={{
            padding: '0.5rem 1rem',
            border: '1px solid var(--cds-border-subtle-01)',
            background: 'var(--cds-layer-01)',
            fontSize: '0.875rem',
            color: 'var(--cds-text-secondary)'
          }}
        >
          {formatDate(content.updated_at)}
        </div>
      </div>

      {/* Metadata */}
      <div>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '0.5rem' }}>
          <p className="cds--label" style={{ margin: 0 }}>Metadata</p>
          <Button
            kind="ghost"
            size="sm"
            renderIcon={Add}
            iconDescription="Add metadata row"
            onClick={handleAddMetadataRow}
          >
            Add
          </Button>
        </div>
        {editedMetadata.length === 0 && (
          <p style={{ fontSize: '0.75rem', color: 'var(--cds-text-secondary)' }}>No metadata</p>
        )}
        <div style={{ display: 'flex', flexDirection: 'column', gap: '0.5rem' }}>
          {editedMetadata.map(([key, value], index) => (
            <div key={index} style={{ display: 'flex', gap: '0.5rem', alignItems: 'flex-end' }}>
              <TextInput
                id={`meta-key-${index}`}
                labelText=""
                value={key}
                onChange={(e) => handleMetadataKeyChange(index, e.target.value)}
                placeholder="Key"
                size="sm"
                hideLabel
              />
              <TextInput
                id={`meta-value-${index}`}
                labelText=""
                value={value}
                onChange={(e) => handleMetadataValueChange(index, e.target.value)}
                placeholder="Value"
                size="sm"
                hideLabel
              />
              <Button
                kind="ghost"
                size="sm"
                renderIcon={TrashCan}
                iconDescription="Remove row"
                hasIconOnly
                onClick={() => handleRemoveMetadataRow(index)}
              />
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}
