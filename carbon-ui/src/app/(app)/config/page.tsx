import { Suspense } from 'react'
import ConfigPageClient from './ConfigPageClient'

export const dynamic = 'force-dynamic'

export default function Page() {
  return (
    <Suspense>
      <ConfigPageClient />
    </Suspense>
  )
}
