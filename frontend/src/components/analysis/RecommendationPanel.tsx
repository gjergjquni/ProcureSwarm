interface RecommendationPanelProps {
  recommendation: any
}

export function RecommendationPanel({ recommendation }: RecommendationPanelProps) {
  if (!recommendation) return null

  const name = recommendation.supplier_name || recommendation.recommended_supplier_name
  const breakdown = recommendation.score_breakdown || {}

  return (
    <div className="rounded-lg border border-border bg-white">
      <div className="border-b border-border px-6 py-5">
        <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">Recommendation</p>
        <h2 className="text-xl font-semibold mt-1">{name}</h2>
      </div>

      <div className="grid grid-cols-3 divide-x divide-border border-b border-border">
        <div className="px-6 py-4">
          <p className="text-2xl font-semibold tabular-nums">
            {Math.round((recommendation.confidence || 0) * 100)}%
          </p>
          <p className="text-xs text-muted-foreground mt-0.5">Confidence</p>
        </div>
        <div className="px-6 py-4">
          <p className="text-2xl font-semibold tabular-nums">{recommendation.overall_score}</p>
          <p className="text-xs text-muted-foreground mt-0.5">Overall score</p>
        </div>
        <div className="px-6 py-4">
          <p className="text-2xl font-semibold tabular-nums text-emerald-600">
            ${Number(recommendation.savings_usd || 0).toLocaleString()}
          </p>
          <p className="text-xs text-muted-foreground mt-0.5">Est. savings</p>
        </div>
      </div>

      <div className="px-6 py-5 space-y-5">
        <p className="text-sm leading-relaxed text-muted-foreground">{recommendation.explanation}</p>

        {Object.keys(breakdown).length > 0 && (
          <div>
            <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground mb-3">Score breakdown</p>
            <div className="space-y-2">
              {Object.entries(breakdown).map(([key, val]) => (
                <div key={key} className="flex items-center gap-3">
                  <span className="w-24 text-xs text-muted-foreground capitalize">{key}</span>
                  <div className="flex-1 h-1.5 rounded-full bg-zinc-100 overflow-hidden">
                    <div
                      className="h-full rounded-full bg-zinc-400"
                      style={{ width: `${Math.min(100, Number(val))}%` }}
                    />
                  </div>
                  <span className="w-8 text-xs tabular-nums text-right">{String(val)}</span>
                </div>
              ))}
            </div>
          </div>
        )}

        <div className="grid gap-6 sm:grid-cols-2">
          {recommendation.pros?.length > 0 && (
            <div>
              <p className="text-xs font-medium text-muted-foreground mb-2">Advantages</p>
              <ul className="space-y-1.5 text-sm">
                {recommendation.pros.map((p: string, i: number) => (
                  <li key={i} className="text-muted-foreground">· {p}</li>
                ))}
              </ul>
            </div>
          )}
          {recommendation.cons?.length > 0 && (
            <div>
              <p className="text-xs font-medium text-muted-foreground mb-2">Considerations</p>
              <ul className="space-y-1.5 text-sm">
                {recommendation.cons.map((c: string, i: number) => (
                  <li key={i} className="text-muted-foreground">· {c}</li>
                ))}
              </ul>
            </div>
          )}
        </div>

        {recommendation.citations?.length > 0 && (
          <div>
            <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground mb-3">
              Supporting evidence ({recommendation.citations.length})
            </p>
            <div className="space-y-2 max-h-48 overflow-y-auto">
              {recommendation.citations.slice(0, 6).map((c: any, i: number) => (
                <div key={i} className="rounded-md bg-zinc-50 px-3 py-2.5 text-xs">
                  <p className="font-medium text-foreground">{c.document_title}</p>
                  <p className="text-muted-foreground mt-1 line-clamp-2">{c.excerpt}</p>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
