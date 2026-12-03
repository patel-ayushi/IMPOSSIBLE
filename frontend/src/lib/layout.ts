// Deterministic swimlane layout for the commitment graph. Positions depend only on node identity,
// so nodes never jump between refreshes; only backend state changes alter what is drawn.
import type { GEdge, GNode, GraphSnapshot } from './api'

export const AGENT_ORDER = ['ATLAS', 'NOVA', 'VAULT', 'LEDGER', 'PULSE'] as const
export const AGENT_COLOR: Record<string, string> = { ATLAS: '#22d3ee', NOVA: '#a78bfa', VAULT: '#34d399', LEDGER: '#fbbf24', PULSE: '#f472b6' }
export const VISIBLE_LABELS = new Set(['Agent', 'Commitment', 'Truck', 'InventoryLot', 'Supplier', 'Budget', 'CustomerOrder', 'Conflict'])
export const VISIBLE_EDGES = new Set([
  'COMMITMENT_ALLOCATES_RESOURCE', 'COMMITMENT_DEPENDS_ON', 'COMMITMENT_CONFLICTS_WITH', 'FOR_ORDER',
  'CONFLICT_INVOLVES', 'CONFLICT_ON_RESOURCE', 'COMMITMENT_SUPERSEDES',
])
const KIND_ORDER = ['PROMISE', 'TRANSPORT', 'PICKUP', 'RESERVE', 'PROCURE', 'FUND']
const ROW = 92
const CW = 104

export interface LayoutOptions { showRejected: boolean; showAllocations: boolean; showDependencies: boolean }
export type Lens = 'full' | 'conflicts' | 'agreement' | 'disruption'

const EDGE_TEXT: Record<string, string> = {
  COMMITMENT_ALLOCATES_RESOURCE: 'allocates', COMMITMENT_DEPENDS_ON: 'depends on', COMMITMENT_CONFLICTS_WITH: 'conflicts with',
  FOR_ORDER: 'for order', CONFLICT_INVOLVES: 'conflict involves', CONFLICT_ON_RESOURCE: 'conflict on resource', COMMITMENT_SUPERSEDES: 'revises (supersedes)',
}

/**
 * Focused views of the same Relate snapshot. A lens only hides nodes and relationships; it never adds or alters any.
 *  - conflicts: conflict nodes, the commitments they involve, every commitment that depends on those (transitively),
 *    and the resources and orders they touch
 *  - agreement: ACCEPTED / FULFILLED commitments and what they allocate
 *  - disruption: commitments flagged at risk by a disruption, their dependency chain, and resources out of service
 */
export function applyLens(snap: GraphSnapshot, lens: Lens): GraphSnapshot {
  if (lens === 'full') return snap
  const seed = new Set<string>()
  if (lens === 'conflicts') {
    for (const n of snap.nodes) if (n.label === 'Conflict') seed.add(n.id)
    for (const e of snap.edges) if (e.type === 'CONFLICT_INVOLVES' && seed.has(e.source)) seed.add(e.target)
  } else if (lens === 'agreement') {
    for (const n of snap.nodes) if (n.label === 'Commitment' && ['ACCEPTED', 'FULFILLED'].includes(n.props.status)) seed.add(n.id)
  } else {
    for (const n of snap.nodes) if (n.label === 'Commitment' && n.props.at_risk) seed.add(n.id)
    for (const n of snap.nodes) if (n.props.active === false) seed.add(n.id)
  }
  if (lens !== 'agreement') {
    // commitments that depend on the seed, transitively (the dependency chain a conflict or disruption reaches)
    let grew = true
    while (grew) {
      grew = false
      for (const e of snap.edges) {
        if (e.type === 'COMMITMENT_DEPENDS_ON' && seed.has(e.target) && !seed.has(e.source)) { seed.add(e.source); grew = true }
      }
    }
  }
  const keep = new Set(seed)
  for (const e of snap.edges) {
    if (seed.has(e.source) && ['COMMITMENT_ALLOCATES_RESOURCE', 'FOR_ORDER', 'CONFLICT_ON_RESOURCE'].includes(e.type)) keep.add(e.target)
  }
  for (const n of snap.nodes) if (n.label === 'Agent') keep.add(n.id)
  return { ...snap, nodes: snap.nodes.filter((n) => keep.has(n.id)), edges: snap.edges.filter((e) => keep.has(e.source) && keep.has(e.target)) }
}

const clockOf = (m: number) => { const t = 360 + m; return `${String(Math.floor(t / 60) % 24).padStart(2, '0')}:${String(t % 60).padStart(2, '0')}` }

function edgeInfo(e: GEdge, byId: Map<string, GNode>): string {
  const p = e.props ?? {}
  const a = byId.get(e.source)
  const b = byId.get(e.target)
  const bits: string[] = []
  if (p.qty != null) bits.push(`${p.qty} units`)
  if (p.amount != null) bits.push(`$${Number(p.amount).toLocaleString()}`)
  if (p.start != null && p.end != null) bits.push(`${clockOf(p.start)}-${clockOf(p.end)}`)
  if (p.kind) bits.push(String(p.kind).replaceAll('_', ' ').toLowerCase())
  return `${a ? nodeCaption(a) : e.source} → ${EDGE_TEXT[e.type] ?? e.type} → ${b ? nodeCaption(b) : e.target}${bits.length ? ` · ${bits.join(' · ')}` : ''}`
}

export interface LaidOut {
  nodes: { id: string; label: string; position: { x: number; y: number }; data: Record<string, any> }[]
  edges: { id: string; source: string; target: string; data: Record<string, any> }[]
}

