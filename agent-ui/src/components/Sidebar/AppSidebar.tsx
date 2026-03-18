'use client'
import { useState, useEffect } from 'react'
import { usePathname } from 'next/navigation'
import { useTheme } from 'next-themes'
import { motion } from 'framer-motion'
import {
  Home,
  MessageSquare,
  BookOpen,
  Brain,
  History,
  Activity,
  BarChart3,
  Workflow,
  PanelLeftClose,
  PanelLeftOpen,
  Sun,
  Moon
} from 'lucide-react'
import Icon from '@/components/ui/icon'
import { SidebarNavItem } from './SidebarNavItem'
import { Button } from '@/components/ui/button'

const SidebarHeader = ({ isCollapsed }: { isCollapsed: boolean }) => (
  <div className="flex items-center gap-2">
    <Icon type="agno" size="xs" />
    {!isCollapsed && (
      <span className="text-xs font-medium uppercase text-primary">iXora</span>
    )}
  </div>
)

export default function AppSidebar() {
  const pathname = usePathname()
  const [isCollapsed, setIsCollapsed] = useState(false)
  const { resolvedTheme, setTheme } = useTheme()
  const [mounted, setMounted] = useState(false)

  useEffect(() => setMounted(true), [])

  const navItems = [
    { icon: Home, label: 'Home', href: '/' },
    { icon: MessageSquare, label: 'Chat', href: '/chat' },
    { icon: Workflow, label: 'Studio', href: '/studio' },
    { icon: BookOpen, label: 'Knowledge', href: '/knowledge' },
    { icon: Brain, label: 'Memory', href: '/memory' },
    { icon: History, label: 'Sessions', href: '/sessions' },
    { icon: Activity, label: 'Traces', href: '/traces' },
    { icon: BarChart3, label: 'Metrics', href: '/metrics' }
  ]

  const isActive = (href: string) => {
    if (href === '/') return pathname === '/'
    return pathname === href || pathname.startsWith(href + '/')
  }

  const toggleTheme = () => {
    setTheme(resolvedTheme === 'dark' ? 'light' : 'dark')
  }

  return (
    <motion.aside
      className="relative flex h-screen shrink-0 flex-col justify-between overflow-hidden bg-background px-2 py-3 font-dmmono"
      initial={{ width: '16rem' }}
      animate={{ width: isCollapsed ? '4rem' : '16rem' }}
      transition={{ type: 'spring', stiffness: 300, damping: 30 }}
    >
      <div className="flex flex-col gap-5">
        <div className="flex items-center justify-between">
          <SidebarHeader isCollapsed={isCollapsed} />
          <Button
            variant="ghost"
            size="icon"
            onClick={() => setIsCollapsed(!isCollapsed)}
            className="size-6 shrink-0 hover:bg-accent"
            aria-label={isCollapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          >
            {isCollapsed ? (
              <PanelLeftOpen className="size-4" />
            ) : (
              <PanelLeftClose className="size-4" />
            )}
          </Button>
        </div>

        {/* Navigation Items */}
        <nav className="flex flex-col gap-1 overflow-y-auto">
          {navItems.map((item) => (
            <SidebarNavItem
              key={item.href}
              icon={item.icon}
              label={item.label}
              href={item.href}
              isActive={isActive(item.href)}
              isCollapsed={isCollapsed}
            />
          ))}
        </nav>
      </div>

      {/* Theme Toggle */}
      <div className="px-1 pb-1">
        <Button
          variant="ghost"
          size="icon"
          onClick={toggleTheme}
          className="size-9 w-full justify-start gap-2 px-3 text-muted-foreground hover:bg-accent hover:text-foreground"
          title={isCollapsed ? 'Toggle theme' : undefined}
        >
          {mounted && resolvedTheme === 'dark' ? (
            <Sun className="size-4 shrink-0" />
          ) : mounted ? (
            <Moon className="size-4 shrink-0" />
          ) : (
            <div className="size-4 shrink-0" />
          )}
          {!isCollapsed && mounted && (
            <span className="text-xs font-medium uppercase">
              {resolvedTheme === 'dark' ? 'Light' : 'Dark'}
            </span>
          )}
        </Button>
      </div>
    </motion.aside>
  )
}
