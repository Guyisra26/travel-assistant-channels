// The proposal card: a trip, a change or a cancellation to confirm, and the words that change with each.

import { useEffect, useReducer, useState } from 'react';
import type { FlightOffer, HotelOffer, TripItem, TripProposal, Variant } from './types';
import { formatMoney } from './format';
import type { Decide } from './cards';
import { CardShell, CheckIcon, FlightLine, HERO_PRICE, HotelLine, SampleTag, StatusChip, type Chip } from './card-parts';

const expiryTime = new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit' });

/** "in 29 min", "in 1 h 5 min", "in under a minute": time left is easier to judge than a clock time. */
export function timeLeft(ms: number): string {
  const minutes = Math.ceil(ms / 60_000);
  if (ms < 60_000) return 'in under a minute';
  if (minutes < 60) return `in ${minutes} min`;
  const rest = minutes % 60;
  return `in ${Math.floor(minutes / 60)} h${rest ? ` ${rest} min` : ''}`;
}

/** The pending proposal's deadline as time left; the exact local time is in the tooltip. */
function Expiry({ at }: { at: string }) {
  return (
    <p className="text-xs text-muted">
      <time dateTime={at} title={`Expires at ${expiryTime.format(new Date(at))}`}>
        Expires {timeLeft(Date.parse(at) - Date.now())}
      </time>
    </p>
  );
}

/** A proposal's status as one word. Green only once the thing asked for is done: booked, changed, added, cancelled. */
export function proposalChip(variant: Variant, status: TripProposal['status']): Chip {
  switch (status) {
    case 'pending':
      return { label: 'Proposed', tone: 'route' };
    case 'confirmed':
      return { label: WORDING[variant].done, tone: 'success' };
    case 'sent_for_review':
      return { label: 'Sent for review', tone: 'caution' };
    case 'cancelled':
      return { label: variant === 'trip' ? 'Cancelled' : 'Dropped', tone: 'muted' };
    case 'expired':
      return { label: 'Expired', tone: 'muted' };
  }
}

type Words = { eyebrow: string; done: string; confirm: [string, string]; keep: [string, string]; simulated: string; cancelled: string; expired: string };

/** An update that adds an item the trip is missing. */
const adding = (eyebrow: string, noun: string): Words => ({
  eyebrow,
  done: 'Added',
  confirm: ['Confirm change', 'Confirm'],
  keep: ['Cancel proposal', 'Cancel'],
  simulated: 'Simulated change, nothing was charged',
  cancelled: 'Nothing was added to your trip',
  expired: `Ask again to add this ${noun}`,
});

/** The words that change with what confirming does. A button label has a full form and a short one for phone width. */
const WORDING: Record<Variant, Words> = {
  trip: {
    eyebrow: 'Trip proposal',
    done: 'Booked',
    confirm: ['Confirm booking', 'Confirm'],
    keep: ['Cancel proposal', 'Cancel'],
    simulated: 'Simulated booking, nothing was purchased',
    cancelled: 'Nothing was booked',
    expired: 'Ask for a new proposal to book this trip',
  },
  flight_change: {
    eyebrow: 'Flight change',
    done: 'Changed',
    confirm: ['Confirm change', 'Confirm'],
    keep: ['Keep current flight', 'Keep flight'],
    simulated: 'Simulated change, nothing was charged or refunded',
    cancelled: 'Your flight was not changed',
    expired: 'Ask again to change this flight',
  },
  hotel_change: {
    eyebrow: 'Hotel change',
    done: 'Changed',
    confirm: ['Confirm change', 'Confirm'],
    keep: ['Keep current hotel', 'Keep hotel'],
    simulated: 'Simulated change, nothing was charged or refunded',
    cancelled: 'Your hotel was not changed',
    expired: 'Ask again to change this hotel',
  },
  add_outbound: adding('Add outbound flight', 'flight'),
  add_return: adding('Add return flight', 'flight'),
  add_hotel: adding('Add hotel', 'hotel'),
  trip_update: {
    eyebrow: 'Trip update',
    done: 'Updated',
    confirm: ['Confirm change', 'Confirm'],
    keep: ['Keep current trip', 'Keep trip'],
    simulated: 'Simulated change, nothing was charged or refunded',
    cancelled: 'Your trip was not changed',
    expired: 'Ask again to update this trip',
  },
  trip_cancellation: {
    eyebrow: 'Trip cancellation',
    done: 'Trip cancelled',
    confirm: ['Confirm cancellation', 'Confirm'],
    keep: ['Keep trip', 'Keep trip'],
    simulated: 'Simulated cancellation, nothing was refunded',
    cancelled: 'Your trip was not cancelled',
    expired: 'Ask again to cancel this trip',
  },
};

