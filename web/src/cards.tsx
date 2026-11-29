// The cards a tool result becomes. Every value shown here comes from the card, never from the reply text.
import { useState } from 'react';
import type { Card, FlightOffer, HotelOffer, PickLabel, PickPolicy, Source, TripProposal } from './types';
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
  if (card.kind === 'trip_proposal') return <ProposalCard proposal={card} onDecide={onDecide} disabled={choose.disabled} />;
  return (
    <ul className="picks space-y-3">
      {card.kind === 'flight_picks'
        ? card.picks.map((p) => <FlightCard key={p.offer.id} {...p} {...choose} />)
        : card.picks.map((p) => <HotelCard key={p.offer.id} {...p} {...choose} />)}
    </ul>
  );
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

/**
 * A trip to confirm. The buttons call the server directly; the card shown is always the server's latest copy.
 * At most two buttons and a few fields, so the same card can be drawn in Slack.
 */
function ProposalCard({ proposal: p, onDecide, disabled }: { proposal: TripProposal; onDecide: Decide; disabled: boolean }) {
  const [working, setWorking] = useState<'confirm' | 'cancel' | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  // The server marks a proposal expired after 30 minutes; grey it out here too once the time has passed.
  const status = p.status === 'pending' && Date.parse(p.expires_at) <= Date.now() ? 'expired' : p.status;
  const review = p.policy.level === 'soft';
  const sample = [p.outbound, p.return_flight, p.hotel].some((offer) => offer?.source === 'fallback');
  const closed = status === 'cancelled' || status === 'expired';

  async function decide(action: 'confirm' | 'cancel') {
    setWorking(action);
    setProblem(await onDecide(p.proposal_id, action));
    setWorking(null);
  }

  return (
    <article className={`overflow-hidden rounded-lg border bg-white ${status === 'pending' ? 'border-route/50' : 'border-rule'} ${closed ? 'text-muted' : ''}`}>
      <header className={`px-4 pb-2 pt-3 ${status === 'pending' ? 'bg-route-tint' : ''}`}>
        <div className="flex items-baseline justify-between gap-3">
          <h3 className={`text-sm font-semibold ${status === 'pending' ? 'text-route-dark' : ''}`}>Trip proposal</h3>
          {sample ? <SourceTag source="fallback" /> : <SourceTag source="live" />}
        </div>
        <p className="mt-0.5 text-xs text-muted">
          {status === 'pending' ? `Not booked yet. Expires at ${expiryTime.format(new Date(p.expires_at))}.` : STATUS_LINES[status]}
        </p>
      </header>

      <dl className="divide-y divide-rule px-4">
        {p.outbound ? <FlightLine title="Outbound" flight={p.outbound} /> : null}
        {p.return_flight ? <FlightLine title="Return" flight={p.return_flight} /> : null}
        {p.hotel ? (
          <Line
            title="Hotel"
            main={p.hotel.name}
            detail={`${daysBetween(p.hotel.check_in, p.hotel.check_out)} nights, ${shortDate(p.hotel.check_in)} to ${shortDate(p.hotel.check_out)}`}
            price={formatMoney(p.hotel.total_cents, p.hotel.currency)}
          />
        ) : null}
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
        <div className="tabular-nums">
          <span className="text-xs text-muted">Total </span>
          <span className={`text-lg font-semibold ${closed ? 'line-through' : ''}`}>{formatMoney(p.total_cents, p.currency)}</span>
        </div>
        {status === 'pending' ? (
          <div className="flex gap-2">
            <button
              type="button"
              disabled={disabled || working !== null}
              onClick={() => decide('cancel')}
              className="min-h-11 rounded-md border border-rule px-3 text-sm font-semibold hover:border-muted disabled:opacity-40"
            >
              {working === 'cancel' ? 'Cancelling' : 'Cancel proposal'}
            </button>
            <button
              type="button"
              disabled={disabled || working !== null}
              onClick={() => decide('confirm')}
              className="min-h-11 rounded-md bg-route px-4 text-sm font-semibold text-white hover:bg-route-dark disabled:opacity-40"
            >
              {working === 'confirm' ? 'Sending' : review ? 'Send for manager review' : 'Confirm booking'}
            </button>
          </div>
        ) : null}
      </footer>

      {status === 'confirmed' || status === 'sent_for_review' ? (
        <p className="border-t border-rule px-4 py-2 text-xs">
          {status === 'confirmed' ? 'Booked' : 'Waiting for manager review'}. Confirmation <span className="font-semibold">{p.confirmation_code}</span>.
          {p.simulated ? ' Simulated booking: nothing was purchased.' : ''}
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

const STATUS_LINES: Record<Exclude<TripProposal['status'], 'pending'>, string> = {
  confirmed: 'Confirmed.',
  sent_for_review: 'Sent for manager review.',
  cancelled: 'Cancelled. Nothing was booked.',
  expired: 'Expired. Ask for a new proposal to book this trip.',
};

function FlightLine({ title, flight: f }: { title: string; flight: FlightOffer }) {
  return (
    <Line
      title={title}
      main={`${f.airline} ${f.flight_number}, ${shortDate(f.depart_at)}`}
      detail={`${f.origin} ${clockTime(f.depart_at)} to ${f.destination} ${clockTime(f.arrive_at)}, ${stopsText(f.stops).toLowerCase()}`}
      price={formatMoney(f.price_cents, f.currency)}
    />
  );
}

function Line({ title, main, detail, price }: { title: string; main: string; detail: string; price: string }) {
  return (
    <div className="grid grid-cols-[5rem_1fr_auto] gap-x-3 py-2.5">
      <dt className="text-xs text-muted">{title}</dt>
      <dd>
        <p className="font-semibold">{main}</p>
        <p className="text-xs text-muted">{detail}</p>
      </dd>
      <dd className="font-semibold tabular-nums">{price}</dd>
    </div>
  );
}
