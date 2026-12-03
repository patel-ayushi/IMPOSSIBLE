import { describe, expect, it, vi, afterEach } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { deriveRun } from '../lib/derive'
import { applyLens, layoutGraph } from '../lib/layout'
import { narrate } from '../lib/story'
import { BudgetMeter } from '../components/ResourcePanel'
import { api, ApiError, clock, runKey, type GraphEvent, type GraphSnapshot } from '../lib/api'
import Transcript from '../components/Transcript'

const ev = (seq: number, type: string, extra: Partial<GraphEvent> = {}): GraphEvent => ({
  id: `s/e${seq}`, seq, run: 's/run-1', type, agent: '', summary: `${type} ${seq}`, payload: {}, ts: seq, ...extra,
})

describe('deriveRun (shared by live view and replay)', () => {
  const events = [
    ev(1, 'RUN_STARTED'),
    ev(2, 'PROPOSAL', { agent: 'ATLAS', payload: { commitments: [{}, {}] } }),
    ev(3, 'CONFLICT_DETECTED'),
    ev(4, 'PARTICIPANTS_SELECTED', { payload: { participants: ['ATLAS', 'NOVA'] } }),
    ev(5, 'COUNTEROFFER', { agent: 'NOVA', payload: { round: 1 } }),
    ev(6, 'COUNTEROFFER_REJECTED', { agent: 'ATLAS', payload: { round: 1 } }),
    ev(7, 'COMMITTED'),
    ev(8, 'RUN_COMPLETED', { payload: { outcome: 'FEASIBLE' } }),
  ]
  it('derives agent states and outcome from the ordered log', () => {
    const v = deriveRun(events)
    expect(v.outcome).toBe('FEASIBLE')
    expect(v.completed).toBe(true)
    expect(v.conflicts).toBe(1)
    expect(v.agents.ATLAS.proposals).toBe(2)
    expect(v.agents.NOVA.concessions).toHaveLength(1)
    expect(v.agents.ATLAS.concessions[0].ok).toBe(false)
    expect(v.agents.PULSE.status).toBe('agreed')
  })
  it('replays deterministically: a prefix of the log gives the intermediate state', () => {
    const mid = deriveRun(events.slice(0, 5))
    expect(mid.outcome).toBeNull()
    expect(mid.agents.NOVA.status).toBe('negotiating')
    expect(mid.agents.VAULT.status).toBe('idle')
    expect(deriveRun(events.slice(0, 5))).toEqual(mid)
  })
})

describe('layoutGraph', () => {
  const snap: GraphSnapshot = {
    run: 's/run-1', at_seq: null,
    nodes: [
      { id: 'a', label: 'Agent', labels: ['Agent'], props: { code: 'ATLAS', key: 'ATLAS' } },
      { id: 'c1', label: 'Commitment', labels: ['Commitment'], props: { agent: 'ATLAS', kind: 'TRANSPORT', order: 'O1', supplier: '', version: 1, status: 'ACCEPTED', key: 'c1' } },
      { id: 'c2', label: 'Commitment', labels: ['Commitment'], props: { agent: 'ATLAS', kind: 'TRANSPORT', order: 'O1', supplier: '', version: 1, status: 'REJECTED', key: 'c2' } },
      { id: 't', label: 'Truck', labels: ['Resource', 'Truck'], props: { name: 'T', key: 'T1', active: true } },
      { id: 'r', label: 'Route', labels: ['Route'], props: { key: 'R' } },
    ],
    edges: [
      { id: 'e1', source: 'c1', target: 't', type: 'COMMITMENT_ALLOCATES_RESOURCE', props: {} },
      { id: 'e2', source: 'c2', target: 't', type: 'COMMITMENT_ALLOCATES_RESOURCE', props: {} },
      { id: 'e3', source: 'c1', target: 'r', type: 'USES_ROUTE', props: {} },
    ],
  }
  it('only draws backend nodes and edges, never invents any', () => {
    const out = layoutGraph(snap, { showRejected: true, showAllocations: true, showDependencies: true })
    const ids = new Set(snap.nodes.map((n) => n.id))
    expect(out.nodes.every((n) => ids.has(n.id))).toBe(true)
    expect(out.edges.every((e) => snap.edges.some((s) => s.id === e.id))).toBe(true)
    expect(out.nodes.find((n) => n.id === 'r')).toBeUndefined()
  })
  it('hides rejected commitments and their edges when asked', () => {
    const out = layoutGraph(snap, { showRejected: false, showAllocations: true, showDependencies: true })
    expect(out.nodes.map((n) => n.id)).not.toContain('c2')
    expect(out.edges.map((e) => e.id)).toEqual(['e1'])
  })
  it('positions are deterministic', () => {
    const o = { showRejected: true, showAllocations: true, showDependencies: true }
    expect(layoutGraph(snap, o)).toEqual(layoutGraph(snap, o))
  })
})

