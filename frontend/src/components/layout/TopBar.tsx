import { Badge } from '@/components/ui/badge'
import { cn } from '@/lib/utils'

interface TopBarProps {
  title: string
  workflow?: { status?: string; current_node?: string } | null
  liveHint?: string | null
  polling?: boolean
}

const STATUS_VARIANT: Record<string, 'default' | 'primary' | 'success' | 'warning' | 'muted'> = {
  PENDING: 'muted',
  PLANNING: 'primary',
  RETRIEVING: 'primary',
  NEGOTIATING: 'primary',
  AWAITING_APPROVAL: 'warning',
  COMPLETED: 'success',
  APPROVED: 'success',
  REJECTED: 'muted',
}

function formatNode(node?: string) {
  if (!node) return null
  return node.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase())
}

export function TopBar({ title, workflow, liveHint, polling }: TopBarProps) {
  const status = workflow?.status
  const variant = status ? STATUS_VARIANT[status] || 'default' : 'muted'

  return (
    <header className="sticky top-0 z-10 border-b border-border bg-white/90 backdrop-blur-sm">
      <div className="flex h-14 items-center justify-between px-6">
        <div>
          <h1 className="text-base font-semibold">{title}</h1>
          {workflow && (
            <div className="mt-0.5 flex items-center gap-2">
              <Badge variant={variant}>{status?.replace(/_/g, ' ') || 'Idle'}</Badge>
              {workflow.current_node && (
                <span className="text-xs text-muted-foreground">{formatNode(workflow.current_node)}</span>
              )}
            </div>
          )}
        </div>
        {polling && (
          <div className="flex items-center gap-2">
            <span className="relative flex h-2 w-2">
              <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-blue-400 opacity-40" />
              <span className="relative inline-flex h-2 w-2 rounded-full bg-blue-500" />
            </span>
            <span className="text-xs text-muted-foreground">Updating</span>
          </div>
        )}
      </div>
      {liveHint && (
        <div className={cn('border-t border-border bg-zinc-50 px-6 py-2.5')}>
          <p className="text-sm text-muted-foreground truncate">{liveHint}</p>
        </div>
      )}
    </header>
  )
}
