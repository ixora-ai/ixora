import {
  Security,
  Activity,
  DataBase,
  ChartLineData,
  TaskSettings,
  SettingsAdjust,
  Sql,
  TextLinkAnalysis,
  Book,
  GroupPresentation,
  Bot,
} from '@carbon/icons-react'
import type { CarbonIconType } from '@carbon/icons-react'

/** Map keywords in agent/team names to Carbon icons */
const ICON_MAP: Record<string, CarbonIconType> = {
  'security': Security,
  'health': Activity,
  'database': DataBase,
  'explorer': DataBase,
  'performance': ChartLineData,
  'work management': TaskSettings,
  'configuration': SettingsAdjust,
  'sql service': Sql,
  'text-to-sql': TextLinkAnalysis,
  'knowledge': Book,
  'team': GroupPresentation,
}

/** Returns the appropriate Carbon icon for an agent or team by name */
export function getEntityIcon(name: string, entityType: 'agent' | 'team'): CarbonIconType {
  if (entityType === 'team') return GroupPresentation
  const lower = name.toLowerCase()
  for (const [key, icon] of Object.entries(ICON_MAP)) {
    if (lower.includes(key)) return icon
  }
  return Bot
}
