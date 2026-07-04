import { Badge } from '@/components/ui/badge'

interface RetrievalListProps {
  items: any[]
}

export function RetrievalList({ items }: RetrievalListProps) {
  if (!items.length) return null

  return (
    <div>
      <h3 className="section-title mb-4">Document retrieval</h3>
      <div className="rounded-lg border border-border bg-white divide-y divide-border">
        {items.map((r: any, i: number) => (
          <div key={i} className="flex items-start justify-between gap-4 px-4 py-3">
            <div className="min-w-0">
              <p className="text-sm font-medium">{r.stage || 'Retrieval'}</p>
              <p className="text-xs text-muted-foreground mt-0.5 truncate">{r.query}</p>
            </div>
            <div className="shrink-0 text-right">
              <Badge variant="muted">{r.source}</Badge>
              <p className="text-xs text-muted-foreground mt-1">{r.results?.length || 0} results</p>
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}
