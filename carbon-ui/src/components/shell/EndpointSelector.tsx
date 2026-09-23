'use client'

import { useState } from 'react'
import {
  HeaderGlobalAction,
  HeaderPanel,
  Button,
  TextInput,
  PasswordInput,
  RadioButtonGroup,
  RadioButton,
  Tag
} from '@carbon/react'
import { ServerDns, Add, TrashCan, Close } from '@carbon/icons-react'
import { useStore } from '@/store'
import type { EndpointConfig } from '@/store'

/** Generates a short random alphanumeric ID for new endpoint records */
function generateId() {
  return Math.random().toString(36).slice(2, 9)
}

/**
 * EndpointSelector
 *
 * Header-panel component for managing **AgentOS backend connections**.
 * Triggered by the `ServerDns` icon in `AppHeader`'s `HeaderGlobalBar`.
 *
 * Features:
 * - Lists all saved endpoints as a `RadioButtonGroup` — selecting one sets
 *   it as the active endpoint in the Zustand store.
 * - Shows a live connection status dot (green = connected, red = disconnected)
 *   driven by `isEndpointActive` from the store.
 * - Inline Edit form (`TextInput`, `PasswordInput`) per endpoint row.
 * - Add Endpoint form for creating new connections.
 * - Delete button (`TrashCan`) per endpoint; auto-selects the first remaining
 *   endpoint when the active one is deleted.
 *
 * All state is persisted to `localStorage` via Zustand's `persist` middleware
 * so endpoints survive page refresh.
 */
