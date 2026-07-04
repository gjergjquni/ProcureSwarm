interface MetricRowProps {
  label: string
  value: string | number
  sub?: string
}

export function MetricRow({ label, value, sub }: MetricRowProps) {
  return (
    <div className="flex items-baseline justify-between gap-4 py-2 border-b border-border/60 last:border-0">
      <span className="text-sm text-muted-foreground">{label}</span>
      <div className="text-right">
        <span className="text-sm font-medium tabular-nums">{value}</span>
        {sub && <p className="text-xs text-muted-foreground">{sub}</p>}
      </div>
    </div>
  )
}

import type { ReactNode } from 'react'

interface AnalysisSectionProps {
  title: string
  items: any[]
  renderItem: (item: any, i: number) => ReactNode
}

export function AnalysisSection({ title, items, renderItem }: AnalysisSectionProps) {
  return (
    <div className="rounded-lg border border-border bg-white p-5">
      <h3 className="text-sm font-medium mb-4">{title}</h3>
      {items.length === 0 ? (
        <p className="text-sm text-muted-foreground">No data available.</p>
      ) : (
        <div className="space-y-1">{items.map(renderItem)}</div>
      )}
    </div>
  )
}
