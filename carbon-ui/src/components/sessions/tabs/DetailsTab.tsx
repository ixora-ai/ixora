'use client'

import React from 'react'
import {
  StructuredListWrapper,
  StructuredListBody,
  StructuredListRow,
  StructuredListCell,
  Button
} from '@carbon/react'
import { Copy } from '@carbon/icons-react'
import type { SessionDetail } from '@/types/os'

/** Props for DetailsTab */
interface DetailsTabProps {
  /** Loaded session detail, or `null` while loading / no session selected */
  sessionData: SessionDetail | null
}

function formatDate(timestamp?: number | string) {
  if (!timestamp) return '-'
  let date: Date
  if (typeof timestamp === 'string') {
    date = new Date(timestamp)
  } else {
    date = new Date(timestamp < 1e12 ? timestamp * 1000 : timestamp)
  }
  if (isNaN(date.getTime())) return '-'
  return (
    date.toLocaleDateString('en-GB', {
      day: 'numeric',
      month: 'short',
      year: 'numeric'
    }) +
    ', ' +
    date.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })
  )
}

/**
 * DetailsTab
 *
 * First tab in `SessionDetailPanel`. Renders session metadata as a Carbon
 * `StructuredListWrapper` with condensed rows.
 *
 * Displayed fields:
 * - Agent ID or Team ID (labelled "AGENT" / "TEAM")
 * - Model name, Model ID, Model provider
 * - Session ID (with clipboard copy button)
 * - Created At / Last Updated (formatted with `en-GB` locale)
 *
 * Shows a centred placeholder when `sessionData` is null.
 */
export function DetailsTab({ sessionData }: DetailsTabProps) {
  const [copied, setCopied] = React.useState(false)

  if (!sessionData) {
    return (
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
        No session selected
      </div>
    )
  }

  const handleCopySessionId = async () => {
    try {
      await navigator.clipboard.writeText(sessionData.session_id)
      setCopied(true)
      setTimeout(() => setCopied(false), 2000)
    } catch {
      console.error('Failed to copy session ID')
    }
  }

  const getAgentDisplay = () => {
    if (sessionData.agent_id) return sessionData.agent_id
    if (sessionData.team_id) return `TEAM: ${sessionData.team_id}`
    return '-'
  }

  const agentLabel = sessionData.team_id ? 'TEAM' : 'AGENT'

  const rows = [
    { label: agentLabel, value: getAgentDisplay(), copyable: false },
    {
      label: 'MODEL',
      value: sessionData.model?.name || sessionData.model?.model || '-',
      copyable: false
    },
    {
      label: 'MODEL ID',
      value: sessionData.model_id || sessionData.model?.model || '-',
      copyable: false
    },
    {
      label: 'MODEL PROVIDER',
      value:
        sessionData.model_provider || sessionData.model?.provider || '-',
      copyable: false
    },
    { label: 'SESSION ID', value: sessionData.session_id, copyable: true },
    {
      label: 'CREATED AT',
      value: formatDate(sessionData.created_at),
      copyable: false
    },
    {
      label: 'LAST UPDATED',
      value: formatDate(
        (sessionData.updated_at || sessionData.created_at) as
          | number
          | string
          | undefined
      ),
      copyable: false
    }
  ]

  return (
    <div style={{ padding: '1rem' }}>
      <StructuredListWrapper isCondensed>
        <StructuredListBody>
          {rows.map((row) => (
            <StructuredListRow key={row.label}>
              <StructuredListCell
                noWrap
                style={{
                  fontSize: '0.75rem',
                  fontWeight: 500,
                  color: 'var(--cds-text-secondary)',
                  textTransform: 'uppercase',
                  letterSpacing: '0.05em',
                  width: '140px'
                }}
              >
                {row.label}
              </StructuredListCell>
              <StructuredListCell>
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: '0.5rem'
                  }}
                >
                  <span
                    style={{
                      fontSize: '0.875rem',
                      wordBreak: 'break-all'
                    }}
                  >
                    {row.value}
                  </span>
                  {row.copyable && (
                    <Button
                      hasIconOnly
                      renderIcon={Copy}
                      iconDescription={copied ? 'Copied!' : 'Copy Session ID'}
                      kind="ghost"
                      size="sm"
                      onClick={handleCopySessionId}
                    />
                  )}
                </div>
              </StructuredListCell>
            </StructuredListRow>
          ))}
        </StructuredListBody>
      </StructuredListWrapper>
    </div>
  )
}
