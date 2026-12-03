import { Pause, Play, RotateCcw, SkipForward, History, Zap, Database, Radio, Compass } from 'lucide-react'
import type { ScenarioListItem, ScenarioState } from '../lib/api'
import type { RunView } from '../lib/derive'
import type { Pace } from '../App'

interface Props {
  scenarios: ScenarioListItem[]; sid: string; onSid: (s: string) => void; state: ScenarioState | null; view: RunView
  running: boolean; paused: boolean; busy: boolean; pace: Pace; onPace: (p: Pace) => void; mode: 'policy' | 'llm'; onMode: (m: 'policy' | 'llm') => void
  connected: boolean; runKeys: string[]; activeRunKey: string | null; onRun: (k: string | null) => void; canReplay: boolean
  actions: { initialize: () => void; start: () => void; pause: () => void; resume: () => void; step: () => void; replay: () => void }
  onTour: () => void; tourOpen: boolean
}

const DIFF_COLOR: Record<string, string> = { Medium: 'text-cyan border-cyan/40', Hard: 'text-amber border-amber/40', Expert: 'text-danger border-danger/40' }

export default function TopBar(p: Props) {
  const current = p.scenarios.find((s) => s.id === p.sid)
  return (
    <header className="flex flex-wrap items-center gap-3 px-4 py-2.5 border-b border-ink-600/40 bg-ink-900/80 backdrop-blur">
      <div className="flex items-center gap-2.5 mr-2">
        <svg width="30" height="30" viewBox="0 0 64 64" aria-hidden><path d="M14 46 L32 14 L50 46 Z" fill="none" stroke="#8b5cf6" strokeWidth="5" strokeLinejoin="round" /><circle cx="32" cy="36" r="5" fill="#22d3ee" /></svg>
        <div>
          <div className="text-[17px] font-extrabold tracking-[0.18em] text-white leading-none">IMPOSSIBLE</div>
          <div className="text-[10.5px] text-mist-400 tracking-wide mt-0.5">Five AI agents. Conflicting promises. One shared reality.</div>
        </div>
      </div>

      <label className="flex items-center gap-2 text-xs text-mist-400">
        <span className="sr-only">Mission</span>
        <select
          aria-label="Select mission"
          className="bg-ink-800 border border-ink-600 rounded-lg px-2.5 py-1.5 text-sm text-mist-200 min-w-[230px]"
          value={p.sid} onChange={(e) => p.onSid(e.target.value)} disabled={p.running}
        >
          {p.scenarios.map((s) => <option key={s.id} value={s.id}>{s.name} · {s.difficulty}</option>)}
        </select>
      </label>
      {current && <span className={`chip ${DIFF_COLOR[current.difficulty] ?? ''}`}>{current.difficulty}</span>}

      <div className="flex items-center gap-1.5 ml-auto flex-wrap">
        <button className="btn" onClick={p.actions.initialize} disabled={p.busy} title="Re-seed this scenario into Relate (cancels any run)">
          <RotateCcw size={14} /> Reset scenario
        </button>
        <button className="btn btn-primary px-4" onClick={p.actions.start} disabled={p.running || p.busy || p.state?.scenario.status === 'FULFILLED'}
          data-testid="unleash" title={p.state?.scenario.status === 'FULFILLED' ? 'Plan already executed - press Reset to start a new shift' : 'Start a new negotiation from the current graph state'}>
          <Zap size={15} /> UNLEASH THE AGENTS
        </button>
        {p.running && !p.paused && <button className="btn" onClick={p.actions.pause} aria-label="Pause"><Pause size={14} /> Pause</button>}
        {p.running && p.paused && <button className="btn" onClick={p.actions.resume} aria-label="Resume"><Play size={14} /> Resume</button>}
        <button className="btn" onClick={p.actions.step} disabled={!p.running} title="Execute exactly one workflow node, then pause"><SkipForward size={14} /> Step</button>
        <button className="btn" onClick={p.actions.replay} disabled={!p.canReplay} data-testid="replay" title="Replay the selected run (and the disruption that caused it) from the events persisted in Relate"><History size={14} /> Replay</button>
        <button className={`btn ${p.tourOpen ? 'border-violet text-white' : ''}`} onClick={p.onTour} aria-pressed={p.tourOpen} data-testid="tour-toggle" title="A 7-step guided explanation using this scenario's real data"><Compass size={14} /> Judge tour</button>

        <select aria-label="Display pacing" className="bg-ink-800 border border-ink-600 rounded-lg px-2 py-1.5 text-xs" value={p.pace}
          onChange={(e) => p.onPace(Number(e.target.value) as Pace)}>
          <option value={0}>Instant</option>
          <option value={0.45}>Watchable</option>
          <option value={1.1}>Cinematic</option>
        </select>
        <select aria-label="Negotiation mode" className="bg-ink-800 border border-ink-600 rounded-lg px-2 py-1.5 text-xs" value={p.mode}
          onChange={(e) => p.onMode(e.target.value as 'policy' | 'llm')}>
          <option value="policy">Policy-driven</option>
          <option value="llm" disabled={!p.state?.llm_available}>LLM-assisted{p.state?.llm_available ? '' : ' (no API key)'}</option>
        </select>
        {p.runKeys.length > 0 && (
          <select aria-label="Run" title="Pick a run to inspect; older runs are shown as they stood when they ended" className="bg-ink-800 border border-ink-600 rounded-lg px-2 py-1.5 text-xs mono" value={p.activeRunKey ?? ''}
            onChange={(e) => p.onRun(e.target.value || null)}>
            {p.runKeys.map((k) => <option key={k} value={k}>{k}</option>)}
          </select>
        )}
        <span className={`chip ${p.connected ? 'text-ok border-ok/40' : 'text-mist-400 border-ink-500'}`} title="Server-Sent Events stream from the backend">
          <Radio size={11} /> {p.connected ? 'live' : 'offline'}
        </span>
        <span className="chip text-violet border-violet/40" title="Persistent Relate store">
          <Database size={11} /> Relate v{p.state?.scenario.version ?? '-'}
        </span>
      </div>
    </header>
  )
}
