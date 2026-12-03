import { useEffect, useState } from 'react'
import { CheckCircle2, XCircle, Wrench, GitCompare, Users, Coins, Search, Ban, PackageCheck, ShieldCheck, Crosshair, ArrowRight } from 'lucide-react'
import { api, clock, money } from '../lib/api'
import { AGENT_COLOR } from '../lib/layout'

import type { RunView } from '../lib/derive'

interface Props {
  sid: string; runKey: string | null; outcome: string | null; busy: boolean; fulfilled: boolean; isLatest: boolean
  replaying: boolean; executing: boolean; committed: boolean; view: RunView; notNow?: boolean
  radius: { conflict: string; commitments: string[]; orders: string[]; resources: string[] }[]
  onChaos: (b: { kind: string; target?: string | null; amount?: number | null; label?: string }) => void
  onHighlight: (ids: string[]) => void
  onFulfill: () => void
}

export default function DecisionPanel({ sid, runKey, outcome, onChaos, busy, fulfilled, isLatest, radius, onHighlight, onFulfill, replaying, executing, committed, view, notNow }: Props) {
  const [data, setData] = useState<{ outcome: string; decision: any; explanation: any } | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [missing, setMissing] = useState(false)
  useEffect(() => {
    let live = true
    setData(null); setErr(null); setMissing(false)
    if (!runKey || !outcome) return
    api.decision(sid, runKey)
      .then((d) => { if (live) setData(d) })
      .catch((e) => { if (!live) return; if (e.status === 404) setMissing(true); else setErr(e.message) })
    return () => { live = false }
  }, [sid, runKey, outcome])

  if (!runKey || !outcome) return (
    <div className="p-3">
      <Lifecycle view={view} committed={committed} executing={executing} fulfilled={fulfilled} />
      <Empty text={replaying ? 'Replay has not reached the decision yet. The verdict appears when the recorded run commits it.' : 'The decision appears here once the agents reach a verified agreement or the system proves infeasibility.'} />
    </div>
  )
  if (missing) return <Empty text={`No decision was recorded for ${runKey}: the run ended ${outcome?.toLowerCase() ?? 'without a decision'} (interrupted, cancelled, aborted as stale, or failed). Start a new negotiation.`} />
  if (err) return <Empty text={err} />
  if (!data) return <Empty text="Loading decision evidence from Relate..." />
  const x = data.explanation
  if (!x) return <Empty text="Explanation is being generated..." />
  const feasible = data.outcome === 'FEASIBLE'

  return (
    <div className="p-3 text-xs space-y-4" data-testid="decision">
      <div className={`rounded-xl border px-3 py-2.5 flex items-start gap-2 ${feasible ? 'border-ok/50 bg-ok/10' : 'border-danger/50 bg-danger/10'}`}>
        {feasible ? <CheckCircle2 className="text-ok shrink-0" size={18} /> : <XCircle className="text-danger shrink-0" size={18} />}
        <div>
          <div className="font-bold text-white text-sm" data-testid="decision-headline">{x.headline}</div>
          {x.llm_summary && <div className="mt-1 text-mist-300"><span className="chip text-violet border-violet/40 mr-1">{x.llm_summary.label}</span>{x.llm_summary.summary}</div>}
        </div>
        {feasible && fulfilled && <span className="ml-auto chip text-cyan border-cyan/50 bg-cyan/10 shrink-0" data-testid="fulfilled-badge"><PackageCheck size={12} /> executed · FULFILLED</span>}
        {feasible && !fulfilled && isLatest && !replaying && (
          <button className="ml-auto btn btn-primary shrink-0" disabled={busy || executing} onClick={onFulfill} data-testid="fulfill"
            title="Re-validates against current state, then moves every ACCEPTED commitment to FULFILLED and marks the orders DELIVERED in one Relate transaction">
            <PackageCheck size={13} /> {executing ? 'Executing…' : 'Execute plan'}
          </button>
        )}
        {feasible && !fulfilled && !isLatest && !replaying && <span className="ml-auto chip text-mist-400 border-ink-500 shrink-0" title="A later run replaced this agreement">superseded agreement</span>}
      </div>

      <Lifecycle view={view} committed={committed} executing={executing} fulfilled={fulfilled} />
      {feasible && !fulfilled && <div className="text-mist-400 -mt-2">Orders in this agreement are <b className="text-mist-200">scheduled, not delivered</b>. Nothing ships until the plan is executed; execution re-checks the plan against the current state first.</div>}

      <Integrity sid={sid} refreshKey={`${runKey}:${fulfilled}:${outcome}`} replaying={replaying || notNow} />

      {feasible && x.before_after?.orders && <BeforeAfter ba={x.before_after} />}

      <div className="grid lg:grid-cols-2 gap-4">
        <Section icon={<Search size={12} />} title="1-3 · What made the proposals incompatible (graph evidence)">
          {x.initial_conflicts.length === 0 && <div className="text-mist-400">No conflicts among the independent proposals.</div>}
          {x.graph_evidence.conflicts.map((c: any) => (
            <div key={c.conflict} className="rounded-lg bg-ink-900/70 border border-ink-600/40 p-2 mb-1.5">
              <div className="flex items-center gap-1.5"><span className="chip text-danger border-danger/40">{c.kind.replaceAll('_', ' ')}</span><span className="text-mist-400">on {c.resource}</span>
                <span className={`ml-auto chip ${c.status === 'RESOLVED' ? 'text-ok border-ok/40' : 'text-danger border-danger/40'}`}>{c.status.toLowerCase()}</span></div>
              <div className="text-mist-200 mt-1">{c.detail}</div>
              {c.constraint && <div className="text-mist-400 mt-0.5">violates: {c.constraint}</div>}
              <div className="mt-1 flex flex-wrap gap-1">
                {c.involved.map((i: any) => <span key={i.commitment} className="chip border-ink-500 text-mist-300" title={i.description}><b style={{ color: AGENT_COLOR[i.agent] }}>{i.agent}</b> {i.commitment}</span>)}
              </div>
              <button className="mt-1.5 chip text-violet border-violet/40 hover:bg-violet/10" data-testid="show-radius"
                onClick={() => {
                  const r = radius.find((z) => z.conflict === c.conflict)
                  const runId = `${sid}/${runKey}`
                  const ids = r
                    ? [c.conflict, ...r.commitments, ...r.resources.map((k) => `${sid}/${k}`), ...r.orders.map((o) => `${sid}/${o}`)]
                    : [c.conflict, ...c.involved.map((i: any) => `${runId}/${i.commitment}`)]
                  onHighlight(ids)
                }}><Crosshair size={10} /> show blast radius in graph</button>
            </div>
          ))}
        </Section>

        <Section icon={<GitCompare size={12} />} title="4 · Commitments that depended on them">
          {x.dependent_commitments.length === 0 ? <div className="text-mist-400">No dependants.</div> : (
            <table className="w-full"><tbody>
              {x.dependent_commitments.slice(0, 14).map((d: any, i: number) => (
                <tr key={i} className="border-b border-ink-700/50"><td className="py-0.5" style={{ color: AGENT_COLOR[d.agent] }}>{d.agent}</td><td className="mono">{d.kind} {d.dependent}</td><td className="text-mist-400">→ {d.depends_on}</td><td className="text-mist-400 text-right">{d.hops} hop{d.hops > 1 ? 's' : ''}</td></tr>
              ))}
            </tbody></table>
          )}
        </Section>

        <Section icon={<Users size={12} />} title="5 & 7 · Alternatives considered and concessions made">
          <div className="max-h-56 overflow-y-auto pr-1 space-y-1">
            {x.alternatives.map((o: any) => (
              <div key={o.id} className="flex items-start gap-1.5">
                <span className="mono text-mist-400 w-6 shrink-0">R{o.round}</span>
                <b className="w-12 shrink-0" style={{ color: AGENT_COLOR[o.agent] }}>{o.agent}</b>
                <span className={`flex-1 ${o.status === 'REJECTED' ? 'line-through text-mist-400' : 'text-mist-200'}`}>{o.description}{o.status === 'REJECTED' && <span className="no-underline text-danger"> ({o.reason})</span>}</span>
                <span className={`chip shrink-0 ${o.used ? 'text-ok border-ok/40' : o.status === 'REJECTED' ? 'text-danger border-danger/40' : 'text-mist-400 border-ink-500'}`}>{o.used ? 'used' : o.status.toLowerCase()}</span>
              </div>
            ))}
          </div>
        </Section>

        {feasible ? (
          <Section icon={<CheckCircle2 size={12} />} title="6 · Why the selected plan is feasible">
            <ul className="space-y-0.5">{x.why_feasible.map((w: string) => <li key={w} className="text-mist-200">✓ {w}</li>)}</ul>
          </Section>
        ) : (
          <Section icon={<Ban size={12} />} title="Blocking constraints (irreducible set)">
            <ul className="space-y-1">{x.blocking.map((g: string) => <li key={g} className="text-rose-200">✗ {x.descriptions[g]}</li>)}</ul>
            <div className="text-mist-400 mt-1.5">{x.irreducible_note}</div>
          </Section>
        )}
      </div>

      {feasible && x.plan && (
        <Section icon={<Coins size={12} />} title="8 · Verified plan, cost of recovery and trade-offs">
          <table className="w-full mb-2">
            <thead><tr className="text-mist-400 text-left"><th>Order</th><th>Truck · route</th><th>Depart</th><th>Arrive</th><th>Due</th><th>Qty</th></tr></thead>
            <tbody>{x.plan.deliveries.map((d: any) => (
              <tr key={d.order} className="border-t border-ink-700/50">
                <td className="py-0.5"><b>{d.order}</b> <span className="text-mist-400">{d.customer}</span></td>
                <td>{d.fulfilled ? `${d.truck_name} · ${d.route_label}` : <span className="text-amber">deferred</span>}</td>
                <td className="mono">{d.depart_clock}</td><td className={`mono ${d.late ? 'text-amber' : 'text-ok'}`}>{d.arrive_clock}</td><td className="mono">{d.due_clock}</td>
                <td>{d.qty}/{d.of}</td>
              </tr>))}</tbody>
          </table>
          <div className="flex flex-wrap gap-2">
            <Kpi label="Spend" value={money(x.cost.spend)} />
            <Kpi label="Lateness penalty" value={money(x.cost.lateness_penalty)} />
            <Kpi label="Lost value" value={money(x.cost.unmet_value)} />
            <Kpi label="Objective" value={x.cost.objective?.toLocaleString()} />
            <Kpi label="Global optimum" value={x.cost.global_optimum_objective?.toLocaleString()} />
            <Kpi label="Price of negotiation" value={x.cost.price_of_negotiation?.toLocaleString()} />
          </div>
          <ul className="mt-2 space-y-0.5">{x.tradeoffs.map((t: string) => <li key={t} className="text-amber">• {t}</li>)}</ul>
        </Section>
      )}

      {!feasible && x.repairs && (
        <Section icon={<Wrench size={12} />} title="Change one assumption and retry">
          <div className="space-y-1.5">
            {x.repairs.map((r: any) => {
              const action = repairAction(r)
              return (
                <div key={r.group} className="flex items-center gap-2 rounded-lg bg-ink-900/70 border border-ink-600/40 px-2 py-1.5">
                  <span className={r.feasible ? 'text-amber' : 'text-mist-400'}>{r.feasible ? '↺' : '·'}</span>
                  <span className="flex-1 text-mist-200">{r.summary}</span>
                  {action && <button className="btn" disabled={busy} onClick={() => onChaos(action)}>Apply & renegotiate</button>}
                </div>
              )
            })}
          </div>
          <div className="text-mist-400 mt-1.5">Each button is an explicit, recorded scenario update (a chaos event). Hard constraints are never relaxed silently.</div>
        </Section>
      )}

      {x.after_chaos && <AfterChaos ac={x.after_chaos} />}

      {x.without_graph && (
        <Section icon={<Ban size={12} />} title="10 · Without cross-agent graph coordination">
          <div className="text-mist-200">Accepting every independent proposal would have violated <b className="text-danger">{x.without_graph.naive_merge_violations}</b> hard constraint(s).</div>
          <div className="text-mist-200 mt-0.5">Graph-free baseline (local repair, same agents, same validator): {x.without_graph.baseline.feasible
            ? <>valid agreement after {x.without_graph.baseline.rounds} round(s), objective {x.without_graph.baseline.costs?.objective?.toLocaleString()}</>
            : <span className="text-danger">no valid agreement within {x.without_graph.baseline.rounds} rounds ({x.without_graph.baseline.invalid_agreements_blocked} invalid agreements blocked)</span>}.</div>
        </Section>
      )}
    </div>
  )
}