export default function EndpointSelector() {
  const {
    savedEndpoints,
    setSavedEndpoints,
    activeEndpointId,
    setActiveEndpointId,
    isEndpointActive
  } = useStore()

  const [panelOpen, setPanelOpen] = useState(false)
  const [editingId, setEditingId] = useState<string | null>(null)
  const [showAddForm, setShowAddForm] = useState(false)
  const [newEndpoint, setNewEndpoint] = useState<Omit<EndpointConfig, 'id'>>({
    name: '',
    url: 'http://localhost:8000',
    credential: ''
  })
  const [editValues, setEditValues] = useState<Partial<EndpointConfig>>({})

  function handleAdd() {
    if (!newEndpoint.name || !newEndpoint.url) return
    const endpoint: EndpointConfig = { id: generateId(), ...newEndpoint }
    const updated = [...savedEndpoints, endpoint]
    setSavedEndpoints(updated)
    setActiveEndpointId(endpoint.id)
    setNewEndpoint({ name: '', url: 'http://localhost:8001', credential: '' })
    setShowAddForm(false)
  }

  function handleDelete(id: string) {
    const updated = savedEndpoints.filter((e) => e.id !== id)
    setSavedEndpoints(updated)
    if (activeEndpointId === id) {
      setActiveEndpointId(updated[0]?.id ?? null)
    }
  }

  function handleSaveEdit(id: string) {
    const updated = savedEndpoints.map((e) =>
      e.id === id ? { ...e, ...editValues } : e
    )
    setSavedEndpoints(updated)
    // If we edited the active endpoint, update selectedEndpoint too
    if (activeEndpointId === id) {
      setActiveEndpointId(id)
    }
    setEditingId(null)
    setEditValues({})
  }

  function startEdit(endpoint: EndpointConfig) {
    setEditingId(endpoint.id)
    setEditValues({ name: endpoint.name, url: endpoint.url, credential: endpoint.credential })
  }

  const activeEndpoint = savedEndpoints.find((e) => e.id === activeEndpointId)

  return (
    <>
      <HeaderGlobalAction
        aria-label={panelOpen ? 'Close endpoint selector' : 'Select AgentOS endpoint'}
        isActive={panelOpen}
        onClick={() => setPanelOpen((p) => !p)}
        tooltipAlignment="end"
      >
        <ServerDns size={20} />
      </HeaderGlobalAction>
      <HeaderPanel expanded={panelOpen} onHeaderPanelFocus={() => {}}>
        <div style={{ padding: '1rem', width: '320px', overflowY: 'auto', maxHeight: 'calc(100vh - 48px)' }}>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '1rem' }}>
            <p className="cds--label" style={{ margin: 0, fontWeight: 600 }}>AgentOS Endpoints</p>
            <Button
              renderIcon={Close}
              kind="ghost"
              iconDescription="Close"
              hasIconOnly
              size="sm"
              onClick={() => setPanelOpen(false)}
            />
          </div>

          {/* Status indicator */}
          <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', marginBottom: '1rem' }}>
            <div
              style={{
                width: 8,
                height: 8,
                borderRadius: '50%',
                backgroundColor: isEndpointActive ? '#24a148' : '#da1e28',
                flexShrink: 0
              }}
            />
            <span className="cds--label" style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              {isEndpointActive ? 'Connected' : 'Disconnected'}
              {activeEndpoint && ` — ${activeEndpoint.name}`}
            </span>
          </div>

          {/* Endpoint list */}
          {savedEndpoints.length > 0 && (
            <RadioButtonGroup
              legendText="Active endpoint"
              name="active-endpoint"
              valueSelected={activeEndpointId ?? ''}
              onChange={(selection: string | number | undefined) => {
                // Carbon UI passes the selected value as the first parameter
                if (typeof selection === 'string') {
                  setActiveEndpointId(selection)
                }
              }}
              orientation="vertical"
            >
              {savedEndpoints.map((ep) => (
                <div key={ep.id} style={{ marginBottom: '0.75rem' }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
                    <RadioButton
                      id={`ep-${ep.id}`}
                      labelText={ep.name}
                      value={ep.id}
                    />
                    <Button
                      renderIcon={TrashCan}
                      kind="ghost"
                      iconDescription="Delete endpoint"
                      hasIconOnly
                      size="sm"
                      onClick={() => handleDelete(ep.id)}
                      style={{ marginLeft: 'auto' }}
                    />
                  </div>
                  <p className="cds--label" style={{ marginLeft: '1.5rem', color: 'var(--cds-text-secondary)', fontSize: '0.75rem' }}>
                    {ep.url}
                  </p>
                  {editingId === ep.id ? (
                    <div style={{ marginTop: '0.5rem', display: 'flex', flexDirection: 'column', gap: '0.5rem' }}>
                      <TextInput
                        id={`ep-name-${ep.id}`}
                        labelText="Name"
                        size="sm"
                        value={editValues.name ?? ''}
                        onChange={(e) => setEditValues((v) => ({ ...v, name: e.target.value }))}
                      />
                      <TextInput
                        id={`ep-url-${ep.id}`}
                        labelText="URL"
                        size="sm"
                        value={editValues.url ?? ''}
                        onChange={(e) => setEditValues((v) => ({ ...v, url: e.target.value }))}
                      />
                      <PasswordInput
                        id={`ep-token-${ep.id}`}
                        labelText="Auth token"
                        size="sm"
                        value={editValues.credential ?? ''}
                        onChange={(e) => setEditValues((v) => ({ ...v, credential: e.target.value || null }))}
                      />
                      <div style={{ display: 'flex', gap: '0.5rem' }}>
                        <Button size="sm" onClick={() => handleSaveEdit(ep.id)}>Save</Button>
                        <Button size="sm" kind="ghost" onClick={() => { setEditingId(null); setEditValues({}) }}>Cancel</Button>
                      </div>
                    </div>
                  ) : (
                    <Button
                      kind="ghost"
                      size="sm"
                      style={{ marginLeft: '1.5rem', marginTop: '0.25rem' }}
                      onClick={() => startEdit(ep)}
                    >
                      Edit
                    </Button>
                  )}
                </div>
              ))}
            </RadioButtonGroup>
          )}

          {/* Add new endpoint */}
          {showAddForm ? (
            <div style={{ marginTop: '1rem', display: 'flex', flexDirection: 'column', gap: '0.5rem' }}>
              <p className="cds--label" style={{ fontWeight: 600 }}>New Endpoint</p>
              <TextInput
                id="new-ep-name"
                labelText="Name"
                size="sm"
                placeholder="e.g. Local Dev"
                value={newEndpoint.name}
                onChange={(e) => setNewEndpoint((v) => ({ ...v, name: e.target.value }))}
              />
              <TextInput
                id="new-ep-url"
                labelText="URL"
                size="sm"
                placeholder="http://localhost:7777"
                value={newEndpoint.url}
                onChange={(e) => setNewEndpoint((v) => ({ ...v, url: e.target.value }))}
              />
              <PasswordInput
                id="new-ep-token"
                labelText="Auth token (optional)"
                size="sm"
                value={newEndpoint.credential ?? ''}
                onChange={(e) => setNewEndpoint((v) => ({ ...v, credential: e.target.value || null }))}
              />
              <div style={{ display: 'flex', gap: '0.5rem' }}>
                <Button size="sm" renderIcon={Add} onClick={handleAdd}>Add</Button>
                <Button size="sm" kind="ghost" onClick={() => setShowAddForm(false)}>Cancel</Button>
              </div>
            </div>
          ) : (
            <Button
              kind="ghost"
              size="sm"
              renderIcon={Add}
              style={{ marginTop: '1rem' }}
              onClick={() => setShowAddForm(true)}
            >
              Add endpoint
            </Button>
          )}
        </div>
      </HeaderPanel>
    </>
  )
}
