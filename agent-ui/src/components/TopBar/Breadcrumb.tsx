'use client'
import { usePathname } from 'next/navigation'

export function Breadcrumb() {
  const pathname = usePathname()
  const section = pathname === '/' ? 'Home' : pathname.split('/')[1]
  const capitalize = (str: string) => str.charAt(0).toUpperCase() + str.slice(1)

  return (
    <div className="text-sm text-muted">
      {capitalize(section)}
    </div>
  )
}