function repairAction(r: any): { kind: string; target?: string; amount?: number; label: string } | null {
  if (!r.feasible) return null
  const [kind, target] = r.group.split(':')
  if (kind === 'budget' && r.required != null && r.current != null) return { kind: 'increase_budget', amount: r.required - r.current, label: `Authorize +$${(r.required - r.current).toLocaleString()} budget` }
  if (kind === 'deadline' && r.required != null && r.current != null) return { kind: 'extend_deadline', target, amount: r.required - r.current, label: `${target} accepts arrival at ${clock(r.required)}` }
  if (kind === 'restore') return { kind: 'restore_truck', target, label: `Restore ${target} to service` }
  if (kind === 'inventory' && r.required != null && r.current != null) return { kind: 'add_inventory', target, amount: r.required - r.current, label: `Emergency stock +${r.required - r.current} to ${target}` }
  return null
}

const STAGES = [
  { id: 'proposed', label: 'Proposed', hint: 'independent agent proposals (round 0)' },
  { id: 'verified', label: 'Verified', hint: 'CP-SAT candidate + independent validator: 0 violations' },
  { id: 'accepted', label: 'Accepted', hint: 'committed atomically in Relate (in-transaction conflict re-check)' },
  { id: 'executing', label: 'Executing', hint: 'Execute plan: re-validation + ACCEPTED → FULFILLED transaction in flight' },
  { id: 'fulfilled', label: 'Fulfilled', hint: 'commitments FULFILLED, orders marked DELIVERED' },
] as const

