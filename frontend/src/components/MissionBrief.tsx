import { Target, CheckCircle2, AlertTriangle, XCircle, Loader2 } from 'lucide-react'
import type { RunInfo, ScenarioState } from '../lib/api'
import type { RunView } from '../lib/derive'

export function OutcomeBadge({ outcome, running }: { outcome: string | null; running?: boolean }) {
  if (running && !outcome) return <span className="chip text-amber border-amber/40"><Loader2 size={11} className="animate-spin" /> negotiating</span>
  if (outcome === 'FEASIBLE') return <span className="chip text-ok border-ok/50 bg-ok/10"><CheckCircle2 size={11} /> verified agreement</span>
  if (outcome === 'INFEASIBLE') return <span className="chip text-danger border-danger/50 bg-danger/10"><XCircle size={11} /> proven infeasible</span>
  if (outcome) return <span className="chip text-amber border-amber/40"><AlertTriangle size={11} /> {outcome.toLowerCase()}</span>
  return <span className="chip text-mist-400 border-ink-500">ready</span>
}

export default function MissionBrief({ state, view, runInfo, historical, replaying }: { state: ScenarioState | null; view: RunView; runInfo?: RunInfo; historical?: boolean; replaying?: boolean }) {
  if (!state) return <div className="panel p-4 text-sm text-mist-400" aria-busy>Loading mission from Relate...</div>
  const s = state.scenario
  return (
    <div className="panel p-4">
      <div className="flex items-center justify-between">
        <span className="panel-title flex items-center gap-1.5"><Target size={12} /> Mission</span>
        <OutcomeBadge outcome={view.outcome} running={!!state.active?.running && !view.completed} />
      </div>
      <h1 className="mt-2 text-lg font-bold text-white leading-tight">{s.name.toUpperCase()}</h1>
      <p className="text-xs text-mist-300 mt-1 italic">{s.tagline}</p>
      <p className="text-[12.5px] text-mist-200 mt-2 leading-relaxed">{s.objective}</p>
      <ul className="mt-2 space-y-1">
        {s.briefing.map((b) => <li key={b} className="text-[11.5px] text-mist-400 leading-snug pl-3 relative before:content-[''] before:absolute before:left-0 before:top-[7px] before:h-1 before:w-1 before:rounded-full before:bg-violet">{b}</li>)}
      </ul>
      <div className="mt-3 grid grid-cols-3 gap-2 text-center">
        <Stat label="Round" value={view.round || '-'} />
        <Stat label="Conflicts found" value={view.conflicts} tone={view.openConflicts ? 'text-danger' : view.conflicts ? 'text-amber' : undefined} />
        <Stat label="State v" value={s.version} />
      </div>
      {view.phase && <div className="mt-2 text-[11px] mono text-cyan truncate" title={view.phase}>▸ {view.phase}</div>}
      {runInfo && <div className="mt-1 text-[10.5px] text-mist-400 truncate" title={runInfo.trigger}>{runInfo.key} · {runInfo.trigger} · {runInfo.mode === 'llm' ? 'LLM-assisted' : 'policy-driven'}</div>}
      {replaying && <div className="mt-1 text-[10.5px] text-cyan">Replaying recorded events: agent cards, graph and resources show that moment.</div>}
      {historical && !replaying && <div className="mt-1 text-[10.5px] text-amber">Viewing an older run as it ended. Pick the latest run to see the live state.</div>}
    </div>
  )
}

function Stat({ label, value, tone }: { label: string; value: string | number; tone?: string }) {
  return (
    <div className="rounded-lg bg-ink-900/70 border border-ink-600/40 py-1.5">
      <div className={`text-base font-bold ${tone ?? 'text-white'}`}>{value}</div>
      <div className="text-[9.5px] uppercase tracking-wider text-mist-400">{label}</div>
    </div>
  )
}
