'use client'

import { useState, useRef, useEffect } from 'react'
import { Screen, Add, Edit, Checkmark, ChevronDown } from '@carbon/icons-react'
import { Modal, TextInput, PasswordInput, Button } from '@carbon/react'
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
    authToken: ''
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
    setFormData({ name: '', url: 'http://localhost:8000', authToken: '' })
    setEditingEndpoint(null)
    setModalOpen(true)
  }

  function openEditModal(endpoint: EndpointConfig, e: React.MouseEvent) {
    e.stopPropagation()
    setModalMode('edit')
    setFormData({
      name: endpoint.name,
      url: endpoint.url,
      authToken: endpoint.authToken || ''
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
        authToken: formData.authToken
      }
      const updated = [...savedEndpoints, newEndpoint]
      setSavedEndpoints(updated)
      setActiveEndpointId(newEndpoint.id)
    } else if (modalMode === 'edit' && editingEndpoint) {
      const updated = savedEndpoints.map((e) =>
        e.id === editingEndpoint.id
          ? { ...e, name: formData.name, url: formData.url, authToken: formData.authToken }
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
            backgroundColor: '#262626',
            border: '1px solid #393939',
            borderRadius: '4px',
            color: '#f4f4f4',
            cursor: 'pointer',
            fontSize: '0.875rem',
            fontFamily: 'IBM Plex Sans, sans-serif',
            minWidth: '200px',
            transition: 'background-color 0.11s',
          }}
          onMouseEnter={(e) => {
            e.currentTarget.style.backgroundColor = '#333333'
          }}
          onMouseLeave={(e) => {
            e.currentTarget.style.backgroundColor = '#262626'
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
              backgroundColor: '#262626',
              border: '1px solid #393939',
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
                borderBottom: '1px solid #393939',
                backgroundColor: '#1c1c1c'
              }}
            >
              <span
                style={{
                  fontSize: '0.75rem',
                  fontWeight: 600,
                  color: '#8d8d8d',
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
                  color: '#f4f4f4',
                  cursor: 'pointer',
                  transition: 'background-color 0.11s'
                }}
                onMouseEnter={(e) => {
                  e.currentTarget.style.backgroundColor = '#333333'
                }}
                onMouseLeave={(e) => {
                  e.currentTarget.style.backgroundColor = 'transparent'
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
                      backgroundColor: isActive ? '#333333' : 'transparent',
                      transition: 'background-color 0.11s',
                      borderLeft: isActive ? '3px solid #0f62fe' : '3px solid transparent'
                    }}
                    onMouseEnter={(e) => {
                      if (!isActive) {
                        e.currentTarget.style.backgroundColor = '#2d2d2d'
                      }
                    }}
                    onMouseLeave={(e) => {
                      if (!isActive) {
                        e.currentTarget.style.backgroundColor = 'transparent'
                      }
                    }}
                  >
                    <Screen size={20} style={{ flexShrink: 0, color: '#8d8d8d' }} />
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <div
                        style={{
                          fontSize: '0.875rem',
                          color: '#f4f4f4',
                          fontFamily: 'IBM Plex Sans, sans-serif',
                          marginBottom: '0.125rem'
                        }}
                      >
                        {endpoint.name}
                      </div>
                      <div
                        style={{
                          fontSize: '0.75rem',
                          color: '#8d8d8d',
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
                        color: '#8d8d8d',
                        cursor: 'pointer',
                        transition: 'all 0.11s',
                        flexShrink: 0
                      }}
                      onMouseEnter={(e) => {
                        e.currentTarget.style.backgroundColor = '#393939'
                        e.currentTarget.style.color = '#f4f4f4'
                      }}
                      onMouseLeave={(e) => {
                        e.currentTarget.style.backgroundColor = 'transparent'
                        e.currentTarget.style.color = '#8d8d8d'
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
            labelText="Auth token (optional)"
            value={formData.authToken}
            onChange={(e) => setFormData((v) => ({ ...v, authToken: e.target.value }))}
          />
        </div>
      </Modal>
    </>
  )
}

// Made with Bob
