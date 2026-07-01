'use client'

import React from 'react'
import {
  Modal,
  TextInput,
  TextArea,
  FileUploader,
  ClickableTile,
  InlineNotification
} from '@carbon/react'
import { DocumentAttachment, Globe, TextFont } from '@carbon/icons-react'
import { useStore } from '@/store'
import { uploadKnowledgeContentAPI } from '@/api/knowledge'

type ContentTypeOption = 'file' | 'web' | 'text'

interface AddContentModalProps {
  open: boolean
  onClose: () => void
  knowledgeId: string
  onUploadComplete: () => void
}

const CONTENT_TYPES: {
  id: ContentTypeOption
  label: string
  Icon: React.ElementType
  description: string
}[] = [
  {
    id: 'file',
    label: 'File',
    Icon: DocumentAttachment,
    description: 'Upload a document or file'
  },
  {
    id: 'web',
    label: 'Web URL',
    Icon: Globe,
    description: 'Add content from a URL'
  },
  {
    id: 'text',
    label: 'Text',
    Icon: TextFont,
    description: 'Add text content directly'
  }
]

export function AddContentModal({
  open,
  onClose,
  knowledgeId,
  onUploadComplete
}: AddContentModalProps) {
  const [step, setStep] = React.useState<'select' | 'form'>('select')
  const [contentType, setContentType] = React.useState<ContentTypeOption>('file')
  const [isUploading, setIsUploading] = React.useState(false)
  const [notification, setNotification] = React.useState<{
    kind: 'success' | 'error'
    message: string
  } | null>(null)

  // Form fields
  const [name, setName] = React.useState('')
  const [description, setDescription] = React.useState('')
  const [url, setUrl] = React.useState('')
  const [textContent, setTextContent] = React.useState('')
  const [files, setFiles] = React.useState<File[]>([])

  const selectedEndpoint = useStore((state) => state.selectedEndpoint)
  const authToken = useStore((state) => state.authToken)

  const resetForm = () => {
    setStep('select')
    setName('')
    setDescription('')
    setUrl('')
    setTextContent('')
    setFiles([])
    setNotification(null)
  }

  const handleClose = () => {
    resetForm()
    onClose()
  }

  const handleTypeSelect = (type: ContentTypeOption) => {
    setContentType(type)
    setStep('form')
  }

  const handleSubmit = async () => {
    setNotification(null)
    const formData = new FormData()
    formData.append('content_type', contentType)
    if (name) formData.append('name', name)
    if (description) formData.append('description', description)

    if (contentType === 'file') {
      if (!files.length) {
        setNotification({ kind: 'error', message: 'Please select a file' })
        return
      }
      formData.append('file', files[0])
      if (!name) formData.append('name', files[0].name)
    } else if (contentType === 'web') {
      if (!url.trim()) {
        setNotification({ kind: 'error', message: 'Please enter a URL' })
        return
      }
      formData.append('url', url)
      if (!name) formData.append('name', url)
    } else if (contentType === 'text') {
      if (!textContent.trim()) {
        setNotification({ kind: 'error', message: 'Please enter some text content' })
        return
      }
      formData.append('text_content', textContent)
      if (!name) formData.append('name', 'Text content')
    }

    setIsUploading(true)
    try {
      const result = await uploadKnowledgeContentAPI(
        selectedEndpoint,
        knowledgeId,
        formData,
        authToken
      )
      if (result) {
        setNotification({ kind: 'success', message: 'Content added successfully' })
        setTimeout(() => {
          handleClose()
          onUploadComplete()
        }, 800)
      } else {
        setNotification({ kind: 'error', message: 'Failed to add content' })
      }
    } catch {
      setNotification({ kind: 'error', message: 'Failed to add content' })
    } finally {
      setIsUploading(false)
    }
  }

  const primaryLabel =
    step === 'select'
      ? 'Cancel'
      : isUploading
      ? 'Uploading...'
      : 'Add Content'

  return (
    <Modal
      open={open}
      onRequestClose={handleClose}
      modalHeading={
        step === 'select'
          ? 'Add Content'
          : `Add ${contentType.charAt(0).toUpperCase() + contentType.slice(1)} Content`
      }
      primaryButtonText={step === 'select' ? undefined : primaryLabel}
      secondaryButtonText={step === 'form' ? 'Back' : undefined}
      onRequestSubmit={step === 'form' ? handleSubmit : undefined}
      onSecondarySubmit={step === 'form' ? () => setStep('select') : undefined}
      primaryButtonDisabled={isUploading}
      size="sm"
    >
      {notification && (
        <InlineNotification
          kind={notification.kind}
          title={notification.message}
          onClose={() => setNotification(null)}
          lowContrast
          style={{ marginBottom: '1rem' }}
        />
      )}

      {step === 'select' ? (
        <div
          style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(3, 1fr)',
            gap: '1rem',
            padding: '1rem 0'
          }}
        >
          {CONTENT_TYPES.map(({ id, label, Icon, description }) => (
            <ClickableTile
              key={id}
              onClick={() => handleTypeSelect(id)}
              style={{
                display: 'flex',
                flexDirection: 'column',
                alignItems: 'center',
                gap: '0.5rem',
                padding: '1.5rem 1rem',
                textAlign: 'center'
              }}
            >
              <Icon size={32} style={{ color: 'var(--cds-icon-primary)' }} />
              <strong style={{ fontSize: '0.875rem' }}>{label}</strong>
              <span style={{ fontSize: '0.75rem', color: 'var(--cds-text-secondary)' }}>
                {description}
              </span>
            </ClickableTile>
          ))}
        </div>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: '1rem', paddingTop: '1rem' }}>
          {contentType === 'file' && (
            <div className="cds--file__container">
              <FileUploader
                labelTitle="File"
                labelDescription="Max file size is 10 MB."
                buttonLabel="Add file"
                buttonKind="primary"
                filenameStatus="edit"
                accept={['.pdf', '.txt', '.md', '.csv', '.json', '.docx']}
                multiple={false}
                iconDescription="Remove file"
                // eslint-disable-next-line @typescript-eslint/no-explicit-any
                onChange={(_evt: any, data?: any) => {
                  if (data?.addedFiles) {
                    setFiles(data.addedFiles as File[])
                  }
                }}
              />
            </div>
          )}

          {contentType === 'web' && (
            <TextInput
              id="add-content-url"
              labelText="URL"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder="https://example.com/page"
              type="url"
            />
          )}

          {contentType === 'text' && (
            <TextArea
              id="add-content-text"
              labelText="Content"
              value={textContent}
              onChange={(e) => setTextContent(e.target.value)}
              placeholder="Enter your text content..."
              rows={6}
            />
          )}

          <TextInput
            id="add-content-name"
            labelText="Name (optional)"
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Content name"
          />

          <TextArea
            id="add-content-description"
            labelText="Description (optional)"
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="Brief description"
            rows={2}
          />
        </div>
      )}
    </Modal>
  )
}
