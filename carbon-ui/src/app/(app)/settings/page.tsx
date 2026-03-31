import { Settings } from '@carbon/icons-react'
import { Tile } from '@carbon/react'

export const dynamic = 'force-dynamic'

export default function SettingsPage() {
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
      <Tile
        style={{
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          gap: '1rem',
          padding: '3rem',
          textAlign: 'center',
          maxWidth: '400px',
          width: '100%'
        }}
      >
        <Settings size={48} style={{ color: 'var(--cds-icon-secondary)' }} />
        <h2 className="cds--heading-04" style={{ margin: 0 }}>
          Settings
        </h2>
        <p className="cds--body-short-01" style={{ color: 'var(--cds-text-secondary)', margin: 0 }}>
          Coming soon
        </p>
      </Tile>
    </div>
  )
}