export function nodeCaption(n: GNode): string {
  const p = n.props
  switch (n.label) {
    case 'Agent': return p.code
    case 'Commitment': return `${p.at_risk ? '⚠ ' : ''}${p.kind}${p.order ? ' ' + p.order : p.supplier ? ' ' + p.supplier.replace('S-', '') : ''}${p.version > 1 ? ' v' + p.version : ''}`
    case 'Truck': return p.name
    case 'InventoryLot': return `${p.key} (${p.qty})`
    case 'Supplier': return p.name
    case 'Budget': return `Budget $${(p.ceiling ?? 0).toLocaleString()}`
    case 'CustomerOrder': return `${p.key} ${p.customer}`
    case 'Conflict': return (p.kind as string).replaceAll('_', ' ')
    default: return p.name ?? p.key ?? n.id
  }
}

export function layoutGraph(snap: GraphSnapshot, opts: LayoutOptions): LaidOut {
  const hiddenStatus = opts.showRejected ? new Set<string>() : new Set(['REJECTED', 'SUPERSEDED'])
  const nodes = snap.nodes.filter((n) => VISIBLE_LABELS.has(n.label) && !(n.label === 'Commitment' && hiddenStatus.has(n.props.status)))
  const keep = new Set(nodes.map((n) => n.id))
  const out: LaidOut = { nodes: [], edges: [] }

  // commitments per agent lane
  const lanes: Record<string, GNode[]> = Object.fromEntries(AGENT_ORDER.map((a) => [a, []]))
  for (const n of nodes) if (n.label === 'Commitment' && lanes[n.props.agent]) lanes[n.props.agent].push(n)
  let maxCols = 4
  for (const a of AGENT_ORDER) {
    lanes[a].sort((x, y) => (KIND_ORDER.indexOf(x.props.kind) - KIND_ORDER.indexOf(y.props.kind)) || String(x.props.order + x.props.supplier).localeCompare(String(y.props.order + y.props.supplier)) || (x.props.version - y.props.version) || x.id.localeCompare(y.id))
    maxCols = Math.max(maxCols, Math.min(lanes[a].length, 10))
  }
  const width = 170 + maxCols * CW
  AGENT_ORDER.forEach((a, i) => {
    const agent = nodes.find((n) => n.label === 'Agent' && n.props.code === a)
    const y = i * ROW
    if (agent) out.nodes.push({ id: agent.id, label: 'Agent', position: { x: 0, y }, data: { caption: a, color: AGENT_COLOR[a], kind: 'Agent', ...flat(agent) } })
    lanes[a].forEach((n, j) => {
      const col = j % 10
      const sub = Math.floor(j / 10)
      out.nodes.push({ id: n.id, label: 'Commitment', position: { x: 170 + col * CW + (sub ? CW / 2 : 0), y: y + (sub ? 34 : -6) },
        data: { caption: nodeCaption(n), color: AGENT_COLOR[a], kind: 'Commitment', status: n.props.status, revised: (n.props.version ?? 1) > 1, atRisk: !!n.props.at_risk, ...flat(n) } })
    })
  })
  // orders on top, resources at the bottom, conflicts in a right-hand column
  const orders = nodes.filter((n) => n.label === 'CustomerOrder').sort((a, b) => a.props.key.localeCompare(b.props.key))
  orders.forEach((n, i) => out.nodes.push({ id: n.id, label: n.label, position: { x: 170 + (i + 0.5) * ((width - 170) / Math.max(orders.length, 1)), y: -100 },
    data: { caption: nodeCaption(n), kind: n.label, ...flat(n) } }))
  const resOrder = ['Truck', 'InventoryLot', 'Supplier', 'Budget']
  const resources = nodes.filter((n) => resOrder.includes(n.label)).sort((a, b) => (resOrder.indexOf(a.label) - resOrder.indexOf(b.label)) || a.props.key.localeCompare(b.props.key))
  const rStep = Math.max(110, (width - 40) / Math.max(resources.length, 1))
  resources.forEach((n, i) => out.nodes.push({ id: n.id, label: n.label, position: { x: 40 + i * rStep, y: AGENT_ORDER.length * ROW + 20 },
    data: { caption: nodeCaption(n), kind: n.label, inactive: n.props.active === false, ...flat(n) } }))
  const conflicts = nodes.filter((n) => n.label === 'Conflict').sort((a, b) => a.id.localeCompare(b.id))
  conflicts.forEach((n, i) => out.nodes.push({ id: n.id, label: 'Conflict', position: { x: Math.max(width, 170 + 4 * CW) + 110, y: -50 + i * 62 },
    data: { caption: nodeCaption(n), kind: 'Conflict', status: n.props.status, ...flat(n) } }))

  const byId = new Map(snap.nodes.map((n) => [n.id, n]))
  for (const e of snap.edges as GEdge[]) {
    if (!VISIBLE_EDGES.has(e.type) || !keep.has(e.source) || !keep.has(e.target)) continue
    if (e.type === 'COMMITMENT_ALLOCATES_RESOURCE' && !opts.showAllocations) continue
    if (e.type === 'COMMITMENT_DEPENDS_ON' && !opts.showDependencies) continue
    // a conflict edge whose Conflict node is RESOLVED (as of this snapshot) is drawn as resolved, not red
    const resolved = e.type === 'COMMITMENT_CONFLICTS_WITH' && byId.get(e.props?.conflict)?.props.status === 'RESOLVED'
    out.edges.push({ id: e.id, source: e.source, target: e.target, data: { type: e.type, resolved, info: edgeInfo(e, byId) } })
  }
  return out
}

function flat(n: GNode): Record<string, any> {
  const p = n.props
  const extra = n.label === 'Commitment' && p.at_risk ? ` · AT RISK: ${p.at_risk_reason ?? 'affected by a disruption'}` : ''
  return { gid: n.id, description: (p.description ?? p.detail ?? p.objective ?? p.name ?? '') + extra, key: p.key }
}
