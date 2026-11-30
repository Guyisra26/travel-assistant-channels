// The cards a tool result becomes. Every value shown here comes from the card, never from the reply text.
import { useEffect, useReducer, useState } from 'react';
import type { Card, Expense, FlightOffer, HotelOffer, PickLabel, PickPolicy, ProposalKind, Source, Trip, TripProposal } from './types';
import { clockTime, daysBetween, formatMoney, shortDate } from './format';

const LABELS: Record<PickLabel, string> = {
  best_overall: 'Best overall',
  most_convenient: 'Most convenient',
  cheapest: 'Cheapest',
  alternative: 'Alternative',
};

type Choose = { onChoose: (text: string) => void; disabled: boolean };

/** Confirm or cancel on the server. Resolves to a sentence to show when it did not go through, else null. */
export type Decide = (proposalId: string, action: 'confirm' | 'cancel') => Promise<string | null>;

export function CardView({ card, onDecide, ...choose }: { card: Card; onDecide: Decide } & Choose) {
  switch (card.kind) {
    case 'flight_picks':
      return (
        <ul className="picks space-y-3">
          {card.picks.map((p) => (
            <FlightCard key={p.offer.id} {...p} {...choose} />
          ))}
        </ul>
      );
    case 'hotel_picks':
      return (
        <ul className="picks space-y-3">
          {card.picks.map((p) => (
            <HotelCard key={p.offer.id} {...p} {...choose} />
          ))}
        </ul>
      );
    case 'trip_proposal':
      return <ProposalCard proposal={card} onDecide={onDecide} disabled={choose.disabled} />;
    case 'trips':
      return <TripsCard trips={card.trips} />;
    case 'expenses':
      return <ExpensesCard expenses={card.expenses} totalCents={card.total_cents} currency={card.currency} />;
    default:
      return null; // a card kind this client does not know yet (the server adds kinds over time): show the text only
  }
}

/** The recommended pick gets a teal edge; the others stay neutral so the eye lands on it first. */
function Shell({ featured, children }: { featured: boolean; children: React.ReactNode }) {
  return (
    <li className={`overflow-hidden rounded-lg border bg-white ${featured ? 'border-route/50' : 'border-rule'}`}>{children}</li>
  );
}

function SourceTag({ source }: { source: Source }) {
  return source === 'fallback' ? (
    <span className="shrink-0 rounded bg-caution-tint px-1.5 text-xs font-medium text-caution">Sample data</span>
  ) : (
    <span className="shrink-0 text-xs text-muted">Live</span>
  );
}

/** Label and source on one line, the server's reason under them, shown exactly as sent. */
function PickHeader({ label, reason, source, policy }: { label: PickLabel; reason: string; source: Source; policy?: PickPolicy }) {
  const featured = label === 'best_overall';
  return (
    <div className={`px-4 pb-2 pt-3 ${featured ? 'bg-route-tint' : ''}`}>
      <div className="flex items-baseline justify-between gap-3">
        <p className={`text-sm font-semibold ${featured ? 'text-route-dark' : ''}`}>{LABELS[label]}</p>
        <SourceTag source={source} />
      </div>
      <p className="mt-0.5 text-xs text-muted">{reason}</p>
      {policy && policy.level !== 'ok' ? (
        <p className={`mt-1 text-xs font-medium ${policy.level === 'hard' ? 'text-danger' : 'text-caution'}`}>
          {policy.level === 'hard' ? 'Not allowed by travel policy.' : 'Outside travel policy, needs a business reason.'} {policy.message}
        </p>
      ) : null}
    </div>
  );
}

/** Filled on the recommended pick, outlined on the rest, so one action stands out. */
function ChooseButton({ text, onChoose, disabled, primary = true, children }: Choose & { text: string; primary?: boolean; children: string }) {
  const look = primary ? 'bg-route text-white hover:bg-route-dark' : 'border border-route text-route hover:bg-route-tint';
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={() => onChoose(text)}
      className={`min-h-11 shrink-0 rounded-md px-4 text-sm font-semibold disabled:cursor-not-allowed disabled:opacity-40 ${look}`}
    >
      {children}
    </button>
  );
}

