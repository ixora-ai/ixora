'use client'

import { useState } from 'react'
import { Dropdown, Modal, TextInput, PasswordInput, Button } from '@carbon/react'
import { Add, Edit, TrashCan, Checkmark } from '@carbon/icons-react'
import { useStore } from '@/store'
import type { EndpointConfig } from '@/store'

/** Generates a short random alphanumeric ID for new endpoint records */
function generateId() {
  return Math.random().toString(36).slice(2, 9)
}

/**
 * EndpointDropdown
 *
 * A Carbon Dropdown component for managing AgentOS backend connections.
 * Displays in the header as a dropdown with the active endpoint name.
 * 
 * Features:
 * - Dropdown showing all saved endpoints
 * - Modal for adding/editing endpoints
 * - Connection status indicator (green dot)
 */
export default function EndpointDropdown() {
  const {
    savedEndpoints,
    setSavedEndpoints,
    activeEndpointId,
    setActiveEndpointId,
    isEndpointActive
  } = useStore()

  const [modalOpen, setModalOpen] = useState(false)
  const [modalMode, setModalMode] = useState<'add' | 'edit'>('add')
  const [editingEndpoint, setEditingEndpoint] = useState<EndpointConfig | null>(null)
  const [formData, setFormData] = useState({
    name: '',
    url: 'http://localhost:8000',
    credential: ''
  })

  const activeEndpoint = savedEndpoints.find((e) => e.id === activeEndpointId)

  // Prepare dropdown items
  const dropdownItems = savedEndpoints.map((ep) => ({
    id: ep.id,
    text: ep.name,
    url: ep.url
  }))

  function handleDropdownChange({ selectedItem }: { selectedItem: any }) {
    if (selectedItem && selectedItem.id) {
      setActiveEndpointId(selectedItem.id)
    }
  }

  function openAddModal() {
    setModalMode('add')
    setFormData({ name: '', url: 'http://localhost:8000', credential: '' })
    setEditingEndpoint(null)
    setModalOpen(true)
  }

  function openEditModal(endpoint: EndpointConfig) {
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

  function handleDelete(id: string) {
    const updated = savedEndpoints.filter((e) => e.id !== id)
    setSavedEndpoints(updated)
    if (activeEndpointId === id) {
      setActiveEndpointId(updated[0]?.id ?? null)
    }
  }

  const selectedItem = dropdownItems.find((item) => item.id === activeEndpointId)

  return (
    <>
      <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
        {/* Connection status indicator */}
        <div
          style={{
            width: 8,
            height: 8,
            borderRadius: '50%',
            backgroundColor: isEndpointActive ? '#24a148' : '#da1e28',
            flexShrink: 0
          }}
        />
        
        <Dropdown
          id="endpoint-selector"
          titleText=""
          label={activeEndpoint?.name || 'Select endpoint'}
          items={dropdownItems}
          itemToString={(item) => (item ? item.text : '')}
          selectedItem={selectedItem}
          onChange={handleDropdownChange}
          size="lg"
          style={{ minWidth: '200px' }}
        />

        <Button
          kind="ghost"
          size="sm"
          renderIcon={Add}
          iconDescription="Add endpoint"
          hasIconOnly
          onClick={openAddModal}
        />

        {activeEndpoint && (
          <>
            <Button
              kind="ghost"
              size="sm"
              renderIcon={Edit}
              iconDescription="Edit endpoint"
              hasIconOnly
              onClick={() => openEditModal(activeEndpoint)}
            />
            <Button
              kind="ghost"
              size="sm"
              renderIcon={TrashCan}
              iconDescription="Delete endpoint"
              hasIconOnly
              onClick={() => handleDelete(activeEndpoint.id)}
              disabled={savedEndpoints.length === 1}
            />
          </>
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
            value={formData.credential}
            onChange={(e) => setFormData((v) => ({ ...v, credential: e.target.value }))}
          />
        </div>
      </Modal>
    </>
  )
}


