'use client'

import { type FC } from 'react'
import ReactMarkdown from 'react-markdown'
import rehypeRaw from 'rehype-raw'
import rehypeSanitize from 'rehype-sanitize'
import remarkGfm from 'remark-gfm'

/** Props for MarkdownRenderer */
interface MarkdownRendererProps {
  /** Markdown string to render */
  children: string
  /**
   * When `true`, renders inline — wraps `<p>` in `<span>` so the output can
   * sit inside a block-level ancestor without causing DOM nesting violations.
   * Default: `false` (block rendering with full typographic styles).
   */
  inline?: boolean
}

/**
 * MarkdownRenderer
 *
 * Renders a markdown string using `react-markdown` with:
 * - `remark-gfm` — GitHub Flavored Markdown (tables, strikethrough, task lists)
 * - `rehype-raw` — allows raw HTML pass-through
 * - `rehype-sanitize` — strips dangerous HTML to prevent XSS
 *
 * All element overrides use **Carbon CSS design tokens** (`--cds-*`) for colours
 * and backgrounds so the output automatically adapts to the active light/dark theme.
 *
 * **Inline mode** (`inline={true}`) renders text content only, without block
 * structure — useful for rendering markdown inside table cells or labels.
 *
 * **Block mode** (default) renders the full set of headings, paragraphs, lists,
 * code blocks, blockquotes, links, and tables.
 */
const MarkdownRenderer: FC<MarkdownRendererProps> = ({
  children,
  inline = false
}) => {
  if (inline) {
    return (
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        rehypePlugins={[rehypeRaw, rehypeSanitize]}
        components={{
          p: ({ children }) => <span>{children}</span>,
          code: ({ children }) => (
            <code
              style={{
                fontFamily: 'monospace',
                background: 'var(--cds-layer-02, #e0e0e0)',
                padding: '0 4px',
                borderRadius: '2px',
                fontSize: '0.875em'
              }}
            >
              {children}
            </code>
          )
        }}
      >
        {children}
      </ReactMarkdown>
    )
  }

  return (
    <div
      style={{
        display: 'flex',
        flexDirection: 'column',
        gap: '1rem',
        width: '100%',
        lineHeight: '1.6'
      }}
    >
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        rehypePlugins={[rehypeRaw, rehypeSanitize]}
        components={{
          h1: ({ children }) => (
            <h1
              style={{
                fontSize: '1.5rem',
                fontWeight: 600,
                marginBottom: '0.5rem'
              }}
            >
              {children}
            </h1>
          ),
          h2: ({ children }) => (
            <h2
              style={{
                fontSize: '1.25rem',
                fontWeight: 600,
                marginBottom: '0.5rem'
              }}
            >
              {children}
            </h2>
          ),
          h3: ({ children }) => (
            <h3
              style={{
                fontSize: '1.125rem',
                fontWeight: 600,
                marginBottom: '0.5rem'
              }}
            >
              {children}
            </h3>
          ),
          p: ({ children }) => (
            <p style={{ marginBottom: '0.5rem' }}>{children}</p>
          ),
          ul: ({ children }) => (
            <ul
              style={{
                paddingLeft: '1.5rem',
                marginBottom: '0.5rem',
                listStyleType: 'disc'
              }}
            >
              {children}
            </ul>
          ),
          ol: ({ children }) => (
            <ol
              style={{
                paddingLeft: '1.5rem',
                marginBottom: '0.5rem',
                listStyleType: 'decimal'
              }}
            >
              {children}
            </ol>
          ),
          li: ({ children }) => (
            <li style={{ marginBottom: '0.25rem' }}>{children}</li>
          ),
          code: ({ className, children }) => {
            const isBlock = className?.startsWith('language-')
            if (isBlock) {
              return (
                <pre
                  style={{
                    background: 'var(--cds-layer-02, #e0e0e0)',
                    padding: '1rem',
                    borderRadius: '4px',
                    overflow: 'auto',
                    fontSize: '0.875rem',
                    fontFamily: 'monospace',
                    marginBottom: '0.5rem'
                  }}
                >
                  <code>{children}</code>
                </pre>
              )
            }
            return (
              <code
                style={{
                  fontFamily: 'monospace',
                  background: 'var(--cds-layer-02, #e0e0e0)',
                  padding: '0 4px',
                  borderRadius: '2px',
                  fontSize: '0.875em'
                }}
              >
                {children}
              </code>
            )
          },
          pre: ({ children }) => (
            <pre
              style={{
                background: 'var(--cds-layer-02, #e0e0e0)',
                padding: '1rem',
                borderRadius: '4px',
                overflow: 'auto',
                fontSize: '0.875rem',
                fontFamily: 'monospace',
                marginBottom: '0.5rem'
              }}
            >
              {children}
            </pre>
          ),
          blockquote: ({ children }) => (
            <blockquote
              style={{
                borderLeft: '4px solid var(--cds-border-strong-01, #8d8d8d)',
                paddingLeft: '1rem',
                marginLeft: 0,
                color: 'var(--cds-text-secondary, #525252)',
                fontStyle: 'italic'
              }}
            >
              {children}
            </blockquote>
          ),
          a: ({ href, children }) => (
            <a
              href={href}
              target="_blank"
              rel="noopener noreferrer"
              style={{
                color: 'var(--cds-link-primary, #0f62fe)',
                textDecoration: 'underline'
              }}
            >
              {children}
            </a>
          ),
          table: ({ children }) => (
            <div style={{ overflowX: 'auto', marginBottom: '0.5rem' }}>
              <table
                style={{
                  borderCollapse: 'collapse',
                  width: '100%',
                  fontSize: '0.875rem'
                }}
              >
                {children}
              </table>
            </div>
          ),
          th: ({ children }) => (
            <th
              style={{
                border: '1px solid var(--cds-border-subtle-01, #e0e0e0)',
                padding: '0.5rem',
                background: 'var(--cds-layer-02, #e0e0e0)',
                textAlign: 'left',
                fontWeight: 600
              }}
            >
              {children}
            </th>
          ),
          td: ({ children }) => (
            <td
              style={{
                border: '1px solid var(--cds-border-subtle-01, #e0e0e0)',
                padding: '0.5rem'
              }}
            >
              {children}
            </td>
          )
        }}
      >
        {children}
      </ReactMarkdown>
    </div>
  )
}

export default MarkdownRenderer
