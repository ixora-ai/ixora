'use client'

import { type FC } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import CodeBlock from './CodeBlock'
import { rehypePlugins } from './markdownPlugins'

/**
 * Preprocesses markdown to prevent a set of common false-positive formatting
 * issues that appear in AI-generated text.
 *
 * Edge cases handled (in order of processing):
 *
 * 1. Fenced code blocks — all other transforms are skipped for lines inside
 *    backtick/tilde fence blocks so code content is never mangled.
 *
 * 2. Setext headings — "text" followed by "---" or "===" on the next line
 *    creates an accidental H2/H1. The preceding line is promoted to an ATX
 *    heading and the underline row is dropped. When the preceding line is blank
 *    the pattern is a thematic break (HR) and is left untouched.
 *
 * 3. Decimal numbers — the old regex matched "3.14 is pi" as list marker "3".
 *    The delimiter is now required to be followed by whitespace or end-of-line
 *    so decimals are never misidentified.
 *
 * 4. Parenthesis-style list markers — CommonMark also accepts "1) item" as an
 *    ordered-list marker. Isolated paren markers are escaped identically to
 *    period markers.
 *
 * 5. Isolated ordered-list markers — a numbered marker is only kept as a real
 *    list when it has a sequential neighbour (±1 in number, same delimiter
 *    style) within a 30-line window. Isolated markers such as "4." or
 *    "4. Some text" have their delimiter escaped so remark never creates a list.
 */
function preprocessMarkdown(content: string): string {
  const lines = content.split('\n')
  const FENCE_RE = /^(`{3,}|~{3,})/

  // ── 1. Mark fenced-code lines ──────────────────────────────────────────────
  const inCode = new Set<number>()
  let fenceOpen = false
  for (let i = 0; i < lines.length; i++) {
    if (FENCE_RE.test(lines[i].trim())) fenceOpen = !fenceOpen
    if (fenceOpen) inCode.add(i)
  }

  // ── 2. Setext heading underlines ───────────────────────────────────────────
  // `text\n---` / `text\n===` create accidental H2/H1 headings.
  // Promote the preceding line to an ATX heading and drop the underline row.
  // When the preceding line is blank, `---`/`===` is a thematic break — leave it.
  const skipLines = new Set<number>()
  const lineOverrides = new Map<number, string>()

  for (let i = 1; i < lines.length; i++) {
    if (inCode.has(i)) continue
    const isH2under = /^-{3,}\s*$/.test(lines[i])
    const isH1under = /^={3,}\s*$/.test(lines[i])
    if (!isH1under && !isH2under) continue
    const prevTrimmed = lines[i - 1].trim()
    if (prevTrimmed.length === 0) continue // blank prev → thematic break, keep
    lineOverrides.set(i - 1, (isH1under ? '# ' : '## ') + prevTrimmed)
    skipLines.add(i) // drop the underline row from output
  }

  // ── 3 & 4. Ordered-list marker detection (`N.` and `N)`) ──────────────────
  // The delimiter must be followed by whitespace or end-of-line so decimals
  // like `3.14` are never mistaken for list markers.
  const markerMap = new Map<number, { num: number; style: '.' | ')' }>()
  for (let i = 0; i < lines.length; i++) {
    if (inCode.has(i) || skipLines.has(i)) continue
    const line = lineOverrides.get(i) ?? lines[i]
    const dotM = line.match(/^\s*(\d+)\.(?:\s|$)/)
    if (dotM) { markerMap.set(i, { num: parseInt(dotM[1], 10), style: '.' }); continue }
    const parenM = line.match(/^\s*(\d+)\)(?:\s|$)/)
    if (parenM) markerMap.set(i, { num: parseInt(parenM[1], 10), style: ')' })
  }

  // ── 5. Isolate real lists ──────────────────────────────────────────────────
  // A marker is part of a real list only when it has a sequential neighbour
  // (±1 in number, same delimiter style) within a 30-line window.
  const realListLines = new Set<number>()
  markerMap.forEach(({ num, style }, i) => {
    for (let j = Math.max(0, i - 30); j <= Math.min(lines.length - 1, i + 30); j++) {
      if (j === i) continue
      const other = markerMap.get(j)
      if (other?.style === style && Math.abs(other.num - num) === 1) {
        realListLines.add(i)
        realListLines.add(j)
      }
    }
  })

  // ── Assemble output ────────────────────────────────────────────────────────
  const output: string[] = []
  for (let i = 0; i < lines.length; i++) {
    if (skipLines.has(i)) continue
    let line = lineOverrides.get(i) ?? lines[i]
    if (markerMap.has(i) && !realListLines.has(i)) {
      const { style } = markerMap.get(i)!
      line = style === '.'
        ? line.replace(/^(\s*)(\d+)\./, '$1$2\\.')
        : line.replace(/^(\s*)(\d+)\)/, '$1$2\\)')
    }
    output.push(line)
  }
  return output.join('\n')
}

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
 * - images rendered as links, so agent output loads no remote resource
 *   on its own (`markdownPlugins.ts`)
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
  // Preprocess markdown to fix false list detection
  const processedContent = preprocessMarkdown(children)
  
  if (inline) {
    return (
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        rehypePlugins={rehypePlugins}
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
        {processedContent}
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
        rehypePlugins={rehypePlugins}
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
                <CodeBlock className={className}>
                  {String(children)}
                </CodeBlock>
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
          pre: ({ children }) => {
            // Check if the pre contains a code block with language class
            // If so, let the code component handle it
            return <>{children}</>
          },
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
        {processedContent}
      </ReactMarkdown>
    </div>
  )
}

export default MarkdownRenderer
