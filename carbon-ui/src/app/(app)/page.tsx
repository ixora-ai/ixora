import { Suspense } from 'react'
import HomePageClient from './HomePageClient'

export const dynamic = 'force-dynamic'

export default function Page() {
  return (
    <Suspense>
      <HomePageClient />
    </Suspense>
  )
}