describe('api client', () => {
  afterEach(() => vi.restoreAllMocks())
  it('surfaces backend error detail', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify({ detail: 'unknown scenario' }), { status: 404 }))
    await expect(api.state('x')).rejects.toMatchObject({ status: 404, message: 'unknown scenario' })
  })
  it('rejects invalid (non-JSON) responses instead of rendering them', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response('<html>oops</html>', { status: 200 }))
    await expect(api.scenarios()).rejects.toBeInstanceOf(ApiError)
  })
  it('start posts to the real run endpoint', async () => {
    const spy = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify({ run: 's/run-1', key: 'run-1' }), { status: 200 }))
    await api.start('last-truck', 'policy', 0)
    expect(spy.mock.calls[0][0]).toBe('/api/v1/scenarios/last-truck/runs')
    expect(JSON.parse((spy.mock.calls[0][1] as RequestInit).body as string)).toEqual({ mode: 'policy', pace: 0 })
  })
  it('helpers', () => {
    expect(clock(0)).toBe('06:00')
    expect(clock(255)).toBe('10:15')
    expect(runKey('last-truck/run-12')).toBe('run-12')
    expect(runKey('evil/../x')).toBeNull()
  })
})

describe('Transcript', () => {
  it('renders persisted events in sequence order and hides phase markers', () => {
    render(<Transcript running={false} replaying={false} chaosEvents={[]}
      events={[ev(2, 'CONFLICT_DETECTED', { summary: 'Reefer-01 is claimed twice' }), ev(3, 'PHASE'), ev(4, 'COMMITTED', { summary: 'Verified agreement committed' })]} />)
    fireEvent.click(screen.getByTestId('view-technical'))
    expect(screen.getByText('Reefer-01 is claimed twice')).toBeInTheDocument()
    expect(screen.getByText('Verified agreement committed')).toBeInTheDocument()
    expect(screen.queryByText('PHASE 3')).toBeNull()
  })
  it('shows an empty state', () => {
    render(<Transcript running={false} replaying={false} chaosEvents={[]} events={[]} />)
    expect(screen.getByText(/No events yet/)).toBeInTheDocument()
  })
})

describe('story narration (plain language from recorded events only)', () => {
  it('builds each sentence from one event and its payload, and skips technical markers', () => {
    const l = narrate(ev(5, 'CONFLICT_DETECTED', { summary: 'Lot L-INS-N: 90 reserved, 25 available', payload: { kind: 'STOCK_OVERSUBSCRIBED', claimed: 90, available: 25 } }))!
    expect(l.text).toContain('VAULT discovered that the warehouse promised more stock than it holds (90 reserved, 25 available)')
    expect(l.seq).toBe(5)
    expect(l.detail).toBe('Lot L-INS-N: 90 reserved, 25 available')
    expect(narrate(ev(6, 'PHASE'))).toBeNull()
    expect(narrate(ev(7, 'COUNTEROFFER', { agent: 'LEDGER', summary: 'LEDGER offers: release contingency', payload: { option: 'cont', source: 'policy' } }))!.text)
      .toContain('LEDGER approved an additional authorized expense')
    expect(narrate(ev(8, 'COMMITTED', { payload: { accepted: 16, revised: 5 } }))!.text).toContain('passed constraint validation')
  })
  it('marks LLM-chosen offers and never labels policy offers as LLM', () => {
    expect(narrate(ev(9, 'COUNTEROFFER', { agent: 'PULSE', summary: 'PULSE offers: extend O3', payload: { option: 'ext:O3', source: 'llm' } }))!.text).toContain('chosen by the LLM')
    expect(narrate(ev(10, 'COUNTEROFFER', { agent: 'PULSE', summary: 'PULSE offers: extend O3', payload: { option: 'ext:O3', source: 'policy' } }))!.text).not.toContain('LLM')
    expect(narrate(ev(11, 'RUN_STARTED', { payload: { mode: 'policy', trigger: 'manual' } }))!.text).toContain('no LLM')
  })
  it('the story view shows narrated lines with their event number', () => {
    render(<Transcript running={false} replaying={false} chaosEvents={[]} events={[ev(4, 'COMMITTED', { payload: { accepted: 3 } })]} />)
    expect(screen.getByTestId('story')).toHaveTextContent('passed constraint validation')
    expect(screen.getByTestId('story')).toHaveTextContent('from event #4')
    expect(screen.getByTestId('mode-badge')).toHaveTextContent('no LLM')
  })
})

