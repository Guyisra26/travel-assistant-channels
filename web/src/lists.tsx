// The user's trips and expenses, as the model's tools return them.

import type { Expense, Trip } from './types';
import { formatMoney, shortDate } from './format';
import { CardShell, FlightLine, HERO_PRICE, HotelLine, StatusChip, type Chip } from './card-parts';

/** A booked trip's status as one word. A cancelled trip is red, not just grey. */
export function tripChip(status: Trip['status']): Chip {
  return { booked: { label: 'Booked', tone: 'success' }, sent_for_review: { label: 'Sent for review', tone: 'caution' }, cancelled: { label: 'Cancelled', tone: 'danger' } }[
    status
  ] as Chip;
}

/** The user's trips, newest first: each leads with where and when, its status, code and total, then what it booked. */
export function TripsCard({ trips }: { trips: Trip[] }) {
  return (
    <CardShell as="section">
      <h3 className="px-4 pb-2 pt-3 font-medium">Your trips</h3>
      <ul className="divide-y divide-rule border-t border-rule">
        {trips.map((t) => {
          const cancelled = t.status === 'cancelled';
          return (
            <li key={t.id} className={`px-4 py-3 ${cancelled ? 'bg-paper' : ''}`}>
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <p className="font-medium">{t.title ?? 'Trip'}</p>
                  {t.dates ? <p className="text-xs text-muted">{t.dates}</p> : null}
                </div>
                <StatusChip chip={tripChip(t.status)} />
              </div>
              <div className="mt-1 flex items-baseline justify-between gap-3">
                <p className="text-xs text-muted">
                  Confirmation <span className="font-mono text-ink">{t.confirmation_code}</span>
                </p>
                <span className={`${HERO_PRICE} ${cancelled ? 'text-muted line-through' : ''}`}>{formatMoney(t.total_cents, t.currency)}</span>
              </div>
              {/* A cancelled trip lists nothing: there is nothing left to fly or stay in. */}
              {cancelled ? null : (
                <dl className="mt-1 divide-y divide-rule/60">
                  {t.outbound ? <FlightLine title="Outbound" flight={t.outbound} /> : null}
                  {t.return_flight ? <FlightLine title="Return" flight={t.return_flight} /> : null}
                  {t.hotel ? <HotelLine hotel={t.hotel} /> : null}
                </dl>
              )}
            </li>
          );
        })}
      </ul>
    </CardShell>
  );
}

/** One row per flight and hotel stay, oldest first. A total only when every row is in one currency. */
export function ExpensesCard({ expenses, totalCents, currency }: { expenses: Expense[]; totalCents: number; currency: string | null }) {
  return (
    <CardShell as="section">
      <h3 className="px-4 pb-1 pt-3 font-medium">Your expenses</h3>
      <div className="overflow-x-auto px-4 pb-2">
        <table className="w-full text-left">
          <thead className="text-xs text-muted">
            <tr>
              <th scope="col" className="py-2 pr-3 font-normal">Date</th>
              <th scope="col" className="py-2 pr-3 font-normal">Description</th>
              <th scope="col" className="py-2 text-right font-normal">Amount</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-rule">
            {expenses.map((e) => (
              <tr key={e.id}>
                <td className="whitespace-nowrap py-2 pr-3 text-xs text-muted">{shortDate(e.created_at)}</td>
                <td className="py-2 pr-3">{e.description}</td>
                <td className={`whitespace-nowrap py-2 text-right tabular-nums ${e.amount_cents < 0 ? 'text-success' : ''}`}>{formatMoney(e.amount_cents, e.currency)}</td>
              </tr>
            ))}
          </tbody>
          {currency ? (
            <tfoot className="border-t border-ink/30">
              <tr>
                <th scope="row" colSpan={2} className="py-2 text-left font-medium">Total</th>
                <td className={`py-2 text-right ${HERO_PRICE}`}>{formatMoney(totalCents, currency)}</td>
              </tr>
            </tfoot>
          ) : null}
        </table>
      </div>
    </CardShell>
  );
}
