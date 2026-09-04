'use client'

import { useRouter } from 'next/navigation'
import { Breadcrumb, BreadcrumbItem } from '@carbon/react'

interface ConfigBreadcrumbProps {
  entityType: 'agent' | 'team'
  entityName: string
}

export function ConfigBreadcrumb({ entityType, entityName }: ConfigBreadcrumbProps) {
  const router = useRouter()
  const sectionLabel = entityType === 'team' ? 'Teams' : 'Agents'

  return (
    <Breadcrumb noTrailingSlash>
      <BreadcrumbItem>
        <a
          href="/"
          onClick={(e) => {
            e.preventDefault()
            router.push('/')
          }}
        >
          Home
        </a>
      </BreadcrumbItem>
      <BreadcrumbItem>
        <a
          href="/"
          onClick={(e) => {
            e.preventDefault()
            router.push('/')
          }}
        >
          {sectionLabel}
        </a>
      </BreadcrumbItem>
      <BreadcrumbItem isCurrentPage>{entityName}</BreadcrumbItem>
    </Breadcrumb>
  )
}