const stopsText = (stops: number) => (stops === 0 ? 'Nonstop' : stops === 1 ? '1 stop' : `${stops} stops`);

// No duration line: the server sends none, and the two times are local clocks in different time zones,
// so subtracting them would show a wrong number.
type PickProps<O> = { label: PickLabel; reason: string; offer: O; policy?: PickPolicy } & Choose;

function FlightCard({ label, reason, offer: f, policy, ...choose }: PickProps<FlightOffer>) {
  const extraDays = daysBetween(f.depart_at, f.arrive_at);
  return (
    <Shell featured={label === 'best_overall'}>
      <PickHeader label={label} reason={reason} source={f.source} policy={policy} />
      <div className="flight-row">
        <div className="flight-airline">
          <p className="font-semibold">{f.airline}</p>
          <p className="text-xs text-muted">{f.flight_number}</p>
          <p className="text-xs text-muted">
            <span className="capitalize">{f.cabin}</span>, {shortDate(f.depart_at)}
          </p>
        </div>
        <div className="flight-times grid grid-cols-[auto_1fr_auto] items-center gap-x-3 tabular-nums">
          <span className="text-xl font-semibold">{clockTime(f.depart_at)}</span>
          <span className="flex items-center gap-2 text-xs text-muted">
            <span className="h-px flex-1 bg-route/40" />
            {stopsText(f.stops)}
            <span className="h-px flex-1 bg-route/40" />
          </span>
          <span className="text-xl font-semibold">
            {clockTime(f.arrive_at)}
            {extraDays > 0 ? <sup className="ml-0.5 text-xs font-normal text-muted">+{extraDays}</sup> : null}
          </span>
          <span className="text-xs text-muted">{f.origin}</span>
          <span />
          <span className="text-xs text-muted">{f.destination}</span>
        </div>
        <div className="flight-action">
          <span className="text-lg font-semibold tabular-nums">{formatMoney(f.price_cents, f.currency)}</span>
          <ChooseButton
            primary={label === 'best_overall'}
            text={`I'll take ${f.airline} ${f.flight_number} on ${shortDate(f.depart_at)}.`}
            {...choose}
          >
            Choose flight
          </ChooseButton>
        </div>
      </div>
    </Shell>
  );
}

function HotelCard({ label, reason, offer: h, policy, ...choose }: PickProps<HotelOffer>) {
  const nights = daysBetween(h.check_in, h.check_out);
  return (
    <Shell featured={label === 'best_overall'}>
      <PickHeader label={label} reason={reason} source={h.source} policy={policy} />
      <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3 px-4 pb-4 pt-3">
        <div className="min-w-[14rem] flex-1">
          <h3 className="text-lg font-semibold">{h.name}</h3>
          <p className="mt-1 text-xs text-muted">
            Rated {h.rating} of 5. {h.distance_to_center_km} km from the center.
          </p>
          <p className="text-xs text-muted">
            {nights} {nights === 1 ? 'night' : 'nights'}, {shortDate(h.check_in)} to {shortDate(h.check_out)}
          </p>
        </div>
        <div className="flex items-center gap-4">
          <div className="text-right tabular-nums">
            <div className="text-lg font-semibold">{formatMoney(h.total_cents, h.currency)}</div>
            <div className="text-xs text-muted">{formatMoney(h.nightly_cents, h.currency)} a night</div>
          </div>
          <ChooseButton text={`I'll take ${h.name}.`} {...choose}>
            Choose this hotel
          </ChooseButton>
        </div>
      </div>
    </Shell>
  );
}

const expiryTime = new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit' });

