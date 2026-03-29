import { redirect } from 'next/navigation'

// Deep-link stub: trace detail is managed by store state, not URL routing.
// Redirect back to the traces list page.
export default function Page() {
  redirect('/traces')
}
