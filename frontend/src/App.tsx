import { motion, AnimatePresence } from 'framer-motion'
import {
  Activity,
  Bot,
  CheckCircle2,
  FileText,
  Gavel,
  LayoutDashboard,
  Network,
  Play,
  Shield,
  TrendingUp,
  Users,
  Zap,
} from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Progress } from '@/components/ui/progress'
import { api } from '@/services/api'
import { cn } from '@/lib/utils'

type View = 'dashboard' | 'workflow' | 'negotiation' | 'analysis' | 'documents' | 'logs'

const DEFAULT_REQUEST = {
  title: '100x Dell Latitude 7450 Laptops',
  description: 'Engineering team refresh Q3 2026',
  category: 'IT_HARDWARE',
  line_items: [{ description: 'Dell Latitude 7450, i7, 32GB RAM, 512GB SSD', quantity: 100, unit_of_measure: 'EA' }],
  constraints: { budget_usd: 90000, delivery_days_max: 21, warranty_years_min: 3, preferred_supplier_tier: 'TIER_1' },
}

function asOfferList(negotiation: any, state: any): any[] {
  const raw = negotiation?.offers ?? state?.negotiation?.offers
  return Array.isArray(raw) ? raw : Object.values(raw || {})
}

const NODE_ICONS: Record<string, typeof Bot> = {
  planning: Bot,
  retrieve_planning: FileText,
  retrieve_history: FileText,
  strategy: Network,
  negotiation_swarm: Users,
  retrieve_contracts: FileText,
  finance: TrendingUp,
  risk: Shield,
  retrieve_regulations: FileText,
  compliance: Gavel,
  decision: Zap,
  approval: CheckCircle2,
  report: FileText,
}

