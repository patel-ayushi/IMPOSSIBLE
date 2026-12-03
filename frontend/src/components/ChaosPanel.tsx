import { useMemo, useState } from 'react'
import { Bomb, Flame } from 'lucide-react'
import type { GraphEvent, ScenarioState } from '../lib/api'

const KINDS: { kind: string; label: string; target: 'Truck' | 'InventoryLot' | 'Budget' | 'CustomerOrder' | 'Supplier'; amount?: string }[] = [
  { kind: 'remove_truck', label: 'Remove a truck', target: 'Truck' },
  { kind: 'restore_truck', label: 'Restore a truck', target: 'Truck' },
  { kind: 'reduce_inventory', label: 'Reduce inventory', target: 'InventoryLot', amount: 'units' },
  { kind: 'add_inventory', label: 'Add inventory', target: 'InventoryLot', amount: 'units' },
  { kind: 'reduce_budget', label: 'Reduce budget', target: 'Budget', amount: 'dollars' },
  { kind: 'increase_budget', label: 'Increase budget (authorized)', target: 'Budget', amount: 'dollars' },
  { kind: 'advance_deadline', label: 'Move a deadline earlier', target: 'CustomerOrder', amount: 'minutes' },
  { kind: 'extend_deadline', label: 'Extend a deadline (authorized)', target: 'CustomerOrder', amount: 'minutes' },
  { kind: 'delay_supplier', label: 'Delay a supplier', target: 'Supplier', amount: 'minutes' },
  { kind: 'raise_priority', label: 'Increase order priority', target: 'CustomerOrder' },
]

interface Props { state: ScenarioState | null; running: boolean; busy: boolean; onChaos: (b: { kind: string; target?: string | null; amount?: number | null; label?: string }) => void; scenarioEvents: GraphEvent[] }

