'use client'

import { AccordionItem } from '@carbon/react'

/** Props for ConfigSection */
interface ConfigSectionProps {
  /** Section heading text */
  title: string
  /** Optional badge value (string or number) shown as a cool-gray tag */
  badge?: string | number
  /** Whether the accordion starts open (default: `false`) */
  defaultOpen?: boolean
  /** Config rows to render inside the accordion body */
  children: React.ReactNode
}

/**
 * ConfigSection
 *
 * Carbon `AccordionItem` wrapper used on the Config page to group related
 * configuration fields. Supports an optional count/value badge rendered
 * inline with the section title.
 *
 * Wraps children in the `AccordionItem` body — typically `ConfigRow` items.
 */
export function ConfigSection({
  title,
  badge,
  defaultOpen = false,
  children
}: ConfigSectionProps) {
  // The title renders inside the accordion's heading <button>. Carbon's
  // <Tag> wraps its label in a DefinitionTooltip <button>, which would nest a
  // button inside a button (invalid HTML, hydration error), so the badge is a
  // plain span styled with the same tag classes.
  const titleNode = (
    <span style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
      {title}
      {badge !== undefined && (
        <span className="cds--tag cds--tag--sm cds--layout--size-sm cds--tag--cool-gray">
          <span className="cds--tag__label">{badge}</span>
        </span>
      )}
    </span>
  )

  return (
    <AccordionItem title={titleNode} open={defaultOpen}>
      {children}
    </AccordionItem>
  )
}

/** Props for ConfigRow */
interface ConfigRowProps {
  /** Uppercase label for the config field */
  label: string
  /** Display value string */
  value: string
}

/**
 * ConfigRow
 *
 * A single label-value row in a `ConfigSection`. Renders two columns:
 * - Left: uppercase label in `cds--text-secondary` colour
 * - Right: right-aligned value with word-break for long strings
 *
 * Separated from the next row by a `cds-border-subtle` bottom border.
 */
export function ConfigRow({ label, value }: ConfigRowProps) {
  return (
    <div
      style={{
        display: 'flex',
        justifyContent: 'space-between',
        alignItems: 'flex-start',
        gap: '1rem',
        paddingTop: '0.375rem',
        paddingBottom: '0.375rem',
        borderBottom: '1px solid var(--cds-border-subtle)'
      }}
    >
      <span
        className="cds--label-01"
        style={{
          flexShrink: 0,
          textTransform: 'uppercase',
          color: 'var(--cds-text-secondary)'
        }}
      >
        {label}
      </span>
      <span
        className="cds--body-short-01"
        style={{ textAlign: 'right', wordBreak: 'break-all' }}
      >
        {value}
      </span>
    </div>
  )
}
