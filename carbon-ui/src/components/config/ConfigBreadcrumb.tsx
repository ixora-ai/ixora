'use client'

import { useRouter } from 'next/navigation'
import { Breadcrumb, BreadcrumbItem } from '@carbon/react'
import { useStore } from '@/store'

export function ConfigBreadcrumb() {
  const router = useRouter()
  const { configEntityId, configEntityType, agents, teams } = useStore()

  const entities = configEntityType === 'team' ? teams : agents
  const currentEntity = entities.find((e) => e.id === configEntityId)
  const entityName = currentEntity?.name || configEntityId || 'Unknown'
  const sectionLabel = configEntityType === 'team' ? 'Teams' : 'Agents'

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
