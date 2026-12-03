import { motion, AnimatePresence } from 'framer-motion'
import { Truck, ShoppingCart, Warehouse, Landmark, HeartPulse, Check, X } from 'lucide-react'
import type { AgentProfile } from '../lib/api'
import type { AgentStatus, RunView } from '../lib/derive'

const ICON = { ATLAS: Truck, NOVA: ShoppingCart, VAULT: Warehouse, LEDGER: Landmark, PULSE: HeartPulse }
const STATUS: Record<AgentStatus, { label: string; cls: string }> = {
  idle: { label: 'idle', cls: 'text-mist-400 border-ink-500' },
  proposing: { label: 'proposing', cls: 'text-cyan border-cyan/40' },
  conflicted: { label: 'in conflict', cls: 'text-danger border-danger/50' },
  negotiating: { label: 'negotiating', cls: 'text-amber border-amber/50' },
  voting: { label: 'voting', cls: 'text-violet border-violet/50' },
  agreed: { label: 'agreed', cls: 'text-ok border-ok/50' },
  blocked: { label: 'no agreement', cls: 'text-danger border-danger/50' },
  executed: { label: 'executed', cls: 'text-cyan border-cyan/50' },
}

export default function AgentCards({ agents, view }: { agents: AgentProfile[]; view: RunView }) {
  return (
    <div className="flex flex-col gap-2" data-testid="agents">
      <span className="panel-title px-1">Autonomous agents</span>
      {agents.map((a) => {
        const v = view.agents[a.code]
        const Icon = ICON[a.code]
        const st = STATUS[v?.status ?? 'idle']
        const active = v && (v.status === 'negotiating' || v.status === 'conflicted')
        return (
          <motion.div layout key={a.code} className="panel p-3 relative overflow-hidden"
            style={{ borderColor: active ? `${a.color}88` : undefined }}>
            <div className="absolute left-0 top-0 bottom-0 w-[3px]" style={{ background: a.color }} />
            <div className="flex items-center gap-2">
              <div className="h-8 w-8 rounded-lg grid place-items-center" style={{ background: `${a.color}22`, color: a.color }}>
                <Icon size={16} />
              </div>
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2">
                  <span className="font-bold text-white text-sm tracking-wide">{a.code}</span>
                  <span className="text-[11px] text-mist-400">{a.role}</span>
                </div>
                <div className="text-[10.5px] text-mist-400 truncate" title={a.objective}>{a.objective}</div>
              </div>
              <span className={`chip ${st.cls}`} data-testid={`agent-status-${a.code}`}>{st.label}</span>
            </div>
            <AnimatePresence mode="wait">
              {v?.action && (
                <motion.div key={v.action} initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }}
                  className="mt-2 text-[11.5px] text-mist-200 leading-snug line-clamp-3">{v.action}</motion.div>
              )}
            </AnimatePresence>
            {v && v.concessions.length > 0 && (
              <div className="mt-2 flex flex-wrap gap-1">
                {v.concessions.slice(-4).map((c, i) => (
                  <span key={i} title={c.text} className={`chip max-w-full truncate ${c.ok ? 'text-amber border-amber/30 bg-amber/5' : 'text-danger border-danger/30 line-through'}`}>
                    {c.ok ? <Check size={10} /> : <X size={10} />} R{c.round}{c.source === 'llm' ? ' · LLM' : ''}
                  </span>
                ))}
                <span className="text-[10px] text-mist-400 self-center">{v.concessions.filter((c) => c.ok).length} concession(s)</span>
              </div>
            )}
            {v?.vote && <div className="mt-1.5 text-[10.5px] text-mist-400 line-clamp-2" title={v.vote.reason}>vote: <span className="text-mist-200">{v.vote.verdict?.toLowerCase().replaceAll('_', ' ')}</span></div>}
          </motion.div>
        )
      })}
    </div>
  )
}
