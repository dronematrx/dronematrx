import { useState, type ReactNode } from 'react'
import { Download, Table2 } from 'lucide-react'
import { VIZ } from '../charts/theme'

interface Props {
  title: string
  definition?: string
  onExport?: () => Promise<unknown>
  table?: ReactNode
  children: ReactNode
  testId?: string
}

/** One chart panel: title, what the number means, chart ⇄ table view, per-chart CSV. */
export function ChartCard({ title, definition, onExport, table, children, testId }: Props) {
  const [asTable, setAsTable] = useState(false)
  const [msg, setMsg] = useState<string | null>(null)
  return (
    <section data-testid={testId} style={{ background: VIZ.surface, color: VIZ.ink, borderRadius: 8, padding: '1rem', display: 'grid', gap: '.5rem', minWidth: 0 }}>
      <header style={{ display: 'flex', gap: '.5rem', alignItems: 'center', flexWrap: 'wrap' }}>
        <h3 style={{ margin: 0, fontSize: '.85rem', letterSpacing: '.06em', textTransform: 'uppercase' }}>{title}</h3>
        <span style={{ marginLeft: 'auto', display: 'flex', gap: 4 }}>
          {table && (
            <button type="button" className="dm-btn" aria-pressed={asTable} onClick={() => setAsTable((v) => !v)} style={{ fontSize: '.72rem' }}>
              <Table2 size={13} /> {asTable ? 'Chart' : 'Table'}
            </button>
          )}
          {onExport && (
            <button
              type="button"
              className="dm-btn"
              style={{ fontSize: '.72rem' }}
              data-testid={testId ? `${testId}-csv` : undefined}
              onClick={() => {
                setMsg(null)
                onExport().then(() => setMsg('CSV downloaded')).catch((e) => setMsg(e instanceof Error ? e.message : 'Export failed'))
              }}
            >
              <Download size={13} /> CSV
            </button>
          )}
        </span>
      </header>
      {definition && <p style={{ margin: 0, fontSize: '.72rem', color: VIZ.ink2 }}>{definition}</p>}
      {asTable && table ? <div style={{ overflowX: 'auto', maxHeight: 360 }}>{table}</div> : children}
      {msg && <p role="status" style={{ margin: 0, fontSize: '.72rem', color: VIZ.ink2 }}>{msg}</p>}
    </section>
  )
}
