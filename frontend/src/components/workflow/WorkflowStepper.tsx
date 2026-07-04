import { cn } from '@/lib/utils'

interface WorkflowStepperProps {
  nodes: { id: string; label: string; status: string }[]
  progress: number
}

export function WorkflowStepper({ nodes, progress }: WorkflowStepperProps) {
  return (
    <div className="space-y-6">
      <div>
        <div className="mb-2 flex justify-between text-xs text-muted-foreground">
          <span>Progress</span>
          <span>{progress}%</span>
        </div>
        <div className="h-1.5 w-full overflow-hidden rounded-full bg-zinc-100">
          <div
            className="h-full rounded-full bg-blue-600 transition-all duration-500 ease-out"
            style={{ width: `${progress}%` }}
          />
        </div>
      </div>

      <ol className="relative space-y-0">
        {nodes.map((node, i) => {
          const isLast = i === nodes.length - 1
          const isActive = node.status === 'active'
          const isDone = node.status === 'completed'
          return (
            <li key={node.id} className="relative flex gap-4 pb-6 last:pb-0">
              {!isLast && (
                <span
                  className={cn(
                    'absolute left-[11px] top-6 h-full w-px',
                    isDone ? 'bg-blue-200' : 'bg-border'
                  )}
                />
              )}
              <span
                className={cn(
                  'relative z-10 mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full border-2 text-[10px] font-medium',
                  isDone && 'border-blue-600 bg-blue-600 text-white',
                  isActive && 'border-blue-600 bg-white text-blue-600',
                  !isDone && !isActive && 'border-zinc-200 bg-white text-zinc-400'
                )}
              >
                {isDone ? '✓' : i + 1}
              </span>
              <div className="min-w-0 pt-0.5">
                <p
                  className={cn(
                    'text-sm',
                    isActive && 'font-medium text-foreground',
                    isDone && 'text-foreground',
                    !isActive && !isDone && 'text-muted-foreground'
                  )}
                >
                  {node.label}
                </p>
              </div>
            </li>
          )
        })}
      </ol>
    </div>
  )
}
