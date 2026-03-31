'use client'

import { useState } from 'react'
import { Prism as SyntaxHighlighter } from 'react-syntax-highlighter'
import { vscDarkPlus } from 'react-syntax-highlighter/dist/esm/styles/prism'
import { Copy, Checkmark } from '@carbon/icons-react'

interface CodeBlockProps {
  /** The code content to display */
  children: string
  /** Programming language for syntax highlighting */
  language?: string
  /** Optional class name from markdown parser */
  className?: string
}

/**
 * CodeBlock
 *
 * Enhanced code block component with:
 * - Syntax highlighting using react-syntax-highlighter
 * - Copy to clipboard functionality
 * - Copy as Markdown functionality
 * - IDE-like appearance with line numbers
 * - Carbon Design System theming
 */
const CodeBlock = ({ children, language, className }: CodeBlockProps) => {
  const [copied, setCopied] = useState(false)

  // Extract language from className (format: language-xxx)
  const lang = language || className?.replace('language-', '') || 'text'
  
  // Clean up the code content
  const code = String(children).replace(/\n$/, '')

  const handleCopy = async () => {
    try {
      // Copy only the raw code content
      await navigator.clipboard.writeText(code)
      setCopied(true)
      setTimeout(() => setCopied(false), 2000)
    } catch (err) {
      console.error('Failed to copy code:', err)
    }
  }

  return (
    <div
      style={{
        position: 'relative',
        marginBottom: '1rem',
        borderRadius: '8px',
        overflow: 'hidden',
        border: '1px solid var(--cds-border-subtle-01, #e0e0e0)',
        background: 'var(--cds-layer-01, #f4f4f4)'
      }}
    >
      {/* Header with language label and copy buttons */}
      <div
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          padding: '0.5rem 1rem',
          background: 'var(--cds-layer-02, #e0e0e0)',
          borderBottom: '1px solid var(--cds-border-subtle-01, #e0e0e0)',
          fontSize: '0.75rem',
          fontWeight: 500,
          color: 'var(--cds-text-secondary, #525252)'
        }}
      >
        <span style={{ textTransform: 'uppercase', letterSpacing: '0.5px' }}>
          {lang}
        </span>
        <button
          onClick={handleCopy}
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: '0.25rem',
            padding: '0.25rem 0.5rem',
            background: copied
              ? 'var(--cds-support-success, #24a148)'
              : 'var(--cds-layer-01, #f4f4f4)',
            color: copied
              ? '#ffffff'
              : 'var(--cds-text-primary, #161616)',
            border: '1px solid var(--cds-border-subtle-01, #e0e0e0)',
            borderRadius: '4px',
            cursor: 'pointer',
            fontSize: '0.75rem',
            fontWeight: 500,
            transition: 'all 0.15s ease'
          }}
          onMouseEnter={(e) => {
            if (!copied) {
              e.currentTarget.style.background = 'var(--cds-layer-hover-01, #e8e8e8)'
            }
          }}
          onMouseLeave={(e) => {
            if (!copied) {
              e.currentTarget.style.background = 'var(--cds-layer-01, #f4f4f4)'
            }
          }}
          title="Copy code as Markdown"
        >
          {copied ? (
            <>
              <Checkmark size={16} />
              <span>Copied!</span>
            </>
          ) : (
            <>
              <Copy size={16} />
              <span>Copy</span>
            </>
          )}
        </button>
      </div>

      {/* Code content with syntax highlighting */}
      <div
        style={{
          maxHeight: '500px',
          overflow: 'auto'
        }}
      >
        <SyntaxHighlighter
          language={lang}
          style={vscDarkPlus}
          showLineNumbers={true}
          customStyle={{
            margin: 0,
            padding: '1rem',
            background: '#1e1e1e',
            fontSize: '0.875rem',
            lineHeight: '1.5'
          }}
          lineNumberStyle={{
            minWidth: '3em',
            paddingRight: '1em',
            color: '#858585',
            userSelect: 'none'
          }}
          codeTagProps={{
            style: {
              fontFamily: "'IBM Plex Mono', 'Menlo', 'Monaco', 'Courier New', monospace"
            }
          }}
        >
          {code}
        </SyntaxHighlighter>
      </div>
    </div>
  )
}

export default CodeBlock