/** The words that change with what confirming does. Statuses mean the same for every kind. */
const WORDING: Record<ProposalKind, { title: string; pending: string; confirm: string; keep: string; done: string; simulated: string; dropped: string; expired: string }> = {
  trip: {
    title: 'Trip proposal',
    pending: 'Not booked yet.',
    confirm: 'Confirm booking',
    keep: 'Cancel proposal',
    done: 'Booked',
    simulated: 'Simulated booking: nothing was purchased.',
    dropped: 'Cancelled. Nothing was booked.',
    expired: 'Expired. Ask for a new proposal to book this trip.',
  },
  flight_change: {
    title: 'Flight change',
    pending: 'Not changed yet.',
    confirm: 'Confirm change',
    keep: 'Keep current flight',
    done: 'Flight changed',
    simulated: 'Simulated change: nothing was charged or refunded.',
    dropped: 'Dropped. Your flight was not changed.',
    expired: 'Expired. Ask again to change this flight.',
  },
  trip_cancellation: {
    title: 'Trip cancellation',
    pending: 'Not cancelled yet.',
    confirm: 'Confirm cancellation',
    keep: 'Keep trip',
    done: 'Trip cancelled',
    simulated: 'Simulated cancellation: nothing was refunded.',
    dropped: 'Dropped. Your trip was not cancelled.',
    expired: 'Expired. Ask again to cancel this trip.',
  },
};

/** "+€40" or "-€25": a fare difference always shows its sign. */
const signedMoney = (cents: number, currency: string) => `${cents > 0 ? '+' : ''}${formatMoney(cents, currency)}`;

/**
 * A trip to confirm. The buttons call the server directly; the card shown is always the server's latest copy.
 * At most two buttons and a few fields, so the same card can be drawn in Slack.
 */
function ProposalCard({ proposal: p, onDecide, disabled }: { proposal: TripProposal; onDecide: Decide; disabled: boolean }) {
  const [working, setWorking] = useState<'confirm' | 'cancel' | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [, redraw] = useReducer((n: number) => n + 1, 0);
  useEffect(() => {
    // Grey the card out the moment it expires, not only on the next render.
    const left = Date.parse(p.expires_at) - Date.now();
    if (p.status !== 'pending' || left <= 0) return;
    const timer = setTimeout(redraw, Math.min(left + 250, 2 ** 31 - 1));
    return () => clearTimeout(timer);
  }, [p.status, p.expires_at]);
  // The server marks a proposal expired after 30 minutes; grey it out here too once the time has passed.
  const status = p.status === 'pending' && Date.parse(p.expires_at) <= Date.now() ? 'expired' : p.status;
  const review = p.policy.level === 'soft';
  const kind = p.proposal_kind ?? 'trip';
  const words = WORDING[kind];
  const sample = [p.outbound, p.return_flight, p.hotel, p.previous_flight].some((offer) => offer?.source === 'fallback');
  const closed = status === 'cancelled' || status === 'expired';
  const was = p.previous_flight ? <FlightLine title="Was" flight={p.previous_flight} muted /> : null;
  const statusLine = { confirmed: `${words.done}.`, sent_for_review: 'Sent for manager review.', cancelled: words.dropped, expired: words.expired };

  async function decide(action: 'confirm' | 'cancel') {
    setWorking(action);
    setProblem(await onDecide(p.proposal_id, action));
    setWorking(null);
  }

  return (
    <article className={`overflow-hidden rounded-lg border bg-white ${status === 'pending' ? 'border-route/50' : 'border-rule'} ${closed ? 'text-muted' : ''}`}>
      <header className={`px-4 pb-2 pt-3 ${status === 'pending' ? 'bg-route-tint' : ''}`}>
        <div className="flex items-baseline justify-between gap-3">
          <h3 className={`text-sm font-semibold ${status === 'pending' ? 'text-route-dark' : ''}`}>
            {words.title}
            {kind !== 'trip' && p.trip_id != null ? `, trip ${p.trip_id}` : ''}
          </h3>
          {sample ? <SourceTag source="fallback" /> : <SourceTag source="live" />}
        </div>
        <p className="mt-0.5 text-xs text-muted">
          {status === 'pending' ? `${words.pending} Expires at ${expiryTime.format(new Date(p.expires_at))}.` : statusLine[status]}
        </p>
      </header>

      <dl className="divide-y divide-rule px-4">
        {p.outbound ? <FlightLine title="Outbound" flight={p.outbound} /> : null}
        {p.changed_leg === 'outbound' ? was : null}
        {p.return_flight ? <FlightLine title="Return" flight={p.return_flight} /> : null}
        {p.changed_leg !== 'outbound' ? was : null}
        {p.hotel ? <HotelLine hotel={p.hotel} /> : null}
      </dl>

      {review ? (
        <div className="mx-4 mb-3 rounded-md bg-caution-tint px-3 py-2 text-xs text-caution">
          <p className="font-semibold">
            Outside travel policy.{status === 'pending' ? ' Confirming sends it to your manager for review.' : ''}
          </p>
          <ul className="mt-1 list-disc pl-4">
            {p.policy.violations.map((v) => (
              <li key={v.rule}>{v.message}</li>
            ))}
          </ul>
          {p.business_reason ? <p className="mt-1 text-ink">Your reason: {p.business_reason}</p> : null}
        </div>
      ) : null}

      <footer className="flex flex-wrap items-center justify-between gap-3 border-t border-rule px-4 py-2">
        <ProposalAmount proposal={p} kind={kind} closed={closed} />
        {status === 'pending' ? (
          <div className="flex gap-2">
            <button
              type="button"
              disabled={disabled || working !== null}
              onClick={() => decide('cancel')}
              className="min-h-11 rounded-md border border-rule px-3 text-sm font-semibold hover:border-muted disabled:opacity-40"
            >
              {working === 'cancel' ? 'Sending' : words.keep}
            </button>
            <button
              type="button"
              disabled={disabled || working !== null}
              onClick={() => decide('confirm')}
              className={`min-h-11 rounded-md px-4 text-sm font-semibold text-white disabled:opacity-40 ${
                kind === 'trip_cancellation' ? 'bg-danger hover:bg-danger/90' : 'bg-route hover:bg-route-dark'
              }`}
            >
              {working === 'confirm' ? 'Sending' : review ? 'Send for manager review' : words.confirm}
            </button>
          </div>
        ) : null}
      </footer>

      {status === 'confirmed' || status === 'sent_for_review' ? (
        <p className="border-t border-rule px-4 py-2 text-xs">
          {status === 'confirmed' ? words.done : 'Waiting for manager review'}.
          {p.confirmation_code ? (
            <>
              {' '}Confirmation <span className="font-semibold">{p.confirmation_code}</span>.
            </>
          ) : null}
          {p.simulated ? ` ${words.simulated}` : ''}
        </p>
      ) : null}
      {problem ? (
        <p role="alert" className="border-t border-rule px-4 py-2 text-xs text-danger">
          {problem}
        </p>
      ) : null}
    </article>
  );
}