/** Where this run is in the commitment lifecycle, derived from recorded events (and the in-flight execute request). */
function Lifecycle({ view, committed, executing, fulfilled }: { view: RunView; committed: boolean; executing: boolean; fulfilled: boolean }) {
  const proposed = Object.values(view.agents).some((a) => a.proposals > 0) || !!view.outcome
  const failed = view.outcome && view.outcome !== 'FEASIBLE'
  const reached: Record<string, boolean> = { proposed, verified: committed, accepted: committed, executing: executing || fulfilled, fulfilled }
  const current = fulfilled ? 'fulfilled' : executing ? 'executing' : committed ? 'accepted' : proposed ? 'proposed' : null
  return (
    <section data-testid="lifecycle" className="mb-3">
      <ol className="flex flex-wrap items-center gap-1">
        {STAGES.map((st, i) => (
          <li key={st.id} className="flex items-center gap-1" title={st.hint}>
            <span data-stage={st.id} data-reached={reached[st.id] ? 'yes' : 'no'}
              className={`chip ${current === st.id ? 'text-white border-violet bg-violet/25' : reached[st.id] ? 'text-ok border-ok/50 bg-ok/10' : 'text-mist-500 border-ink-600'}`}>
              {reached[st.id] ? '✓' : `${i + 1}`} {st.label}
            </span>
            {i < STAGES.length - 1 && <ArrowRight size={10} className="text-mist-500" />}
          </li>
        ))}
        {failed && <li className="chip text-danger border-danger/50 bg-danger/10 ml-1">{view.outcome === 'INFEASIBLE' ? 'stopped: proven infeasible (nothing accepted)' : `stopped: ${view.outcome!.toLowerCase()} (nothing accepted)`}</li>}
      </ol>
    </section>
  )
}

