const API_BASE = ''

async function fetchJson<T>(url: string, options?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${url}`, {
    headers: { 'Content-Type': 'application/json', ...options?.headers },
    ...options,
  })
  if (!res.ok) {
    const text = await res.text()
    throw new Error(text || res.statusText)
  }
  return res.json()
}

export interface ProcurementRequest {
  title: string
  description?: string
  category: string
  industry: string
  line_items: { description: string; quantity: number; unit_of_measure: string }[]
  constraints: {
    budget_usd: number
    delivery_days_max: number
    warranty_years_min: number
    preferred_supplier_tier: string
    industry?: string
  }
}

export const api = {
  health: () => fetchJson<{ status: string; demo_mode: boolean }>('/health'),
  diagnostics: () => fetchJson<any>('/health/diagnostics'),
  createRequest: (data: ProcurementRequest) =>
    fetchJson<{ request_id: string; workflow_id: string; status: string; message: string }>(
      '/v1/procurement/request',
      { method: 'POST', body: JSON.stringify(data) }
    ),
  getWorkflow: (id: string) => fetchJson<any>(`/v1/workflow/${id}`),
  getWorkflowGraph: (id: string) => fetchJson<any>(`/v1/workflow/${id}/graph`),
  getWorkflowState: (id: string) => fetchJson<any>(`/v1/workflow/${id}/state`),
  getWorkflowEvents: (id: string) => fetchJson<any[]>(`/v1/workflow/${id}/events`),
  getNegotiation: (id: string) => fetchJson<any>(`/v1/workflow/${id}/negotiation`),
  getFinance: (id: string) => fetchJson<any[]>(`/v1/workflow/${id}/finance`),
  getRisk: (id: string) => fetchJson<any[]>(`/v1/workflow/${id}/risk`),
  getCompliance: (id: string) => fetchJson<any>(`/v1/workflow/${id}/compliance`),
  getRetrieval: (id: string) => fetchJson<any[]>(`/v1/workflow/${id}/retrieval`),
  getRecommendation: (id: string) => fetchJson<any>(`/v1/recommendation/${id}`),
  getAgents: (id: string) => fetchJson<any[]>(`/v1/workflow/${id}/agents`),
  getBlackboard: (id: string) => fetchJson<any>(`/v1/workflow/${id}/blackboard`),
  getChannels: (id: string) => fetchJson<any>(`/v1/integrations/channels/${id}`),
  getSupplierIntegrations: () => fetchJson<any[]>('/v1/integrations/suppliers/config'),
  getIntegrationConfig: () => fetchJson<any>('/v1/integrations/config'),
  getTools: () => fetchJson<any>('/v1/tools'),
  getRetrievalAudit: (id: string) => fetchJson<any>(`/v1/workflow/${id}/retrieval-audit`),
  submitApproval: (workflow_id: string, decision: string, comments?: string) =>
    fetchJson<any>('/v1/approval', {
      method: 'POST',
      body: JSON.stringify({ workflow_id, decision, comments }),
    }),
  getSuppliers: () => fetchJson<any[]>('/v1/suppliers'),
  getDocuments: () => fetchJson<any[]>('/v1/documents'),
  getRequests: () => fetchJson<any[]>('/v1/procurement/requests'),
}
