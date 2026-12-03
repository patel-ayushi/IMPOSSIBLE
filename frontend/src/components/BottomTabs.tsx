import { useEffect } from 'react'
import { Gauge, Scale, Bomb, Search, Sparkles } from 'lucide-react'
import type { GraphEvent, GraphSnapshot, ScenarioState } from '../lib/api'
import type { RunView } from '../lib/derive'
import ResourcePanel from './ResourcePanel'
import DecisionPanel from './DecisionPanel'
import ChaosPanel from './ChaosPanel'
import EvidencePanel from './EvidencePanel'
import WhyRelate from './WhyRelate'

export type Tab = 'resources' | 'decision' | 'chaos' | 'evidence' | 'why'
const TABS: { id: Tab; label: string; icon: any }[] = [
  { id: 'resources', label: 'Resources', icon: Gauge },
  { id: 'decision', label: 'Decision', icon: Scale },
  { id: 'chaos', label: 'Chaos Engine', icon: Bomb },
  { id: 'evidence', label: 'Graph Evidence', icon: Search },
  { id: 'why', label: 'Why Relate Matters', icon: Sparkles },
]

interface Props {
  sid: string; state: ScenarioState | null; snapshot: GraphSnapshot | null; runKey: string | null; view: RunView; events: GraphEvent[]
  scenarioEvents: GraphEvent[]; running: boolean; busy: boolean; onInspect: (id: string) => void
  onChaos: (b: { kind: string; target?: string | null; amount?: number | null; label?: string }) => void
  onHighlight: (ids: string[]) => void; onFulfill: () => void; isLatest: boolean
  tab: Tab; onTab: (t: Tab) => void; replaying: boolean; historical?: boolean; executing: boolean
}

export default function BottomTabs(p: Props) {
  const { tab, onTab: setTab } = p
  // jump to the decision when a live run finishes (not while scrubbing a replay)
  const done = p.view.completed && !!p.view.outcome
  useEffect(() => { if (done && !p.replaying) setTab('decision') }, [done]) // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <div className="panel h-[55%] xl:h-[38%] min-h-[260px] flex flex-col">
      <div className="flex items-center gap-1 px-2 pt-2 border-b border-ink-600/40 overflow-x-auto" role="tablist" aria-label="Detail panels">
        {TABS.map((t) => (
          <button key={t.id} role="tab" aria-selected={tab === t.id} data-testid={`tab-${t.id}`} onClick={() => setTab(t.id)}
            className={`flex items-center gap-1.5 px-3 py-2 text-[12px] font-semibold rounded-t-lg border-b-2 whitespace-nowrap ${tab === t.id ? 'border-violet text-white bg-violet/10' : 'border-transparent text-mist-400 hover:text-mist-200'}`}>
            <t.icon size={13} />{t.label}
            {t.id === 'decision' && p.view.outcome && <span className={`h-1.5 w-1.5 rounded-full ${p.view.outcome === 'FEASIBLE' ? 'bg-ok' : 'bg-danger'}`} />}
          </button>
        ))}
      </div>
      <div className="flex-1 min-h-0 overflow-y-auto" role="tabpanel">
        {tab === 'resources' && <ResourcePanel snapshot={p.snapshot} contingencyReleased={p.view.contingency} />}
        {tab === 'decision' && <DecisionPanel sid={p.sid} runKey={p.runKey} outcome={p.view.completed ? p.view.outcome : null} onChaos={p.onChaos}
          busy={p.busy || p.running} fulfilled={p.view.fulfilled || (!p.replaying && p.isLatest && p.state?.scenario.status === 'FULFILLED')} isLatest={p.isLatest}
          replaying={p.replaying} notNow={p.replaying || !!p.historical} executing={p.executing} committed={p.view.outcome === 'FEASIBLE'} view={p.view}
          radius={p.events.find((e) => e.type === 'DEPENDENCY_ANALYSIS')?.payload?.radius ?? []}
          onHighlight={(ids) => p.onHighlight(ids)} onFulfill={p.onFulfill} />}
        {tab === 'chaos' && <ChaosPanel state={p.state} running={p.running} busy={p.busy} onChaos={p.onChaos} scenarioEvents={p.scenarioEvents} />}
        {tab === 'evidence' && <EvidencePanel sid={p.sid} runKey={p.runKey} />}
        {tab === 'why' && <WhyRelate sid={p.sid} events={p.events} scenarioEvents={p.scenarioEvents} />}
      </div>
    </div>
  )
}
