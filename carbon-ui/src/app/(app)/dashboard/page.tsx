import { Suspense } from 'react'
import DashboardPageClient from './DashboardPageClient'

export const dynamic = 'force-dynamic'

export default function Page() {
  return (
    <Suspense>
      <DashboardPageClient />
    </Suspense>
  )
}
