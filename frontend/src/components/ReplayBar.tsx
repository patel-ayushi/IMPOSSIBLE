import { ChevronLeft, ChevronRight, Pause, Play, SkipBack, SkipForward, X } from 'lucide-react'
import type { GraphEvent } from '../lib/api'
import { narrate } from '../lib/story'

interface R { on: boolean; cursor: number; playing: boolean; speed: number }

// key moments a viewer wants to jump between (all are recorded event types)
const KEY: Record<string, { label: string; color: string }> = {
  CHAOS_INJECTED: { label: 'disruption', color: '#fb7185' },
  IMPACT_ANALYSIS: { label: 'impact', color: '#a78bfa' },
  CONFLICT_DETECTED: { label: 'conflict', color: '#f43f5e' },
  AGREEMENT_BLOCKED: { label: 'blocked', color: '#f43f5e' },
  DEPENDENCY_ANALYSIS: { label: 'traversal', color: '#8b5cf6' },
  OBJECTION: { label: 'objection', color: '#f59e0b' },
  COMMITTED: { label: 'agreement', color: '#10b981' },
  INFEASIBLE: { label: 'infeasible', color: '#f43f5e' },
  PLAN_FULFILLED: { label: 'executed', color: '#22d3ee' },
}

export default function ReplayBar({ events, replay, onChange }: { events: GraphEvent[]; replay: R; onChange: (r: R) => void }) {
  const seqs = events.map((e) => e.seq)
  const first = seqs[0] ?? 0
  const last = seqs[seqs.length - 1] ?? 0
  const idx = Math.max(0, events.findIndex((e) => e.seq >= replay.cursor))
  const current = events[idx]
  const line = current ? narrate(current) : null
  const keys = events.filter((e) => KEY[e.type] && !(e.type === 'CONFLICT_DETECTED' && events[events.indexOf(e) - 1]?.type === 'CONFLICT_DETECTED'))
  const go = (seq: number | undefined) => { if (seq != null) onChange({ ...replay, cursor: seq, playing: false }) }
  const span = Math.max(1, last - first)
  return (
    <div className="panel px-3 py-2 border-violet/40 shrink-0" data-testid="replay-bar">
      <div className="flex items-center gap-1.5">
        <button className="btn px-2" aria-label="Previous key moment" title="Previous key moment" onClick={() => go([...keys].reverse().find((e) => e.seq < replay.cursor)?.seq ?? first)}><SkipBack size={13} /></button>
        <button className="btn px-2" aria-label="Previous event" onClick={() => go(seqs[Math.max(0, idx - 1)])}><ChevronLeft size={13} /></button>
        <button className="btn px-2" aria-label={replay.playing ? 'Pause replay' : 'Play replay'} onClick={() => onChange({ ...replay, playing: !replay.playing, cursor: !replay.playing && replay.cursor >= last ? first : replay.cursor })}>
          {replay.playing ? <Pause size={14} /> : <Play size={14} />}
        </button>
        <button className="btn px-2" aria-label="Next event" onClick={() => go(seqs[Math.min(seqs.length - 1, idx + 1)])}><ChevronRight size={13} /></button>
        <button className="btn px-2" aria-label="Next key moment" title="Next key moment" onClick={() => go(keys.find((e) => e.seq > replay.cursor)?.seq ?? last)}><SkipForward size={13} /></button>
        <div className="flex-1 min-w-0 px-1">
          <div className="relative h-3">
            {keys.map((e) => (
              <button key={e.id} title={`#${e.seq} ${KEY[e.type].label}`} aria-label={`Jump to ${KEY[e.type].label} at event ${e.seq}`} onClick={() => go(e.seq)}
                className="absolute top-0 h-3 w-1.5 -ml-[3px] rounded-sm" style={{ left: `${((e.seq - first) / span) * 100}%`, background: KEY[e.type].color }} />
            ))}
          </div>
          <input type="range" min={first} max={last} value={replay.cursor} aria-label="Replay position"
            onChange={(e) => {
              const target = Number(e.target.value)
              go(events.reduce((best, ev) => (ev.seq <= target ? ev.seq : best), first))
            }} className="w-full accent-violet-500" />
        </div>
        <select aria-label="Replay speed" className="bg-ink-800 border border-ink-600 rounded-lg px-2 py-1 text-xs" value={replay.speed}
          onChange={(e) => onChange({ ...replay, speed: Number(e.target.value) })}>
          {[0.5, 1, 2, 4].map((s) => <option key={s} value={s}>{s}x</option>)}
        </select>
        <button className="btn px-2" aria-label="Exit replay" onClick={() => onChange({ ...replay, on: false, playing: false })}><X size={14} /></button>
      </div>
      <div className="mt-1 text-[11.5px] text-mist-200 truncate" data-testid="replay-caption" title={line?.text ?? current?.summary}>
        <span className="mono text-mist-400">#{replay.cursor} · {idx + 1}/{events.length}</span>{' '}
        {current?.agent && <b>{current.agent} </b>}{line?.text ?? current?.summary}
      </div>
    </div>
  )
}