function AfterChaos({ ac }: { ac: any }) {
  const prev = new Map<string, any>((ac.previous_plan?.deliveries ?? []).map((d: any) => [d.order, d]))
  const rows: any[] = ac.new_plan?.deliveries ?? []
  const cell = (d: any) => !d ? '-' : d.fulfilled === false ? 'deferred' : `${d.truck_name ?? '-'} ${d.depart_clock}→${d.arrive_clock} · ${d.qty}/${d.of}u`
  const changes: Record<string, string[]> = ac.agent_changes ?? {}
  return (
    <Section icon={<GitCompare size={12} />} title="9 · Disruption: old agreement vs new agreement">
      <div className="text-mist-300 mb-1.5" data-testid="after-chaos">
        <b className="text-rose-200">{ac.events?.[0]?.summary ?? 'State changed during a negotiation (stale result discarded, full replan)'}</b>
        {ac.impacted_commitments.length > 0
          ? <> · graph traversal reopened {ac.impacted_commitments.length} commitment(s) of {ac.previous_run?.split('/').pop()}; the others were proposed again unchanged (the table shows what actually changed).</>
          : <> · no commitments were reopened by traversal; the table compares the two agreements.</>}
      </div>
      {rows.length > 0 ? (
        <table className="w-full mb-2">
          <thead><tr className="text-left text-mist-400"><th>Order</th><th>Old plan ({ac.previous_run?.split('/').pop()})</th><th></th><th>New verified plan</th></tr></thead>
          <tbody>{rows.map((d) => {
            const o = prev.get(d.order)
            const same = cell(o) === cell(d)
            return (
              <tr key={d.order} className="border-t border-ink-700/50">
                <td className="py-0.5"><b>{d.order}</b> <span className="text-mist-400">{d.customer}</span></td>
                <td className="mono text-mist-400">{cell(o)}</td>
                <td><ArrowRight size={11} className={same ? 'text-mist-500' : 'text-amber'} /></td>
                <td className={`mono ${same ? 'text-mist-200' : 'text-amber'}`}>{cell(d)}{same && <span className="font-sans text-mist-400"> (kept)</span>}</td>
              </tr>)
          })}</tbody>
        </table>
      ) : <div className="text-danger mb-2">No new agreement: the new state is {String(ac.new_outcome ?? '').toLowerCase()}.</div>}
      <div className="panel-title mb-1">Agents that had to change their promises</div>
      <div className="grid sm:grid-cols-2 gap-1">
        {Object.entries(changes).map(([agent, list]) => (
          <div key={agent} className="rounded-md bg-ink-900/60 px-2 py-1">
            <b style={{ color: AGENT_COLOR[agent] }}>{agent}</b>{' '}
            {list.length ? <span className="text-amber">changed</span> : <span className="text-mist-400">kept its promises</span>}
            {list.map((t) => <div key={t} className="text-mist-300 mono text-[10.5px]">{t}</div>)}
          </div>
        ))}
      </div>
      <div className="mt-1 text-mist-300">Spend {money(ac.previous_costs?.spend)} → {money(ac.new_costs?.spend)}</div>
    </Section>
  )
}

