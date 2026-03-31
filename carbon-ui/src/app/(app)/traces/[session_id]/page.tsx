import { redirect } from 'next/navigation'

export const dynamic = 'force-dynamic'

// Deep-link stub: trace detail is managed by store state, not URL routing.
// Redirect back to the traces list page.
export default function Page() {
  redirect('/traces')
}
