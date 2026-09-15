'use client'

import { useEffect, useState, useCallback } from 'react'
import { useRouter } from 'next/navigation'
import {
  Accordion,
  Button,
  SkeletonText,
  Tag,
  Tile,
  InlineNotification
} from '@carbon/react'
import { Renew, Launch } from '@carbon/icons-react'
import { useQueryState } from 'nuqs'
import { useStore } from '@/store'
import { getAgentConfigAPI, getTeamConfigAPI } from '@/api/os'
import type { AgentFullConfig } from '@/types/os'
import { ConfigBreadcrumb } from '@/components/config/ConfigBreadcrumb'
import { ConfigSection, ConfigRow } from '@/components/config/ConfigSection'

export default function ConfigPageClient() {
  const router = useRouter()
  // The selected entity lives in the URL (`?agent=` / `?team=`, as on /chat)
  // so the page survives a reload and can be deep-linked.
  const [agentParam] = useQueryState('agent')
  const [teamParam] = useQueryState('team')
  const configEntityId = agentParam ?? teamParam
  const configEntityType: 'agent' | 'team' = agentParam ? 'agent' : 'team'

  const {
    selectedEndpoint,
    authToken,
    hydrated,
    agents,
    teams,
    setMode,
    setMessages,
    setSelectedModel
  } = useStore()

  const [config, setConfig] = useState<AgentFullConfig | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const entities = configEntityType === 'team' ? teams : agents
  const currentEntity = entities.find((e) => e.id === configEntityId)
  // agents/teams are not persisted, so on a direct load the name comes from
  // the config response rather than the store.
  const entityName = config?.name || currentEntity?.name || configEntityId || ''

  const fetchConfig = useCallback(async () => {
    if (!configEntityId) return
    setLoading(true)
    setError(null)
    try {
      const fetchEntityConfig =
        configEntityType === 'team' ? getTeamConfigAPI : getAgentConfigAPI
      const data = await fetchEntityConfig(
        selectedEndpoint,
        configEntityId,
        authToken
      )
      setConfig(data)
    } catch {
      setError('Failed to load configuration.')
    } finally {
      setLoading(false)
    }
  }, [configEntityId, configEntityType, selectedEndpoint, authToken])

  useEffect(() => {
    // On a direct load, wait for the persisted endpoint to rehydrate so the
    // first request does not go to the default endpoint.
    if (hydrated) fetchConfig()
  }, [hydrated, fetchConfig])

  function handleOpenInChat() {
    if (!configEntityId) return
    setMode(configEntityType === 'team' ? 'team' : 'agent')
    setSelectedModel(currentEntity?.model?.model || '')
    setMessages([])
    const param = configEntityType === 'team' ? 'team' : 'agent'
    router.push(`/chat?${param}=${encodeURIComponent(configEntityId)}`)
  }

  if (!configEntityId) {
    return (
      <div
        style={{
          display: 'flex',
          height: '100%',
          alignItems: 'center',
          justifyContent: 'center',
          padding: '2rem'
        }}
      >
        <p
          className="cds--body-01"
          style={{ color: 'var(--cds-text-secondary)' }}
        >
          No entity selected. Go to the Home page and click &quot;View Config&quot; on an
          agent or team.
        </p>
      </div>
    )
  }

  if (loading) {
    return (
      <div style={{ height: '100%', overflowY: 'auto', padding: '2rem' }}>
        <ConfigBreadcrumb entityType={configEntityType} entityName={entityName} />
        <div style={{ marginTop: '1.5rem', display: 'flex', flexDirection: 'column', gap: '1rem' }}>
          {Array.from({ length: 5 }).map((_, i) => (
            <div key={i} style={{ padding: '1rem', border: '1px solid var(--cds-border-subtle)' }}>
              <SkeletonText heading />
              <SkeletonText />
            </div>
          ))}
        </div>
      </div>
    )
  }

  const toolsList = config?.tools?.tools || []
  const defaultTools = config?.default_tools || {}
  const defaultToolsEntries = Object.entries(defaultTools)

  return (
    <div style={{ height: '100%', overflowY: 'auto', padding: '2rem' }}>
      <ConfigBreadcrumb entityType={configEntityType} entityName={entityName} />

      {/* Header */}
      <div
        style={{
          marginTop: '1rem',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          flexWrap: 'wrap',
          gap: '0.75rem'
        }}
      >
        <div>
          <h1 className="cds--heading-04">{entityName}</h1>
          {(config?.description || currentEntity?.description) && (
            <p className="cds--body-01" style={{ color: 'var(--cds-text-secondary)', marginTop: '0.25rem' }}>
              {config?.description || currentEntity?.description}
            </p>
          )}
        </div>
        <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap' }}>
          <Button kind="primary" size="sm" onClick={handleOpenInChat}>
            Open in Chat
          </Button>
          <Button
            kind="secondary"
            size="sm"
            renderIcon={Launch}
            onClick={() => window.open('https://docs.agno.com', '_blank')}
          >
            Docs
          </Button>
          <Button
            kind="ghost"
            size="sm"
            hasIconOnly
            renderIcon={Renew}
            iconDescription="Refresh"
            tooltipPosition="bottom"
            onClick={fetchConfig}
          />
        </div>
      </div>

      {error && (
        <div style={{ marginTop: '1rem' }}>
          <InlineNotification
            kind="error"
            title="Error"
            subtitle={error}
            hideCloseButton
          />
        </div>
      )}

      {/* Config Sections */}
      <div style={{ marginTop: '1.5rem' }}>
        <Accordion>
          {/* Entity Details */}
          <ConfigSection
            title={configEntityType === 'team' ? 'Team Details' : 'Agent Details'}
            defaultOpen
          >
            <ConfigRow label="ID" value={config?.id || configEntityId} />
            {config?.name && <ConfigRow label="Name" value={config.name} />}
            {config?.db_id && (
              <ConfigRow label="Database ID" value={config.db_id} />
            )}
          </ConfigSection>

          {/* Model */}
          {config?.model && (
            <ConfigSection
              title="Model"
              badge={config.model.provider}
              defaultOpen
            >
              <div style={{ marginBottom: '0.5rem' }}>
                <Tag type="blue" size="sm">
                  {config.model.provider}
                </Tag>
              </div>
              <ConfigRow
                label="Model ID"
                value={config.model.model || config.model.name || '-'}
              />
              <ConfigRow
                label="Provider"
                value={config.model.provider || '-'}
              />
              {config.model.name && (
                <ConfigRow label="Model Name" value={config.model.name} />
              )}
            </ConfigSection>
          )}

          {/* Tools */}
          {toolsList.length > 0 && (
            <ConfigSection title="Tools" badge={toolsList.length}>
              <div
                style={{
                  display: 'flex',
                  flexDirection: 'column',
                  gap: '0.5rem'
                }}
              >
                {toolsList.map((tool, i) => (
                  <Tile key={i}>
                    <p
                      className="cds--label-01"
                      style={{ fontWeight: 600 }}
                    >
                      {tool.name}
                    </p>
                    {tool.description && (
                      <p
                        className="cds--body-short-01"
                        style={{ color: 'var(--cds-text-secondary)', marginTop: '0.25rem' }}
                      >
                        {tool.description}
                      </p>
                    )}
                  </Tile>
                ))}
              </div>
            </ConfigSection>
          )}

          {/* Sessions */}
          {config?.sessions && (
            <ConfigSection title="Sessions">
              {config.sessions.session_table && (
                <ConfigRow
                  label="Table"
                  value={config.sessions.session_table}
                />
              )}
              <ConfigRow
                label="History in Context"
                value={config.sessions.add_history_to_context ? 'Yes' : 'No'}
              />
              {config.sessions.num_history_runs !== undefined && (
                <ConfigRow
                  label="History Runs"
                  value={String(config.sessions.num_history_runs)}
                />
              )}
            </ConfigSection>
          )}

          {/* Knowledge */}
          {config?.knowledge && (
            <ConfigSection title="Knowledge">
              {config.knowledge.db_id && (
                <ConfigRow label="Database ID" value={config.knowledge.db_id} />
              )}
              {config.knowledge.knowledge_table && (
                <ConfigRow
                  label="Table"
                  value={config.knowledge.knowledge_table}
                />
              )}
            </ConfigSection>
          )}

          {/* Memory */}
          {config?.memory && (
            <ConfigSection title="Memory">
              <ConfigRow
                label="Agentic Memory"
                value={
                  config.memory.enable_agentic_memory ? 'Enabled' : 'Disabled'
                }
              />
              <ConfigRow
                label="User Memories"
                value={
                  config.memory.update_memory_on_run ? 'Enabled' : 'Disabled'
                }
              />
              {config.memory.model && (
                <ConfigRow
                  label="Memory Model"
                  value={config.memory.model.model || '-'}
                />
              )}
            </ConfigSection>
          )}

          {/* Default Tools */}
          {defaultToolsEntries.length > 0 && (
            <ConfigSection
              title="Default Tools"
              badge={defaultToolsEntries.length}
            >
              {defaultToolsEntries.map(([key, value]) => (
                <ConfigRow
                  key={key}
                  label={key}
                  value={value ? 'Enabled' : 'Disabled'}
                />
              ))}
            </ConfigSection>
          )}

          {/* System Message */}
          {config?.system_message && (
            <ConfigSection title="System Message">
              {config.system_message.instructions && (
                <div style={{ marginBottom: '0.75rem' }}>
                  <p
                    className="cds--label-01"
                    style={{
                      textTransform: 'uppercase',
                      color: 'var(--cds-text-secondary)',
                      marginBottom: '0.5rem'
                    }}
                  >
                    Instructions
                  </p>
                  <pre
                    style={{
                      maxHeight: '15rem',
                      overflowY: 'auto',
                      whiteSpace: 'pre-wrap',
                      wordBreak: 'break-word',
                      padding: '0.75rem',
                      background: 'var(--cds-layer)',
                      border: '1px solid var(--cds-border-subtle)',
                      fontSize: '0.75rem',
                      fontFamily: 'var(--cds-code-01-font-family, monospace)'
                    }}
                  >
                    {config.system_message.instructions}
                  </pre>
                </div>
              )}
              {config.system_message.markdown !== undefined && (
                <ConfigRow
                  label="Markdown"
                  value={config.system_message.markdown ? 'Yes' : 'No'}
                />
              )}
              {config.system_message.add_datetime_to_context !== undefined && (
                <ConfigRow
                  label="DateTime in Context"
                  value={
                    config.system_message.add_datetime_to_context
                      ? 'Yes'
                      : 'No'
                  }
                />
              )}
            </ConfigSection>
          )}
        </Accordion>
      </div>
    </div>
  )
}
