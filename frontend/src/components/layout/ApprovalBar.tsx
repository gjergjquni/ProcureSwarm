import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/input'

interface ApprovalBarProps {
  supplierName?: string
  confidence?: number
  score?: number
  comments: string
  onCommentsChange: (v: string) => void
  onApprove: () => void
  onReject: () => void
  onRenegotiate: () => void
  loading: boolean
}

export function ApprovalBar({
  supplierName,
  confidence,
  score,
  comments,
  onCommentsChange,
  onApprove,
  onReject,
  onRenegotiate,
  loading,
}: ApprovalBarProps) {
  return (
    <div className="fixed bottom-0 left-56 right-0 z-20 border-t border-border bg-white shadow-[0_-4px_24px_rgba(0,0,0,0.06)]">
      <div className="mx-auto flex max-w-6xl flex-col gap-4 px-6 py-4 lg:flex-row lg:items-end">
        <div className="flex-1 min-w-0">
          <p className="text-sm font-medium">Approval required</p>
          <p className="text-sm text-muted-foreground mt-0.5">
            Recommended supplier: <span className="text-foreground font-medium">{supplierName || '—'}</span>
            {confidence != null && <> · {Math.round(confidence * 100)}% confidence</>}
            {score != null && <> · Score {score}</>}
          </p>
        </div>
        <Textarea
          className="lg:w-72 min-h-[40px] resize-none"
          placeholder="Add a comment (optional)"
          value={comments}
          onChange={(e) => onCommentsChange(e.target.value)}
          rows={1}
        />
        <div className="flex shrink-0 gap-2">
          <Button onClick={onApprove} disabled={loading}>Approve</Button>
          <Button variant="outline" onClick={onRenegotiate} disabled={loading}>Renegotiate</Button>
          <Button variant="outline" onClick={onReject} disabled={loading} className="text-red-600 hover:text-red-700">
            Reject
          </Button>
        </div>
      </div>
    </div>
  )
}
