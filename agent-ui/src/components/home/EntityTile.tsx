'use client'

import { useRouter } from 'next/navigation'
import { useStore } from '@/store'
import { AgentDetails, TeamDetails } from '@/types/os'
import { Button } from '@/components/ui/button'
import Icon from '@/components/ui/icon'
import { getProviderIcon } from '@/lib/modelProvider'

interface EntityTileProps {
  entity: AgentDetails | TeamDetails
  entityType: 'agent' | 'team'
}

export function EntityTile({ entity, entityType }: EntityTileProps) {
  const router = useRouter()
  const {
    setMode,
    setConfigEntityId,
    setConfigEntityType,
    setSelectedModel,
    setMessages
  } = useStore()

  const providerIcon = entity.model ? getProviderIcon(entity.model.model) : null

  const handleChat = () => {
    setMode(entityType === 'team' ? 'team' : 'agent')
    setSelectedModel(entity.model?.model || '')
    setMessages([])
    const param = entityType === 'team' ? 'team' : 'agent'
    router.push(`/chat?${param}=${encodeURIComponent(entity.id)}`)
  }

  const handleConfig = () => {
    setConfigEntityId(entity.id)
    setConfigEntityType(entityType)
    router.push('/config')
  }

  return (
    <div className="flex items-center justify-between rounded-lg border border-border bg-primaryAccent p-4">
      <div className="flex items-center gap-3 overflow-hidden">
        <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md border border-border bg-background">
          <Icon type="agno" size="xs" />
        </div>
        <div className="overflow-hidden">
          <p className="truncate text-sm font-medium text-primary">
            {entity.name || entity.id}
          </p>
          {entity.model && (
            <div className="flex items-center gap-1.5 text-xs text-muted">
              {providerIcon && <Icon type={providerIcon} size="xxs" />}
              <span className="truncate">
                {entity.model.model || entity.model.provider}
              </span>
            </div>
          )}
        </div>
      </div>
      <div className="flex shrink-0 items-center gap-2">
        <Button
          variant="outline"
          size="sm"
          onClick={handleChat}
          className="h-7 text-xs font-medium uppercase"
        >
          Chat
        </Button>
        <Button
          variant="outline"
          size="sm"
          onClick={handleConfig}
          className="h-7 text-xs font-medium uppercase"
        >
          Config
        </Button>
      </div>
    </div>
  )
}
