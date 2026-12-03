import { useEffect, useState } from 'react'
import { Play, Code2 } from 'lucide-react'
import { api, type CatalogQuery, type QueryResult } from '../lib/api'

export default function EvidencePanel({ sid, runKey }: { sid: string; runKey: string | null }) {
  const [catalog, setCatalog] = useState<CatalogQuery[]>([])
  const [selected, setSelected] = useState<string>('conflict-evidence')
  const [result, setResult] = useState<QueryResult | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  useEffect(() => { api.queries().then(setCatalog).catch((e) => setErr(e.message)) }, [])
  const q = catalog.find((c) => c.id === selected)
  const run = async () => {
    if (!q) return
    setLoading(true); setErr(null)
    try { setResult(await api.runQuery(q.id, sid, q.needs_run ? runKey : null)) } catch (e: any) { setErr(e.message); setResult(null) } finally { setLoading(false) }
  }
  useEffect(() => { setResult(null) }, [selected, sid, runKey])

  return (
    <div className="p-3 text-xs grid lg:grid-cols-[230px_minmax(0,1fr)] gap-3" data-testid="evidence">
      <div className="space-y-1 max-h-[300px] overflow-y-auto pr-1">
        {catalog.map((c) => (
          <button key={c.id} onClick={() => setSelected(c.id)} className={`w-full text-left rounded-lg px-2 py-1.5 border ${selected === c.id ? 'border-violet/60 bg-violet/10 text-white' : 'border-transparent hover:bg-ink-800 text-mist-300'}`}>
            <div className="font-semibold">{c.title}</div>
            <div className="text-[10.5px] text-mist-400 leading-snug">{c.question}</div>
          </button>
        ))}
      </div>
      <div className="min-w-0">
        {q && (
          <>
            <div className="flex items-center gap-2 mb-1.5">
              <span className="panel-title flex items-center gap-1.5"><Code2 size={12} /> Parameterized Cypher (read-only, executed in Relate)</span>
              <button className="btn btn-primary ml-auto" onClick={run} disabled={loading || (q.needs_run && !runKey)} data-testid="run-query"><Play size={12} /> Run query</button>
            </div>
            <pre className="mono text-[10.5px] text-cyan bg-ink-950 border border-ink-600/50 rounded-lg p-2.5 whitespace-pre-wrap break-words max-h-36 overflow-y-auto">{formatCypher(q.cypher)}</pre>
            {q.needs_run && !runKey && <div className="text-amber mt-1">Start a negotiation first - this query is scoped to a run.</div>}
          </>
        )}
        {err && <div className="text-danger mt-2">{err}</div>}
        {result && (
          <div className="mt-2">
            <div className="text-mist-400 mb-1 mono">{result.rows.length} row(s) · {result.ms} ms · params {JSON.stringify(result.params)}</div>
            <ResultTable rows={result.rows} />
          </div>
        )}
      </div>
    </div>
  )
}

export function formatCypher(c: string) {
  return c.replace(/\s+(MATCH|OPTIONAL MATCH|WHERE|WITH|RETURN|ORDER BY|UNWIND|CREATE|SET|LIMIT)\s/g, '\n$1 ').trim()
}

export function ResultTable({ rows }: { rows: Record<string, any>[] }) {
  if (!rows.length) return <div className="text-mist-400 italic">No rows (an empty result is evidence too - e.g. the invariant check).</div>
  const cols = Object.keys(rows[0])
  return (
    <div className="overflow-auto max-h-64 border border-ink-600/40 rounded-lg">
      <table className="w-full text-[11px]">
        <thead className="sticky top-0 bg-ink-800"><tr>{cols.map((c) => <th key={c} className="text-left px-2 py-1 text-mist-400 font-semibold mono">{c}</th>)}</tr></thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i} className="border-t border-ink-700/50 align-top">
              {cols.map((c) => <td key={c} className="px-2 py-1 text-mist-200 mono break-words max-w-[340px]">{fmt(r[c])}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function fmt(v: any): string {
  if (v == null) return '∅'
  if (Array.isArray(v)) return v.map((x) => (typeof x === 'object' ? JSON.stringify(x) : String(x))).join(', ')
  if (typeof v === 'object') return JSON.stringify(v)
  return String(v)
}
