import { useEffect, useMemo, useRef, useState } from 'react'
import cytoscape, { type Core, type EventObject } from 'cytoscape'
import { Maximize2, Minimize2, Network, ZoomIn, ZoomOut, Scan } from 'lucide-react'
import type { GraphSnapshot } from '../lib/api'
import { applyLens, layoutGraph, type Lens, type LayoutOptions } from '../lib/layout'

const STATUS_FILL: Record<string, string> = {
  PROPOSED: '#1e293b', CONFLICTED: '#4c0519', NEGOTIATING: '#451a03', ACCEPTED: '#064e3b', REJECTED: '#111827', SUPERSEDED: '#111827', FULFILLED: '#083344',
}
const STATUS_BORDER: Record<string, string> = {
  CONFLICTED: '#f43f5e', NEGOTIATING: '#f59e0b', ACCEPTED: '#10b981', REJECTED: '#374151', SUPERSEDED: '#374151', FULFILLED: '#22d3ee',
}

const STYLE: any[] = [
  { selector: 'node', style: { label: 'data(caption)', color: '#e2e8f5', 'font-size': 11, 'font-family': 'Inter, sans-serif', 'text-valign': 'bottom', 'text-margin-y': 5,
    'text-wrap': 'ellipsis', 'text-max-width': '110px', 'min-zoomed-font-size': 6, 'text-background-color': '#0b1020', 'text-background-opacity': 0.75, 'text-background-padding': '2px',
    'text-background-shape': 'roundrectangle', 'transition-property': 'background-color, border-color, opacity, border-width', 'transition-duration': 350 } },
  { selector: 'node[kind = "Agent"]', style: { shape: 'round-rectangle', width: 104, height: 44, 'background-color': 'data(color)', 'background-opacity': 0.16, 'border-width': 2, 'border-color': 'data(color)', 'text-valign': 'center', 'text-margin-y': 0, 'font-size': 14, 'font-weight': 800, color: 'data(color)', 'text-background-opacity': 0 } },
  { selector: 'node[kind = "Commitment"]', style: { shape: 'round-rectangle', width: 28, height: 28, 'background-color': '#1e293b', 'border-width': 2.5, 'border-color': 'data(color)', 'font-size': 10 } },
  ...Object.entries(STATUS_FILL).map(([s, c]) => ({ selector: `node[kind = "Commitment"][status = "${s}"]`, style: { 'background-color': c, ...(STATUS_BORDER[s] ? { 'border-color': STATUS_BORDER[s] } : {}) } })),
  { selector: 'node[kind = "Commitment"][status = "REJECTED"], node[kind = "Commitment"][status = "SUPERSEDED"]', style: { opacity: 0.35 } },
  { selector: 'node[kind = "Commitment"][status = "CONFLICTED"]', style: { 'border-width': 3.5 } },
  { selector: 'node[kind = "Commitment"][?revised]', style: { 'border-style': 'double', 'border-width': 5 } },
  { selector: 'node[kind = "Commitment"][?atRisk]', style: { 'border-color': '#fb923c', 'border-style': 'dashed', 'border-width': 4, color: '#fdba74' } },
  { selector: 'node[kind = "Truck"]', style: { shape: 'hexagon', width: 38, height: 34, 'background-color': '#0e7490', 'border-color': '#22d3ee', 'border-width': 1.5 } },
  { selector: 'node[kind = "Truck"][?inactive]', style: { 'background-color': '#3f3f46', 'border-color': '#f43f5e', 'border-style': 'dashed', opacity: 0.8, color: '#fda4af' } },
  { selector: 'node[kind = "InventoryLot"]', style: { shape: 'barrel', width: 34, height: 34, 'background-color': '#065f46', 'border-color': '#34d399', 'border-width': 1.5 } },
  { selector: 'node[kind = "Supplier"]', style: { shape: 'diamond', width: 36, height: 36, 'background-color': '#4c1d95', 'border-color': '#a78bfa', 'border-width': 1.5 } },
  { selector: 'node[kind = "Budget"]', style: { shape: 'star', width: 38, height: 38, 'background-color': '#78350f', 'border-color': '#fbbf24', 'border-width': 1.5 } },
  { selector: 'node[kind = "CustomerOrder"]', style: { shape: 'ellipse', width: 34, height: 34, 'background-color': '#831843', 'border-color': '#f472b6', 'border-width': 1.5, 'text-valign': 'top', 'text-margin-y': -5 } },
  { selector: 'node[kind = "Conflict"]', style: { shape: 'octagon', width: 34, height: 34, 'background-color': '#881337', 'border-color': '#f43f5e', 'border-width': 2, color: '#fda4af', 'font-weight': 700, 'text-valign': 'center', 'text-halign': 'right', 'text-margin-x': 7, 'text-margin-y': 0, 'text-max-width': '170px' } },
  { selector: 'node[kind = "Conflict"][status = "RESOLVED"]', style: { 'background-color': '#064e3b', 'border-color': '#10b981', color: '#6ee7b7' } },
  { selector: 'node.pulse', style: { 'border-width': 6 } },
  { selector: 'edge', style: { width: 1.2, 'curve-style': 'bezier', 'line-color': '#3a4870', 'target-arrow-shape': 'triangle', 'target-arrow-color': '#3a4870', 'arrow-scale': 0.7, opacity: 0.55, 'transition-property': 'line-color, opacity, width', 'transition-duration': 300 } },
  { selector: 'edge[type = "COMMITMENT_ALLOCATES_RESOURCE"]', style: { 'line-color': '#155e75', 'target-arrow-color': '#155e75', opacity: 0.3 } },
  { selector: 'edge[type = "FOR_ORDER"]', style: { 'line-color': '#4a2040', 'target-arrow-color': '#4a2040', opacity: 0.3 } },
  { selector: 'edge[type = "COMMITMENT_DEPENDS_ON"]', style: { 'line-color': '#8b5cf6', 'target-arrow-color': '#8b5cf6', 'line-style': 'dashed', opacity: 0.6 } },
  { selector: 'edge[type = "COMMITMENT_CONFLICTS_WITH"]', style: { 'line-color': '#f43f5e', 'target-arrow-shape': 'none', width: 3, opacity: 0.9, 'curve-style': 'unbundled-bezier', 'control-point-distances': 40 } },
  { selector: 'edge[type = "COMMITMENT_CONFLICTS_WITH"][?resolved]', style: { 'line-color': '#10b981', 'line-style': 'dotted', width: 1.5, opacity: 0.45 } },
  { selector: 'edge[type = "CONFLICT_INVOLVES"], edge[type = "CONFLICT_ON_RESOURCE"]', style: { 'line-color': '#be123c', 'target-arrow-color': '#be123c', 'line-style': 'dotted', opacity: 0.5 } },
  { selector: 'edge[type = "COMMITMENT_SUPERSEDES"]', style: { 'line-color': '#10b981', 'target-arrow-color': '#10b981', 'line-style': 'dotted', opacity: 0.7 } },
  { selector: '.faded', style: { opacity: 0.07 } },
  { selector: 'node.entering', style: { opacity: 0 } },
  { selector: 'node.focus', style: { 'border-width': 4, 'border-color': '#22d3ee' } },
  { selector: 'edge.focus', style: { opacity: 1, width: 3 } },
  { selector: 'edge.picked', style: { opacity: 1, width: 4, 'line-color': '#22d3ee', 'target-arrow-color': '#22d3ee' } },
]