function Integrity({ sid, refreshKey, replaying }: { sid: string; refreshKey: string; replaying?: boolean }) {
  const [rep, setRep] = useState<Awaited<ReturnType<typeof api.integrity>> | null>(null)
  const [err, setErr] = useState<string | null>(null)
  useEffect(() => {
    let live = true
    api.integrity(sid).then((r) => { if (live) { setRep(r); setErr(null) } }).catch((e) => { if (live) setErr(e.message) })
    return () => { live = false }
  }, [sid, refreshKey])
  if (err) return <div className="text-danger">Integrity check failed to load: {err}</div>
  if (!rep) return null
  return (
    <section className={`rounded-xl border px-3 py-2 ${rep.ok ? 'border-ok/30 bg-ok/[0.04]' : 'border-danger/40 bg-danger/[0.06]'}`} data-testid="integrity">
      <div className="panel-title mb-1 flex items-center gap-1.5"><ShieldCheck size={12} /> Live integrity check (Relate + validator, state v{rep.version}){replaying && <span className="text-cyan normal-case"> · current state, not the moment you are viewing</span>}</div>
      <div className="grid md:grid-cols-2 gap-x-4 gap-y-0.5">
        {rep.checks.map((c) => (
          <div key={c.name} className="flex gap-1.5"><span className={c.ok ? 'text-ok' : 'text-amber'}>{c.ok ? '✓' : '!'}</span>
            <span className="text-mist-200">{c.name}<span className="text-mist-400"> — {c.detail}</span></span></div>
        ))}
      </div>
    </section>
  )
}

