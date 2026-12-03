import { useEffect, useMemo, useRef, useState } from 'react'
import { MessagesSquare, BookOpen, Terminal } from 'lucide-react'
import { narrate } from '../lib/story'
import type { GraphEvent } from '../lib/api'
import { EVENT_TONE } from '../lib/derive'
import { AGENT_COLOR } from '../lib/layout'

const TONE: Record<string, string> = {
  danger: 'border-danger/60 bg-danger/[0.06]', amber: 'border-amber/60 bg-amber/[0.05]', ok: 'border-ok/60 bg-ok/[0.06]',
  cyan: 'border-cyan/50', violet: 'border-violet/50',
}
const LABEL: Record<string, string> = {
  PROPOSAL: 'proposal', CONFLICT_DETECTED: 'conflict', AGREEMENT_BLOCKED: 'validator', COUNTEROFFER: 'counteroffer', COUNTEROFFER_REJECTED: 'rejected',
  CANDIDATE_EVALUATED: 'solver', VOTE: 'vote', OBJECTION: 'objection', COMMITTED: 'decision', INFEASIBLE: 'decision', UNRESOLVED: 'decision',
  DEPENDENCY_ANALYSIS: 'graph', PARTICIPANTS_SELECTED: 'graph', IMPACT_ANALYSIS: 'graph', CHAOS_INJECTED: 'chaos', CONTEXT_LOADED: 'graph',
  PERSISTED: 'graph', EXPLANATION: 'explain', RUN_STARTED: 'run', RUN_COMPLETED: 'run', DEADLOCK: 'deadlock', NO_NEW_OFFER: 'no offer',
  LLM_FALLBACK: 'llm', SCENARIO_INITIALIZED: 'seed', AGREEMENT_CHECK: 'validator', ROUND_LIMIT: 'limit', RUN_ABORTED: 'aborted', PLAN_FULFILLED: 'fulfilled', RUN_OUTDATED: 'outdated', RUN_INTERRUPTED: 'interrupted', RUN_FAILED: 'failed', RUN_CANCELLED: 'cancelled',
}
type Filter = 'all' | 'negotiation' | 'graph'
type Mode = 'story' | 'technical'
const STORY_TONE: Record<string, string> = { info: 'border-ink-500', bad: 'border-danger/70', good: 'border-ok/70', warn: 'border-amber/70', chaos: 'border-rose-400' }