const Label = ({ text: [long, short] }: { text: [string, string] }) => (
  <>
    <span className="label-long">{long}</span>
    <span className="label-short">{short}</span>
  </>
);

/** A small label and its amount on one baseline, with a real gap between them (not a trailing space). */
function LabelledAmount({ label, value, struck, className = '' }: { label: string; value: string; struck: boolean; className?: string }) {
  return (
    <p className={`flex items-baseline gap-2 ${className}`}>
      <span className="text-xs text-muted">{label}</span>
      <span className={`${HERO_PRICE} ${struck ? 'line-through' : ''}`}>{value}</span>
    </p>
  );
}

/** "+€40" or "-€25": a fare difference always shows its sign. */
const signedMoney = (cents: number, currency: string) => `${cents > 0 ? '+' : ''}${formatMoney(cents, currency)}`;

/**
 * A trip to confirm, drawn as a small checkout: what it is and its status, the lines, the total, the decision.
 * Once confirmed it reads as a receipt. The buttons call the server directly; the card shown is the server's latest copy.
 * At most two buttons and a few fields, so the same card can be drawn in Slack.
 */
export function ProposalCard({ proposal: p, onDecide, disabled }: { proposal: TripProposal; onDecide: Decide; disabled: boolean }) {
  const [working, setWorking] = useState<'confirm' | 'cancel' | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [, redraw] = useReducer((n: number) => n + 1, 0);
  useEffect(() => {
    // Grey the card out the moment it expires, not only on the next render.
    const left = Date.parse(p.expires_at) - Date.now();
    if (p.status !== 'pending' || left <= 0) return;
    const timer = setTimeout(redraw, Math.min(left + 250, 2 ** 31 - 1));
    // ...and keep "Expires in N min" current while it waits.
    const tick = setInterval(redraw, 20_000);
    return () => {
      clearTimeout(timer);
      clearInterval(tick);
    };
  }, [p.status, p.expires_at]);
  // The server marks a proposal expired after a while; grey it out here too once the time has passed.
  const status = p.status === 'pending' && Date.parse(p.expires_at) <= Date.now() ? 'expired' : p.status;
  const review = p.policy.level === 'soft';
  const { proposal_kind: kind, variant } = p;
  const words = WORDING[variant];
  // A change's item says which kind of offer its `previous` is.
  const was = (item: TripItem) => p.changes.find((c) => c.item === item)?.previous ?? null;
  // "Sample data" sits in the header when every item is sample data, else on the lines that are (live flights with a sample hotel).
  const items = [p.outbound, p.return_flight, p.hotel].filter((offer) => offer != null);
  const allSample = items.every((offer) => offer.source === 'fallback');
  const sampleLine = (offer: FlightOffer | HotelOffer) => !allSample && offer.source === 'fallback';
  const closed = status === 'cancelled' || status === 'expired';
  const refund = p.difference_cents != null ? -p.difference_cents : p.total_cents;

  async function decide(action: 'confirm' | 'cancel') {
    setWorking(action);
    setProblem(await onDecide(p.proposal_id, action));
    setWorking(null);
  }

  return (
    <div className="cq">
      <CardShell>
        <header className="border-b border-rule px-4 pb-3 pt-3">
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0">
              <p className="text-xs text-muted">{words.eyebrow}</p>
              {p.title ? <h3 className="font-medium">{p.title}</h3> : null}
              {p.dates ? <p className="text-xs text-muted">{p.dates}</p> : null}
            </div>
            <div className="flex flex-col items-end gap-1">
              <StatusChip chip={proposalChip(variant, status)} />
              <SampleTag show={allSample} />
            </div>
          </div>
          {kind === 'flight_change' && p.difference_cents != null ? (
            <LabelledAmount
              className="mt-2"
              label={variant === 'flight_change' ? 'Fare difference' : 'Price difference'}
              value={signedMoney(p.difference_cents, p.currency)}
              struck={closed}
            />
          ) : null}
          {kind === 'trip_cancellation' ? (
            <LabelledAmount className="mt-2" label="Refund" value={formatMoney(refund, p.currency)} struck={closed} />
          ) : null}
        </header>

        <dl className={`divide-y divide-rule px-4 ${closed || (kind === 'trip_cancellation' && status === 'confirmed') ? 'text-muted' : ''}`}>
          {p.outbound ? <FlightLine title="Outbound" flight={p.outbound} was={was('outbound') as FlightOffer | null} sample={sampleLine(p.outbound)} /> : null}
          {p.return_flight ? <FlightLine title="Return" flight={p.return_flight} was={was('return') as FlightOffer | null} sample={sampleLine(p.return_flight)} /> : null}
          {p.hotel ? <HotelLine hotel={p.hotel} was={was('hotel') as HotelOffer | null} sample={sampleLine(p.hotel)} /> : null}
        </dl>

        {review ? (
          <div className="mx-4 mb-3 rounded-lg bg-caution-tint px-3 py-2 text-xs text-caution">
            <p className="font-medium">
              Outside travel policy.{status === 'pending' ? ' Confirming sends it to your manager for review.' : ''}
            </p>
            <ul className="mt-1 list-disc pl-4">
              {p.policy.violations.map((v) => (
                <li key={v.rule}>{v.message}</li>
              ))}
            </ul>
            {p.business_reason ? <p className="mt-1 text-ink">Your reason: {p.business_reason}</p> : null}
          </div>
        ) : kind !== 'trip_cancellation' && !closed ? (
          // Said out loud, not only implied by the absence of a warning: this is the moment the user commits.
          <p className="mx-4 mb-3 flex items-center gap-2 text-xs font-medium text-success">
            <CheckIcon />
            Within travel policy
          </p>
        ) : null}

        <div className="proposal-footer border-t border-rule px-4 py-3">
          {kind !== 'trip_cancellation' ? (
            <div>
              <LabelledAmount label={kind === 'flight_change' ? 'New trip total' : 'Total'} value={formatMoney(p.total_cents, p.currency)} struck={closed} />
              {status === 'pending' ? <Expiry at={p.expires_at} /> : null}
            </div>
          ) : status === 'pending' ? (
            <Expiry at={p.expires_at} />
          ) : null}
          {status === 'pending' ? (
            <div className="proposal-buttons">
              <button
                type="button"
                disabled={disabled || working !== null}
                onClick={() => decide('cancel')}
                className="min-h-11 rounded-lg border border-rule bg-white px-3 font-medium hover:border-muted disabled:opacity-40"
              >
                {working === 'cancel' ? 'Sending' : <Label text={words.keep} />}
              </button>
              <button
                type="button"
                disabled={disabled || working !== null}
                onClick={() => decide('confirm')}
                className={`min-h-11 rounded-lg px-4 font-medium disabled:opacity-40 ${
                  kind === 'trip_cancellation'
                    ? 'border border-danger bg-white text-danger hover:bg-danger-tint' // destructive, but not a red slab
                    : 'bg-route text-white hover:bg-route-dark'
                }`}
              >
                {working === 'confirm' ? 'Sending' : <Label text={review ? ['Send for manager review', 'Send for review'] : words.confirm} />}
              </button>
            </div>
          ) : null}
        </div>

        {status === 'confirmed' || status === 'sent_for_review' ? (
          <div className="border-t border-dashed border-rule px-4 py-3">
            {status === 'sent_for_review' ? <p className="mb-2">Waiting for your manager's review</p> : null}
            {p.confirmation_code ? (
              <>
                <p className="text-xs text-muted">Confirmation code</p>
                <p className="font-mono text-xl font-semibold tracking-wider">{p.confirmation_code}</p>
              </>
            ) : null}
            {p.simulated ? <p className="mt-1 text-xs text-muted">{words.simulated}</p> : null}
          </div>
        ) : null}
        {closed ? <p className="border-t border-rule px-4 py-2 text-xs text-muted">{words[status]}</p> : null}
        {problem ? (
          <p role="alert" className="border-t border-rule px-4 py-2 text-xs text-danger">
            {problem}
          </p>
        ) : null}
      </CardShell>
    </div>
  );
}
