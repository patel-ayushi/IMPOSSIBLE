import { useEffect, useState } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import { X, ArrowRight, ArrowLeft } from 'lucide-react'
import { api, type NodeDetail } from '../lib/api'

export default function NodeDrawer({ nodeId, onClose, onNavigate, notNow }: { nodeId: string | null; onClose: () => void; onNavigate: (id: string) => void; notNow?: boolean }) {
  const [detail, setDetail] = useState<NodeDetail | null>(null)
  const [err, setErr] = useState<string | null>(null)
  useEffect(() => {
    if (!nodeId) return
    setDetail(null); setErr(null)
    api.node(nodeId).then(setDetail).catch((e) => setErr(e.message))
  }, [nodeId])
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', k)
    return () => window.removeEventListener('keydown', k)
  }, [onClose])
  return (
    <AnimatePresence>
      {nodeId && (
        <motion.aside initial={{ x: 420 }} animate={{ x: 0 }} exit={{ x: 420 }} transition={{ type: 'spring', damping: 26, stiffness: 260 }}
          className="fixed right-0 top-0 bottom-0 w-[420px] max-w-full z-50 bg-ink-900 border-l border-ink-600 shadow-2xl flex flex-col"
          role="dialog" aria-label="Graph node inspector">
          <div className="flex items-center justify-between px-4 py-3 border-b border-ink-600/50">
            <div>
              <div className="panel-title">Graph Evidence Inspector</div>
              <div className="text-sm text-white mono break-all">{nodeId}</div>
            </div>
            <button className="btn" onClick={onClose} aria-label="Close inspector"><X size={14} /></button>
          </div>
          <div className="flex-1 overflow-y-auto p-4 text-xs space-y-4">
            {err && <div className="text-danger">{err}</div>}
            {!detail && !err && <div className="text-mist-400">Querying Relate...</div>}
            {detail && notNow && <div className="rounded-md border border-cyan/40 bg-cyan/10 px-2 py-1 text-cyan" data-testid="inspector-now">The inspector shows this node as it is in Relate now, not at the moment shown in the graph.</div>}
            {detail && (
              <>
                <div className="flex gap-1 flex-wrap">{detail.labels.map((l) => <span key={l} className="chip text-violet border-violet/40">:{l}</span>)}</div>
                <table className="w-full">
                  <tbody>
                    {Object.entries(detail.props).filter(([k]) => !['spec_json', 'prop_log', 'at_risk_log'].includes(k)).map(([k, v]) => (
                      <tr key={k} className="border-b border-ink-700/60 align-top">
                        <td className="py-1 pr-2 text-mist-400 mono whitespace-nowrap">{k}</td>
                        <td className="py-1 text-mist-200 mono break-all">{typeof v === 'object' ? JSON.stringify(v) : String(v)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                <Rels title="Outgoing relationships" rels={detail.outgoing} dir="out" onNavigate={onNavigate} />
                <Rels title="Incoming relationships" rels={detail.incoming} dir="in" onNavigate={onNavigate} />
              </>
            )}
          </div>
        </motion.aside>
      )}
    </AnimatePresence>
  )
}

function Rels({ title, rels, dir, onNavigate }: { title: string; rels: NodeDetail['outgoing']; dir: 'in' | 'out'; onNavigate: (id: string) => void }) {
  return (
    <div>
      <div className="panel-title mb-1">{title} ({rels.length})</div>
      <ul className="space-y-1">
        {rels.map((r, i) => (
          <li key={i}>
            <button className="w-full text-left rounded-md px-2 py-1 bg-ink-800/70 hover:bg-ink-700 flex items-center gap-1.5" onClick={() => onNavigate(r.id)}>
              {dir === 'out' ? <ArrowRight size={11} className="text-cyan shrink-0" /> : <ArrowLeft size={11} className="text-violet shrink-0" />}
              <span className="mono text-amber">{r.type}</span>
              <span className="text-mist-200 truncate">{r.name}</span>
              <span className="text-mist-400 ml-auto">:{r.labels.filter((l) => l !== 'Resource')[0]}</span>
            </button>
          </li>
        ))}
      </ul>
    </div>
  )
}
