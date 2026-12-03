// Optional guided walkthrough for judges. Every number and sentence below is read from the live scenario state,
// the persisted event log, or the integrity endpoint. When a step has no data yet, it says so and offers the
// action that would produce it. It never invents results.
import { useEffect, useState } from 'react'
import { ChevronLeft, ChevronRight, Compass, X } from 'lucide-react'
import { api, clock, money, type GraphEvent, type ScenarioState } from '../lib/api'
import type { RunView } from '../lib/derive'
import { AGENT_COLOR } from '../lib/layout'
import type { Tab } from './BottomTabs'

interface Props {
  state: ScenarioState | null; view: RunView; events: GraphEvent[]; scenarioEvents: GraphEvent[]; runKey: string | null; sid: string
  onClose: () => void; onTab: (t: Tab) => void; onStart: () => void; onReplay: () => void; onHighlight: (ids: string[]) => void
  running: boolean; busy: boolean
}

export default function JudgeTour(p: Props) {
  const [step, setStep] = useState(0)
  const [integrity, setIntegrity] = useState<Awaited<ReturnType<typeof api.integrity>> | null>(null)
  useEffect(() => {
    let live = true
    api.integrity(p.sid).then((r) => { if (live) setIntegrity(r) }).catch(() => { if (live) setIntegrity(null) })
    return () => { live = false }
  }, [p.sid, p.view.outcome, p.view.fulfilled])

  const w = p.state?.world
  const ev = (t: string) => p.events.filter((e) => e.type === t)
  const conflicts = ev('CONFLICT_DETECTED')
  const blocked = ev('AGREEMENT_BLOCKED')[0]
  const dep = ev('DEPENDENCY_ANALYSIS')[0]
  const ctxEv = ev('CONTEXT_LOADED')[0]
  const offers = ev('COUNTEROFFER')
  const rejectedOffers = ev('COUNTEROFFER_REJECTED')
  const committed = ev('COMMITTED')[0]
  const infeasible = ev('INFEASIBLE')[0]
  const candidates = ev('CANDIDATE_EVALUATED').filter((e) => e.payload?.costs)
  const impact = [...p.scenarioEvents].reverse().find((e) => e.type === 'IMPACT_ANALYSIS')
  const chaos = [...p.scenarioEvents].reverse().find((e) => e.type === 'CHAOS_INJECTED')
  const disruptionRuns = p.state?.runs.filter((r) => r.trigger?.startsWith('disruption')) ?? []
  const hasRun = p.events.length > 0
  const noRun = (
    <div className="text-mist-400">No negotiation recorded for this scenario yet.{' '}
      <button className="btn btn-primary mt-1.5" disabled={p.running || p.busy} onClick={p.onStart}>Unleash the agents</button></div>
  )

  const steps: { title: string; body: React.ReactNode }[] = [
    {
      title: '1 · The business problem',
      body: !p.state || !w ? <div className="text-mist-400">Loading…</div> : (
        <>
          <p className="text-mist-200">{p.state.scenario.objective}</p>
          <ul className="mt-2 space-y-0.5">
            {Object.values(w.orders).map((o) => <li key={o.id} className="text-mist-300"><b>{o.id}</b> {o.customer}: {o.qty} units, {o.priority}, due {clock(o.due)}</li>)}
          </ul>
          <p className="mt-2 text-mist-300">{Object.values(w.trucks).length} trucks, {Object.values(w.lots).length} stock lots, {Object.values(w.suppliers).length} suppliers. Budget {money(w.budget.ceiling)} + {money(w.budget.contingency)} authorized contingency = {money(w.budget.ceiling + w.budget.contingency)} maximum.</p>
          <p className="mt-2 text-mist-400">Five agents each own one part of this (transport, procurement, warehouse, finance, customer promises). None of them can see the whole picture.</p>
        </>
      ),
    },
    {
      title: '2 · The initial conflict',
      body: !hasRun ? noRun : (
        <>
          <p className="text-mist-200">Each agent proposed what was best for itself. Together, the proposals produced <b className="text-danger">{conflicts.length} conflict(s)</b>{blocked?.payload?.violations ? <> and break <b className="text-danger">{blocked.payload.violations.length}</b> hard constraint(s)</> : null}:</p>
          <ul className="mt-1.5 space-y-0.5">{conflicts.slice(0, 6).map((c) => <li key={c.id} className="text-rose-200">✗ {c.summary}</li>)}</ul>
          <button className="btn mt-2" onClick={() => p.onTab('resources')}>See it on the truck timeline and budget</button>
        </>
      ),
    },
    {
      title: '3 · How Relate detects connected constraints',
      body: !hasRun ? noRun : (
        <>
          <p className="text-mist-200">Every promise is a <b>Commitment</b> node in Relate, linked to the trucks, lots, suppliers, budget and orders it uses, and to the commitments it depends on.{ctxEv?.payload?.graph ? <> This run read {ctxEv.payload.graph.nodes} nodes and {ctxEv.payload.graph.relationships} relationships.</> : null}</p>
          <p className="mt-1.5 text-mist-300">The conflicts above were found by Cypher conflict queries over those relationships, not by the agents.{dep ? <> A variable-length dependency traversal ({dep.payload?.query_ms} ms) then showed they reach {dep.payload?.orders?.length ?? 0} order(s) and the agents {(dep.payload?.agents ?? []).join(', ')}.</> : ' No dependency traversal was needed (no conflicts).'}</p>
          <div className="flex flex-wrap gap-1.5 mt-2">
            {dep?.payload?.radius?.length > 0 && <button className="btn" onClick={() => {
              const r = dep.payload.radius[0]
              p.onHighlight([r.conflict, ...r.commitments, ...r.resources.map((k: string) => `${p.sid}/${k}`), ...r.orders.map((o: string) => `${p.sid}/${o}`)])
            }}>Highlight the first conflict's reach</button>}
            <button className="btn" onClick={() => p.onTab('evidence')}>Run the Cypher queries yourself</button>
          </div>
        </>
      ),
    },
    {
      title: '4 · How the five agents negotiate',
      body: !hasRun ? noRun : (
        <>
          <p className="text-mist-200">The graph and the solver decide <i>who</i> must concede. The agents then trade concrete, typed offers. This run had <b>{offers.length}</b> accepted offer(s), <b>{rejectedOffers.length}</b> rejected by screening, over {p.view.round} round(s).</p>
          <div className="mt-2 grid grid-cols-1 gap-1">
            {Object.entries(p.view.agents).map(([code, a]) => (
              <div key={code} className="rounded-md bg-ink-900/60 px-2 py-1">
                <b style={{ color: AGENT_COLOR[code] }}>{code}</b> <span className="text-mist-400">{a.concessions.filter((c) => c.ok).length} offer(s){a.vote ? ` · vote: ${String(a.vote.verdict).toLowerCase().replaceAll('_', ' ')}` : ''}</span>
                {a.concessions.find((c) => c.ok) && <div className="text-mist-300 truncate" title={a.concessions.find((c) => c.ok)!.text}>{a.concessions.find((c) => c.ok)!.text}</div>}
              </div>
            ))}
          </div>
          <p className="mt-1.5 text-mist-400">{p.view.mode === 'llm' ? 'LLM-assisted run: offers marked LLM were chosen by Claude from the enumerated options and validated.' : 'Policy-driven run: every decision came from a deterministic agent policy. No LLM was called.'}</p>
        </>
      ),
    },
    {
      title: '5 · How the validator proves feasibility',
      body: !hasRun ? noRun : (
        <>
          {committed ? (
            <p className="text-mist-200">A CP-SAT solver may only combine options the agents actually offered ({candidates.length} candidate(s) evaluated). The candidate was re-checked by an independent validator, and the commit transaction re-ran every conflict query over the accepted commitments: <b className="text-ok">0 rows</b>. {committed.payload?.accepted} commitments were accepted.</p>
          ) : infeasible ? (
            <p className="text-mist-200">No agreement exists here, and the system <b className="text-danger">proved it</b>: the blocking constraints are {(infeasible.payload?.blocking ?? []).map((g: string) => infeasible.payload?.descriptions?.[g] ?? g).join('; ')}. Nothing was faked or committed.</p>
          ) : <p className="text-mist-400">This run has not reached a decision yet.</p>}
          {integrity && (
            <div className={`mt-2 rounded-md border px-2 py-1 ${integrity.ok ? 'border-ok/40' : 'border-amber/50'}`}>
              <div className="font-semibold text-mist-200">Live integrity check (now): {integrity.ok ? 'all checks pass' : 'attention needed'}</div>
              {integrity.checks.slice(0, 5).map((c) => <div key={c.name} className="text-mist-400"><span className={c.ok ? 'text-ok' : 'text-amber'}>{c.ok ? '✓' : '!'}</span> {c.name}</div>)}
            </div>
          )}
          <button className="btn mt-2" onClick={() => p.onTab('decision')}>Open the decision evidence</button>
        </>
      ),
    },
    {
      title: '6 · How a disruption changes the result',
      body: (
        <>
          {chaos ? (
            <>
              <p className="text-mist-200">Last disruption: <b className="text-rose-200">{chaos.summary}</b>.</p>
              {impact && <p className="mt-1 text-mist-300">Relate traced it to {impact.payload?.direct?.length ?? 0} direct and {impact.payload?.dependents?.length ?? 0} dependent commitment(s){impact.payload?.agents?.length ? ` owned by ${impact.payload.agents.join(', ')}` : ''}.{' '}
                {impact.payload?.at_risk_keys?.length ? `${impact.payload.at_risk_keys.length} were flagged at risk.` : impact.payload?.positive ? 'It relaxed a constraint, so nothing was put at risk.' : impact.payload?.base_run ? 'None were flagged at risk.' : 'There was no agreement yet to invalidate.'}</p>}
              {disruptionRuns.length > 0 && <p className="mt-1 text-mist-300">Replans triggered by disruptions in this scenario: {disruptionRuns.map((r) => `${r.key} → ${String(r.outcome ?? r.status).toLowerCase()}`).join(', ')}.</p>}
            </>
          ) : <p className="text-mist-400">No disruption has been injected in this scenario yet. Pick one in the Chaos Engine: the results depend on the new constraints, not on a script.</p>}
          <button className="btn mt-2" onClick={() => p.onTab('chaos')}>Open the Chaos Engine</button>
        </>
      ),
    },
    {
      title: '7 · How replay proves what happened',
      body: !hasRun ? noRun : (
        <>
          <p className="text-mist-200">This run is stored in Relate as <b>{p.events.length}</b> ordered events. Replay reads those events back. At each step the graph is rebuilt <i>as it was at that moment</i>, including resource values before a disruption. Nothing is re-simulated.</p>
          <button className="btn btn-primary mt-2" disabled={p.running} onClick={p.onReplay}>Replay {p.runKey}</button>
        </>
      ),
    },
  ]

  const s = steps[step]
  return (
    <aside className="fixed right-3 bottom-3 z-40 w-[min(400px,calc(100vw-24px))] max-h-[70vh] panel flex flex-col shadow-2xl border-violet/50" aria-label="Judge walkthrough" data-testid="judge-tour">
      <div className="flex items-center justify-between px-3 pt-2.5 pb-1.5 border-b border-ink-600/40">
        <span className="panel-title flex items-center gap-1.5"><Compass size={12} /> Judge tour · {p.state?.scenario.name}</span>
        <button className="text-mist-400 hover:text-white" onClick={p.onClose} aria-label="Close tour"><X size={14} /></button>
      </div>
      <div className="px-3 py-2 overflow-y-auto text-xs leading-relaxed">
        <div className="font-bold text-white text-sm mb-1.5" data-testid="tour-title">{s.title}</div>
        {s.body}
      </div>
      <div className="flex items-center justify-between px-3 py-2 border-t border-ink-600/40">
        <button className="btn" disabled={step === 0} onClick={() => setStep(step - 1)} aria-label="Previous step"><ChevronLeft size={13} /> Back</button>
        <div className="flex gap-1">{steps.map((_, i) => <button key={i} aria-label={`Step ${i + 1}`} onClick={() => setStep(i)} className={`h-1.5 w-4 rounded-full ${i === step ? 'bg-violet' : 'bg-ink-600'}`} />)}</div>
        <button className="btn" disabled={step === steps.length - 1} onClick={() => setStep(step + 1)} aria-label="Next step" data-testid="tour-next">Next <ChevronRight size={13} /></button>
      </div>
    </aside>
  )
}
