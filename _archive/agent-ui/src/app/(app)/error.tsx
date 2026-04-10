'use client'

import { useEffect } from 'react'

export default function AppError({
  error,
  reset
}: {
  error: Error & { digest?: string }
  reset: () => void
}) {
  useEffect(() => {
    console.error('App error boundary caught:', error)
  }, [error])

  return (
    <div className="flex h-full flex-col items-center justify-center gap-4 p-8">
      <div className="text-center">
        <h2 className="text-lg font-semibold text-primary">
          Something went wrong
        </h2>
        <p className="mt-1 text-sm text-muted-foreground">
          {error.message || 'An unexpected error occurred.'}
        </p>
        {error.digest && (
          <p className="mt-1 font-dmmono text-xs text-muted-foreground">
            Error ID: {error.digest}
          </p>
        )}
      </div>
      <button
        onClick={reset}
        className="rounded-lg border border-border bg-background px-4 py-2 text-sm font-medium text-primary transition-colors hover:bg-accent"
      >
        Try again
      </button>
    </div>
  )
}