/** The money that matters for the kind: the trip total, the signed fare difference, or the refund. */
function ProposalAmount({ proposal: p, kind, closed }: { proposal: TripProposal; kind: ProposalKind; closed: boolean }) {
  const strike = closed ? 'line-through' : '';
  if (kind === 'flight_change' && p.difference_cents != null) {
    return (
      <div className="tabular-nums">
        <span className="text-xs text-muted">Fare difference </span>
        <span className={`text-lg font-semibold ${strike}`}>{signedMoney(p.difference_cents, p.currency)}</span>
        <span className="text-xs text-muted">. New trip total {formatMoney(p.total_cents, p.currency)}</span>
      </div>
    );
  }
  if (kind === 'trip_cancellation') {
    return (
      <div className="tabular-nums">
        <span className="text-xs text-muted">Refund </span>
        <span className={`text-lg font-semibold ${strike}`}>
          {formatMoney(p.difference_cents != null ? -p.difference_cents : p.total_cents, p.currency)}
        </span>
      </div>
    );
  }
  return (
    <div className="tabular-nums">
      <span className="text-xs text-muted">Total </span>
      <span className={`text-lg font-semibold ${strike}`}>{formatMoney(p.total_cents, p.currency)}</span>
    </div>
  );
}

function FlightLine({ title, flight: f, muted = false }: { title: string; flight: FlightOffer; muted?: boolean }) {
  return (
    <Line
      muted={muted}
      title={title}
      main={`${f.airline} ${f.flight_number}, ${shortDate(f.depart_at)}`}
      detail={`${f.origin} ${clockTime(f.depart_at)} to ${f.destination} ${clockTime(f.arrive_at)}, ${stopsText(f.stops).toLowerCase()}`}
      price={formatMoney(f.price_cents, f.currency)}
    />
  );
}

