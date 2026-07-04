import { useCallback, useEffect, useState } from 'react'
import { AnalysisSection, MetricRow } from '@/components/analysis/AnalysisSections'
import { RecommendationPanel } from '@/components/analysis/RecommendationPanel'
import { ApprovalBar } from '@/components/layout/ApprovalBar'
import { Sidebar, type View } from '@/components/layout/Sidebar'
import { TopBar } from '@/components/layout/TopBar'
import { NegotiationActivity } from '@/components/negotiation/NegotiationActivity'
import { SupplierTable } from '@/components/negotiation/SupplierTable'
import { Badge } from '@/components/ui/badge'
import { Input } from '@/components/ui/input'
import { RetrievalAuditPanel } from '@/components/workflow/RetrievalAuditPanel'
import { RetrievalList } from '@/components/workflow/RetrievalList'
import { WorkflowStepper } from '@/components/workflow/WorkflowStepper'
import { api } from '@/services/api'

const DEFAULT_REQUEST = {
  title: '100x Dell Latitude 7450 Laptops',
  description: 'Engineering team refresh Q3 2026',
  category: 'IT_HARDWARE',
  line_items: [{ description: 'Dell Latitude 7450, i7, 32GB RAM, 512GB SSD', quantity: 100, unit_of_measure: 'EA' }],
  constraints: { budget_usd: 90000, delivery_days_max: 21, warranty_years_min: 3, preferred_supplier_tier: 'TIER_1' },
}

const VIEW_TITLES: Record<View, string> = {
  dashboard: 'Overview',
  workflow: 'Workflow',
  negotiation: 'Negotiation',
  analysis: 'Analysis',
  documents: 'Documents',
  logs: 'Audit log',
}