describe('graph lenses only hide, never add', () => {
  const n = (id: string, label: string, props: Record<string, any> = {}) => ({ id, label, labels: [label], props: { key: id, ...props } })
  const snap: GraphSnapshot = {
    run: 's/run-1', at_seq: null,
    nodes: [n('A', 'Agent', { code: 'ATLAS' }), n('c1', 'Commitment', { status: 'ACCEPTED', agent: 'ATLAS', kind: 'TRANSPORT' }),
      n('c2', 'Commitment', { status: 'REJECTED', agent: 'ATLAS', kind: 'TRANSPORT' }), n('c3', 'Commitment', { status: 'ACCEPTED', agent: 'ATLAS', kind: 'PROMISE', at_risk: true }),
      n('x1', 'Conflict', { status: 'OPEN', kind: 'TRUCK_DOUBLE_BOOKED' }), n('T1', 'Truck', { name: 'Reefer-01' }), n('T2', 'Truck', { name: 'Spare' })],
    edges: [
      { id: 'e1', source: 'x1', target: 'c2', type: 'CONFLICT_INVOLVES', props: {} },
      { id: 'e2', source: 'c2', target: 'T1', type: 'COMMITMENT_ALLOCATES_RESOURCE', props: {} },
      { id: 'e3', source: 'c1', target: 'T2', type: 'COMMITMENT_ALLOCATES_RESOURCE', props: {} },
      { id: 'e4', source: 'c3', target: 'c1', type: 'COMMITMENT_DEPENDS_ON', props: {} },
    ],
  }
  const ids = (s: GraphSnapshot) => s.nodes.map((x) => x.id).sort()
  it('conflicts lens: conflicts, involved commitments, their resources', () => {
    expect(ids(applyLens(snap, 'conflicts'))).toEqual(['A', 'T1', 'c2', 'x1'])
  })
  it('agreement lens: accepted commitments and what they hold', () => {
    expect(ids(applyLens(snap, 'agreement'))).toEqual(['A', 'T2', 'c1', 'c3'])
  })
  it('disruption lens: at-risk commitments and their dependants', () => {
    expect(ids(applyLens(snap, 'disruption'))).toEqual(['A', 'c3'])
  })
  it('every lens is a subset of the snapshot', () => {
    for (const lens of ['full', 'conflicts', 'agreement', 'disruption'] as const) {
      const out = applyLens(snap, lens)
      expect(out.nodes.every((x) => snap.nodes.includes(x))).toBe(true)
      expect(out.edges.every((x) => snap.edges.includes(x))).toBe(true)
    }
  })
  it('a conflict edge is drawn as resolved only when its Conflict node is RESOLVED in this snapshot', () => {
    const s2: GraphSnapshot = { ...snap, edges: [...snap.edges, { id: 'e5', source: 'c1', target: 'c2', type: 'COMMITMENT_CONFLICTS_WITH', props: { conflict: 'x1' } }] }
    const open = layoutGraph(s2, { showRejected: true, showAllocations: true, showDependencies: true }).edges.find((e) => e.id === 'e5')!
    expect(open.data.resolved).toBe(false)
    const s3 = { ...s2, nodes: s2.nodes.map((x) => (x.id === 'x1' ? { ...x, props: { ...x.props, status: 'RESOLVED' } } : x)) }
    expect(layoutGraph(s3, { showRejected: true, showAllocations: true, showDependencies: true }).edges.find((e) => e.id === 'e5')!.data.resolved).toBe(true)
  })
})

describe('derived run facts for chaos replay and budget', () => {
  it('records the cause of a disruption replan and the committed contingency authorization', () => {
    const v = deriveRun([
      ev(10, 'RUN_STARTED', { payload: { cause_event: 's/e000008', parent: 's/run-1', mode: 'policy' } }),
      ev(11, 'COUNTEROFFER', { agent: 'LEDGER', payload: { option: 'cont' } }),
      ev(12, 'COMMITTED', { payload: { plan: { authorizations: { contingency: false } } } }),
    ])
    expect(v.causeEvent).toBe('s/e000008')
    expect(v.parentRun).toBe('s/run-1')
    expect(v.startSeq).toBe(10)
    expect(v.contingency).toBe(false) // offered during negotiation, but the committed plan did not need it
  })
  it('budget meter: base + contingency = maximum permitted', () => {
    render(<BudgetMeter spend={1840} base={1700} contingency={400} released />)
    const m = screen.getByTestId('budget-meter')
    expect(m).toHaveTextContent('$1,700')
    expect(m).toHaveTextContent('$400')
    expect(m).toHaveTextContent('$2,100')
    expect(m).toHaveTextContent('uses $140 of the released contingency')
  })
  it('budget meter flags spend above base when contingency is not released', () => {
    render(<BudgetMeter spend={1840} base={1700} contingency={400} released={false} />)
    expect(screen.getByTestId('budget-meter')).toHaveTextContent('needs LEDGER to release contingency')
  })
})

describe('impact narration follows the recorded impact payload', () => {
  it('a relaxation puts nothing at risk; a breakage names the flagged count', () => {
    const base = { node_key: 'L-FRZ-1', direct: ['a'], dependents: [], agents: ['VAULT'], base_run: 's/run-1', impacted_keys: ['RESERVE:O2:L-FRZ-1'] }
    expect(narrate(ev(1, 'IMPACT_ANALYSIS', { payload: { ...base, positive: true, at_risk_keys: [] } }))!.text).toContain('nothing was put at risk')
    expect(narrate(ev(2, 'IMPACT_ANALYSIS', { payload: { ...base, positive: false, at_risk_keys: ['RESERVE:O2:L-FRZ-1'] } }))!.text).toContain('1 commitment(s) of the current agreement were flagged at risk')
    expect(narrate(ev(3, 'CONFLICT_DETECTED', { payload: { kind: 'TRUCK_DOUBLE_BOOKED' } }))!.text).not.toMatch(/ATLAS and NOVA/)
  })
})
