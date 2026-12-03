// Pure derivations from the persisted, ordered event log. Live view and replay use the same function,
// so a replay shows exactly what the backend recorded - never regenerated content.
import type { AgentCode, GraphEvent } from './api'

export type AgentStatus = 'idle' | 'proposing' | 'conflicted' | 'negotiating' | 'voting' | 'agreed' | 'blocked' | 'executed'

export interface AgentView {
  status: AgentStatus
  action: string | null
  concessions: { text: string; ok: boolean; round: number; source?: string }[]
  vote: { verdict: string; reason: string } | null
  proposals: number
}

export interface RunView {
  phase: string | null
  round: number
  outcome: string | null
  runId: string | null
  agents: Record<AgentCode, AgentView>
  conflicts: number
  openConflicts: number
  lastSeq: number
  blocked: boolean
  completed: boolean
  fulfilled: boolean
  contingency: boolean
  committedPlan: any | null
  causeEvent: string | null
  parentRun: string | null
  mode: string | null
  startSeq: number | null
}

const CODES: AgentCode[] = ['ATLAS', 'NOVA', 'VAULT', 'LEDGER', 'PULSE']

export function emptyAgents(): Record<AgentCode, AgentView> {
  return Object.fromEntries(CODES.map((c) => [c, { status: 'idle', action: null, concessions: [], vote: null, proposals: 0 }])) as unknown as Record<AgentCode, AgentView>
}

export function deriveRun(events: GraphEvent[]): RunView {
  const v: RunView = { phase: null, round: 0, outcome: null, runId: null, agents: emptyAgents(), conflicts: 0, openConflicts: 0, lastSeq: 0, blocked: false, completed: false, fulfilled: false, contingency: false, committedPlan: null, causeEvent: null, parentRun: null, mode: null, startSeq: null }
  for (const e of events) {
    v.lastSeq = Math.max(v.lastSeq, e.seq)
    if (e.run) v.runId = e.run
    const a = (e.agent && (CODES as string[]).includes(e.agent) ? v.agents[e.agent as AgentCode] : null)
    switch (e.type) {
      case 'RUN_STARTED':
        v.agents = emptyAgents(); v.round = 0; v.outcome = null; v.conflicts = 0; v.openConflicts = 0; v.completed = false; v.blocked = false
        v.causeEvent = e.payload?.cause_event ?? null; v.parentRun = e.payload?.parent ?? null; v.mode = e.payload?.mode ?? null; v.startSeq = e.seq
        break
      case 'PHASE':
        v.phase = e.summary
        if (typeof e.payload?.round === 'number') v.round = e.payload.round
        break
      case 'PROPOSAL':
        if (a) { a.status = 'proposing'; a.action = e.summary; a.proposals += (e.payload?.commitments?.length ?? 0) }
        break
      case 'CONFLICT_DETECTED': {
        v.conflicts += 1; v.openConflicts += 1
        break
      }
      case 'AGREEMENT_BLOCKED':
        v.blocked = true
        break
      case 'DEPENDENCY_ANALYSIS':
        for (const code of (e.payload?.agents ?? []) as AgentCode[]) if (v.agents[code] && v.agents[code].status !== 'negotiating') v.agents[code].status = 'conflicted'
        break
      case 'PARTICIPANTS_SELECTED':
        for (const code of (e.payload?.participants ?? []) as AgentCode[]) if (v.agents[code]) { v.agents[code].status = 'negotiating'; v.agents[code].action = 'Selected to negotiate' }
        break
      case 'COUNTEROFFER':
      case 'COUNTEROFFER_REJECTED':
        if (a) {
          a.status = 'negotiating'; a.action = e.summary
          a.concessions.push({ text: e.summary, ok: e.type === 'COUNTEROFFER', round: e.payload?.round ?? v.round, source: e.payload?.source })
        }
        if (e.type === 'COUNTEROFFER' && e.payload?.option === 'cont') v.contingency = true
        break
      case 'NO_NEW_OFFER':
        if (a) a.action = e.summary
        break
      case 'VOTE':
        if (a) { a.status = 'voting'; a.vote = { verdict: e.payload?.verdict, reason: e.payload?.reason }; a.action = e.summary }
        break
      case 'OBJECTION':
        if (a) { a.status = 'negotiating'; a.action = e.summary }
        break
      case 'COMMITTED':
        v.outcome = 'FEASIBLE'; v.openConflicts = 0; v.committedPlan = e.payload?.plan ?? null
        if (e.payload?.plan?.authorizations) v.contingency = !!e.payload.plan.authorizations.contingency
        for (const c of CODES) v.agents[c].status = 'agreed'
        break
      case 'INFEASIBLE':
      case 'UNRESOLVED':
        v.outcome = e.type
        for (const c of CODES) v.agents[c].status = 'blocked'
        break
      case 'PLAN_FULFILLED':
        v.fulfilled = true
        for (const c of CODES) { v.agents[c].status = 'executed'; v.agents[c].action = 'Plan executed: commitments FULFILLED' }
        break
      case 'RUN_INTERRUPTED':
        v.outcome = 'INTERRUPTED'; v.completed = true
        break
      case 'RUN_ABORTED':
      case 'RUN_FAILED':
      case 'RUN_CANCELLED':
        v.outcome = e.type.replace('RUN_', '')
        v.completed = true
        break
      case 'RUN_COMPLETED':
        v.completed = true
        v.outcome = e.payload?.outcome ?? v.outcome
        break
    }
  }
  return v
}

export const EVENT_TONE: Record<string, string> = {
  CONFLICT_DETECTED: 'danger', AGREEMENT_BLOCKED: 'danger', COUNTEROFFER_REJECTED: 'danger', INFEASIBLE: 'danger', RUN_FAILED: 'danger', RUN_ABORTED: 'danger',
  DEADLOCK: 'amber', OBJECTION: 'amber', COUNTEROFFER: 'amber', ROUND_LIMIT: 'amber', UNRESOLVED: 'amber', LLM_FALLBACK: 'amber',
  COMMITTED: 'ok', PLAN_FULFILLED: 'ok', RUN_OUTDATED: 'amber', RUN_INTERRUPTED: 'amber', CANDIDATE_EVALUATED: 'cyan', VOTE: 'ok', EXPLANATION: 'ok', RUN_COMPLETED: 'ok',
  CHAOS_INJECTED: 'danger', IMPACT_ANALYSIS: 'violet', DEPENDENCY_ANALYSIS: 'violet', PARTICIPANTS_SELECTED: 'violet',
  PROPOSAL: 'cyan', CONTEXT_LOADED: 'violet', PERSISTED: 'violet',
}
