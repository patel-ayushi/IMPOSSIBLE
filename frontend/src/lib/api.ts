// Typed client for the IMPOSSIBLE backend (/api/v1). The backend is the only source of truth.

export type AgentCode = 'ATLAS' | 'NOVA' | 'VAULT' | 'LEDGER' | 'PULSE'

export interface ScenarioListItem {
  id: string; name: string; difficulty: string; tagline: string; status: string; version: number | null; runs: number; running: boolean
}
export interface AgentProfile { code: AgentCode; name: string; role: string; objective: string; color: string }
export interface Truck { id: string; name: string; capacity: number; refrigerated: boolean; avail_from: number; avail_to: number; trip_cost: number; home: string; active: boolean }
export interface Lot { id: string; product: string; warehouse: string; qty: number }
export interface Supplier { id: string; name: string; product: string; max_qty: number; unit_cost: number; lead: number; pickup_minutes: number | null; warehouse: string }
export interface Order { id: string; customer: string; product: string; qty: number; priority: 'critical' | 'high' | 'normal'; due: number; max_ext: number; min_qty: number | null; unit_value: number; penalty_per_hour: number; deferrable: boolean }
export interface World {
  sid: string; version: number; trucks: Record<string, Truck>; lots: Record<string, Lot>; suppliers: Record<string, Supplier>
  orders: Record<string, Order>; budget: { ceiling: number; contingency: number; approval_limit: number }
  warehouses: Record<string, { id: string; name: string }>; products: Record<string, { id: string; name: string; cold: boolean }>
  routes: Record<string, { id: string; origin: string; order: string; minutes: number; cost: number; label: string }>
}
export interface ChaosPreset { id: string; label: string; kind: string; target: string | null; amount: number | null; description: string }
export interface RunInfo { id: string; key: string; n: number; mode: string; trigger: string; status: string; outcome?: string; rounds?: number; duration_ms?: number; parent?: string }
export interface ScenarioState {
  scenario: { id: string; name: string; difficulty: string; tagline: string; objective: string; briefing: string[]; version: number; status: string; run_count: number; latest_run?: string; accepted_run?: string }
  world: World; runs: RunInfo[]; active: { run: string; running: boolean; mode: string; error: string | null } | null
  presets: ChaosPreset[]; agents: AgentProfile[]; llm_available: boolean
}
export interface GraphEvent { id: string; seq: number; run: string; type: string; agent: string; summary: string; payload: Record<string, any>; ts: number }
export interface GNode { id: string; label: string; labels: string[]; props: Record<string, any> }
export interface GEdge { id: string; source: string; target: string; type: string; props: Record<string, any> }
export interface GraphSnapshot { nodes: GNode[]; edges: GEdge[]; run: string | null; at_seq: number | null }
export interface CatalogQuery { id: string; title: string; question: string; cypher: string; needs_run: boolean }
export interface QueryResult { query: CatalogQuery; params: Record<string, string>; rows: Record<string, any>[]; ms: number }
export interface NodeDetail { id: string; labels: string[]; props: Record<string, any>; outgoing: Rel[]; incoming: Rel[] }
export interface Rel { type: string; id: string; labels: string[]; name: string; props: Record<string, any> }

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) { super(message); this.status = status }
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api/v1${path}`, {
    ...init,
    headers: { 'content-type': 'application/json', ...(init?.headers ?? {}) },
  })
  const text = await res.text()
  let body: any = null
  try { body = text ? JSON.parse(text) : null } catch { throw new ApiError(res.status, `Invalid JSON from ${path}`) }
  if (!res.ok) {
    const detail = body?.detail
    throw new ApiError(res.status, typeof detail === 'string' ? detail : `Request failed (${res.status})`)
  }
  return body as T
}

const post = <T,>(path: string, body?: unknown) => req<T>(path, { method: 'POST', body: JSON.stringify(body ?? {}) })

export const api = {
  ready: () => req<{ ready: boolean; graph: { nodes: number; relationships: number }; store: string; storage: string; llm_available: boolean; relate_version: string }>('/ready'),
  scenarios: () => req<ScenarioListItem[]>('/scenarios'),
  state: (sid: string) => req<ScenarioState>(`/scenarios/${sid}/state`),
  initialize: (sid: string) => post<{ nodes: number; relationships: number }>(`/scenarios/${sid}/initialize`),
  reset: (sid: string) => post<{ nodes: number; relationships: number }>(`/scenarios/${sid}/reset`),
  start: (sid: string, mode: 'policy' | 'llm', pace: number) => post<{ run: string; key: string }>(`/scenarios/${sid}/runs`, { mode, pace }),
  control: (sid: string, action: 'pause' | 'resume' | 'step') => post<{ mode: string }>(`/scenarios/${sid}/control`, { action }),
  runEvents: (sid: string, key: string) => req<GraphEvent[]>(`/scenarios/${sid}/runs/${key}/events`),
  events: (sid: string, after = 0) => req<GraphEvent[]>(`/scenarios/${sid}/events?after=${after}`),
  graph: (sid: string, key?: string | null, atSeq?: number | null) => {
    const q = new URLSearchParams()
    if (key) q.set('run', key)
    if (atSeq != null) q.set('at_seq', String(atSeq))
    return req<GraphSnapshot>(`/scenarios/${sid}/graph?${q}`)
  },
  decision: (sid: string, key: string) => req<{ outcome: string; decision: any; explanation: any }>(`/scenarios/${sid}/runs/${key}/decision`),
  chaos: (sid: string, body: { kind: string; target?: string | null; amount?: number | null; label?: string; pace?: number; mode?: string }) =>
    post<{ impact: any; invalid: any[]; replan_run: string | null; impacted_keys: string[]; note?: string }>(`/scenarios/${sid}/chaos`, body),
  queries: () => req<CatalogQuery[]>('/queries'),
  runQuery: (qid: string, sid: string, run?: string | null) => post<QueryResult>(`/queries/${qid}/run`, { sid, run }),
  node: (id: string) => req<NodeDetail>(`/nodes/${id.split('/').map(encodeURIComponent).join('/')}`),
  compare: (sid: string) => req<any>(`/scenarios/${sid}/compare`),
  fulfill: (sid: string, key: string) => post<{ fulfilled_commitments: number; delivered: { order: string; qty: number; arrive: number; due: number }[] }>(`/scenarios/${sid}/runs/${key}/fulfill`),
  integrity: (sid: string) => req<{ ok: boolean; checks: { name: string; ok: boolean; detail: string }[]; current: { run: string | null; fresh: boolean | null }; version: number; scenario_status: string; commitment_status_counts: { s: string; n: number }[] }>(`/scenarios/${sid}/integrity`),
  evaluation: () => req<any>('/evaluation'),
}

export function runKey(runId?: string | null): string | null {
  if (!runId) return null
  const k = runId.split('/').pop() ?? null
  return k && /^run-\d+$/.test(k) ? k : null
}

export const clock = (m: number | null | undefined): string => {
  if (m == null || m < 0) return '--:--'
  const t = 6 * 60 + m
  return `${String(Math.floor(t / 60) % 24).padStart(2, '0')}:${String(t % 60).padStart(2, '0')}`
}

export const money = (n: number | null | undefined) => (n == null ? '-' : `$${n.toLocaleString('en-US')}`)
