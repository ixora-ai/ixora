'use client'

import { useState, useRef, useEffect } from 'react'
import { Screen, Add, Edit, Checkmark, ChevronDown } from '@carbon/icons-react'
import { Modal, TextInput, PasswordInput } from '@carbon/react'
import { useStore } from '@/store'
import type { EndpointConfig } from '@/store'

/** Generates a short random alphanumeric ID for new endpoint records */
function generateId() {
  return Math.random().toString(36).slice(2, 9)
}

/**
 * AgentOSDropdown
 *
 * A custom dropdown component for managing AgentOS backend connections.
 * Matches the design with a dark theme, expandable list, and inline actions.
 */
export default function AgentOSDropdown() {
  const {
    savedEndpoints,
    setSavedEndpoints,
    activeEndpointId,
    setActiveEndpointId,
    isEndpointActive
  } = useStore()

  const [isOpen, setIsOpen] = useState(false)
  const [modalOpen, setModalOpen] = useState(false)
  const [modalMode, setModalMode] = useState<'add' | 'edit'>('add')
  const [editingEndpoint, setEditingEndpoint] = useState<EndpointConfig | null>(null)
  const [formData, setFormData] = useState({
    name: '',
    url: 'http://localhost:8000',
    credential: ''
  })

  const dropdownRef = useRef<HTMLDivElement>(null)
  const activeEndpoint = savedEndpoints.find((e) => e.id === activeEndpointId)

  // Close dropdown when clicking outside
  useEffect(() => {
    function handleClickOutside(event: MouseEvent) {
      if (dropdownRef.current && !dropdownRef.current.contains(event.target as Node)) {
        setIsOpen(false)
      }
    }

    if (isOpen) {
      document.addEventListener('mousedown', handleClickOutside)
      return () => document.removeEventListener('mousedown', handleClickOutside)
    }
  }, [isOpen])

  function handleSelectEndpoint(id: string) {
    setActiveEndpointId(id)
    setIsOpen(false)
  }

  function openAddModal() {
    setModalMode('add')
    setFormData({ name: '', url: 'http://localhost:8000', credential: '' })
    setEditingEndpoint(null)
    setModalOpen(true)
  }

  function openEditModal(endpoint: EndpointConfig, e: React.MouseEvent) {
    e.stopPropagation()
    setModalMode('edit')
    setFormData({
      name: endpoint.name,
      url: endpoint.url,
      credential: endpoint.credential || ''
    })
    setEditingEndpoint(endpoint)
    setModalOpen(true)
  }

  function handleSave() {
    if (!formData.name || !formData.url) return

    if (modalMode === 'add') {
      const newEndpoint: EndpointConfig = {
        id: generateId(),
        name: formData.name,
        url: formData.url,
        credential: formData.credential || null
      }
      const updated = [...savedEndpoints, newEndpoint]
      setSavedEndpoints(updated)
      setActiveEndpointId(newEndpoint.id)
    } else if (modalMode === 'edit' && editingEndpoint) {
      const updated = savedEndpoints.map((e) =>
        e.id === editingEndpoint.id
          ? { ...e, name: formData.name, url: formData.url, credential: formData.credential || null }
          : e
      )
      setSavedEndpoints(updated)
    }

    setModalOpen(false)
  }

  return (
    <>
      <div ref={dropdownRef} style={{ position: 'relative' }}>
        {/* Dropdown Button */}
        <button
          onClick={() => setIsOpen(!isOpen)}
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: '0.75rem',
            padding: '0.625rem 1rem',
            backgroundColor: 'var(--cds-layer-01)',
            border: '1px solid var(--cds-border-subtle-01)',
            borderRadius: '4px',
            color: 'var(--cds-text-primary)',
            cursor: 'pointer',
            fontSize: '0.875rem',
            fontFamily: 'IBM Plex Sans, sans-serif',
            minWidth: '200px',
            transition: 'background-color 0.11s',
          }}
          onMouseEnter={(e) => {
            e.currentTarget.style.setProperty('background-color', 'var(--cds-layer-hover-01)')
          }}
          onMouseLeave={(e) => {
            e.currentTarget.style.setProperty('background-color', 'var(--cds-layer-01)')
          }}
        >
          <Screen size={20} style={{ flexShrink: 0 }} />
          <span style={{ flex: 1, textAlign: 'left' }}>
            {activeEndpoint?.name || 'Select endpoint'}
          </span>
          {/* Status dot */}
          <div
            style={{
              width: 8,
              height: 8,
              borderRadius: '50%',
              backgroundColor: isEndpointActive ? '#24a148' : '#da1e28',
              flexShrink: 0
            }}
          />
          <ChevronDown
            size={16}
            style={{
              flexShrink: 0,
              transform: isOpen ? 'rotate(180deg)' : 'rotate(0deg)',
              transition: 'transform 0.11s'
            }}
          />
        </button>

        {/* Dropdown Panel */}
        {isOpen && (
          <div
            style={{
              position: 'absolute',
              top: 'calc(100% + 4px)',
              right: 0,
              backgroundColor: 'var(--cds-layer-01)',
              border: '1px solid var(--cds-border-subtle-01)',
              borderRadius: '4px',
              boxShadow: '0 2px 6px rgba(0, 0, 0, 0.3)',
              zIndex: 9999,
              minWidth: '400px',
              maxHeight: '400px',
              overflow: 'hidden',
              display: 'flex',
              flexDirection: 'column'
            }}
          >
            {/* Header */}
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                padding: '0.75rem 1rem',
                borderBottom: '1px solid var(--cds-border-subtle-01)',
                backgroundColor: 'var(--cds-background)'
              }}
            >
              <span
                style={{
                  fontSize: '0.75rem',
                  fontWeight: 600,
                  color: 'var(--cds-text-secondary)',
                  letterSpacing: '0.32px',
                  fontFamily: 'IBM Plex Sans, sans-serif'
                }}
              >
                AGENTOS
              </span>
              <button
                onClick={(e) => {
                  e.stopPropagation()
                  openAddModal()
                }}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  width: '32px',
                  height: '32px',
                  backgroundColor: 'transparent',
                  border: 'none',
                  borderRadius: '4px',
                  color: 'var(--cds-text-primary)',
                  cursor: 'pointer',
                  transition: 'background-color 0.11s'
                }}
                onMouseEnter={(e) => {
                  e.currentTarget.style.setProperty('background-color', 'var(--cds-layer-hover-01)')
                }}
                onMouseLeave={(e) => {
                  e.currentTarget.style.setProperty('background-color', 'transparent')
                }}
              >
                <Add size={20} />
              </button>
            </div>

            {/* Endpoints List */}
            <div
              style={{
                flex: 1,
                overflowY: 'auto',
                padding: '0.5rem 0'
              }}
            >
              {savedEndpoints.map((endpoint) => {
                const isActive = endpoint.id === activeEndpointId
                return (
                  <div
                    key={endpoint.id}
                    onClick={() => handleSelectEndpoint(endpoint.id)}
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      gap: '0.75rem',
                      padding: '0.75rem 1rem',
                      cursor: 'pointer',
                      backgroundColor: isActive ? 'var(--cds-layer-selected-01)' : 'transparent',
                      transition: 'background-color 0.11s',
                      borderLeft: isActive ? '3px solid var(--cds-interactive)' : '3px solid transparent'
                    }}
                    onMouseEnter={(e) => {
                      if (!isActive) {
                        e.currentTarget.style.setProperty('background-color', 'var(--cds-layer-hover-01)')
                      }
                    }}
                    onMouseLeave={(e) => {
                      if (!isActive) {
                        e.currentTarget.style.setProperty('background-color', 'transparent')
                      }
                    }}
                  >
                    <Screen size={20} style={{ flexShrink: 0, color: 'var(--cds-text-secondary)' }} />
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <div
                        style={{
                          fontSize: '0.875rem',
                          color: 'var(--cds-text-primary)',
                          fontFamily: 'IBM Plex Sans, sans-serif',
                          marginBottom: '0.125rem'
                        }}
                      >
                        {endpoint.name}
                      </div>
                      <div
                        style={{
                          fontSize: '0.75rem',
                          color: 'var(--cds-text-secondary)',
                          fontFamily: 'IBM Plex Mono, monospace',
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                          whiteSpace: 'nowrap'
                        }}
                      >
                        {endpoint.url}
                      </div>
                    </div>
                    {isActive && (
                      <Checkmark size={20} style={{ flexShrink: 0, color: '#24a148' }} />
                    )}
                    <button
                      onClick={(e) => openEditModal(endpoint, e)}
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'center',
                        width: '32px',
                        height: '32px',
                        backgroundColor: 'transparent',
                        border: 'none',
                        borderRadius: '4px',
                        color: 'var(--cds-text-secondary)',
                        cursor: 'pointer',
                        transition: 'all 0.11s',
                        flexShrink: 0
                      }}
                      onMouseEnter={(e) => {
                        e.currentTarget.style.setProperty('background-color', 'var(--cds-layer-hover-01)')
                        e.currentTarget.style.setProperty('color', 'var(--cds-text-primary)')
                      }}
                      onMouseLeave={(e) => {
                        e.currentTarget.style.setProperty('background-color', 'transparent')
                        e.currentTarget.style.setProperty('color', 'var(--cds-text-secondary)')
                      }}
                    >
                      <Edit size={16} />
                    </button>
                  </div>
                )
              })}
            </div>
          </div>
        )}
      </div>

      {/* Backdrop with blur effect when modal is open */}
      {modalOpen && (
        <div
          style={{
            position: 'fixed',
            top: 0,
            left: 0,
            right: 0,
            bottom: 0,
            backgroundColor: 'rgba(0, 0, 0, 0.5)',
            backdropFilter: 'blur(8px)',
            WebkitBackdropFilter: 'blur(8px)',
            zIndex: 8999,
            transition: 'all 0.2s ease-in-out'
          }}
          onClick={() => setModalOpen(false)}
        />
      )}

      {/* Add/Edit Modal */}
      <Modal
        open={modalOpen}
        onRequestClose={() => setModalOpen(false)}
        modalHeading={modalMode === 'add' ? 'Add Endpoint' : 'Edit Endpoint'}
        primaryButtonText="Save"
        secondaryButtonText="Cancel"
        onRequestSubmit={handleSave}
        size="sm"
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
          <TextInput
            id="endpoint-name"
            labelText="Name"
            placeholder="e.g. Local Dev"
            value={formData.name}
            onChange={(e) => setFormData((v) => ({ ...v, name: e.target.value }))}
          />
          <TextInput
            id="endpoint-url"
            labelText="URL"
            placeholder="http://localhost:8000"
            value={formData.url}
            onChange={(e) => setFormData((v) => ({ ...v, url: e.target.value }))}
          />
          <PasswordInput
            id="endpoint-token"
            labelText="Sign-in key or token (optional)"
            helperText="An ixp_ sign-in key is exchanged for a short-lived token; any other value is sent as the bearer."
            value={formData.credential}
            onChange={(e) => setFormData((v) => ({ ...v, credential: e.target.value }))}
          />
        </div>
      </Modal>
    </>
  )
}