function asOfferList(negotiation: any, state: any): any[] {
  const raw = negotiation?.offers ?? state?.negotiation?.offers
  return Array.isArray(raw) ? raw : Object.values(raw || {})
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
      setRetrieval(ret.length ? ret : st?.retrieval_results || [])
      setEvents(evts)
      setAgents(agt)

      const latestEvent = evts.length ? evts[evts.length - 1] : null
      if (wf.status === 'AWAITING_APPROVAL') {
        setLiveHint('Recommendation ready for your review.')
      } else if (wf.current_node === 'evidence_gathering' || wf.current_node === 'supplemental_evidence') {
        const audit = st?.retrieval_audit || []
        const last = audit[audit.length - 1]
        setLiveHint(
          last?.query
            ? `Retrieval Agent: "${last.query.slice(0, 50)}…" → ${last.hits ?? 0} docs (${last.goal})`
            : 'Retrieval Agent searching enterprise documents via VultronRetriever…'
        )
      } else if (latestEvent?.payload?.message) {
        setLiveHint(latestEvent.payload.message)
      } else if (wf.current_node) {
        setLiveHint(formatNode(wf.current_node))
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

      if (['COMPLETED', 'REJECTED'].includes(wf.status)) setPolling(false)
    } catch (e) {
      console.error(e)
    }
  }, [])

  useEffect(() => {
    api.getDocuments().then(setDocuments).catch(console.error)
    api.health().then(setHealth).catch(console.error)
    api.diagnostics().then(setDiagnostics).catch(console.error)
  }, [])

  useEffect(() => {
    if (!workflowId || !polling) return
    const interval = setInterval(() => refresh(workflowId), 2000)
    return () => clearInterval(interval)
  }, [workflowId, polling, refresh])

  const startDemo = async () => {
    setLoading(true)
    try {
      const res = await api.createRequest({
        title: form.title,
        description: form.description,
        category: 'IT_HARDWARE',
        industry: 'FINANCE',
        line_items: [{ description: form.item, quantity: Number(form.quantity), unit_of_measure: 'EA' }],
        constraints: {
          budget_usd: Number(form.budget_usd),
          delivery_days_max: Number(form.delivery_days_max),
          warranty_years_min: Number(form.warranty_years_min),
          preferred_supplier_tier: 'TIER_1',
          industry: 'FINANCE',
        },
      })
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
      if (decision === 'RENEGOTIATE') setPolling(true)
      else setPolling(false)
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

  const activeRec = recommendation || state?.recommendation
  const showApproval = workflow?.status === 'AWAITING_APPROVAL' && activeRec
  const offers = asOfferList(negotiation, state)

  return (
    <div className="flex h-screen overflow-hidden bg-background">
      <Sidebar
        view={view}
        onViewChange={setView}
        onStart={startDemo}
        loading={loading}
        polling={polling}
      />

      <div className="flex flex-1 flex-col min-w-0">
        <TopBar
          title={VIEW_TITLES[view]}
          workflow={workflow}
          liveHint={polling || liveHint ? liveHint : null}
          polling={polling}
        />

        <main className={`flex-1 overflow-y-auto ${showApproval ? 'pb-28' : ''}`}>
          <div className="page-container">
            {view === 'dashboard' && (
              <div className="space-y-8">
                <div>
                  <h2 className="text-lg font-semibold">New procurement request</h2>
                  <p className="text-sm text-muted-foreground mt-1">
                    Submit a request to run the full procurement workflow.
                  </p>
                </div>

                <div className="rounded-lg border border-border bg-white p-6 space-y-5">
                  <div className="grid gap-4 sm:grid-cols-2">
                    <label className="space-y-1.5 sm:col-span-2">
                      <span className="text-xs font-medium text-muted-foreground">Title</span>
                      <Input value={form.title} onChange={(e) => setForm((f) => ({ ...f, title: e.target.value }))} />
                    </label>
                    <label className="space-y-1.5 sm:col-span-2">
                      <span className="text-xs font-medium text-muted-foreground">Description</span>
                      <Input value={form.description} onChange={(e) => setForm((f) => ({ ...f, description: e.target.value }))} />
                    </label>
                    <label className="space-y-1.5 sm:col-span-2">
                      <span className="text-xs font-medium text-muted-foreground">Line item</span>
                      <Input value={form.item} onChange={(e) => setForm((f) => ({ ...f, item: e.target.value }))} />
                    </label>
                    <label className="space-y-1.5">
                      <span className="text-xs font-medium text-muted-foreground">Quantity</span>
                      <Input type="number" value={form.quantity} onChange={(e) => setForm((f) => ({ ...f, quantity: Number(e.target.value) }))} />
                    </label>
                    <label className="space-y-1.5">
                      <span className="text-xs font-medium text-muted-foreground">Budget (USD)</span>
                      <Input type="number" value={form.budget_usd} onChange={(e) => setForm((f) => ({ ...f, budget_usd: Number(e.target.value) }))} />
                    </label>
                    <label className="space-y-1.5">
                      <span className="text-xs font-medium text-muted-foreground">Max delivery (days)</span>
                      <Input type="number" value={form.delivery_days_max} onChange={(e) => setForm((f) => ({ ...f, delivery_days_max: Number(e.target.value) }))} />
                    </label>
                    <label className="space-y-1.5">
                      <span className="text-xs font-medium text-muted-foreground">Min warranty (years)</span>
                      <Input type="number" value={form.warranty_years_min} onChange={(e) => setForm((f) => ({ ...f, warranty_years_min: Number(e.target.value) }))} />
                    </label>
                  </div>
                </div>

                {health && (
                  <div className="flex flex-wrap gap-3 text-xs text-muted-foreground">
                    <span>Provider: {health.provider}</span>
                    <span>·</span>
                    <span>{health.live_llm ? 'Live inference' : 'Offline mode'}</span>
                    <span>·</span>
                    <span>{documents.length} documents indexed</span>
                    {diagnostics && (
                      <>
                        <span>·</span>
                        <span className={diagnostics.status === 'ok' ? 'text-green-600' : 'text-amber-600'}>
                          Diagnostics: {diagnostics.status}
                          {diagnostics.checks?.vultr_vector_store?.ok ? ' · Vultr Vector Store ✓' : ''}
                          {!diagnostics.checks?.vultr_rerank?.skipped &&
                            (diagnostics.checks?.vultr_rerank?.ok ? ' · Vultron rerank ✓' : ' · Vultron rerank ✗')}
                        </span>
                      </>
                    )}
                  </div>
                )}
              </div>
            )}

            {view === 'workflow' && (
              <div className="space-y-8">
                {graph ? (
                  <WorkflowStepper nodes={graph.nodes} progress={progress} />
                ) : (
                  <p className="text-sm text-muted-foreground">Start a request to view workflow progress.</p>
                )}
                <RetrievalList items={retrieval} />
                <RetrievalAuditPanel
                  audit={state?.retrieval_audit}
                  vultrUsage={state?.vultr_usage}
                  health={health}
                />
                {state?.plan?.retrieval_plan && (
                  <div>
                    <h3 className="section-title mb-3">Planning output</h3>
                    <pre className="rounded-lg border border-border bg-zinc-50 p-4 text-xs overflow-auto max-h-48 font-mono text-muted-foreground">
                      {JSON.stringify(state.plan.retrieval_plan, null, 2)}
                    </pre>
                  </div>
                )}
              </div>
            )}

            {view === 'negotiation' && (
              <div className="space-y-8">
                <div>
                  <h2 className="text-lg font-semibold">Supplier comparison</h2>
                  <p className="text-sm text-muted-foreground mt-1">Final offers from parallel negotiations.</p>
                </div>
                <SupplierTable
                  offers={offers}
                  recommendedId={activeRec?.supplier_id || activeRec?.recommended_supplier_id}
                />
                <div>
                  <h3 className="section-title mb-4">Activity</h3>
                  <NegotiationActivity
                    threads={state?.negotiation?.threads}
                    events={negotiation?.events || state?.negotiation?.events}
                    boardPosts={state?.negotiation?.board_posts}
                  />
                </div>
              </div>
            )}

            {view === 'analysis' && (
              <div className="space-y-8">
                {activeRec && <RecommendationPanel recommendation={activeRec} />}
                <div className="grid gap-4 lg:grid-cols-3">
                  <AnalysisSection
                    title="Finance"
                    items={finance}
                    renderItem={(f, i) => (
                      <div key={i} className="py-2 border-b border-border/60 last:border-0">
                        <p className="text-sm font-medium">{f.supplier_name}</p>
                        <MetricRow label="TCO" value={`$${f.tco?.tco_usd?.toLocaleString() ?? '—'}`} />
                        <MetricRow label="Score" value={f.finance_score ?? '—'} />
                      </div>
                    )}
                  />
                  <AnalysisSection
                    title="Risk"
                    items={risk}
                    renderItem={(r, i) => (
                      <div key={i} className="py-2 border-b border-border/60 last:border-0">
                        <p className="text-sm font-medium">{r.supplier_name}</p>
                        <MetricRow label="Risk score" value={`${r.risk_score}/100`} />
                        <MetricRow label="Confidence" value={`${Math.round((r.risk?.confidence || 0) * 100)}%`} />
                      </div>
                    )}
                  />
                  <AnalysisSection
                    title="Compliance"
                    items={compliance?.evaluations || []}
                    renderItem={(c, i) => (
                      <div key={i} className="py-2 border-b border-border/60 last:border-0">
                        <p className="text-sm font-medium">{c.supplier_name}</p>
                        <MetricRow label="Score" value={`${c.compliance?.compliance_score}/100`} />
                        {c.compliance?.violations?.length > 0 && (
                          <p className="text-xs text-red-600 mt-1">{c.compliance.violations.join('; ')}</p>
                        )}
                      </div>
                    )}
                  />
                </div>
              </div>
            )}

            {view === 'documents' && (
              <div className="rounded-lg border border-border bg-white divide-y divide-border">
                {documents.map((d: any) => (
                  <div key={d.id} className="flex items-center justify-between gap-4 px-4 py-3">
                    <div>
                      <p className="text-sm font-medium">{d.title}</p>
                      <p className="text-xs text-muted-foreground mt-0.5">{d.file_path}</p>
                    </div>
                    <Badge variant="muted">{d.document_type}</Badge>
                  </div>
                ))}
              </div>
            )}

            {view === 'logs' && (
              <div className="rounded-lg border border-border bg-white font-mono text-xs max-h-[640px] overflow-y-auto">
                {[...agents.map((a) => ({ type: 'agent', ...a })), ...events.map((e) => ({ type: 'event', ...e }))]
                  .sort((a, b) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime())
                  .map((entry, i) => (
                    <div key={i} className="border-b border-border/60 px-4 py-2.5 last:border-0">
                      {entry.type === 'agent' ? (
                        <span>
                          <span className="text-muted-foreground">[{entry.agent_name}]</span>{' '}
                          {entry.output_summary}
                        </span>
                      ) : (
                        <span>
                          <span className="text-muted-foreground">[{entry.node_name}]</span>{' '}
                          {entry.payload?.message || entry.event_type}
                        </span>
                      )}
                    </div>
                  ))}
              </div>
            )}
          </div>
        </main>

        {showApproval && (
          <ApprovalBar
            supplierName={activeRec?.supplier_name || activeRec?.recommended_supplier_name}
            confidence={activeRec?.confidence}
            score={activeRec?.overall_score}
            comments={approvalComments}
            onCommentsChange={setApprovalComments}
            onApprove={() => handleApproval('APPROVED')}
            onReject={() => handleApproval('REJECTED')}
            onRenegotiate={() => handleApproval('RENEGOTIATE')}
            loading={loading}
          />
        )}
      </div>
    </div>
  )
}

function formatNode(node: string) {
  return node.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase())
}
