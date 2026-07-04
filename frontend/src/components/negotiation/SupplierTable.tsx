import { cn } from '@/lib/utils'

interface SupplierTableProps {
  offers: any[]
  recommendedId?: string
}

export function SupplierTable({ offers, recommendedId }: SupplierTableProps) {
  if (!offers.length) {
    return (
      <div className="rounded-lg border border-dashed border-border bg-zinc-50/50 px-6 py-12 text-center">
        <p className="text-sm text-muted-foreground">Supplier offers will appear when negotiation begins.</p>
      </div>
    )
  }

  const sorted = [...offers].sort(
    (a, b) => Number(a.unit_price_usd ?? 0) - Number(b.unit_price_usd ?? 0)
  )

  return (
    <div className="overflow-hidden rounded-lg border border-border bg-white">
      <table className="data-table">
        <thead>
          <tr className="px-4">
            <th className="pl-4">Supplier</th>
            <th>Unit price</th>
            <th>Total</th>
            <th>Warranty</th>
            <th>Delivery</th>
            <th className="pr-4">Terms</th>
          </tr>
        </thead>
        <tbody>
          {sorted.map((offer, i) => {
            const isRec =
              recommendedId &&
              (offer.supplier_id === recommendedId || offer.supplier_name === recommendedId)
            return (
              <tr
                key={i}
                className={cn(isRec && 'bg-blue-50/50')}
              >
                <td className="pl-4 font-medium">
                  {offer.supplier_name || 'Supplier'}
                  {isRec && (
                    <span className="ml-2 text-[10px] font-medium uppercase tracking-wide text-blue-600">
                      Recommended
                    </span>
                  )}
                </td>
                <td>${Number(offer.unit_price_usd ?? 0).toFixed(2)}</td>
                <td>${Number(offer.total_price_usd ?? 0).toLocaleString()}</td>
                <td>{offer.warranty_years ?? '—'} yr</td>
                <td>{offer.delivery_days ?? '—'} days</td>
                <td className="pr-4 text-muted-foreground">{offer.payment_terms || '—'}</td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}
