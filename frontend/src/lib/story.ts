// Plain-language narration of the persisted event log. Every sentence is built only from one recorded event
// (its type, agent, summary and payload). Nothing is scripted per scenario, and no LLM is involved: if an event
// is not in Relate, there is no sentence for it.
import type { GraphEvent } from './api'

export interface StoryLine { seq: number; id: string; agent: string | null; tone: 'info' | 'bad' | 'good' | 'warn' | 'chaos'; text: string; detail?: string }

const CONFLICT_STORY: Record<string, (p: any, summary: string) => string> = {
  TRUCK_DOUBLE_BOOKED: () => 'Two commitments booked the same truck for overlapping times.',
  TRUCK_UNAVAILABLE: () => 'A promise relies on a truck that is out of service or outside its working hours.',
  TRUCK_CAPACITY: () => 'A truck was promised more units than it can carry.',
  STOCK_OVERSUBSCRIBED: (p) => `VAULT discovered that the warehouse promised more stock than it holds${p.claimed >= 0 && p.available >= 0 ? ` (${p.claimed} reserved, ${p.available} available)` : ''}.`,
  SUPPLIER_OVERSUBSCRIBED: (p) => `NOVA ordered more than a supplier can provide${p.claimed >= 0 && p.available >= 0 ? ` (${p.claimed} vs ${p.available})` : ''}.`,
  BUDGET_EXCEEDED: (p) => `LEDGER approved each request on its own, but together they exceed the budget${p.claimed >= 0 && p.available >= 0 ? ` ($${Number(p.claimed).toLocaleString()} vs $${Number(p.available).toLocaleString()})` : ''}.`,
  DEPENDENCY_TIMING: () => 'ATLAS scheduled a departure before the goods it depends on are ready.',
  PICKUP_TOO_EARLY: () => 'NOVA planned a pickup before the supplier has the goods ready.',
  DEADLINE_MISSED: () => 'ATLAS found that a proposed shipment would miss its delivery window.',
  UNCOVERED_DEMAND: () => 'A customer promise has no stock or purchase behind it.',
  ROUTING_INVALID: () => 'A shipment uses a route or truck that cannot serve that order.',
  POLICY_VIOLATION: () => 'A proposal breaks a business policy (for example cold chain or a critical order shipped short).',
}

const money = (n: any) => (typeof n === 'number' ? `$${n.toLocaleString('en-US')}` : '-')

