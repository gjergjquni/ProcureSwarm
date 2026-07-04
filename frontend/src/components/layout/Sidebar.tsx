import { FileText, LayoutDashboard, List, Network, TrendingUp, Users } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'

export type View = 'dashboard' | 'workflow' | 'negotiation' | 'analysis' | 'documents' | 'logs'

const NAV: { id: View; label: string; icon: typeof LayoutDashboard }[] = [
  { id: 'dashboard', label: 'Overview', icon: LayoutDashboard },
  { id: 'workflow', label: 'Workflow', icon: Network },
  { id: 'negotiation', label: 'Negotiation', icon: Users },
  { id: 'analysis', label: 'Analysis', icon: TrendingUp },
  { id: 'documents', label: 'Documents', icon: FileText },
  { id: 'logs', label: 'Audit log', icon: List },
]

interface SidebarProps {
  view: View
  onViewChange: (view: View) => void
  onStart: () => void
  loading: boolean
  polling: boolean
}

export function Sidebar({ view, onViewChange, onStart, loading, polling }: SidebarProps) {
  return (
    <aside className="flex w-56 shrink-0 flex-col border-r border-border bg-white">
      <div className="flex h-14 items-center gap-2.5 border-b border-border px-5">
        <div className="flex h-7 w-7 items-center justify-center rounded bg-zinc-900 text-xs font-semibold text-white">
          PS
        </div>
        <div>
          <p className="text-sm font-semibold leading-none">ProcureSwarm</p>
          <p className="text-[11px] text-muted-foreground mt-0.5">Procurement</p>
        </div>
      </div>

      <nav className="flex-1 space-y-0.5 p-3">
        {NAV.map(({ id, label, icon: Icon }) => (
          <button
            key={id}
            onClick={() => onViewChange(id)}
            className={cn(
              'flex w-full items-center gap-2.5 rounded-md px-3 py-2 text-sm transition-colors',
              view === id
                ? 'bg-zinc-100 font-medium text-foreground'
                : 'text-muted-foreground hover:bg-zinc-50 hover:text-foreground'
            )}
          >
            <Icon className="h-4 w-4 shrink-0 opacity-70" />
            {label}
          </button>
        ))}
      </nav>

      <div className="border-t border-border p-3">
        <Button onClick={onStart} disabled={loading || polling} className="w-full" size="default">
          {polling ? 'Processing…' : 'New request'}
        </Button>
      </div>
    </aside>
  )
}
