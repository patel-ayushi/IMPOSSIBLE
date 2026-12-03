import { useEffect, useState } from 'react'
import { Database, Swords, Sparkles } from 'lucide-react'
import { api, money, type GraphEvent } from '../lib/api'
import { formatCypher } from './EvidencePanel'

export default function WhyRelate({ sid, events, scenarioEvents }: { sid: string; events: GraphEvent[]; scenarioEvents: GraphEvent[] }) {
  const [ready, setReady] = useState<any>(null)
  const [cmp, setCmp] = useState<any>(null)
  const [loading, setLoading] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  useEffect(() => { api.ready().then(setReady).catch(() => {}) }, [events.length])
  useEffect(() => { setCmp(null) }, [sid])

  const blocked = events.find((e) => e.type === 'AGREEMENT_BLOCKED' || e.type === 'AGREEMENT_CHECK')
  const dep = events.find((e) => e.type === 'DEPENDENCY_ANALYSIS')
  const parts = events.filter((e) => e.type === 'PARTICIPANTS_SELECTED')
  const ledger = events.find((e) => e.type === 'PROPOSAL' && e.agent === 'LEDGER')
  const impact = [...scenarioEvents, ...events].filter((e) => e.type === 'IMPACT_ANALYSIS').pop()
  const conflicts = events.filter((e) => e.type === 'CONFLICT_DETECTED').length

  const runCompare = async () => {
    setLoading(true); setErr(null)
    try { setCmp(await api.compare(sid)) } catch (e: any) { setErr(e.message) } finally { setLoading(false) }
  }

  return (
    <div className="p-3 text-xs space-y-4" data-testid="why-relate">
      <div className="grid lg:grid-cols-2 gap-4">
        <section>
          <div className="panel-title mb-1.5 flex items-center gap-1.5"><Sparkles size={12} /> How connected context drove this run</div>
          {!events.length && <div className="text-mist-400">Run a negotiation to see the graph at work.</div>}
          <ol className="space-y-1.5 list-decimal pl-4 text-mist-200">
            {blocked && <li><b>Conflict discovery in Cypher.</b> {conflicts} conflict(s) found by pattern queries over <span className="mono text-cyan">COMMITMENT_ALLOCATES_RESOURCE</span> / <span className="mono text-cyan">COMMITMENT_DEPENDS_ON</span> in {blocked.payload.graph_query_ms} ms; cross-check with the independent validator: <b className={blocked.payload.cross_check === 'match' ? 'text-ok' : 'text-amber'}>{blocked.payload.cross_check}</b>.</li>}
            {ledger && <li><b>Shared state, not messages.</b> LEDGER read every costed request other agents wrote into the graph ({ledger.summary.replace('LEDGER ', '')}).</li>}
            {dep && <li><b>Dependency blast radius.</b> {dep.summary.replace('Graph traversal: ', '')} - computed with variable-length <span className="mono text-cyan">COMMITMENT_DEPENDS_ON*1..4</span> traversal in {dep.payload.query_ms} ms.</li>}
            {parts.length > 0 && <li><b>Who must negotiate.</b> Participants each round = owners of withheld options in the solver's blocking set, filtered to the graph blast radius ({parts.map((p) => p.payload.participants.join('/')).join(' → ')}).</li>}
            {impact && <li><b>Disruption impact.</b> {impact.summary} ({impact.payload.query_ms} ms). Unaffected commitments were carried over unchanged.</li>}
            {events.some((e) => e.type === 'COMMITTED') && <li><b>Transactional invariant.</b> Before commit, every conflict query re-ran over ACCEPTED commitments inside the same Relate transaction and returned 0 rows.</li>}
          </ol>
          {dep && <pre className="mono text-[10px] text-cyan bg-ink-950 border border-ink-600/50 rounded-lg p-2 mt-2 whitespace-pre-wrap max-h-32 overflow-y-auto">{formatCypher(dep.payload.cypher)}</pre>}
        </section>
        <section>
          <div className="panel-title mb-1.5 flex items-center gap-1.5"><Database size={12} /> Relate database state</div>
          {ready ? (
            <div className="space-y-1 text-mist-200">
              <div>Storage: <b>{ready.storage}</b>, embedded <span className="mono">relate-db {ready.relate_version}</span></div>
              <div className="mono text-[10.5px] text-mist-400 break-all">{ready.store}</div>
              <div>{ready.graph.nodes.toLocaleString()} nodes · {ready.graph.relationships.toLocaleString()} relationships across all scenarios and runs</div>
              <div className="text-mist-400">Single writer thread · parameterized Cypher · explicit transactions · survives restarts</div>
            </div>
          ) : <div className="text-mist-400">Loading...</div>}
        </section>
      </div>

      <section>
        <div className="flex items-center gap-2 mb-1.5">
          <span className="panel-title flex items-center gap-1.5"><Swords size={12} /> Head-to-head on the current state: graph-coordinated vs graph-free baseline</span>
          <button className="btn btn-primary ml-auto" onClick={runCompare} disabled={loading} data-testid="run-compare">{loading ? 'Running both...' : 'Run comparison'}</button>
        </div>
        <p className="text-mist-400 mb-2">Same agents, same round-0 proposals, same validator, same 6-round budget. The baseline repairs violations locally with a fixed priority rule and never sees dependency chains. Measured live - not canned.</p>
        {err && <div className="text-danger">{err}</div>}
        {cmp && (
          <table className="w-full">
            <thead><tr className="text-left text-mist-400"><th className="py-1">Metric</th><th>IMPOSSIBLE (Relate)</th><th>Baseline (no graph)</th></tr></thead>
            <tbody>
              {[
                ['Outcome', cmp.impossible.outcome, cmp.baseline.outcome],
                ['Initial hard-constraint violations', cmp.impossible.initial_violations, cmp.baseline.initial_violations],
                ['Invalid agreements blocked', cmp.impossible.invalid_agreements_blocked, cmp.baseline.invalid_agreements_blocked],
                ['Negotiation rounds', cmp.impossible.rounds, cmp.baseline.rounds],
                ['Unfulfilled priority orders', cmp.impossible.unfulfilled_priority_orders ?? '-', cmp.baseline.unfulfilled_priority_orders ?? '-'],
                ['Spend', money(cmp.impossible.spend), money(cmp.baseline.spend)],
                ['Objective (spend + penalties + lost value)', cmp.impossible.objective?.toLocaleString() ?? '-', cmp.baseline.objective?.toLocaleString() ?? '-'],
                ['Proves infeasibility', cmp.impossible.proven_infeasible ? 'yes' : 'no', 'no'],
                ['Time to verified decision', `${cmp.impossible.time_to_verified_decision_ms} ms`, `${cmp.baseline.time_to_verified_decision_ms} ms`],
              ].map(([k, a, b]) => (
                <tr key={k as string} className="border-t border-ink-700/50"><td className="py-1 text-mist-400">{k}</td><td className="text-white font-semibold">{String(a)}</td><td className="text-mist-200">{String(b)}</td></tr>
              ))}
            </tbody>
          </table>
        )}
        {cmp && <p className="text-mist-400 mt-1.5">The baseline is faster per decision (no database or solver). The comparison reports measured values whichever way they fall.</p>}
      </section>
    </div>
  )
}
