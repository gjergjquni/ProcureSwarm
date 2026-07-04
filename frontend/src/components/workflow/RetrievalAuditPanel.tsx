import { Badge } from '@/components/ui/badge'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'

interface RetrievalAuditPanelProps {
  audit?: any[]
  vultrUsage?: any
  health?: any
}

export function RetrievalAuditPanel({ audit = [], vultrUsage, health }: RetrievalAuditPanelProps) {
  if (!audit.length && !vultrUsage) return null

  return (
    <div className="space-y-4">
      {audit.length > 0 && (
        <div>
          <div className="flex items-center justify-between mb-3">
            <h3 className="section-title">Retrieval audit trail</h3>
            {vultrUsage && (
              <Badge variant="muted">
                VultronRetriever · {vultrUsage.rerank_calls || 0} reranks ·{' '}
                {vultrUsage.live ? 'LIVE Vultr' : 'offline'}
              </Badge>
            )}
          </div>
          <div className="rounded-lg border border-border bg-white divide-y divide-border font-mono text-xs">
            {audit.map((entry: any, i: number) => (
              <div key={i} className="px-4 py-2.5">
                <span className="text-muted-foreground">[{entry.goal || entry.stage}]</span>{' '}
                {entry.query?.slice(0, 80)}
                {entry.query?.length > 80 ? '…' : ''} → {entry.hits ?? entry.results?.length ?? 0} hits
                {entry.source && (
                  <span className="text-muted-foreground"> · {entry.source}</span>
                )}
              </div>
            ))}
          </div>
        </div>
      )}

      {vultrUsage && (
        <Card>
          <CardHeader>
            <CardTitle className="text-base">Vultr infrastructure used</CardTitle>
          </CardHeader>
          <CardContent className="grid gap-3 sm:grid-cols-2 text-sm">
            <div>
              <p className="text-muted-foreground">Reasoning</p>
              <p className="font-mono text-primary">{vultrUsage.reasoning_model || health?.models?.reasoning}</p>
            </div>
            <div>
              <p className="text-muted-foreground">Negotiation</p>
              <p className="font-mono text-primary">{vultrUsage.negotiation_model || health?.models?.negotiation}</p>
            </div>
            <div>
              <p className="text-muted-foreground">VultronRetriever</p>
              <p className="font-mono text-primary">{vultrUsage.rerank_model || health?.models?.retriever}</p>
            </div>
            <div>
              <p className="text-muted-foreground">Rerank calls</p>
              <p className="font-mono text-primary">{vultrUsage.rerank_calls || 0}</p>
            </div>
          </CardContent>
        </Card>
      )}
    </div>
  )
}