const LENSES: { id: Lens; label: string; hint: string }[] = [
  { id: 'full', label: 'full graph', hint: 'Every node and relationship of this run' },
  { id: 'conflicts', label: 'conflicts', hint: 'Conflicts, the commitments they involve, and everything that depends on them' },
  { id: 'agreement', label: 'agreement', hint: 'Accepted / fulfilled commitments and the resources they hold' },
  { id: 'disruption', label: 'disruption', hint: 'Commitments a disruption put at risk, their dependency chain, and resources out of service' },
]

interface Tip { x: number; y: number; title: string; body?: string; status?: string; edge?: boolean }
interface Props {
  snapshot: GraphSnapshot | null; onInspect: (id: string) => void; outcome: string | null; phase: string | null; running: boolean
  highlight?: string[]; onClearHighlight?: () => void; onHighlight?: (ids: string[]) => void
  focus?: boolean; onFocus?: () => void; context?: string | null
}

export default function GraphView({ snapshot, onInspect, outcome, phase, running, highlight, onClearHighlight, focus, onFocus, context }: Props) {
  const host = useRef<HTMLDivElement>(null)
  const cy = useRef<Core | null>(null)
  const [opts, setOpts] = useState<LayoutOptions>({ showRejected: true, showAllocations: true, showDependencies: true })
  const [lens, setLens] = useState<Lens>('full')
  const [tip, setTip] = useState<Tip | null>(null)
  const [picked, setPicked] = useState<Tip | null>(null)
  const userMoved = useRef(false)
  const lastIds = useRef('')
  const highlightRef = useRef<string[] | undefined>(highlight)
  highlightRef.current = highlight
  const reduced = useMemo(() => typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches, [])

  /** Re-apply the persistent highlight (or clear focus styling). Returns the highlighted nodes. */
  const applyHighlight = (c: Core) => {
    c.elements().removeClass('faded focus')
    const ids = new Set(highlightRef.current ?? [])
    if (!ids.size) return c.collection()
    const hit = c.nodes().filter((n) => ids.has(n.id()))
    if (hit.empty()) return hit // ids from another run/scenario: never fade the whole graph
    const lit = hit.union(hit.edgesWith(hit))
    c.elements().not(lit).addClass('faded')
    lit.addClass('focus')
    return hit
  }

  const fit = (c: Core, animate = false) => {
    if (!c.nodes().length) return
    if (animate && !reduced) c.animate({ fit: { eles: c.elements(), padding: 36 } }, { duration: 350 })
    else c.fit(undefined, 36)
  }

  useEffect(() => {
    if (!host.current) return
    const c = cytoscape({ container: host.current, style: STYLE, minZoom: 0.15, maxZoom: 3, wheelSensitivity: 0.25, boxSelectionEnabled: false })
    const pos = (e: EventObject) => ({ x: e.renderedPosition?.x ?? 0, y: e.renderedPosition?.y ?? 0 })
    c.on('tap', 'node', (e) => onInspect(e.target.id()))
    c.on('tap', 'edge', (e) => {
      c.edges().removeClass('picked'); e.target.addClass('picked')
      setPicked({ ...pos(e), title: e.target.data('type').replaceAll('_', ' ').toLowerCase(), body: e.target.data('info'), edge: true })
    })
    c.on('tap', (e) => { if (e.target === c) { setPicked(null); c.edges().removeClass('picked') } })
    c.on('mouseover', 'node', (e) => {
      const n = e.target
      setTip({ ...pos(e), title: n.data('caption'), body: n.data('description'), status: n.data('status') })
      // a commitment's whole dependency chain (both directions), otherwise the direct neighbourhood
      let lit = n.closedNeighborhood()
      if (n.data('kind') === 'Commitment') {
        const dep = c.edges('[type = "COMMITMENT_DEPENDS_ON"]')
        let chain = n.collection()
        let frontier = n.collection()
        while (frontier.nonempty()) {
          const next = frontier.connectedEdges().intersection(dep).connectedNodes().difference(chain)
          chain = chain.union(next); frontier = next
        }
        lit = lit.union(chain).union(chain.edgesWith(chain))
      }
      c.elements().not(lit).addClass('faded')
      lit.addClass('focus')
    })
    c.on('mouseout', 'node', () => { setTip(null); applyHighlight(c) })
    c.on('mouseover', 'edge', (e) => setTip({ ...pos(e), title: e.target.data('type').replaceAll('_', ' ').toLowerCase(), body: e.target.data('info'), edge: true }))
    c.on('mouseout', 'edge', () => setTip(null))
    // the camera is "the user's" after a wheel zoom or a drag of more than a few pixels (a plain click does not count)
    let down: { x: number; y: number } | null = null
    const wheel = () => { userMoved.current = true }
    const pd = (e: PointerEvent) => { down = { x: e.clientX, y: e.clientY } }
    const pu = (e: PointerEvent) => { if (down && Math.hypot(e.clientX - down.x, e.clientY - down.y) > 6) userMoved.current = true; down = null }
    const el = host.current
    el.addEventListener('wheel', wheel, { passive: true })
    el.addEventListener('pointerdown', pd)
    window.addEventListener('pointerup', pu)
    cy.current = c
    const ro = new ResizeObserver(() => { c.resize(); if (!userMoved.current) { c.stop(true, true); fit(c) } })
    ro.observe(el)
    return () => {
      ro.disconnect(); el.removeEventListener('wheel', wheel); el.removeEventListener('pointerdown', pd); window.removeEventListener('pointerup', pu)
      c.destroy(); cy.current = null
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [onInspect])

  const lensed = useMemo(() => (snapshot ? applyLens(snapshot, lens) : null), [snapshot, lens])
  const laid = useMemo(() => (lensed ? layoutGraph(lensed, opts) : null), [lensed, opts])

  useEffect(() => {
    const c = cy.current
    if (!c || !laid) return
    const wanted = new Set([...laid.nodes.map((n) => n.id), ...laid.edges.map((e) => e.id)])
    c.batch(() => {
      c.elements().forEach((el) => { if (!wanted.has(el.id())) el.remove() })
      for (const n of laid.nodes) {
        const ex = c.getElementById(n.id)
        if (ex.nonempty()) { ex.data(n.data); ex.position(n.position) }
        else c.add({ group: 'nodes', data: { id: n.id, ...n.data }, position: n.position, classes: reduced ? '' : 'entering' })
      }
      for (const e of laid.edges) {
        const ex = c.getElementById(e.id)
        if (ex.empty()) c.add({ group: 'edges', data: { id: e.id, source: e.source, target: e.target, ...e.data } })
        else ex.data(e.data)
      }
    })
    if (!reduced) requestAnimationFrame(() => { if (cy.current === c && !c.destroyed()) c.nodes('.entering').removeClass('entering') }) // fades in via the opacity transition
    // auto-fit whenever the set of nodes changes, unless the user has zoomed or panned since
    const ids = laid.nodes.map((n) => n.id).join('|')
    if (ids !== lastIds.current) {
      const firstDraw = lastIds.current === ''
      lastIds.current = ids
      if (!userMoved.current && !(highlightRef.current ?? []).length) {
        c.stop(true, true); fit(c, !firstDraw)
        // the surrounding layout may still be settling (e.g. the replay bar just appeared): re-fit once it has
        setTimeout(() => { if (cy.current === c && !c.destroyed() && !userMoved.current && !(highlightRef.current ?? []).length) { c.stop(true, true); fit(c) } }, 450)
      }
    }
  }, [laid, reduced])

  // persistent highlight (blast radius); the camera only moves when the highlight itself changes
  const fittedHighlight = useRef('')
  useEffect(() => {
    const c = cy.current
    if (!c) return
    const hit = applyHighlight(c)
    const key = (highlight ?? []).join('|')
    if (key && key !== fittedHighlight.current && hit.nonempty()) {
      c.animate({ fit: { eles: hit, padding: 60 } }, { duration: reduced ? 0 : 450 })
    }
    fittedHighlight.current = key
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [highlight, laid, reduced])

  // pulse conflicted commitments while conflicts are open (driven by backend status only)
  useEffect(() => {
    const c = cy.current
    if (!c || reduced) return
    const id = setInterval(() => { c.nodes('[status = "CONFLICTED"], node[kind = "Conflict"][status = "OPEN"]').toggleClass('pulse') }, 650)
    return () => clearInterval(id)
  }, [reduced])

  // a new run or lens starts with a fresh camera
  useEffect(() => { userMoved.current = false; setPicked(null) }, [snapshot?.run, lens])
  useEffect(() => {
    const c = cy.current
    if (!c) return
    userMoved.current = false
    const t = setTimeout(() => { if (cy.current === c && !c.destroyed()) fit(c, true) }, 60)
    return () => clearTimeout(t)
  }, [focus]) // eslint-disable-line react-hooks/exhaustive-deps

  const counts = useMemo(() => {
    const out = { n: snapshot?.nodes.length ?? 0, e: snapshot?.edges.length ?? 0, shownN: laid?.nodes.length ?? 0, open: 0, conflicted: 0, accepted: 0, revised: 0, rejected: 0, risk: 0, fulfilled: 0 }
    for (const n of snapshot?.nodes ?? []) {
      if (n.label === 'Conflict' && n.props.status === 'OPEN') out.open++
      if (n.label !== 'Commitment') continue
      const s = n.props.status
      if (s === 'CONFLICTED') out.conflicted++
      if (s === 'ACCEPTED') out.accepted++
      if (s === 'FULFILLED') out.fulfilled++
      if (s === 'REJECTED' || s === 'SUPERSEDED') out.rejected++
      if ((n.props.version ?? 1) > 1 && ['ACCEPTED', 'FULFILLED'].includes(s)) out.revised++
      if (n.props.at_risk) out.risk++
    }
    return out
  }, [snapshot, laid])

  const zoom = (f: number) => { const c = cy.current; if (!c) return; userMoved.current = true; c.zoom({ level: c.zoom() * f, renderedPosition: { x: c.width() / 2, y: c.height() / 2 } }) }
  const shown = picked ?? tip
  return (
    <div className="absolute inset-0 flex flex-col">
      <div className="flex flex-wrap items-start justify-between gap-2 px-3 pt-3 pb-1">
        <div className="min-w-0">
          <div className="panel-title flex items-center gap-1.5"><Network size={12} /> Commitment graph · live from Relate</div>
          <div className="flex items-center gap-1.5 mt-0.5 flex-wrap">
            <span className="text-[11px] text-mist-400 mono" data-testid="graph-counts">
              {snapshot ? `${counts.n} nodes · ${counts.e} relationships${lens !== 'full' ? ` · showing ${counts.shownN}` : ''}${snapshot.at_seq != null ? ` · as of event #${snapshot.at_seq}` : ''}` : 'loading...'}
            </span>
            {counts.open > 0 && <span className="chip text-danger border-danger/50 bg-danger/10" data-testid="open-conflicts">{counts.open} open conflict{counts.open > 1 ? 's' : ''}</span>}
            {outcome === 'FEASIBLE' && counts.open === 0 && <span className="chip text-ok border-ok/50 bg-ok/10">all conflicts resolved · verified</span>}
            {counts.risk > 0 && <span className="chip text-orange-300 border-orange-400/50 bg-orange-400/10" data-testid="at-risk">{counts.risk} at risk</span>}
            {counts.accepted + counts.fulfilled > 0 && <span className="chip text-mist-300 border-ink-500">{counts.accepted} accepted{counts.fulfilled ? ` · ${counts.fulfilled} fulfilled` : ''}{counts.revised ? ` · ${counts.revised} revised` : ''}{counts.rejected ? ` · ${counts.rejected} rejected/superseded` : ''}</span>}
            {running && phase && <span className="text-[11px] mono text-cyan">▸ {phase}</span>}
            {!!highlight?.length && <button className="chip text-violet border-violet/50 bg-violet/10" onClick={onClearHighlight} data-testid="clear-highlight">highlighting blast radius · clear</button>}
          </div>
          {context && <div className="text-[10.5px] text-cyan mt-0.5" data-testid="graph-context">{context}</div>}
        </div>
        <div className="flex flex-col items-end gap-1 max-w-full">
          <div className="flex gap-1 flex-wrap justify-end" role="tablist" aria-label="Graph lens">
            {LENSES.map((l) => (
              <button key={l.id} role="tab" aria-selected={lens === l.id} title={l.hint} data-testid={`lens-${l.id}`}
                className={`chip ${lens === l.id ? 'text-white border-violet/70 bg-violet/20' : 'text-mist-400 border-ink-500'}`} onClick={() => setLens(l.id)}>{l.label}</button>
            ))}
          </div>
          <div className="flex gap-1 flex-wrap justify-end">
            {([['showRejected', 'rejected'], ['showAllocations', 'allocations'], ['showDependencies', 'dependencies']] as const).map(([k, label]) => (
              <button key={k} className={`chip ${opts[k] ? 'text-cyan border-cyan/40' : 'text-mist-400 border-ink-500'}`} aria-pressed={opts[k]}
                onClick={() => setOpts((o) => ({ ...o, [k]: !o[k] }))}>{label}</button>
            ))}
            <button className="chip text-mist-300 border-ink-500" onClick={() => zoom(1.25)} aria-label="Zoom in"><ZoomIn size={11} /></button>
            <button className="chip text-mist-300 border-ink-500" onClick={() => zoom(0.8)} aria-label="Zoom out"><ZoomOut size={11} /></button>
            <button className="chip text-mist-300 border-ink-500" onClick={() => { const c = cy.current; if (c) { userMoved.current = false; fit(c, true) } }} aria-label="Fit graph"><Scan size={10} /> fit</button>
            {onFocus && <button className="chip text-mist-300 border-ink-500" onClick={onFocus} aria-pressed={!!focus} data-testid="graph-expand" aria-label={focus ? 'Show panels' : 'Expand graph'}>
              {focus ? <><Minimize2 size={10} /> panels</> : <><Maximize2 size={10} /> expand</>}</button>}
          </div>
        </div>
      </div>
      <div className="relative flex-1 min-h-0">
        <div className="absolute inset-0">
          <div ref={host} className="w-full h-full" data-testid="graph-canvas" aria-label="Commitment graph from Relate" role="img" />
        </div>
        {laid && laid.nodes.filter((n) => n.label !== 'Agent').length === 0 && (
          <div className="absolute inset-0 grid place-items-center text-sm text-mist-400 pointer-events-none">
            {lens === 'full' ? 'No commitments yet.' : `Nothing to show in the ${lens} lens for this moment.`}
          </div>
        )}
        {shown && (
          <div className={`absolute max-w-xs panel px-3 py-2 text-xs ${picked ? '' : 'pointer-events-none'}`} data-testid="graph-tooltip"
            style={{ left: Math.min(shown.x + 14, (host.current?.clientWidth ?? 600) - 300), top: Math.max(4, shown.y + 12) }}>
            <div className="font-semibold text-white">{shown.title} {shown.status && <span className="text-mist-400 font-normal">· {shown.status.toLowerCase()}</span>}</div>
            {shown.body && <div className="text-mist-300 mt-0.5 break-words">{shown.body}</div>}
            <div className="text-mist-500 mt-1">{shown.edge ? (picked ? 'relationship in Relate · click empty space to close' : 'click to pin') : 'click to inspect the node and all its relationships'}</div>
          </div>
        )}
      </div>
      <Legend />
    </div>
  )
}

function Legend() {
  const item = (c: string, label: string, shape = 'rounded-sm', extra = '') => (
    <span className="flex items-center gap-1"><span className={`inline-block h-2.5 w-2.5 ${shape} ${extra}`} style={{ background: c }} />{label}</span>
  )
  return (
    <div className="px-3 py-1.5 border-t border-ink-600/40 flex flex-wrap gap-x-3 gap-y-1 text-[10px] text-mist-300">
      {item('#1e293b', 'proposed')}{item('#f43f5e', 'conflicted')}{item('#f59e0b', 'negotiating')}{item('#10b981', 'accepted')}
      <span className="flex items-center gap-1"><span className="inline-block h-2.5 w-2.5 rounded-sm border-[3px] border-double border-emerald-400" />revised (v2+)</span>
      <span className="flex items-center gap-1"><span className="inline-block h-2.5 w-2.5 rounded-sm border-2 border-dashed border-orange-400" />at risk</span>
      {item('#22d3ee', 'fulfilled')}{item('#374151', 'rejected / superseded')}
      <span className="text-mist-400">|</span>
      {item('#0e7490', 'truck')}{item('#065f46', 'stock lot')}{item('#4c1d95', 'supplier')}{item('#78350f', 'budget')}{item('#831843', 'order', 'rounded-full')}{item('#881337', 'conflict')}
      <span className="text-mist-400">| <span className="text-violet">- - depends on</span> · <span className="text-danger">— conflicts with</span> · <span className="text-ok">··· resolved</span> · hover = dependency chain</span>
    </div>
  )
}