export default function App() {
  const [view, setView] = useState<View>('dashboard')
  const [workflowId, setWorkflowId] = useState<string | null>(null)
  const [workflow, setWorkflow] = useState<any>(null)
  const [graph, setGraph] = useState<any>(null)
  const [state, setState] = useState<any>(null)
  const [negotiation, setNegotiation] = useState<any>(null)
  const [finance, setFinance] = useState<any[]>([])
  const [risk, setRisk] = useState<any[]>([])
  const [compliance, setCompliance] = useState<any>(null)
  const [retrieval, setRetrieval] = useState<any[]>([])
  const [recommendation, setRecommendation] = useState<any>(null)
  const [agents, setAgents] = useState<any[]>([])
  const [events, setEvents] = useState<any[]>([])
  const [suppliers, setSuppliers] = useState<any[]>([])
  const [documents, setDocuments] = useState<any[]>([])
  const [loading, setLoading] = useState(false)
  const [polling, setPolling] = useState(false)
  const [approvalComments, setApprovalComments] = useState('')
  const [health, setHealth] = useState<any>(null)
  const [diagnostics, setDiagnostics] = useState<any>(null)
  const [liveHint, setLiveHint] = useState<string | null>(null)
  const [form, setForm] = useState({
    title: DEFAULT_REQUEST.title,
    description: DEFAULT_REQUEST.description,
    quantity: 100,
    budget_usd: 90000,
    delivery_days_max: 21,
    warranty_years_min: 3,
    item: DEFAULT_REQUEST.line_items[0].description,
  })

  const refresh = useCallback(async (id: string) => {
    try {
      const [wf, g, st, neg, fin, rsk, comp, ret, evts, agt] = await Promise.all([
        api.getWorkflow(id),
        api.getWorkflowGraph(id),
        api.getWorkflowState(id),
        api.getNegotiation(id),
        api.getFinance(id),
        api.getRisk(id),
        api.getCompliance(id),
        api.getRetrieval(id),
        api.getWorkflowEvents(id),
        api.getAgents(id),
      ])
      setWorkflow(wf)
      setGraph(g)
      setState(st)
      setNegotiation(neg)
      setFinance(fin)
      setRisk(rsk)
      setCompliance(comp)
      setRetrieval(ret.length ? ret : (st?.retrieval_results || []))
      setEvents(evts)
      setAgents(agt)

      const latestEvent = evts.length ? evts[evts.length - 1] : null
      const negRound = st?.negotiation?.current_round
      const negEvents = st?.negotiation?.events?.length || 0
      if (wf.status === 'AWAITING_APPROVAL') {
        setLiveHint('Decision ready — human approval required (see bar below)')
      } else if (wf.current_node === 'negotiation_swarm') {
        setLiveHint(
          `Negotiating round ${negRound || '?'} · ${negEvents} messages · board ${(st?.negotiation?.board_posts || []).length} posts`
        )
      } else if (latestEvent?.payload?.message) {
        setLiveHint(latestEvent.payload.message)
      } else if (wf.current_node) {
        setLiveHint(`Running: ${wf.current_node.replace(/_/g, ' ')}`)
      }

      const recFromState = st?.recommendation
      if (['AWAITING_APPROVAL', 'COMPLETED', 'APPROVED'].includes(wf.status)) {
        try {
          const rec = await api.getRecommendation(id)
          setRecommendation(rec)
        } catch {
          if (recFromState) setRecommendation(recFromState)
        }
      } else if (recFromState) {
        setRecommendation(recFromState)
      }

      if (['COMPLETED', 'REJECTED'].includes(wf.status)) {
        setPolling(false)
      }
    } catch (e) {
      console.error(e)
    }
  }, [])

  useEffect(() => {
    api.getSuppliers().then(setSuppliers).catch(console.error)
    api.getDocuments().then(setDocuments).catch(console.error)
    api.health().then(setHealth).catch(console.error)
    api.diagnostics().then(setDiagnostics).catch(console.error)
  }, [])

  useEffect(() => {
    if (!workflowId || !polling) return
    const interval = setInterval(() => refresh(workflowId), 1500)
    return () => clearInterval(interval)
  }, [workflowId, polling, refresh])

  const startDemo = async () => {
    setLoading(true)
    try {
      const payload = {
        title: form.title,
        description: form.description,
        category: 'IT_HARDWARE',
        line_items: [{ description: form.item, quantity: Number(form.quantity), unit_of_measure: 'EA' }],
        constraints: {
          budget_usd: Number(form.budget_usd),
          delivery_days_max: Number(form.delivery_days_max),
          warranty_years_min: Number(form.warranty_years_min),
          preferred_supplier_tier: 'TIER_1',
        },
      }
      const res = await api.createRequest(payload)
      setWorkflowId(res.workflow_id)
      setRecommendation(null)
      setPolling(true)
      setView('workflow')
      setTimeout(() => refresh(res.workflow_id), 500)
    } catch (e) {
      alert(String(e))
    } finally {
      setLoading(false)
    }
  }

  const handleApproval = async (decision: string) => {
    if (!workflowId) return
    setLoading(true)
    try {
      await api.submitApproval(workflowId, decision, approvalComments)
      if (decision === 'RENEGOTIATE') {
        setPolling(true)
        setLiveHint('Renegotiation started…')
      } else {
        setPolling(false)
      }
      await refresh(workflowId)
    } catch (e) {
      alert(String(e))
    } finally {
      setLoading(false)
    }
  }

  const progress = graph?.nodes
    ? Math.round((graph.nodes.filter((n: any) => n.status === 'completed').length / graph.nodes.length) * 100)
    : 0

  const showApproval =
    workflow?.status === 'AWAITING_APPROVAL' &&
    (recommendation || state?.recommendation)

  const activeRec = recommendation || state?.recommendation

  const nav = [
    { id: 'dashboard' as View, label: 'Dashboard', icon: LayoutDashboard },
    { id: 'workflow' as View, label: 'Workflow', icon: Network },
    { id: 'negotiation' as View, label: 'Negotiation', icon: Users },
    { id: 'analysis' as View, label: 'Analysis', icon: TrendingUp },
    { id: 'documents' as View, label: 'Documents', icon: FileText },
    { id: 'logs' as View, label: 'Agent Logs', icon: Activity },
  ]

  return (
    <div className="flex h-screen overflow-hidden">
      <aside className="w-64 border-r border-border bg-card flex flex-col">
        <div className="p-6 border-b border-border">
          <div className="flex items-center gap-2">
            <div className="h-9 w-9 rounded-lg bg-primary/20 flex items-center justify-center">
              <Bot className="h-5 w-5 text-primary" />
            </div>
            <div>
              <h1 className="font-bold text-lg">ProcureSwarm</h1>
              <p className="text-xs text-muted-foreground">Enterprise Agent Platform</p>
            </div>
          </div>
        </div>
        <nav className="flex-1 p-3 space-y-1">
          {nav.map(({ id, label, icon: Icon }) => (
            <button
              key={id}
              onClick={() => setView(id)}
              className={cn(
                'w-full flex items-center gap-3 px-3 py-2.5 rounded-md text-sm transition-colors',
                view === id ? 'bg-primary/15 text-primary' : 'text-muted-foreground hover:bg-secondary hover:text-foreground'
              )}
            >
              <Icon className="h-4 w-4" />
              {label}
            </button>
          ))}
        </nav>
        <div className="p-4 border-t border-border">
          <Button onClick={startDemo} disabled={loading || polling} className="w-full" size="lg">
            <Play className="h-4 w-4" />
            {polling ? 'Running...' : 'Start Demo'}
          </Button>
        </div>
      </aside>

      <main className="flex-1 overflow-auto">
        <header className="sticky top-0 z-10 border-b border-border bg-background/80 backdrop-blur px-8 py-4 flex items-center justify-between">
          <div>
            <h2 className="text-xl font-semibold capitalize">{view}</h2>
            {workflow && (
              <p className="text-sm text-muted-foreground">
                Status: <span className="text-primary font-medium">{workflow.status}</span>
                {workflow.current_node && <> · Node: {workflow.current_node}</>}
              </p>
            )}
          </div>
          {workflowId && polling && (
            <div className="flex items-center gap-2 text-sm text-primary animate-pulse-slow">
              <Activity className="h-4 w-4" />
              Live workflow execution
            </div>
          )}
        </header>

        {(polling || liveHint) && (
          <div className="sticky top-[73px] z-10 border-b border-primary/30 bg-primary/5 px-8 py-3">
            <div className="flex items-start gap-3">
              <Activity className={cn('h-4 w-4 mt-0.5 shrink-0', polling && 'animate-pulse text-primary')} />
              <div className="flex-1 min-w-0">
                <p className="text-sm font-medium text-primary">Live activity</p>
                <p className="text-sm text-muted-foreground truncate">{liveHint || 'Starting workflow…'}</p>
                {events.length > 0 && (
                  <div className="mt-2 flex flex-wrap gap-2 max-h-20 overflow-auto">
                    {events.slice(-6).map((e: any) => (
                      <span key={e.id} className="text-xs rounded-full border border-border bg-background px-2 py-0.5">
                        {e.node_name || e.event_type}: {(e.payload?.message || e.event_type || '').slice(0, 60)}
                      </span>
                    ))}
                  </div>
                )}
              </div>
              {workflow?.current_node === 'negotiation_swarm' && (
                <Button variant="outline" size="sm" onClick={() => setView('negotiation')}>
                  View negotiation
                </Button>
              )}
              {workflow?.current_node?.startsWith('retrieve') && (
                <Button variant="outline" size="sm" onClick={() => setView('workflow')}>
                  View retrieval
                </Button>
              )}
            </div>
          </div>
        )}

        {showApproval && (
          <div className="sticky bottom-0 z-20 border-t-2 border-primary bg-background/95 backdrop-blur px-8 py-4 shadow-lg">
            <div className="flex flex-col lg:flex-row lg:items-center gap-4">
              <div className="flex-1">
                <p className="font-semibold text-primary flex items-center gap-2">
                  <CheckCircle2 className="h-5 w-5" />
                  Human approval required
                </p>
                <p className="text-sm text-muted-foreground mt-1">
                  Recommend: {activeRec?.supplier_name || activeRec?.recommended_supplier_name} ·{' '}
                  {((activeRec?.confidence || 0) * 100).toFixed(0)}% confidence ·{' '}
                  Score {activeRec?.overall_score}
                </p>
              </div>
              <textarea
                className="w-full lg:w-64 rounded-md border border-border bg-secondary/30 p-2 text-sm"
                placeholder="Comments (optional)"
                value={approvalComments}
                onChange={(e) => setApprovalComments(e.target.value)}
                rows={1}
              />
              <div className="flex gap-2 shrink-0">
                <Button onClick={() => handleApproval('APPROVED')} disabled={loading}>Approve</Button>
                <Button variant="destructive" onClick={() => handleApproval('REJECTED')} disabled={loading}>Reject</Button>
                <Button variant="outline" onClick={() => handleApproval('RENEGOTIATE')} disabled={loading}>Renegotiate</Button>
                <Button variant="ghost" size="sm" onClick={() => setView('analysis')}>Details</Button>
              </div>
            </div>
          </div>
        )}

        <div className={cn('p-8 space-y-6', showApproval && 'pb-32')}>
          <AnimatePresence mode="wait">
            {view === 'dashboard' && (
              <motion.div key="dash" initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} className="space-y-6">
                <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
                  {[
                    { label: 'Suppliers', value: suppliers.length, icon: Users },
                    { label: 'Documents', value: documents.length, icon: FileText },
                    { label: 'Retrieval Stages', value: retrieval.length || '—', icon: FileText },
                    { label: 'Confidence', value: recommendation ? `${(recommendation.confidence * 100).toFixed(0)}%` : '—', icon: Zap },
                  ].map((s) => (
                    <Card key={s.label}>
                      <CardContent className="pt-6 flex items-center gap-4">
                        <div className="h-10 w-10 rounded-lg bg-primary/10 flex items-center justify-center">
                          <s.icon className="h-5 w-5 text-primary" />
                        </div>
                        <div>
                          <p className="text-2xl font-bold">{s.value}</p>
                          <p className="text-xs text-muted-foreground">{s.label}</p>
                        </div>
                      </CardContent>
                    </Card>
                  ))}
                </div>
                <Card>
                  <CardHeader>
                    <CardTitle>Enterprise Multi-Agent Procurement</CardTitle>
                  </CardHeader>
                  <CardContent className="space-y-4">
                    <p className="text-muted-foreground">
                      Live Vultr agents plan, retrieve documents multiple times via VultronRetriever, negotiate in parallel,
                      call finance/risk/compliance tools, and produce an explainable recommendation for human approval.
                    </p>
                    {health && (
                      <div className="rounded-lg border border-border bg-secondary/30 p-3 text-xs space-y-1">
                        <p>
                          Provider: <span className="text-primary font-medium">{health.provider}</span>
                          {' · '}Live LLM: <span className="text-primary font-medium">{String(health.live_llm)}</span>
                        </p>
                        {health.models && (
                          <p className="text-muted-foreground">
                            Reasoning: {health.models.reasoning} · Retriever: {health.models.retriever}
                          </p>
                        )}
                        {diagnostics && (
                          <p className={cn('font-medium', diagnostics.status === 'ok' ? 'text-green-400' : 'text-amber-400')}>
                            API diagnostics: {diagnostics.status} · DB {diagnostics.checks?.database?.ok ? '✓' : '✗'}
                            {!diagnostics.checks?.vultr_chat?.skipped && (
                              <> · Vultr chat {diagnostics.checks?.vultr_chat?.ok ? '✓' : '✗'}</>
                            )}
                            {!diagnostics.checks?.vultr_rerank?.skipped && (
                              <> · Vultron rerank {diagnostics.checks?.vultr_rerank?.ok ? '✓' : '✗'}</>
                            )}
                          </p>
                        )}
                      </div>
                    )}
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                      {[
                        ['title', 'Request title', form.title],
                        ['description', 'Description', form.description],
                        ['item', 'Line item', form.item],
                        ['quantity', 'Quantity', form.quantity],
                        ['budget_usd', 'Budget (USD)', form.budget_usd],
                        ['delivery_days_max', 'Max delivery days', form.delivery_days_max],
                        ['warranty_years_min', 'Min warranty years', form.warranty_years_min],
                      ].map(([key, label, value]) => (
                        <label key={key as string} className="text-sm space-y-1">
                          <span className="text-muted-foreground">{label}</span>
                          <input
                            className="w-full rounded-md border border-border bg-secondary/30 px-3 py-2"
                            value={value as string | number}
                            onChange={(e) => setForm((f) => ({ ...f, [key as string]: e.target.value }))}
                          />
                        </label>
                      ))}
                    </div>
                    <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
                      {['Planning', 'Multi-stage Retrieval', 'Negotiation Swarm', 'Decision + HITL'].map((step) => (
                        <div key={step} className="rounded-lg border border-border p-3 text-center text-sm">
                          {step}
                        </div>
                      ))}
                    </div>
                  </CardContent>
                </Card>
              </motion.div>
            )}

            {view === 'workflow' && (
              <motion.div key="wf" initial={{ opacity: 0 }} animate={{ opacity: 1 }} className="space-y-6">
                {graph && (
                  <>
                    <div className="space-y-2">
                      <div className="flex justify-between text-sm">
                        <span>Workflow Progress</span>
                        <span>{progress}%</span>
                      </div>
                      <Progress value={progress} />
                    </div>
                    <div className="grid grid-cols-2 md:grid-cols-4 lg:grid-cols-6 gap-3">
                      {graph.nodes.map((node: any, i: number) => {
                        const Icon = NODE_ICONS[node.id] || Bot
                        return (
                          <motion.div
                            key={node.id}
                            initial={{ opacity: 0, scale: 0.9 }}
                            animate={{ opacity: 1, scale: 1 }}
                            transition={{ delay: i * 0.05 }}
                            className={cn(
                              'rounded-lg border p-4 text-center transition-all',
                              node.status === 'active' && 'border-primary bg-primary/10 shadow-lg shadow-primary/20',
                              node.status === 'completed' && 'border-green-500/30 bg-green-500/5',
                              node.status === 'pending' && 'border-border opacity-50'
                            )}
                          >
                            <Icon className={cn('h-6 w-6 mx-auto mb-2', node.status === 'active' && 'text-primary animate-pulse')} />
                            <p className="text-xs font-medium">{node.label}</p>
                          </motion.div>
                        )
                      })}
                    </div>
                  </>
                )}
                {state?.plan && (
                  <Card>
                    <CardHeader><CardTitle>Planning Output</CardTitle></CardHeader>
                    <CardContent>
                      <pre className="text-xs bg-secondary/50 rounded-lg p-4 overflow-auto max-h-48">
                        {JSON.stringify(state.plan.retrieval_plan || state.plan, null, 2)}
                      </pre>
                    </CardContent>
                  </Card>
                )}
                {retrieval.length > 0 && (
                  <Card>
                    <CardHeader><CardTitle>Retrieval Stages ({retrieval.length})</CardTitle></CardHeader>
                    <CardContent className="space-y-3">
                      {retrieval.map((r: any, i: number) => (
                        <div key={i} className="rounded-lg border border-border p-3 animate-slide-up">
                          <div className="flex justify-between text-sm mb-1">
                            <span className="font-medium">{r.stage}</span>
                            <span className="text-primary">{r.source}</span>
                          </div>
                          <p className="text-xs text-muted-foreground">{r.query}</p>
                          <p className="text-xs mt-1">{r.results?.length || 0} results retrieved</p>
                        </div>
                      ))}
                    </CardContent>
                  </Card>
                )}
              </motion.div>
            )}

            {view === 'negotiation' && (
              <motion.div key="neg" initial={{ opacity: 0 }} animate={{ opacity: 1 }} className="space-y-6">
                <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4">
                  {asOfferList(negotiation, state).map((offer: any, i: number) => (
                    <motion.div key={i} initial={{ opacity: 0, y: 20 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: i * 0.1 }}>
                      <Card className="border-primary/20">
                        <CardHeader className="pb-2">
                          <CardTitle className="text-base">{offer.supplier_name || 'Supplier'}</CardTitle>
                          {offer.buyer_agent && (
                            <p className="text-xs text-muted-foreground">Handled by {offer.buyer_agent}</p>
                          )}
                        </CardHeader>
                        <CardContent className="space-y-2 text-sm">
                          <div className="text-2xl font-bold text-primary">
                            ${offer.unit_price_usd != null ? Number(offer.unit_price_usd).toFixed(2) : '—'}
                            <span className="text-sm font-normal text-muted-foreground">/unit</span>
                          </div>
                          <p>Warranty: {offer.warranty_years}yr · Delivery: {offer.delivery_days}d</p>
                          <p>Terms: {offer.payment_terms}</p>
                          {offer.extras && Object.keys(offer.extras).length > 0 && (
                            <div className="text-xs text-green-400">{Object.keys(offer.extras).join(', ')}</div>
                          )}
                        </CardContent>
                      </Card>
                    </motion.div>
                  ))}
                </div>

                <Card className="border-amber-500/30">
                  <CardHeader>
                    <CardTitle>Shared Bid Board</CardTitle>
                    <p className="text-xs text-muted-foreground">
                      Buyer agents post competitor bids here. Other agents read this and pressure their supplier to outbid or improve terms.
                    </p>
                  </CardHeader>
                  <CardContent className="space-y-2 max-h-64 overflow-auto">
                    {(state?.negotiation?.board_posts || []).length === 0 && (
                      <p className="text-sm text-muted-foreground">Board posts appear during negotiation…</p>
                    )}
                    {(state?.negotiation?.board_posts || []).map((p: any, i: number) => (
                      <div key={i} className="rounded-lg border border-amber-500/20 bg-amber-500/5 p-3 text-sm">
                        <div className="flex justify-between gap-2 text-xs mb-1">
                          <span className="text-amber-400 font-medium">{p.posted_by}</span>
                          <span className="text-muted-foreground">Round {p.round}</span>
                        </div>
                        <p>{p.note || p.message}</p>
                        <p className="text-xs text-primary mt-1">
                          {p.supplier_name}: ${p.unit_price_usd}/unit · {p.warranty_years}yr · {p.delivery_days}d
                        </p>
                      </div>
                    ))}
                  </CardContent>
                </Card>

                <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                  {(state?.negotiation?.threads || []).map((thread: any) => (
                    <Card key={thread.supplier_id}>
                      <CardHeader className="pb-2">
                        <CardTitle className="text-base">
                          {thread.buyer_agent} ↔ {thread.supplier_name}
                        </CardTitle>
                      </CardHeader>
                      <CardContent className="space-y-2 max-h-80 overflow-auto">
                        {(thread.messages || []).filter((m: any) => m.event_type !== 'BOARD_POST').map((m: any, i: number) => (
                          <div
                            key={i}
                            className={cn(
                              'rounded-lg p-3 text-sm border',
                              m.speaker === 'BUYER' ? 'border-primary/30 bg-primary/5' : 'border-border bg-secondary/30'
                            )}
                          >
                            <div className="flex justify-between text-xs mb-1">
                              <span className="font-medium text-primary">
                                {m.speaker === 'BUYER' ? m.buyer_name : m.supplier_name}
                              </span>
                              <span className="text-muted-foreground">R{m.round}</span>
                            </div>
                            <p>{m.message}</p>
                            {m.board_reference && (
                              <p className="text-xs text-amber-400 mt-1">Leverage: {m.board_reference}</p>
                            )}
                          </div>
                        ))}
                      </CardContent>
                    </Card>
                  ))}
                </div>

                {!(state?.negotiation?.threads || []).length && (
                  <Card>
                    <CardHeader><CardTitle>Negotiation Timeline</CardTitle></CardHeader>
                    <CardContent className="space-y-2 max-h-96 overflow-auto">
                      {(negotiation?.events || state?.negotiation?.events || []).map((e: any, i: number) => (
                        <div
                          key={i}
                          className={cn(
                            'rounded-lg p-3 text-sm border',
                            e.event_type === 'BOARD_POST' ? 'border-amber-500/30 bg-amber-500/5' :
                            e.event_type === 'BUYER_MESSAGE' ? 'border-primary/30 bg-primary/5' : 'border-border'
                          )}
                        >
                          <span className="text-xs text-primary font-mono mr-2">[{e.event_type}]</span>
                          {e.message}
                        </div>
                      ))}
                    </CardContent>
                  </Card>
                )}
              </motion.div>
            )}

            {view === 'analysis' && (
              <motion.div key="analysis" initial={{ opacity: 0 }} animate={{ opacity: 1 }} className="space-y-6">
                <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
                  <Card>
                    <CardHeader><CardTitle className="flex items-center gap-2"><TrendingUp className="h-4 w-4" /> Finance</CardTitle></CardHeader>
                    <CardContent className="space-y-3">
                      {finance.map((f: any, i: number) => (
                        <div key={i} className="rounded border border-border p-3 text-sm">
                          <p className="font-medium">{f.supplier_name}</p>
                          <p>TCO: ${f.tco?.tco_usd?.toLocaleString()}</p>
                          <p>Score: {f.finance_score}</p>
                          {f.narrative && <p className="text-xs text-muted-foreground mt-1">{f.narrative}</p>}
                          <p className="text-xs text-muted-foreground">Tools: {f.tools_used?.join(', ')}</p>
                        </div>
                      ))}
                    </CardContent>
                  </Card>
                  <Card>
                    <CardHeader><CardTitle className="flex items-center gap-2"><Shield className="h-4 w-4" /> Risk</CardTitle></CardHeader>
                    <CardContent className="space-y-3">
                      {risk.map((r: any, i: number) => (
                        <div key={i} className="rounded border border-border p-3 text-sm">
                          <p className="font-medium">{r.supplier_name}</p>
                          <p>Risk Score: {r.risk_score}/100</p>
                          <p className="text-xs">Confidence: {(r.risk?.confidence * 100).toFixed(0)}%</p>
                        </div>
                      ))}
                    </CardContent>
                  </Card>
                  <Card>
                    <CardHeader><CardTitle className="flex items-center gap-2"><Gavel className="h-4 w-4" /> Compliance</CardTitle></CardHeader>
                    <CardContent className="space-y-3">
                      {(compliance?.evaluations || []).map((c: any, i: number) => (
                        <div key={i} className="rounded border border-border p-3 text-sm">
                          <p className="font-medium">{c.supplier_name}</p>
                          <p>Score: {c.compliance?.compliance_score}/100</p>
                          {c.compliance?.violations?.length > 0 && (
                            <p className="text-red-400 text-xs">{c.compliance.violations.join('; ')}</p>
                          )}
                        </div>
                      ))}
                    </CardContent>
                  </Card>
                </div>

                {recommendation && (
                  <Card className="border-primary/30">
                    <CardHeader>
                      <CardTitle>Recommendation — {recommendation.supplier_name || recommendation.recommended_supplier_name}</CardTitle>
                    </CardHeader>
                    <CardContent className="space-y-4">
                      <div className="flex gap-6">
                        <div>
                          <p className="text-3xl font-bold text-primary">{((recommendation.confidence || 0) * 100).toFixed(0)}%</p>
                          <p className="text-xs text-muted-foreground">Confidence</p>
                        </div>
                        <div>
                          <p className="text-3xl font-bold">{recommendation.overall_score}</p>
                          <p className="text-xs text-muted-foreground">Overall Score</p>
                        </div>
                        <div>
                          <p className="text-3xl font-bold text-green-400">${recommendation.savings_usd?.toLocaleString()}</p>
                          <p className="text-xs text-muted-foreground">Est. Savings</p>
                        </div>
                      </div>
                      <p className="text-sm">{recommendation.explanation}</p>
                      <div className="grid grid-cols-2 gap-4">
                        <div>
                          <p className="text-xs font-medium text-green-400 mb-1">Pros</p>
                          <ul className="text-sm space-y-1">{recommendation.pros?.map((p: string, i: number) => <li key={i}>+ {p}</li>)}</ul>
                        </div>
                        <div>
                          <p className="text-xs font-medium text-amber-400 mb-1">Cons</p>
                          <ul className="text-sm space-y-1">{recommendation.cons?.map((c: string, i: number) => <li key={i}>- {c}</li>)}</ul>
                        </div>
                      </div>
                      {recommendation.citations?.length > 0 && (
                        <div>
                          <p className="text-xs font-medium mb-2">Evidence Citations ({recommendation.citations.length})</p>
                          <div className="space-y-2 max-h-40 overflow-auto">
                            {recommendation.citations.slice(0, 5).map((c: any, i: number) => (
                              <div key={i} className="text-xs bg-secondary/50 rounded p-2 border border-border">
                                <span className="text-primary">{c.document_title}</span> — {c.excerpt?.slice(0, 120)}...
                              </div>
                            ))}
                          </div>
                        </div>
                      )}
                      {workflow?.status === 'AWAITING_APPROVAL' && (
                        <p className="text-sm text-primary border-t border-border pt-4">
                          Use the approval bar at the bottom of the screen to Approve, Reject, or Renegotiate.
                        </p>
                      )}
                    </CardContent>
                  </Card>
                )}
                {!recommendation && workflow?.status === 'AWAITING_APPROVAL' && state?.recommendation && (
                  <Card className="border-primary/30">
                    <CardHeader><CardTitle>Recommendation loading…</CardTitle></CardHeader>
                    <CardContent><p className="text-sm">Approval bar is available at the bottom of the screen.</p></CardContent>
                  </Card>
                )}
              </motion.div>
            )}

            {view === 'documents' && (
              <motion.div key="docs" initial={{ opacity: 0 }} animate={{ opacity: 1 }}>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  {documents.map((d: any) => (
                    <Card key={d.id}>
                      <CardContent className="pt-6">
                        <p className="font-medium">{d.title}</p>
                        <p className="text-xs text-primary mt-1">{d.document_type}</p>
                        <p className="text-xs text-muted-foreground mt-2">{d.file_path}</p>
                      </CardContent>
                    </Card>
                  ))}
                </div>
              </motion.div>
            )}

            {view === 'logs' && (
              <motion.div key="logs" initial={{ opacity: 0 }} animate={{ opacity: 1 }} className="space-y-4">
                <Card>
                  <CardHeader><CardTitle>Agent Execution Log</CardTitle></CardHeader>
                  <CardContent className="space-y-2 max-h-[600px] overflow-auto font-mono text-xs">
                    {agents.map((a: any) => (
                      <div key={a.id} className="border-b border-border pb-2">
                        <span className="text-primary">[{a.agent_name}]</span> {a.output_summary}
                        {a.tools_called?.length > 0 && <span className="text-muted-foreground"> · tools: {a.tools_called.join(', ')}</span>}
                      </div>
                    ))}
                    {events.map((e: any) => (
                      <div key={e.id} className="border-b border-border pb-2">
                        <span className="text-amber-400">[{e.node_name}]</span> {e.event_type}: {e.payload?.message || ''}
                      </div>
                    ))}
                  </CardContent>
                </Card>
              </motion.div>
            )}
          </AnimatePresence>
        </div>
      </main>
    </div>
  )
}