export default function ChaosPanel({ state, running, busy, onChaos, scenarioEvents }: Props) {
  const [kind, setKind] = useState('remove_truck')
  const [target, setTarget] = useState('')
  const [amount, setAmount] = useState(30)
  const spec = KINDS.find((k) => k.kind === kind)!
  const targets = useMemo(() => {
    const w = state?.world
    if (!w) return []
    switch (spec.target) {
      case 'Truck': return Object.values(w.trucks).map((t) => ({ id: t.id, label: `${t.name}${t.active ? '' : ' (out of service)'}` }))
      case 'InventoryLot': return Object.values(w.lots).map((l) => ({ id: l.id, label: `${l.id} (${l.qty}u)` }))
      case 'Supplier': return Object.values(w.suppliers).map((s) => ({ id: s.id, label: s.name }))
      case 'CustomerOrder': return Object.values(w.orders).map((o) => ({ id: o.id, label: `${o.id} ${o.customer} (${o.priority})` }))
      default: return []
    }
  }, [state, spec])
  const impacts = scenarioEvents.filter((e) => e.type === 'IMPACT_ANALYSIS').slice(-3).reverse()
  const fulfilled = state?.scenario.status === 'FULFILLED'
  const disabled = busy || !state || fulfilled

  return (
    <div className="p-3 text-xs grid lg:grid-cols-[1fr_1fr] gap-4" data-testid="chaos">
      <div>
        <div className="panel-title mb-1.5 flex items-center gap-1.5"><Flame size={12} /> Scenario disruptions</div>
        {fulfilled && <div className="mb-2 text-amber">The plan has been executed (FULFILLED). Reset the scenario to start a new shift before injecting disruptions.</div>}
        <div className="grid sm:grid-cols-2 gap-1.5">
          {state?.presets.map((p) => (
            <button key={p.id} className="text-left rounded-lg border border-danger/30 bg-danger/[0.06] hover:bg-danger/15 px-2.5 py-2 disabled:opacity-40"
              disabled={disabled} onClick={() => onChaos({ kind: p.kind, target: p.target, amount: p.amount, label: p.label })} data-testid={`preset-${p.id}`}>
              <div className="font-semibold text-rose-200">{p.label}</div>
              <div className="text-mist-400 text-[10.5px]">{p.description}</div>
            </button>
          ))}
        </div>
        <div className="panel-title mt-4 mb-1.5">Custom disruption</div>
        <div className="flex flex-wrap gap-1.5 items-center">
          <select aria-label="Disruption type" className="bg-ink-800 border border-ink-600 rounded-lg px-2 py-1.5" value={kind} onChange={(e) => { setKind(e.target.value); setTarget('') }}>
            {KINDS.map((k) => <option key={k.kind} value={k.kind}>{k.label}</option>)}
          </select>
          {spec.target !== 'Budget' && (
            <select aria-label="Target" className="bg-ink-800 border border-ink-600 rounded-lg px-2 py-1.5" value={target} onChange={(e) => setTarget(e.target.value)}>
              <option value="">choose target</option>
              {targets.map((t) => <option key={t.id} value={t.id}>{t.label}</option>)}
            </select>
          )}
          {spec.amount && <label className="flex items-center gap-1 text-mist-400"><input aria-label="Amount" type="number" min={0} max={100000} value={amount} onChange={(e) => setAmount(Number(e.target.value))}
            className="w-20 bg-ink-800 border border-ink-600 rounded-lg px-2 py-1.5 text-mist-200" />{spec.amount}</label>}
          <button className="btn btn-danger" disabled={disabled || (spec.target !== 'Budget' && !target)}
            onClick={() => onChaos({ kind, target: spec.target === 'Budget' ? null : target, amount: spec.amount ? amount : null, label: spec.label })}>
            <Bomb size={13} /> Inject
          </button>
        </div>
        <p className="text-mist-400 mt-2 leading-relaxed">Each disruption is written to Relate in one transaction (state change + version bump + event). The graph is traversed from the changed node to find affected commitments, the accepted agreement is re-validated, and a fresh negotiation starts from the new state, carrying over everything the disruption did not touch.{running && ' A running negotiation will be refused at commit because its state version is stale, then replanned.'}</p>
      </div>
      <div>
        <div className="panel-title mb-1.5">Impact analysis (graph traversal)</div>
        {impacts.length === 0 && <div className="text-mist-400">No disruption injected yet.</div>}
        {impacts.map((e) => (
          <div key={e.id} className="rounded-lg bg-ink-900/70 border border-violet/30 p-2 mb-2">
            <div className="text-mist-200 font-semibold">{e.summary}</div>
            {(() => {
              const cause = scenarioEvents.find((c) => c.id === e.payload.cause_event)
              const before = cause?.payload?.before ?? {}
              return Object.keys(before).length > 0 && (
                <div className="text-rose-200 mt-0.5">{cause!.summary} · {Object.keys(before).map((k) => `${k} ${JSON.stringify(before[k])} → ${JSON.stringify(cause!.payload.after?.[k])}`).join(', ')}</div>
              )
            })()}
            <div className="text-mist-400 mt-0.5">orders affected: {(e.payload.orders ?? []).join(', ') || '-'} · agents who must revisit promises: <b className="text-mist-200">{(e.payload.agents ?? []).join(', ') || 'none'}</b> · depth {e.payload.depth} · {e.payload.query_ms} ms</div>
            {!e.payload.base_run && <div className="text-mist-400 mt-0.5">No accepted agreement existed yet, so nothing was invalidated; the next negotiation starts from the new state.</div>}
            {(e.payload.invalid ?? []).map((v: any, i: number) => <div key={i} className="text-rose-300 mt-0.5">✗ {v.detail}</div>)}
            {(e.payload.impacted_keys ?? []).length > 0 && <div className="mt-1 flex flex-wrap gap-1">{e.payload.impacted_keys.map((k: string) => <span key={k} className="chip text-violet border-violet/30 mono">{k}</span>)}</div>}
          </div>
        ))}
      </div>
    </div>
  )
}
