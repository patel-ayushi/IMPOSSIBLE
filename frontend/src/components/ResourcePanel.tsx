import { useMemo, useState } from 'react'
import { clock, money, type GraphSnapshot } from '../lib/api'
import { AGENT_COLOR } from '../lib/layout'

const ACTIVE = new Set(['PROPOSED', 'CONFLICTED', 'NEGOTIATING', 'ACCEPTED', 'FULFILLED'])

export default function ResourcePanel({ snapshot, contingencyReleased }: { snapshot: GraphSnapshot | null; contingencyReleased?: boolean }) {
  const [onlyAccepted, setOnlyAccepted] = useState(false)
  const data = useMemo(() => {
    if (!snapshot) return null
    const byId = new Map(snapshot.nodes.map((n) => [n.id, n]))
    const isActive = (status: string) => (onlyAccepted ? status === 'ACCEPTED' : ACTIVE.has(status))
    const allocs = snapshot.edges.filter((e) => e.type === 'COMMITMENT_ALLOCATES_RESOURCE')
      .map((e) => ({ e, c: byId.get(e.source)!, r: byId.get(e.target)! }))
      .filter((x) => x.c && x.r && isActive(x.c.props.status))
    const trucks = snapshot.nodes.filter((n) => n.label === 'Truck').sort((a, b) => a.props.key.localeCompare(b.props.key))
    const lots = snapshot.nodes.filter((n) => n.label === 'InventoryLot').sort((a, b) => a.props.key.localeCompare(b.props.key))
    const sups = snapshot.nodes.filter((n) => n.label === 'Supplier')
    const budget = snapshot.nodes.find((n) => n.label === 'Budget')
    const orders = snapshot.nodes.filter((n) => n.label === 'CustomerOrder').sort((a, b) => a.props.key.localeCompare(b.props.key))
    const transports = snapshot.nodes.filter((n) => n.label === 'Commitment' && n.props.kind === 'TRANSPORT' && isActive(n.props.status))
    return { allocs, trucks, lots, sups, budget, orders, transports }
  }, [snapshot, onlyAccepted])

  if (!data) return <div className="text-sm text-mist-400 p-4">Loading resources from Relate...</div>
  const H0 = 0, H1 = 720
  const pct = (m: number) => `${Math.max(0, Math.min(100, ((m - H0) / (H1 - H0)) * 100))}%`
  const funded = data.allocs.filter((a) => a.r.label === 'Budget').reduce((s, a) => s + (a.e.props.amount ?? 0), 0)

  return (
    <div className="p-3 space-y-4 text-xs" data-testid="resources">
      <div className="flex items-center gap-2">
        <span className="text-mist-400">Showing</span>
        <button className={`chip ${!onlyAccepted ? 'text-amber border-amber/50' : 'text-mist-400 border-ink-500'}`} onClick={() => setOnlyAccepted(false)} aria-pressed={!onlyAccepted}>all live claims (proposed + accepted)</button>
        <button className={`chip ${onlyAccepted ? 'text-ok border-ok/50' : 'text-mist-400 border-ink-500'}`} onClick={() => setOnlyAccepted(true)} aria-pressed={onlyAccepted}>accepted allocations only</button>
      </div>

      <section>
        <div className="panel-title mb-1.5">Truck schedule (06:00 - 18:00) · overlap = conflict</div>
        <div className="space-y-1.5">
          {data.trucks.map((t) => {
            const slots = data.allocs.filter((a) => a.r.id === t.id).sort((a, b) => a.e.props.start - b.e.props.start)
            const overlaps = new Set<number>()
            slots.forEach((a, i) => slots.forEach((b, j) => { if (i < j && a.e.props.start < b.e.props.end && b.e.props.start < a.e.props.end) { overlaps.add(i); overlaps.add(j) } }))
            return (
              <div key={t.id} className="flex items-center gap-2">
                <div className="w-28 shrink-0">
                  <div className={`font-semibold ${t.props.active ? 'text-mist-200' : 'text-danger line-through'}`}>{t.props.name}</div>
                  <div className="text-[10px] text-mist-400">{t.props.capacity}u · {t.props.refrigerated ? 'reefer' : 'dry'} · {t.props.home}</div>
                </div>
                <div className="relative flex-1 h-7 rounded-md bg-ink-900 border border-ink-600/50 overflow-hidden">
                  <div className="absolute top-0 bottom-0 bg-ink-700/50" style={{ left: 0, width: pct(t.props.avail_from) }} title="unavailable" />
                  <div className="absolute top-0 bottom-0 bg-ink-700/50" style={{ left: pct(t.props.avail_to), right: 0 }} />
                  {slots.map((a, i) => (
                    <div key={a.e.id} title={a.c.props.description}
                      className={`absolute top-1 bottom-1 rounded-[4px] border text-[9.5px] px-1 truncate font-semibold ${overlaps.has(i) ? 'border-danger bg-danger/40 text-white' : a.c.props.status === 'ACCEPTED' ? 'border-ok/80 bg-ok/25 text-emerald-100' : 'bg-ink-600/70 text-mist-200'}`}
                      style={{ left: pct(a.e.props.start), width: `calc(${pct(a.e.props.end)} - ${pct(a.e.props.start)})`, borderColor: overlaps.has(i) ? undefined : AGENT_COLOR[a.c.props.agent] }}>
                      {a.c.props.kind === 'PICKUP' ? 'pickup' : a.c.props.order} {clock(a.e.props.start)}
                    </div>
                  ))}
                </div>
              </div>
            )
          })}
        </div>
      </section>

      <div className="grid md:grid-cols-3 gap-4">
        <section>
          <div className="panel-title mb-1.5">Inventory lots</div>
          {data.lots.map((l) => {
            const used = data.allocs.filter((a) => a.r.id === l.id).reduce((s, a) => s + (a.e.props.qty ?? 0), 0)
            return <Meter key={l.id} label={`${l.props.key} · ${l.props.product} @${l.props.warehouse}`} used={used} cap={l.props.qty} unit="u" />
          })}
          {data.sups.map((s) => {
            const used = data.allocs.filter((a) => a.r.id === s.id).reduce((x, a) => x + (a.e.props.qty ?? 0), 0)
            return used > 0 ? <Meter key={s.id} label={`${s.props.name} (supplier)`} used={used} cap={s.props.max_qty} unit="u" /> : null
          })}
        </section>
        <section>
          <div className="panel-title mb-1.5">Budget</div>
          {data.budget && <BudgetMeter spend={funded} base={data.budget.props.ceiling} contingency={data.budget.props.contingency ?? 0} released={!!contingencyReleased} />}
        </section>
        <section>
          <div className="panel-title mb-1.5">Delivery windows</div>
          <div className="space-y-1">
            {data.orders.map((o) => {
              const t = data.transports.filter((c) => c.props.order === o.props.key).sort((a, b) => (a.props.status === 'ACCEPTED' ? -1 : 1) - (b.props.status === 'ACCEPTED' ? -1 : 1))[0]
              const arrive = t?.props.arrive
              const late = arrive != null && arrive > o.props.due
              const beyond = arrive != null && arrive > o.props.due + o.props.max_ext
              return (
                <div key={o.id} className="flex items-center justify-between gap-2 rounded-md bg-ink-900/60 px-2 py-1">
                  <div className="min-w-0">
                    <div className="font-semibold text-mist-200 truncate">{o.props.key} · {o.props.customer}</div>
                    <div className="text-[10px] text-mist-400">{o.props.priority} · {o.props.qty}u · due {clock(o.props.due)}{o.props.max_ext ? ` (+${o.props.max_ext}m authorizable)` : ''}</div>
                  </div>
                  <span className={`chip ${!t ? 'text-mist-400 border-ink-500' : beyond ? 'text-danger border-danger/50' : late ? 'text-amber border-amber/50' : 'text-ok border-ok/50'}`}>
                    {t ? `arrives ${clock(arrive)}` : 'no transport'}
                  </span>
                </div>
              )
            })}
          </div>
        </section>
      </div>
    </div>
  )
}

