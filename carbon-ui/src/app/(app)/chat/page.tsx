import { Suspense } from 'react'
import ChatPage from '@/components/chat/ChatPage'

export const dynamic = 'force-dynamic'

export default function Page() {
  return (
    <Suspense>
      <ChatPage />
    </Suspense>
  )
}
