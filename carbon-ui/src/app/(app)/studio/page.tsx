import { Suspense } from 'react'
import StudioPageClient from './StudioPageClient'

export const dynamic = 'force-dynamic'

export default function Page() {
  return (
    <Suspense>
      <StudioPageClient />
    </Suspense>
  )
}
