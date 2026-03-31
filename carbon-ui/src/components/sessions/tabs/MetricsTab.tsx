'use client'

import React from 'react'
import {
  StructuredListWrapper,
  StructuredListBody,
  StructuredListRow,
  StructuredListCell
} from '@carbon/react'
import type { SessionDetail } from '@/types/os'

interface MetricsTabProps {
  sessionData: SessionDetail | null
}

function formatNumber(num?: number) {
  if (num === undefined || num === null) return '0'
  return new Intl.NumberFormat('en-US').format(num)
}

export function MetricsTab({ sessionData }: MetricsTabProps) {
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

  const metrics = sessionData.metrics

  if (
    !metrics ||
    (metrics.input_tokens === 0 &&
      metrics.output_tokens === 0 &&
      metrics.total_tokens === 0)
  ) {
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
        No metrics available
      </div>
    )
  }

  const rows = [
    { label: 'INPUT TOKENS', value: formatNumber(metrics.input_tokens) },
    { label: 'OUTPUT TOKENS', value: formatNumber(metrics.output_tokens) },
    { label: 'TOTAL TOKENS', value: formatNumber(metrics.total_tokens) }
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
                  width: '160px'
                }}
              >
                {row.label}
              </StructuredListCell>
              <StructuredListCell>
                <span
                  style={{
                    fontSize: '0.875rem',
                    fontVariantNumeric: 'tabular-nums'
                  }}
                >
                  {row.value}
                </span>
              </StructuredListCell>
            </StructuredListRow>
          ))}
        </StructuredListBody>
      </StructuredListWrapper>
    </div>
  )
}