export function narrate(e: GraphEvent): StoryLine | null {
  const p = e.payload ?? {}
  const base = { seq: e.seq, id: e.id, agent: e.agent || null }
  switch (e.type) {
    case 'SCENARIO_INITIALIZED': return { ...base, tone: 'info', text: 'The scenario was loaded into Relate from its seed data.' }
    case 'RUN_STARTED': return { ...base, tone: 'info', text: `A new negotiation started (${p.trigger ?? 'manual'}). Agents: ${p.mode === 'llm' ? 'LLM-assisted choices, validated and with a policy fallback' : 'deterministic policies, no LLM'}.` }
    case 'CONTEXT_LOADED': return { ...base, tone: 'info', text: `Every agent read its own view of the shared graph: ${p.graph?.nodes ?? '?'} nodes and ${p.graph?.relationships ?? '?'} relationships (state v${p.version}).` + (p.impacted?.length ? ` ${p.impacted.length} commitment(s) from the previous agreement must be renegotiated; the rest carry over.` : '') }
    case 'PROPOSAL': {
      const cs: any[] = p.commitments ?? []
      const first = cs[0]?.description
      if (e.agent === 'LEDGER') return { ...base, tone: 'info', text: `LEDGER reviewed the costed requests the others wrote into the graph and approved each one individually.`, detail: e.summary }
      return { ...base, tone: 'info', text: `${e.agent} independently proposed ${cs.length} commitment(s)${first ? `, e.g. "${first}"` : ''}.`, detail: cs.some((c) => String(c.evidence ?? '').startsWith('carried over')) ? 'Some were carried over unchanged from the previous agreement.' : undefined }
    }
    case 'PERSISTED': return { ...base, tone: 'info', text: `All ${p.commitments} promises were written to Relate as commitment nodes, linked by ${p.dependencies} dependency relationships.` }
    case 'CONFLICT_DETECTED': {
      const f = CONFLICT_STORY[p.kind]
      return { ...base, tone: 'bad', text: f ? f(p, e.summary) : `Relate found a conflict: ${e.summary}`, detail: e.summary }
    }
    case 'AGREEMENT_BLOCKED':
      return { ...base, tone: 'bad', text: p.violations?.length ? `Simply accepting everyone's proposals would break ${p.violations.length} hard constraint(s), so the validator blocked it.` : 'The validator rejected a candidate plan.', detail: p.cross_check ? `Cypher conflict queries and the independent Python validator ${p.cross_check === 'match' ? 'agree' : 'differ'}.` : undefined }
    case 'AGREEMENT_CHECK': return { ...base, tone: 'good', text: 'The independent proposals already fit together: no hard constraint is violated.' }
    case 'DEPENDENCY_ANALYSIS': return { ...base, tone: 'info', text: `Following dependency relationships in the graph, the conflicts reach ${p.orders?.length ?? 0} order(s) and the agents ${(p.agents ?? []).join(', ') || 'none'}.`, detail: `Variable-length Cypher traversal in ${p.query_ms} ms.` }
    case 'PARTICIPANTS_SELECTED': return { ...base, tone: 'info', text: `${(p.participants ?? []).join(', ')} were asked to negotiate, because the graph and the solver show their promises are involved.`, detail: e.summary }
    case 'COUNTEROFFER': {
      const what = e.summary.replace(/^[A-Z]+ (concedes|offers): /, '')
      const by = p.source === 'llm' ? ' (chosen by the LLM from the allowed options, then validated)' : ''
      if (e.agent === 'LEDGER' && p.option === 'cont') return { ...base, tone: 'warn', text: `LEDGER approved an additional authorized expense: it released the contingency reserve${by}.` }
      if (e.agent === 'NOVA' && String(p.option).startsWith('sup:')) return { ...base, tone: 'warn', text: `NOVA proposed purchasing replacement inventory: ${what}${by}.` }
      return { ...base, tone: 'warn', text: p.hold ? `${e.agent} agreed to let its earlier promise be changed: ${what}${by}.` : `${e.agent} offered an alternative: ${what}${by}.` }
    }
    case 'COUNTEROFFER_REJECTED': return { ...base, tone: 'bad', text: `${e.agent}'s offer was checked and rejected before use: ${p.reason ?? 'it cannot work'}.` }
    case 'NO_NEW_OFFER': return { ...base, tone: 'info', text: `${e.agent} had no further concession to offer.` }
    case 'LLM_FALLBACK': return { ...base, tone: 'warn', text: `The LLM was unavailable or returned an invalid choice, so ${e.agent} used its deterministic policy.` }
    case 'CANDIDATE_EVALUATED':
      return p.costs
        ? { ...base, tone: 'good', text: `The CP-SAT solver combined only the offered concessions into a candidate plan (spend ${money(p.costs.spend)}), and the validator found no violation.` }
        : { ...base, tone: 'warn', text: `The concessions offered so far are not enough: ${p.withheld?.length ?? 0} more would be needed.` }
    case 'VOTE': return { ...base, tone: 'good', text: `${e.agent} ${p.verdict === 'ACCEPT' ? 'accepts' : 'accepts with reservations'}: ${p.reason}` }
    case 'OBJECTION': return { ...base, tone: 'warn', text: `LEDGER objected: a better agreement is reachable (${p.reachable?.objective?.toLocaleString?.() ?? '?'} vs ${p.current?.objective?.toLocaleString?.() ?? '?'}), so the agents were asked for more concessions.` }
    case 'DEADLOCK': return { ...base, tone: 'bad', text: p.blocking ? 'No remaining concession can help: only hard constraints block an agreement.' : 'No agent made a new concession, so negotiation stopped.' }
    case 'ROUND_LIMIT': return { ...base, tone: 'warn', text: 'The round limit was reached without an agreement.' }
    case 'COMMITTED': return { ...base, tone: 'good', text: `The agents reached an agreement that passed constraint validation. It was committed to Relate in one transaction: ${p.accepted} commitments accepted${p.revised ? `, ${p.revised} revised` : ''}.`, detail: 'Inside that transaction every conflict query was re-run over ACCEPTED commitments and returned 0 rows.' }
    case 'INFEASIBLE': return { ...base, tone: 'bad', text: 'No agreement is possible under the current rules. The system proved it and named the blocking constraints instead of faking a plan.', detail: (p.blocking ?? []).map((g: string) => p.descriptions?.[g] ?? g).join('; ') }
    case 'UNRESOLVED': return { ...base, tone: 'warn', text: 'A feasible plan exists, but the agents did not converge within the round budget. Nothing was committed.' }
    case 'EXPLANATION': return { ...base, tone: 'info', text: 'The decision explanation was generated from graph queries and solver evidence.' }
    case 'RUN_COMPLETED': return { ...base, tone: 'info', text: `Negotiation finished: ${String(p.outcome ?? '').toLowerCase()} after ${p.rounds} round(s).` }
    case 'PLAN_FULFILLED': return { ...base, tone: 'good', text: `The plan was executed: ${p.fulfilled_commitments ?? ''} commitments moved from ACCEPTED to FULFILLED${p.delivered ? ` and ${p.delivered.length} order(s) were marked delivered` : ''}.` }
    case 'CHAOS_INJECTED': return { ...base, tone: 'chaos', text: `Disruption: ${e.summary}.`, detail: p.before && Object.keys(p.before).length ? Object.keys(p.before).map((k) => `${k}: ${JSON.stringify(p.before[k])} → ${JSON.stringify(p.after?.[k])}`).join(', ') : undefined }
    case 'IMPACT_ANALYSIS': return { ...base, tone: 'chaos', text: `Relate traced the disruption from ${p.node_key ?? 'the changed node'} to ${p.direct?.length ?? 0} directly affected and ${p.dependents?.length ?? 0} dependent commitment(s)${p.agents?.length ? ` owned by ${p.agents.join(', ')}` : ''}.${!p.base_run ? ' There was no accepted agreement yet, so nothing had to be invalidated.'
       : p.positive ? ` This change relaxes a constraint: nothing was put at risk, and ${p.impacted_keys?.length ?? 0} commitment(s) are reopened so the agents can use it.`
       : ` ${(p.at_risk_keys ?? p.impacted_keys)?.length ?? 0} commitment(s) of the current agreement were flagged at risk and will be renegotiated.`}`, detail: p.invalid?.length ? `The validator confirms ${p.invalid.length} accepted assumption(s) no longer hold; every commitment of an order whose promise broke is included.` : undefined }
    case 'RUN_OUTDATED': return { ...base, tone: 'warn', text: 'The state changed during this negotiation, so its result was discarded and a replan started.' }
    case 'RUN_ABORTED': return { ...base, tone: 'bad', text: `The commit was refused (${p.reason ?? 'aborted'}). Nothing was accepted.` }
    case 'RUN_INTERRUPTED': return { ...base, tone: 'warn', text: 'The server restarted during this negotiation; the run was closed cleanly and its open commitments rejected.' }
    case 'RUN_FAILED': return { ...base, tone: 'bad', text: `The run failed: ${e.summary}` }
    case 'RUN_CANCELLED': return { ...base, tone: 'warn', text: 'The negotiation was cancelled.' }
    default: return null // PHASE and other technical markers stay in the technical transcript
  }
}
