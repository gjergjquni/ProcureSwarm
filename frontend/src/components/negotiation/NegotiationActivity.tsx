interface NegotiationActivityProps {
  threads?: any[]
  events?: any[]
  boardPosts?: any[]
}

export function NegotiationActivity({ threads, events, boardPosts }: NegotiationActivityProps) {
  const hasThreads = (threads || []).length > 0

  if (hasThreads) {
    return (
      <div className="space-y-6">
        {(boardPosts || []).length > 0 && (
          <div>
            <h3 className="section-title mb-3">Market intelligence</h3>
            <div className="space-y-2">
              {boardPosts!.map((p: any, i: number) => (
                <div key={i} className="rounded-md border border-border bg-zinc-50 px-4 py-3 text-sm">
                  <div className="flex justify-between text-xs text-muted-foreground mb-1">
                    <span>{p.posted_by || 'System'}</span>
                    <span>Round {p.round}</span>
                  </div>
                  <p>{p.note || p.message}</p>
                </div>
              ))}
            </div>
          </div>
        )}

        <div className="grid gap-4 lg:grid-cols-2">
          {threads!.map((thread: any) => (
            <div key={thread.supplier_id} className="rounded-lg border border-border bg-white">
              <div className="border-b border-border px-4 py-3">
                <p className="text-sm font-medium">
                  {thread.supplier_name}
                </p>
                {thread.buyer_agent && (
                  <p className="text-xs text-muted-foreground">{thread.buyer_agent}</p>
                )}
              </div>
              <div className="max-h-80 overflow-y-auto px-4 py-3 space-y-3">
                {(thread.messages || [])
                  .filter((m: any) => m.event_type !== 'BOARD_POST')
                  .map((m: any, i: number) => (
                    <div key={i} className="text-sm">
                      <div className="flex justify-between text-xs text-muted-foreground mb-1">
                        <span className="font-medium text-foreground">
                          {m.speaker === 'BUYER' ? m.buyer_name : m.supplier_name}
                        </span>
                        <span>R{m.round}</span>
                      </div>
                      <p className="text-muted-foreground leading-relaxed">{m.message}</p>
                    </div>
                  ))}
              </div>
            </div>
          ))}
        </div>
      </div>
    )
  }

  const list = events || []
  if (!list.length) {
    return (
      <p className="text-sm text-muted-foreground py-8 text-center">No negotiation activity yet.</p>
    )
  }

  return (
    <div className="rounded-lg border border-border bg-white divide-y divide-border max-h-[480px] overflow-y-auto">
      {list.map((e: any, i: number) => (
        <div key={i} className="px-4 py-3 text-sm">
          <div className="flex gap-2 text-xs text-muted-foreground mb-1">
            <span className="font-mono">{e.event_type}</span>
            {e.round != null && <span>· R{e.round}</span>}
          </div>
          <p>{e.message}</p>
        </div>
      ))}
    </div>
  )
}
