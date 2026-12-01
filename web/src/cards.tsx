// The cards a tool result becomes. Every value shown here comes from the card, never from the reply text.
import { useEffect, useReducer, useState, type ReactNode } from 'react';
import type { Card, Expense, FlightOffer, HotelOffer, PickLabel, PickPolicy, ProposalKind, Trip, TripChange, TripItem, TripProposal } from './types';
import { carrierCode, clockTime, daysBetween, formatDuration, formatMoney, shortDate } from './format';

const LABELS: Record<PickLabel, string> = {
  best_overall: 'Best overall',
  most_convenient: 'Most convenient',
  cheapest: 'Cheapest',
  alternative: 'Alternative',
};

// One price scale for every card: the price that decides (a pick, a total, a refund) and the price of a line in a list.
const HERO_PRICE = 'text-lg font-semibold tabular-nums';
const ROW_PRICE = 'font-medium tabular-nums';

/**
 * What the pick cards of one reply may do. `answer` is the user's next message: a Choose click sends a pick's
 * sentence, so it names the chosen pick. Only the latest reply's picks are `live` (choosable).
 */
type Choose = { onChoose: (text: string) => void; disabled: boolean; answer?: string | null; live?: boolean };

/** Confirm or cancel on the server. Resolves to a sentence to show when it did not go through, else null. */
export type Decide = (proposalId: string, action: 'confirm' | 'cancel') => Promise<string | null>;

// The sentences a Choose click sends. Slack sends the same ones, so keep them word for word.
// With both times: two itineraries can start with the same flight and differ only in the connection.
export const flightChoice = (f: FlightOffer) =>
  `I'll take ${f.airline} ${f.flight_number} on ${shortDate(f.depart_at)}, ${clockTime(f.depart_at)} to ${clockTime(f.arrive_at)}.`;
export const hotelChoice = (h: HotelOffer) => `I'll take ${h.name}.`;