function HotelLine({ hotel: h }: { hotel: HotelOffer }) {
  return (
    <Line
      title="Hotel"
      main={h.name}
      detail={`${daysBetween(h.check_in, h.check_out)} nights, ${shortDate(h.check_in)} to ${shortDate(h.check_out)}`}
      price={formatMoney(h.total_cents, h.currency)}
    />
  );
}

function Line({ title, main, detail, price, muted = false }: { title: string; main: string; detail: string; price: string; muted?: boolean }) {
  return (
    <div className={`grid grid-cols-[5rem_1fr_auto] gap-x-3 py-2.5 ${muted ? 'text-muted' : ''}`}>
      <dt className="text-xs text-muted">{title}</dt>
      <dd>
        <p className="font-semibold">{main}</p>
        <p className="text-xs text-muted">{detail}</p>
      </dd>
      <dd className="font-semibold tabular-nums">{price}</dd>
    </div>
  );
}

const TRIP_STATUS: Record<Trip['status'], string> = { booked: 'Booked', sent_for_review: 'Waiting for manager review', cancelled: 'Cancelled' };

/** The user's booked trips, newest first, each with what it booked. */
function TripsCard({ trips }: { trips: Trip[] }) {
  return (
    <section className="overflow-hidden rounded-lg border border-rule bg-white">
      <h3 className="px-4 pb-1 pt-3 text-sm font-semibold">Your trips</h3>
      <ul className="divide-y divide-rule">
        {trips.map((t) => (
          <li key={t.id} className={`px-4 py-2 ${t.status === 'cancelled' ? 'text-muted' : ''}`}>
            <div className="flex items-baseline justify-between gap-3">
              <p className="text-xs text-muted">
                Trip {t.id}. {TRIP_STATUS[t.status]}. Confirmation{' '}
                <span className={`font-semibold ${t.status === 'cancelled' ? '' : 'text-ink'}`}>{t.confirmation_code}</span>.
              </p>
              <span className={`font-semibold tabular-nums ${t.status === 'cancelled' ? 'line-through' : ''}`}>
                {formatMoney(t.total_cents, t.currency)}
              </span>
            </div>
            <dl className="divide-y divide-rule/60">
              {t.outbound ? <FlightLine title="Outbound" flight={t.outbound} /> : null}
              {t.return_flight ? <FlightLine title="Return" flight={t.return_flight} /> : null}
              {t.hotel ? <HotelLine hotel={t.hotel} /> : null}
            </dl>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** One row per flight and hotel stay, oldest first. A total only when every row is in one currency. */
function ExpensesCard({ expenses, totalCents, currency }: { expenses: Expense[]; totalCents: number; currency: string | null }) {
  return (
    <section className="overflow-hidden rounded-lg border border-rule bg-white">
      <h3 className="px-4 pb-1 pt-3 text-sm font-semibold">Your expenses</h3>
      <div className="overflow-x-auto px-4 pb-2">
        <table className="w-full text-left">
          <thead className="text-xs text-muted">
            <tr>
              <th scope="col" className="py-1.5 pr-3 font-normal">Date</th>
              <th scope="col" className="py-1.5 pr-3 font-normal">Description</th>
              <th scope="col" className="py-1.5 pr-3 font-normal">Trip</th>
              <th scope="col" className="py-1.5 text-right font-normal">Amount</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-rule">
            {expenses.map((e) => (
              <tr key={e.id}>
                <td className="whitespace-nowrap py-2 pr-3 text-xs text-muted">{shortDate(e.created_at)}</td>
                <td className="py-2 pr-3">{e.description}</td>
                <td className="py-2 pr-3 text-xs text-muted">{e.trip_id}</td>
                <td className="py-2 text-right tabular-nums">{formatMoney(e.amount_cents, e.currency)}</td>
              </tr>
            ))}
          </tbody>
          {currency ? (
            <tfoot className="border-t border-ink/30">
              <tr>
                <th scope="row" colSpan={3} className="py-2 text-left font-semibold">Total</th>
                <td className="py-2 text-right font-semibold tabular-nums">{formatMoney(totalCents, currency)}</td>
              </tr>
            </tfoot>
          ) : null}
        </table>
      </div>
    </section>
  );
}
