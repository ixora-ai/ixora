import { Cognitive } from '@carbon/icons-react'
import { notFound } from 'next/navigation'
import { MEMORY_PAGE_ENABLED } from '@/lib/features'

export const dynamic = 'force-dynamic'

export default function MemoryPage() {
  if (!MEMORY_PAGE_ENABLED) {
    notFound()
  }
  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        height: '100%',
        padding: '2rem'
      }}
    >
      <div
        style={{
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          gap: '1.5rem',
          padding: '2rem',
          textAlign: 'center',
          maxWidth: '400px',
          width: '100%'
        }}
      >
        <Cognitive size={120} style={{ color: 'var(--cds-icon-secondary)' }} />
        <h2 className="cds--heading-03" style={{ margin: 0, fontSize: '3.5rem', fontWeight: 600 }}>
          Memory
        </h2>
        <p className="cds--body-long-01" style={{ color: 'var(--cds-text-secondary)', margin: 0, fontSize: '2.0rem' }}>
          Coming soon
        </p>
      </div>
    </div>
  )
}