function BeforeAfter({ ba }: { ba: any }) {
  const field = (d: any) => d?.fulfilled === false ? 'deferred' : `${d?.truck_name ?? '-'} · ${d?.depart_clock ?? '--'}→${d?.arrive_clock ?? '--'} · ${d?.qty ?? '-'}u`
  return (
    <section data-testid="before-after">
      <div className="panel-title mb-1.5 flex items-center gap-1.5"><GitCompare size={12} /> Before vs after: independent proposals → verified agreement</div>
      <div className="grid sm:grid-cols-3 gap-2 mb-2">
        <Kpi label="Hard-constraint violations" value={<span><span className="text-danger">{ba.before_violations}</span> → <span className="text-ok">{ba.after_violations}</span></span>} />
        <Kpi label="Spend" value={`${money(ba.before_costs?.spend)} → ${money(ba.after_costs?.spend)}`} />
        <Kpi label="Objective (if it were valid)" value={`${ba.before_costs?.objective?.toLocaleString() ?? '-'} → ${ba.after_costs?.objective?.toLocaleString() ?? '-'}`} />
      </div>
      <table className="w-full">
        <thead><tr className="text-left text-mist-400"><th className="py-0.5">Order</th><th>Proposed (round 0)</th><th></th><th>Agreed (verified)</th></tr></thead>
        <tbody>{ba.orders.map((r: any) => (
          <tr key={r.order} className="border-t border-ink-700/50 align-top">
            <td className="py-1"><b>{r.order}</b> <span className="text-mist-400">due {r.due}</span></td>
            <td className="mono text-mist-300">{field(r.before)}</td>
            <td><ArrowRight size={11} className={r.changed.length ? 'text-amber' : 'text-mist-500'} /></td>
            <td className={`mono ${r.changed.length ? 'text-amber' : 'text-mist-200'}`}>{field(r.after)}{r.changed.length ? <span className="text-mist-400 font-sans"> (changed: {r.changed.join(', ')})</span> : <span className="text-mist-400 font-sans"> (kept)</span>}</td>
          </tr>))}</tbody>
      </table>
      {(ba.before_pickups?.length > 0 || ba.after_pickups?.length > 0) && (
        <div className="text-mist-400 mt-1">Pickups: {ba.before_pickups.map((p: any) => `${p.supplier} on ${p.truck} ${clock(p.start)}`).join(', ') || 'none'} → {ba.after_pickups.map((p: any) => `${p.supplier} on ${p.truck} ${clock(p.start)}`).join(', ') || 'none'}</div>
      )}
    </section>
  )
}

function Section({ icon, title, children }: { icon: React.ReactNode; title: string; children: React.ReactNode }) {
  return <section><div className="panel-title mb-1.5 flex items-center gap-1.5">{icon}{title}</div>{children}</section>
}
function Kpi({ label, value }: { label: string; value: React.ReactNode }) {
  return <div className="rounded-lg bg-ink-900/70 border border-ink-600/40 px-2.5 py-1"><div className="text-[9.5px] uppercase tracking-wider text-mist-400">{label}</div><div className="text-sm font-bold text-white">{value ?? '-'}</div></div>
}
function Empty({ text }: { text: string }) { return <div className="p-6 text-sm text-mist-400 text-center">{text}</div> }
