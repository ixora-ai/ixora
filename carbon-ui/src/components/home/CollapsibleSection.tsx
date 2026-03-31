'use client'

import { Accordion, AccordionItem, Tag } from '@carbon/react'

/** Props for CollapsibleSection */
interface CollapsibleSectionProps {
  /** Section heading text */
  title: string
  /** Optional numeric badge rendered next to the title using a `Tag` */
  count?: number
  /** Content to render inside the accordion body */
  children: React.ReactNode
  /** Whether the section starts open (default: `true`) */
  defaultOpen?: boolean
}

/**
 * CollapsibleSection
 *
 * Carbon `Accordion` wrapper that renders a single collapsible section on the
 * Home page. Displays the section `title` alongside an optional `count` badge
 * (rendered as a `Tag type="cool-gray"`).
 *
 * Used to group Agents and Teams into separate expandable sections.
 */
export function CollapsibleSection({
  title,
  count,
  children,
  defaultOpen = true
}: CollapsibleSectionProps) {
  const titleNode = (
    <span style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
      {title}
      {count !== undefined && (
        <Tag type="cool-gray" size="sm">
          {count}
        </Tag>
      )}
    </span>
  )

  return (
    <Accordion>
      <AccordionItem title={titleNode} open={defaultOpen}>
        {children}
      </AccordionItem>
    </Accordion>
  )
}