export function CardView({ card, onDecide, ...choose }: { card: Card; onDecide: Decide } & Choose) {
  switch (card.kind) {
    case 'flight_picks': {
      const first = card.picks[0]?.offer;
      if (!first) return null; // nothing found: the reply text says so
      const oneDay = card.picks.every((p) => p.offer.depart_at.slice(0, 10) === first.depart_at.slice(0, 10));
      const allSample = card.picks.every((p) => p.offer.source === 'fallback');
      return (
        <PickGroup
          title={`Flights from ${first.origin} to ${first.destination}`}
          note={`${oneDay ? `${shortDate(first.depart_at)}, ` : ''}${options(card.picks.length)}`}
          sample={allSample}
        >
          {card.picks.map((p) => (
            <FlightPick
              key={p.offer.id}
              {...p}
              sample={!allSample && p.offer.source === 'fallback'}
              showDate={!oneDay}
              action={p.booked ? <OnTrip /> : <PickAction text={flightChoice(p.offer)} name={`${p.offer.airline} ${p.offer.flight_number}`} sentences={card.picks.map((q) => flightChoice(q.offer))} {...choose} />}
            />
          ))}
        </PickGroup>
      );
    }
    case 'hotel_picks': {
      const first = card.picks[0]?.offer;
      if (!first) return null;
      const sameStay = card.picks.every((p) => p.offer.check_in === first.check_in && p.offer.check_out === first.check_out);
      const allSample = card.picks.every((p) => p.offer.source === 'fallback');
      return (
        <PickGroup
          title={`Hotels in ${first.city}`}
          note={`${sameStay ? `${stay(first)}, ` : ''}${options(card.picks.length)}`}
          sample={allSample}
        >
          {card.picks.map((p) => (
            <HotelPick
              key={p.offer.id}
              {...p}
              sample={!allSample && p.offer.source === 'fallback'}
              showDate={!sameStay}
              action={p.booked ? <OnTrip /> : <PickAction text={hotelChoice(p.offer)} name={p.offer.name} sentences={card.picks.map((q) => hotelChoice(q.offer))} {...choose} />}
            />
          ))}
        </PickGroup>
      );
    }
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

/** The one frame every card kind uses: white, 1px rule, 8px radius. Content sets its own 16px sides. */
function CardShell({ as: Tag = 'article', className = '', children }: { as?: 'article' | 'section'; className?: string; children: ReactNode }) {
  return <Tag className={`overflow-hidden rounded-xl border border-rule bg-white ${className}`}>{children}</Tag>;
}

/** Shown once per card when any offer in it came from the sample provider. Live data gets no tag. */
function SampleTag({ show }: { show: boolean }) {
  return show ? <span className="shrink-0 rounded bg-caution-tint px-1.5 text-xs font-medium text-caution">Sample data</span> : null;
}

const options = (n: number) => (n === 1 ? '1 option' : `${n} options`);

/** "3 nights, Tue 8 Dec to Fri 11 Dec" */
const stay = (h: HotelOffer) => {
  const nights = daysBetween(h.check_in, h.check_out);
  return `${nights} ${nights === 1 ? 'night' : 'nights'}, ${shortDate(h.check_in)} to ${shortDate(h.check_out)}`;
};

/**
 * All picks of one search in one card, so they read as a comparison: what was searched on top, a row per pick.
 * "Sample data" sits in the header when every pick is sample data, else on the rows that are.
 */
function PickGroup({ title, note, sample, children }: { title: string; note: string; sample: boolean; children: ReactNode }) {
  return (
    <div className="picks">
      <CardShell>
        <header className="flex items-start justify-between gap-3 border-b border-rule px-4 py-3">
          <div className="min-w-0">
            <h3 className="font-medium">{title}</h3>
            <p className="text-xs text-muted">{note}</p>
          </div>
          <SampleTag show={sample} />
        </header>
        <ul className="divide-y divide-rule">{children}</ul>
      </CardShell>
    </div>
  );
}

/** One row of a pick group. The recommended pick differs by one thing only: its row is tinted. */
const PickRow = ({ label, children }: { label: PickLabel; children: ReactNode }) => (
  <li className={label === 'best_overall' ? 'bg-route-tint/70' : ''}>{children}</li>
);

/** Label and the server's reason on one line, any policy note under them. */
function PickHeader({ label, reason, sample, policy }: { label: PickLabel; reason: string; sample: boolean; policy?: PickPolicy }) {
  return (
    <div className="px-4 pt-3">
      <div className="flex items-start justify-between gap-3">
        <p className="min-w-0">
          <span className="font-medium">{LABELS[label]}</span> <span className="text-xs text-muted">{reason}</span>
        </p>
        <SampleTag show={sample} />
      </div>
      {policy && policy.level !== 'ok' ? (
        <p className={`mt-1 text-xs font-medium ${policy.level === 'hard' ? 'text-danger' : 'text-caution'}`}>
          {policy.level === 'hard' ? 'Not allowed by travel policy.' : 'Outside travel policy, needs a business reason.'} {policy.message}
        </p>
      ) : null}
    </div>
  );
}

const CheckIcon = () => (
  <svg viewBox="0 0 16 16" aria-hidden="true" className="size-4">
    <path d="M3 8.5l3.2 3.2L13 5" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
  </svg>
);

/**
 * Choose, or "Chosen" once the user's next message is this pick's sentence. After a choice the other picks
 * lose their buttons, and picks in older replies never have one: the conversation has moved on.
 */
function PickAction({ text, name, sentences, onChoose, disabled, answer = null, live = true }: Choose & { text: string; name: string; sentences: string[] }) {
  if (answer === text) {
    return (
      <span className="inline-flex min-h-11 min-w-24 items-center justify-center gap-2 font-medium text-success">
        <CheckIcon />
        Chosen
      </span>
    );
  }
  if (!live || (answer !== null && sentences.includes(answer))) return null;
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={() => onChoose(text)}
      aria-label={`Choose ${name}`}
      className="min-h-11 min-w-24 shrink-0 rounded-lg border border-route px-3 font-medium text-route hover:bg-route-tint disabled:cursor-not-allowed disabled:opacity-40"
    >
      Choose
    </button>
  );
}

/** In place of Choose on a pick that is already on the user's trip: there is nothing to choose. */
const OnTrip = () => <span className="inline-flex min-h-11 items-center text-xs font-medium text-muted">On your trip</span>;

/** Keeps the price in the same place whether the pick has a button, "Chosen", or nothing. */
const ActionSlot = ({ children }: { children: ReactNode }) => <span className="flex min-w-24 justify-end">{children}</span>;

const stopsText = (stops: number) => (stops === 0 ? 'Nonstop' : stops === 1 ? '1 stop' : `${stops} stops`);

type PickProps<O> = { label: PickLabel; reason: string; offer: O; policy?: PickPolicy; action: ReactNode; sample: boolean; showDate: boolean };

/** Departure, a line carrying the duration and the stops, arrival. Airports under the times. */
function Timeline({ flight: f }: { flight: FlightOffer }) {
  const extraDays = daysBetween(f.depart_at, f.arrive_at);
  return (
    <div className="grid grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-x-3 tabular-nums">
      <span className="text-xl font-semibold">{clockTime(f.depart_at)}</span>
      <span className="row-span-2 flex flex-col items-center whitespace-nowrap text-xs text-muted">
        {f.duration_minutes ? <span>{formatDuration(f.duration_minutes)}</span> : null}
        <span className="my-1 flex h-px w-full items-center justify-evenly bg-route/50" aria-hidden="true">
          {Array.from({ length: f.stops }, (_, i) => (
            <span key={i} className="size-1.5 rounded-full bg-white ring-1 ring-route" />
          ))}
        </span>
        <span>{stopsText(f.stops)}</span>
      </span>
      <span className="relative pr-5 text-xl font-semibold">
        {clockTime(f.arrive_at)}
        {extraDays > 0 ? (
          // Sits in the arrival's fixed right padding, so arrivals line up and the row never grows.
          <sup className="absolute right-0 top-1 text-xs font-normal text-muted">
            +{extraDays}
            <span className="sr-only"> {extraDays === 1 ? 'day' : 'days'}</span>
          </sup>
        ) : null}
      </span>
      <span className="text-xs text-muted">{f.origin}</span>
      <span className="text-xs text-muted">{f.destination}</span>
    </div>
  );
}

/** The airline's two-letter code, from the flight number: a mark to scan by, not a logo. */
function CarrierBadge({ flightNumber }: { flightNumber: string }) {
  return (
    <span aria-hidden="true" className="grid size-8 shrink-0 place-items-center rounded-lg bg-paper text-xs font-medium text-muted ring-1 ring-rule">
      {carrierCode(flightNumber)}
    </span>
  );
}

function FlightPick({ label, reason, offer: f, policy, action, sample, showDate }: PickProps<FlightOffer>) {
  return (
    <PickRow label={label}>
      <PickHeader label={label} reason={reason} sample={sample} policy={policy} />
      <div className="pick-body flight-body">
        <div className="flex min-w-0 items-center gap-3">
          <CarrierBadge flightNumber={f.flight_number} />
          <div className="min-w-0">
            <p className="line-clamp-2 text-xs font-medium" title={f.airline}>
              {f.airline}
            </p>
            <p className="text-xs text-muted">
              {f.flight_number}
              {showDate ? `, ${shortDate(f.depart_at)}` : ''}
            </p>
            <p className="text-xs capitalize text-muted">{f.cabin}</p>
          </div>
        </div>
        <Timeline flight={f} />
        <div className="pick-action">
          <span className={HERO_PRICE}>{formatMoney(f.price_cents, f.currency)}</span>
          <ActionSlot>{action}</ActionSlot>
        </div>
      </div>
    </PickRow>
  );
}

function HotelPick({ label, reason, offer: h, policy, action, sample, showDate }: PickProps<HotelOffer>) {
  return (
    <PickRow label={label}>
      <PickHeader label={label} reason={reason} sample={sample} policy={policy} />
      <div className="pick-body hotel-body">
        <div className="min-w-0">
          <p className="line-clamp-2 font-medium">{h.name}</p>
          <p className="text-xs text-muted">
            Rated {h.rating} of 5, {h.distance_to_center_km} km from the center
          </p>
          {showDate ? <p className="text-xs text-muted">{stay(h)}</p> : null}
        </div>
        <div className="pick-action">
          <div className="tabular-nums">
            <p className={HERO_PRICE}>{formatMoney(h.total_cents, h.currency)}</p>
            <p className="text-xs text-muted">{formatMoney(h.nightly_cents, h.currency)} a night</p>
          </div>
          <ActionSlot>{action}</ActionSlot>
        </div>
      </div>
    </PickRow>
  );
}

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

type Tone = 'route' | 'success' | 'caution' | 'danger' | 'muted';
const TONES: Record<Tone, string> = {
  route: 'bg-route-tint text-route-dark',
  success: 'bg-success-tint text-success',
  caution: 'bg-caution-tint text-caution',
  danger: 'bg-danger-tint text-danger',
  muted: 'bg-paper text-muted ring-1 ring-inset ring-rule',
};
export type Chip = { label: string; tone: Tone };

function StatusChip({ chip }: { chip: Chip }) {
  return <span className={`shrink-0 rounded px-2 py-0.5 text-xs font-medium ${TONES[chip.tone]}`}>{chip.label}</span>;
}

/** What a proposal card is drawn as: its kind or, for an update of a trip, what it changes or adds. */
export type Variant = ProposalKind | 'hotel_change' | 'add_outbound' | 'add_return' | 'add_hotel' | 'trip_update';

/** An update's changes. A card saved before an update could set several items names its one item; one saved before hotels and additions, a flight. */
function changesOf(p: TripProposal): TripChange[] {
  if (p.changes) return p.changes;
  const item = p.changed_item ?? p.changed_leg;
  return item ? [{ item, previous: p.previous ?? p.previous_flight ?? null }] : [];
}

function variantOf(p: TripProposal, changes: TripChange[]): Variant {
  const kind = p.proposal_kind ?? 'trip';
  if (kind !== 'flight_change' || changes.length === 0) return kind;
  if (changes.length > 1) return 'trip_update';
  const [{ item, previous }] = changes;
  if (previous) return item === 'hotel' ? 'hotel_change' : 'flight_change';
  return `add_${item}`;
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
function ProposalCard({ proposal: p, onDecide, disabled }: { proposal: TripProposal; onDecide: Decide; disabled: boolean }) {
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
  const kind = p.proposal_kind ?? 'trip';
  const changes = changesOf(p);
  const variant = variantOf(p, changes);
  const words = WORDING[variant];
  // A change's item says which kind of offer its `previous` is.
  const was = (item: TripItem) => changes.find((c) => c.item === item)?.previous ?? null;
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

const flightTimes = (f: FlightOffer) => `${clockTime(f.depart_at)} to ${clockTime(f.arrive_at)}`;

/** The offer a change replaces, struck through under the new one. */
const Replaced = ({ children }: { children: ReactNode }) => (
  <p className="text-xs text-muted">
    <span className="sr-only">Replaces </span>
    <del>{children}</del>
  </p>
);

/** One flight as a line in a list. `was` is the flight a change replaces. */
function FlightLine({ title, flight: f, was, sample }: { title: string; flight: FlightOffer; was?: FlightOffer | null; sample?: boolean }) {
  const length = f.duration_minutes ? `, ${formatDuration(f.duration_minutes)}` : '';
  return (
    <Line
      title={title}
      main={`${f.airline} ${f.flight_number}, ${shortDate(f.depart_at)}`}
      detail={`${f.origin} ${clockTime(f.depart_at)} to ${f.destination} ${clockTime(f.arrive_at)}${length}, ${stopsText(f.stops).toLowerCase()}`}
      price={formatMoney(f.price_cents, f.currency)}
      sample={sample}
      extra={
        was ? (
          <Replaced>
            {was.airline} {was.flight_number}, {flightTimes(was)}, {formatMoney(was.price_cents, was.currency)}
          </Replaced>
        ) : null
      }
    />
  );
}

/** One hotel stay as a line in a list. `was` is the stay a change replaces. */
function HotelLine({ hotel: h, was, sample }: { hotel: HotelOffer; was?: HotelOffer | null; sample?: boolean }) {
  return (
    <Line
      title="Hotel"
      main={h.name}
      detail={`${daysBetween(h.check_in, h.check_out)} nights, ${shortDate(h.check_in)} to ${shortDate(h.check_out)}`}
      price={formatMoney(h.total_cents, h.currency)}
      sample={sample}
      extra={
        was ? (
          <Replaced>
            {was.name}, {shortDate(was.check_in)} to {shortDate(was.check_out)}, {formatMoney(was.total_cents, was.currency)}
          </Replaced>
        ) : null
      }
    />
  );
}

function Line({ title, main, detail, price, extra, sample }: { title: string; main: string; detail: string; price: string; extra?: ReactNode; sample?: boolean }) {
  return (
    <div className="grid grid-cols-[4.5rem_1fr_auto] gap-x-3 py-3">
      <dt className="text-xs text-muted">{title}</dt>
      <dd className="min-w-0">
        <p className="font-medium">{main}</p>
        <p className="text-xs text-muted">{detail}</p>
        <SampleTag show={!!sample} />
        {extra}
      </dd>
      <dd className={ROW_PRICE}>{price}</dd>
    </div>
  );
}

/** A booked trip's status as one word. A cancelled trip is red, not just grey. */
export function tripChip(status: Trip['status']): Chip {
  return { booked: { label: 'Booked', tone: 'success' }, sent_for_review: { label: 'Sent for review', tone: 'caution' }, cancelled: { label: 'Cancelled', tone: 'danger' } }[
    status
  ] as Chip;
}

/** The user's trips, newest first: each leads with where and when, its status, code and total, then what it booked. */
function TripsCard({ trips }: { trips: Trip[] }) {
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
function ExpensesCard({ expenses, totalCents, currency }: { expenses: Expense[]; totalCents: number; currency: string | null }) {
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
