import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api, runKey, type GraphEvent, type GraphSnapshot, type ScenarioListItem, type ScenarioState } from './lib/api'
import { deriveRun } from './lib/derive'
import TopBar from './components/TopBar'
import MissionBrief from './components/MissionBrief'
import AgentCards from './components/AgentCards'
import GraphView from './components/GraphView'
import Transcript from './components/Transcript'
import BottomTabs from './components/BottomTabs'
import ReplayBar from './components/ReplayBar'
import NodeDrawer from './components/NodeDrawer'
import JudgeTour from './components/JudgeTour'
import type { Tab } from './components/BottomTabs'

export type Pace = 0 | 0.45 | 1.1

export default function App() {
  const [scenarios, setScenarios] = useState<ScenarioListItem[]>([])
  const [sid, setSid] = useState<string>('last-truck')
  // Everything loaded for a scenario is tagged with that scenario, so a render right after switching can never
  // mix the previous scenario's events, graph or state into the new one.
  const [stateRaw, setState] = useState<ScenarioState | null>(null)
  const [log, setLog] = useState<{ sid: string; events: GraphEvent[] }>({ sid, events: [] })
  const [selectedRun, setSelectedRun] = useState<string | null>(null) // run key; null = follow latest
  const [snapRaw, setSnapRaw] = useState<{ sid: string; g: GraphSnapshot } | null>(null)
  const state = stateRaw?.scenario.id === sid ? stateRaw : null
  const events = log.sid === sid ? log.events : []
  const snapshot = snapRaw?.sid === sid ? snapRaw.g : null
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [pace, setPace] = useState<Pace>(0.45)
  const [mode, setMode] = useState<'policy' | 'llm'>('policy')
  const [replay, setReplay] = useState<{ on: boolean; cursor: number; playing: boolean; speed: number }>({ on: false, cursor: 0, playing: false, speed: 1 })
  const [inspect, setInspect] = useState<string | null>(null)
  const [connected, setConnected] = useState(false)
  const [highlight, setHighlight] = useState<string[]>([])
  const [tab, setTab] = useState<Tab>('resources')
  const [executing, setExecuting] = useState(false)
  const [graphFocus, setGraphFocus] = useState(false)
  const [tour, setTour] = useState(false)
  const lastSeq = useRef(0)
  const sidRef = useRef(sid)
  sidRef.current = sid

  // ---------------------------------------------------------------- loading
  const refreshState = useCallback(async () => {
    try {
      const s = await api.state(sid)
      if (sidRef.current !== sid) return // the user switched scenarios while this request was in flight
      setState(s)
      setError(null)
    } catch (e: any) {
      if (sidRef.current === sid) setError(e.message)
    }
  }, [sid])

  useEffect(() => { api.scenarios().then(setScenarios).catch((e) => setError(e.message)) }, [])

  useEffect(() => {
    setLog({ sid, events: [] }); setSnapRaw(null); setState(null); setSelectedRun(null); setHighlight([]); setReplay({ on: false, cursor: 0, playing: false, speed: 1 }); lastSeq.current = 0
    refreshState()
    const es = new EventSource(`/api/v1/scenarios/${sid}/stream?after=0`)
    es.addEventListener('open', () => setConnected(true))
    es.addEventListener('error', () => setConnected(false))
    es.addEventListener('graph-event', (msg) => {
      try {
        const ev: GraphEvent = JSON.parse((msg as MessageEvent).data)
        if (ev.seq <= lastSeq.current) return
        lastSeq.current = ev.seq
        if (ev.type === 'SCENARIO_INITIALIZED') { setLog({ sid, events: [ev] }); setSelectedRun(null); return } // reset: start a fresh log
        setLog((prev) => (prev.sid === sid ? { sid, events: [...prev.events, ev] } : { sid, events: [ev] }))
      } catch { /* ignore malformed */ }
    })
    return () => es.close()
  }, [sid, refreshState])

  // runs present in the log
  const runKeys = useMemo(() => {
    const ks: string[] = []
    for (const e of events) { const k = runKey(e.run); if (k && !ks.includes(k)) ks.push(k) }
    return ks
  }, [events])
  const activeRunKey = selectedRun ?? runKeys[runKeys.length - 1] ?? null
  const latestRunKey = runKeys[runKeys.length - 1] ?? null
  const runEvents = useMemo(() => events.filter((e) => !!e.run && runKey(e.run) === activeRunKey), [events, activeRunKey])
  const scenarioEvents = useMemo(() => events.filter((e) => !e.run), [events])
  // the disruption (and its graph impact analysis) that caused this run, linked by id in RUN_STARTED
  const causeEvents = useMemo(() => {
    const start = runEvents.find((e) => e.type === 'RUN_STARTED')
    const cause = start?.payload?.cause_event
    if (!start || !cause) return []
    const c = scenarioEvents.find((e) => e.id === cause)
    return c ? scenarioEvents.filter((e) => e.seq >= c.seq && e.seq < start.seq) : []
  }, [runEvents, scenarioEvents])
  // replay timeline = the disruption + the whole run, in persisted order
  const timeline = useMemo(() => [...causeEvents, ...runEvents].sort((a, b) => a.seq - b.seq), [causeEvents, runEvents])
  const visibleEvents = replay.on ? runEvents.filter((e) => e.seq <= replay.cursor) : runEvents
  const visibleScenarioEvents = replay.on ? scenarioEvents.filter((e) => e.seq <= replay.cursor) : scenarioEvents
  const view = useMemo(() => deriveRun(visibleEvents), [visibleEvents])
  const fullView = useMemo(() => deriveRun(runEvents), [runEvents])
  const running = !!state?.active?.running && !view.completed

  // refresh state when key lifecycle events arrive
  const lastEvent = events[events.length - 1]
  useEffect(() => {
    if (!lastEvent) return
    if (['RUN_STARTED', 'RUN_COMPLETED', 'CHAOS_INJECTED', 'SCENARIO_INITIALIZED', 'RUN_CANCELLED', 'RUN_FAILED', 'COMMITTED', 'PLAN_FULFILLED', 'RUN_INTERRUPTED'].includes(lastEvent.type)) refreshState()
    if (['RUN_STARTED', 'SCENARIO_INITIALIZED', 'CHAOS_INJECTED'].includes(lastEvent.type)) setHighlight([])
  }, [lastEvent, refreshState])

  // ---------------------------------------------------------------- graph snapshot (always from backend)
  // Which run and which moment the graph shows:
  //  - replay: the persisted state at the cursor (before the run started, the parent agreement the disruption hit)
  //  - an older run picked in the run selector: frozen at its last event (no later disruptions leak in)
  //  - the latest run: live
  const startSeq = fullView.startSeq
  const parentKey = runKey(fullView.parentRun)
  const graphRun = replay.on && startSeq != null && replay.cursor < startSeq && parentKey ? parentKey : activeRunKey
  const historical = !replay.on && !!activeRunKey && activeRunKey !== latestRunKey
  const graphAt = replay.on ? replay.cursor : historical ? (runEvents[runEvents.length - 1]?.seq ?? null) : null
  const graphTrigger = replay.on ? `r${replay.cursor}` : `${activeRunKey}:${runEvents.length}:${scenarioEvents.length}`
  useEffect(() => {
    let cancelled = false
    const t = setTimeout(async () => {
      try {
        const g = await api.graph(sid, graphRun, graphAt)
        if (!cancelled && sidRef.current === sid) setSnapRaw({ sid, g })
      } catch (e: any) { if (!cancelled) setError(e.message) }
    }, replay.on ? 120 : 220)
    return () => { cancelled = true; clearTimeout(t) }
  }, [sid, graphRun, graphAt, graphTrigger, replay.on])

  // ---------------------------------------------------------------- replay ticker
  useEffect(() => {
    if (!replay.on || !replay.playing) return
    const seqs = timeline.map((e) => e.seq)
    const idx = seqs.findIndex((s) => s > replay.cursor)
    if (idx < 0) { setReplay((r) => ({ ...r, playing: false })); return }
    const t = setTimeout(() => setReplay((r) => ({ ...r, cursor: seqs[idx] })), 700 / replay.speed)
    return () => clearTimeout(t)
  }, [replay, timeline])

  // ---------------------------------------------------------------- actions
  const act = async (fn: () => Promise<unknown>) => {
    setBusy(true)
    try { await fn(); setError(null) } catch (e: any) { setError(e.message) } finally { setBusy(false); refreshState() }
  }
  const actions = {
    initialize: () => act(async () => { setSelectedRun(null); setReplay((r) => ({ ...r, on: false })); await api.reset(sid) }),
    start: () => act(async () => { setSelectedRun(null); setReplay((r) => ({ ...r, on: false })); await api.start(sid, mode, pace) }),
    pause: () => act(() => api.control(sid, 'pause')),
    resume: () => act(() => api.control(sid, 'resume')),
    step: () => act(() => api.control(sid, 'step')),
    replay: () => {
      if (!timeline.length) return
      setTab('decision')
      setSelectedRun(activeRunKey) // pin: a run arriving mid-replay must not swap the timeline under the cursor
      setReplay({ on: true, cursor: timeline[0].seq, playing: true, speed: replay.speed })
    },
    fulfill: () => act(async () => {
      if (!activeRunKey) return
      setExecuting(true)
      try { await api.fulfill(sid, activeRunKey) } finally { setExecuting(false) }
    }),
    chaos: (body: { kind: string; target?: string | null; amount?: number | null; label?: string }) =>
      act(async () => { setSelectedRun(null); setReplay((r) => ({ ...r, on: false })); await api.chaos(sid, { ...body, pace, mode }) }),
  }

  const runInfo = state?.runs.find((r) => r.key === activeRunKey)
  const paused = state?.active?.mode === 'paused'

  return (
    <div className="min-h-full xl:h-full flex flex-col grid-bg">
      <TopBar
        scenarios={scenarios} sid={sid} onSid={setSid} state={state} view={view} running={running} paused={paused} busy={busy}
        pace={pace} onPace={setPace} mode={mode} onMode={setMode} connected={connected}
        runKeys={runKeys} activeRunKey={activeRunKey} onRun={(k) => { setSelectedRun(k); setHighlight([]); setReplay((r) => ({ ...r, on: false })) }}
        actions={actions} canReplay={!running && runEvents.length > 0} onTour={() => setTour((t) => !t)} tourOpen={tour}
      />
      {error && (
        <div role="alert" className="mx-4 mt-2 rounded-lg border border-danger/50 bg-danger/10 px-3 py-2 text-sm text-rose-200 flex justify-between">
          <span>{error}</span><button className="text-rose-300 underline" onClick={() => setError(null)}>dismiss</button>
        </div>
      )}
      <main className="xl:flex-1 xl:min-h-0 grid gap-3 p-3 grid-cols-1 md:grid-cols-[280px_minmax(0,1fr)] xl:grid-cols-[300px_minmax(0,1fr)_380px]">
        <aside className="flex flex-col gap-3 min-h-0 xl:overflow-y-auto pr-1 md:row-span-2 xl:row-span-1" aria-label="Mission and agents">
          <MissionBrief state={state} view={view} runInfo={runInfo} historical={historical} replaying={replay.on} />
          <AgentCards agents={state?.agents ?? []} view={view} />
        </aside>
        <section className={`flex flex-col gap-3 min-h-0 min-w-0 ${graphFocus ? 'h-[900px]' : 'h-[1100px] md:h-[1150px]'} xl:h-auto`}>
          <div className="panel relative flex-1 min-h-[380px] overflow-hidden">
            <GraphView key={sid} snapshot={snapshot} onInspect={setInspect} outcome={view.outcome} phase={view.phase} running={running} highlight={highlight}
              onClearHighlight={() => setHighlight([])} onHighlight={setHighlight} focus={graphFocus} onFocus={() => setGraphFocus((f) => !f)}
              context={replay.on ? (graphRun !== activeRunKey ? `replay · ${graphRun} as it stood at event #${replay.cursor} (the agreement the disruption hit)` : `replay · state at event #${replay.cursor}`) : historical ? `history · ${activeRunKey} frozen at its last event` : null} />
          </div>
          {replay.on && <ReplayBar events={timeline} replay={replay} onChange={(r) => {
            if (!r.on && activeRunKey === latestRunKey) setSelectedRun(null) // back to following the latest run
            setReplay(r)
          }} />}
          {!graphFocus && <BottomTabs
            sid={sid} state={state} snapshot={snapshot} runKey={activeRunKey} view={view} events={visibleEvents}
            scenarioEvents={visibleScenarioEvents} running={running} busy={busy} onChaos={actions.chaos} onInspect={setInspect}
            onHighlight={setHighlight} onFulfill={actions.fulfill} isLatest={!!activeRunKey && state?.scenario.accepted_run === `${sid}/${activeRunKey}`}
            tab={tab} onTab={setTab} replaying={replay.on} historical={historical} executing={executing}
          />}
        </section>
        <aside className="min-h-0 flex flex-col h-[640px] xl:h-auto md:col-start-2 xl:col-start-auto" aria-label="Negotiation transcript">
          <Transcript events={visibleEvents} chaosEvents={replay.on ? causeEvents.filter((e) => e.seq <= replay.cursor) : causeEvents} running={running} replaying={replay.on}
            cursor={replay.on ? replay.cursor : null} mode={fullView.mode} />
        </aside>
      </main>
      {tour && <JudgeTour state={state} view={fullView} events={runEvents} scenarioEvents={scenarioEvents} runKey={activeRunKey} sid={sid}
        onClose={() => setTour(false)} onTab={(t) => { setGraphFocus(false); setTab(t) }} onStart={actions.start} onReplay={actions.replay}
        onHighlight={setHighlight} running={running} busy={busy} />}
      <NodeDrawer nodeId={inspect} onClose={() => setInspect(null)} onNavigate={setInspect} notNow={replay.on || historical} />
    </div>
  )
}
