import { Suspense } from 'react'
import { notFound } from 'next/navigation'
import { STUDIO_PAGE_ENABLED } from '@/lib/features'
import StudioPageClient from './StudioPageClient'

export const dynamic = 'force-dynamic'

export default function Page() {
  if (!STUDIO_PAGE_ENABLED) {
    notFound()
  }
  return (
    <Suspense>
      <StudioPageClient />
    </Suspense>
  )
}