export default function Transcript({ events, chaosEvents, running, replaying, cursor, mode: runMode }: { events: GraphEvent[]; chaosEvents: GraphEvent[]; running: boolean; replaying: boolean; cursor?: number | null; mode?: string | null }) {
  const [filter, setFilter] = useState<Filter>('all')
  const [view, setView] = useState<Mode>('story')
  const box = useRef<HTMLDivElement>(null)
  const merged = useMemo(() => {
    // chaosEvents = the disruption that caused this run (linked by id), already limited to the replay cursor
    const byId = new Map([...chaosEvents, ...events].map((e) => [e.id, e]))
    return [...byId.values()].filter((e) => e.type !== 'PHASE').sort((a, b) => a.seq - b.seq)
  }, [events, chaosEvents])
  const shown = merged.filter((e) => filter === 'all' || (filter === 'graph' ? ['graph', 'chaos', 'validator', 'solver'].includes(LABEL[e.type]) : !['graph'].includes(LABEL[e.type])))
  const story = useMemo(() => merged.map(narrate).filter((x): x is NonNullable<typeof x> => !!x), [merged])
  useEffect(() => { box.current?.scrollTo?.({ top: box.current.scrollHeight, behavior: 'smooth' }) }, [shown.length, story.length, view])

  return (
    <div className="panel flex-1 min-h-0 flex flex-col">
      <div className="flex items-center justify-between px-3 pt-3 pb-2 border-b border-ink-600/40">
        <span className="panel-title flex items-center gap-1.5"><MessagesSquare size={12} /> Negotiation {replaying && <span className="text-cyan">· replay</span>}</span>
        <div className="flex gap-1" role="tablist" aria-label="Transcript view">
          <button role="tab" aria-selected={view === 'story'} data-testid="view-story" className={`chip ${view === 'story' ? 'text-white border-violet/60 bg-violet/15' : 'text-mist-400 border-ink-500'}`} onClick={() => setView('story')}><BookOpen size={10} /> story</button>
          <button role="tab" aria-selected={view === 'technical'} data-testid="view-technical" className={`chip ${view === 'technical' ? 'text-white border-violet/60 bg-violet/15' : 'text-mist-400 border-ink-500'}`} onClick={() => setView('technical')}><Terminal size={10} /> technical</button>
        </div>
      </div>
      <div className="flex items-center justify-between gap-2 px-3 py-1 border-b border-ink-600/30 text-[10px]">
        <span className={`chip ${runMode === 'llm' ? 'text-violet border-violet/40' : 'text-mist-300 border-ink-500'}`} data-testid="mode-badge"
          title={runMode === 'llm' ? 'Concessions may be chosen by Claude from enumerated options; each choice is validated, and lines marked LLM came from it' : 'Every agent decision comes from a deterministic policy. No LLM is called.'}>
          {runMode === 'llm' ? 'LLM-assisted run (LLM choices are marked)' : 'policy-driven run · no LLM calls'}
        </span>
        {view === 'technical' && (
          <div className="flex gap-1" role="tablist" aria-label="Transcript filter">
            {(['all', 'negotiation', 'graph'] as Filter[]).map((f) => (
              <button key={f} role="tab" aria-selected={filter === f} className={`chip ${filter === f ? 'text-white border-violet/60 bg-violet/15' : 'text-mist-400 border-ink-500'}`} onClick={() => setFilter(f)}>{f}</button>
            ))}
          </div>
        )}
        {view === 'story' && <span className="text-mist-500">each line is one recorded event</span>}
      </div>
      <div ref={box} className="flex-1 min-h-0 overflow-y-auto px-3 py-2 space-y-1.5" aria-live={running ? 'polite' : 'off'} data-testid="transcript">
        {(view === 'story' ? story.length : shown.length) === 0 && <div className="text-sm text-mist-400 py-8 text-center">No events yet. Press <b className="text-white">UNLEASH THE AGENTS</b> to start a negotiation.</div>}
        {view === 'story' && <div data-testid="story">{story.map((l) => (
          <div key={l.id} className={`rounded-lg border-l-2 px-2.5 py-1.5 mb-1.5 bg-ink-900/40 ${STORY_TONE[l.tone]} ${cursor === l.seq ? 'ring-1 ring-cyan/70' : ''}`}>
            <div className="text-[12.5px] text-mist-100 leading-snug">
              {l.agent && <b className="mr-1" style={{ color: AGENT_COLOR[l.agent] }}>{l.agent}</b>}{l.text}
            </div>
            {l.detail && <div className="text-[11px] text-mist-400 mt-0.5">{l.detail}</div>}
            <div className="text-[9.5px] text-mist-500 mono mt-0.5">from event #{l.seq}</div>
          </div>
        ))}</div>}
        {view === 'technical' && shown.map((e) => (
          <div key={e.id} className={`rounded-lg border-l-2 px-2.5 py-1.5 bg-ink-900/40 ${TONE[EVENT_TONE[e.type]] ?? 'border-ink-500'} ${cursor === e.seq ? 'ring-1 ring-cyan/70' : ''}`}>
            <div className="flex items-center gap-2 text-[10px] text-mist-400">
              <span className="mono">#{e.seq}</span>
              <span className="uppercase tracking-wider font-semibold">{LABEL[e.type] ?? e.type.toLowerCase()}</span>
              {e.agent && <span className="font-bold" style={{ color: AGENT_COLOR[e.agent] }}>{e.agent}</span>}
              {e.payload?.source === 'llm' && <span className="chip text-violet border-violet/40">LLM</span>}
              {e.payload?.source === 'policy' && e.type === 'COUNTEROFFER' && <span className="chip text-mist-400 border-ink-500">policy</span>}
              {e.payload?.round != null && e.type === 'COUNTEROFFER' && <span>R{e.payload.round}</span>}
            </div>
            <div className="text-[12px] text-mist-200 leading-snug mt-0.5">{e.summary}</div>
            {e.payload?.rationale && <div className="text-[11px] italic text-mist-400 mt-0.5">"{e.payload.rationale}"</div>}
            {e.type === 'AGREEMENT_BLOCKED' && Array.isArray(e.payload?.violations) && (
              <ul className="mt-1 space-y-0.5">{e.payload.violations.slice(0, 5).map((v: any, i: number) => <li key={i} className="text-[11px] text-rose-300 mono">✗ {v.detail}</li>)}</ul>
            )}
            {e.type === 'CANDIDATE_EVALUATED' && e.payload?.solver_ms != null && (
              <div className="text-[10.5px] text-mist-400 mono mt-0.5">CP-SAT {e.payload.status} · {e.payload.solver_ms} ms · {e.payload.model?.variables} vars · {e.payload.enabled} offered options</div>
            )}
            {e.type === 'INFEASIBLE' && Array.isArray(e.payload?.repairs) && (
              <ul className="mt-1 space-y-0.5">{e.payload.repairs.filter((r: any) => r.feasible).map((r: any) => <li key={r.group} className="text-[11px] text-amber">↺ {r.summary}</li>)}</ul>
            )}
          </div>
        ))}
      </div>
    </div>
  )
}
