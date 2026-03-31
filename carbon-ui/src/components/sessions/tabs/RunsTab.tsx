'use client'

import React from 'react'
import { Accordion, SkeletonText } from '@carbon/react'
import { RunItem } from './RunItem'
import type { SessionDetail } from '@/types/os'

interface RunsTabProps {
  sessionData: SessionDetail | null
  loading: boolean
}

export function RunsTab({ sessionData, loading }: RunsTabProps) {
  if (loading) {
    return (
      <div style={{ padding: '1rem' }}>
        <SkeletonText paragraph lineCount={6} />
      </div>
    )
  }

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

  const runs = sessionData.runs || []

  if (runs.length === 0) {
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
        No runs in this session
      </div>
    )
  }

  return (
    <div>
      <div
        style={{
          padding: '0.75rem 1rem',
          borderBottom: '1px solid var(--cds-border-subtle-01)',
          fontSize: '0.875rem',
          color: 'var(--cds-text-secondary)',
          fontWeight: 500
        }}
      >
        {runs.length} Run{runs.length !== 1 ? 's' : ''}
      </div>
      <Accordion>
        {runs.map((run, index) => (
          <RunItem key={run.run_id} run={run} index={index} />
        ))}
      </Accordion>
    </div>
  )
}