function Meter({ label, used, cap, unit, money: isMoney }: { label: string; used: number; cap: number; unit: string; money?: boolean }) {
  const over = used > cap
  const w = cap > 0 ? Math.min(100, (used / cap) * 100) : used > 0 ? 100 : 0
  const fmt = (n: number) => (isMoney ? money(n) : `${n}${unit}`)
  return (
    <div className="mb-2">
      <div className="flex justify-between text-[11px]"><span className="text-mist-300 truncate">{label}</span><span className={over ? 'text-danger font-bold' : 'text-mist-200'}>{fmt(used)} / {fmt(cap)}</span></div>
      <div className="h-2 rounded-full bg-ink-900 border border-ink-600/50 overflow-hidden mt-0.5">
        <div className={`h-full rounded-full ${over ? 'bg-danger' : w > 85 ? 'bg-amber' : 'bg-cyan'}`} style={{ width: `${w}%` }} />
      </div>
      {over && <div className="text-[10px] text-danger mt-0.5">oversubscribed by {fmt(used - cap)}</div>}
    </div>
  )
}

/** Base budget + authorized contingency = maximum permitted spend. The contingency only counts once LEDGER releases it. */
export function BudgetMeter({ spend, base, contingency, released }: { spend: number; base: number; contingency: number; released: boolean }) {
  const max = base + contingency
  const cap = released ? max : base
  const scale = Math.max(max, spend, 1)
  const pctOf = (n: number) => `${Math.min(100, (n / scale) * 100)}%`
  const state = spend > max ? { t: `exceeds the maximum permitted by ${money(spend - max)}`, c: 'text-danger' }
    : spend > base ? (released ? { t: `uses ${money(spend - base)} of the released contingency`, c: 'text-amber' } : { t: `${money(spend - base)} over base: needs LEDGER to release contingency`, c: 'text-danger' })
    : { t: 'within the base budget', c: 'text-ok' }
  return (
    <div data-testid="budget-meter">
      <div className="grid grid-cols-3 gap-1 text-center mb-1.5">
        <div className="rounded-md bg-ink-900/70 border border-ink-600/40 py-1"><div className="text-[9px] uppercase tracking-wider text-mist-400">Base</div><div className="font-bold text-white">{money(base)}</div></div>
        <div className="rounded-md bg-ink-900/70 border border-ink-600/40 py-1"><div className="text-[9px] uppercase tracking-wider text-mist-400">+ Contingency</div><div className="font-bold text-amber">{money(contingency)}</div></div>
        <div className="rounded-md bg-ink-900/70 border border-ink-600/40 py-1"><div className="text-[9px] uppercase tracking-wider text-mist-400">= Max permitted</div><div className="font-bold text-white">{money(max)}</div></div>
      </div>
      <div className="relative h-3 rounded-full bg-ink-900 border border-ink-600/50 overflow-hidden" aria-label={`Spend ${money(spend)} of ${money(cap)} currently permitted`}>
        <div className="absolute top-0 bottom-0 bg-amber/15" style={{ left: pctOf(base), width: `calc(${pctOf(max)} - ${pctOf(base)})` }} />
        <div className={`absolute top-0 bottom-0 left-0 ${spend > cap ? 'bg-danger' : spend > base ? 'bg-amber' : 'bg-cyan'}`} style={{ width: pctOf(spend) }} />
        <div className="absolute top-0 bottom-0 w-px bg-white/70" style={{ left: pctOf(base) }} title="base budget" />
      </div>
      <div className="flex justify-between text-[11px] mt-1"><span className="text-mist-300">Funded {money(spend)}</span><span className={state.c}>{state.t}</span></div>
      <div className="text-[10px] text-mist-400 mt-0.5">Contingency is {released ? <b className="text-amber">released by LEDGER in this run</b> : 'not released (usable only if LEDGER concedes it)'}.</div>
    </div>
  )
}
