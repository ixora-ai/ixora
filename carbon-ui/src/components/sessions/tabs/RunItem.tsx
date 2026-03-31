'use client'

import React from 'react'
import { AccordionItem } from '@carbon/react'
import MarkdownRenderer from '@/components/chat/MarkdownRenderer'
import type { RunDetail } from '@/types/os'

interface RunItemProps {
  run: RunDetail
  index: number
}

function formatDate(timestamp: number) {
  const date = new Date(timestamp < 1e12 ? timestamp * 1000 : timestamp)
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

function getPreview(input: unknown): string {
  const str = typeof input === 'string' ? input : JSON.stringify(input ?? '')
  return str.length > 80 ? str.slice(0, 80) + '…' : str
}

function getContentString(content: string | object | undefined): string {
  if (!content) return ''
  if (typeof content === 'string') return content
  return JSON.stringify(content, null, 2)
}

export function RunItem({ run, index }: RunItemProps) {
  const preview = getPreview(run.run_input)
  const timestamp = formatDate(run.created_at)
  const contentStr = getContentString(run.content)

  const title = (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
      <span style={{ fontWeight: 500, fontSize: '0.875rem' }}>
        Run {index + 1}
      </span>
      <span
        style={{
          fontSize: '0.75rem',
          color: 'var(--cds-text-secondary)',
          fontWeight: 400
        }}
      >
        {timestamp}
      </span>
      <span
        style={{
          fontSize: '0.75rem',
          color: 'var(--cds-text-secondary)',
          fontWeight: 400,
          overflow: 'hidden',
          textOverflow: 'ellipsis',
          whiteSpace: 'nowrap',
          maxWidth: '320px'
        }}
      >
        {preview}
      </span>
    </div>
  )

  return (
    <AccordionItem title={title}>
      <div style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
        {/* Input */}
        {run.run_input && (
          <div>
            <p
              style={{
                fontSize: '0.75rem',
                fontWeight: 600,
                color: 'var(--cds-text-secondary)',
                textTransform: 'uppercase',
                letterSpacing: '0.05em',
                marginBottom: '0.5rem',
                margin: '0 0 0.5rem 0'
              }}
            >
              Input
            </p>
            <div
              style={{
                padding: '0.75rem',
                background: 'var(--cds-layer-02)',
                borderRadius: '4px',
                fontSize: '0.875rem'
              }}
            >
              {typeof run.run_input === 'string'
                ? run.run_input
                : JSON.stringify(run.run_input, null, 2)}
            </div>
          </div>
        )}

        {/* Response */}
        {contentStr && (
          <div>
            <p
              style={{
                fontSize: '0.75rem',
                fontWeight: 600,
                color: 'var(--cds-text-secondary)',
                textTransform: 'uppercase',
                letterSpacing: '0.05em',
                margin: '0 0 0.5rem 0'
              }}
            >
              Response
            </p>
            <MarkdownRenderer>{contentStr}</MarkdownRenderer>
          </div>
        )}

        {/* Tool Calls */}
        {run.tools && run.tools.length > 0 && (
          <div>
            <p
              style={{
                fontSize: '0.75rem',
                fontWeight: 600,
                color: 'var(--cds-text-secondary)',
                textTransform: 'uppercase',
                letterSpacing: '0.05em',
                margin: '0 0 0.5rem 0'
              }}
            >
              Tool Calls ({run.tools.length})
            </p>
            <div
              style={{
                display: 'flex',
                flexDirection: 'column',
                gap: '0.5rem'
              }}
            >
              {run.tools.map((tc, i) => (
                <div
                  key={i}
                  style={{
                    padding: '0.5rem 0.75rem',
                    background: 'var(--cds-layer-02)',
                    borderRadius: '4px',
                    fontSize: '0.8125rem',
                    fontFamily: 'monospace'
                  }}
                >
                  <span style={{ fontWeight: 600 }}>
                    {tc.tool_name || 'tool'}
                  </span>
                  {tc.tool_args && (
                    <pre
                      style={{
                        margin: '0.25rem 0 0',
                        whiteSpace: 'pre-wrap',
                        fontSize: '0.75rem',
                        color: 'var(--cds-text-secondary)'
                      }}
                    >
                      {JSON.stringify(tc.tool_args, null, 2)}
                    </pre>
                  )}
                  {tc.result && (
                    <div
                      style={{
                        marginTop: '0.25rem',
                        fontSize: '0.75rem',
                        color: 'var(--cds-text-secondary)'
                      }}
                    >
                      <strong>Result:</strong> {tc.result}
                    </div>
                  )}
                </div>
              ))}
            </div>
          </div>
        )}

        {/* Reasoning Steps */}
        {run.extra_data?.reasoning_steps &&
          run.extra_data.reasoning_steps.length > 0 && (
            <div>
              <p
                style={{
                  fontSize: '0.75rem',
                  fontWeight: 600,
                  color: 'var(--cds-text-secondary)',
                  textTransform: 'uppercase',
                  letterSpacing: '0.05em',
                  margin: '0 0 0.5rem 0'
                }}
              >
                Reasoning ({run.extra_data.reasoning_steps.length} steps)
              </p>
              <div
                style={{
                  padding: '0.75rem',
                  background: 'var(--cds-layer-02)',
                  borderRadius: '4px',
                  fontSize: '0.8125rem',
                  color: 'var(--cds-text-secondary)'
                }}
              >
                {run.extra_data.reasoning_steps.map((step, i) => (
                  <div key={i} style={{ marginBottom: '0.5rem' }}>
                    <strong>Step {i + 1}:</strong>{' '}
                    {typeof step === 'string' ? step : JSON.stringify(step)}
                  </div>
                ))}
              </div>
            </div>
          )}

        {/* Metrics */}
        {run.metrics && (
          <div>
            <p
              style={{
                fontSize: '0.75rem',
                fontWeight: 600,
                color: 'var(--cds-text-secondary)',
                textTransform: 'uppercase',
                letterSpacing: '0.05em',
                margin: '0 0 0.5rem 0'
              }}
            >
              Metrics
            </p>
            <div
              style={{
                display: 'flex',
                gap: '1rem',
                flexWrap: 'wrap',
                fontSize: '0.8125rem'
              }}
            >
              {run.metrics.input_tokens !== undefined && (
                <span>
                  <strong>Input:</strong>{' '}
                  {new Intl.NumberFormat().format(run.metrics.input_tokens)}{' '}
                  tokens
                </span>
              )}
              {run.metrics.output_tokens !== undefined && (
                <span>
                  <strong>Output:</strong>{' '}
                  {new Intl.NumberFormat().format(run.metrics.output_tokens)}{' '}
                  tokens
                </span>
              )}
              {run.metrics.total_tokens !== undefined && (
                <span>
                  <strong>Total:</strong>{' '}
                  {new Intl.NumberFormat().format(run.metrics.total_tokens)}{' '}
                  tokens
                </span>
              )}
            </div>
          </div>
        )}
      </div>
    </AccordionItem>
  )
}
