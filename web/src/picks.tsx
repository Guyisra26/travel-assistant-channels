// The pick cards of a search: one card per search, a row per flight or hotel the user can choose.

import type { ReactNode } from 'react';
import type { FlightOffer, HotelOffer, PickLabel, PickPolicy } from './types';
import { carrierCode, clockTime, daysBetween, formatDuration, formatMoney, shortDate } from './format';
import { CardShell, CheckIcon, HERO_PRICE, SampleTag, stay, stopsText } from './card-parts';

const LABELS: Record<PickLabel, string> = {
  best_overall: 'Best overall',
  most_convenient: 'Most convenient',
  cheapest: 'Cheapest',
  alternative: 'Alternative',
};

/**
 * What the pick cards of one reply may do. `answer` is the user's next message: a Choose click sends a pick's
 * sentence, so it names the chosen pick. Only the latest reply's picks are `live` (choosable).
 */
export type Choose = { onChoose: (text: string) => void; disabled: boolean; answer?: string | null; live?: boolean };

/**
 * All picks of one search in one card, so they read as a comparison: what was searched on top, a row per pick.
 * "Sample data" sits in the header when every pick is sample data, else on the rows that are.
 */
export function PickGroup({ title, note, sample, children }: { title: string; note: string; sample: boolean; children: ReactNode }) {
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

/**
 * Choose, or "Chosen" once the user's next message is this pick's sentence. After a choice the other picks
 * lose their buttons, and picks in older replies never have one: the conversation has moved on.
 */
export function PickAction({ text, name, sentences, onChoose, disabled, answer = null, live = true }: Choose & { text: string; name: string; sentences: string[] }) {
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
export const OnTrip = () => <span className="inline-flex min-h-11 items-center text-xs font-medium text-muted">On your trip</span>;

/** Keeps the price in the same place whether the pick has a button, "Chosen", or nothing. */
const ActionSlot = ({ children }: { children: ReactNode }) => <span className="flex min-w-24 justify-end">{children}</span>;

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

export function FlightPick({ label, reason, offer: f, policy, action, sample, showDate }: PickProps<FlightOffer>) {
  return (
    <PickRow label={label}>
      <PickHeader label={label} reason={reason} sample={sample} policy={policy} />
      <div className="pick-body flight-body">
        <div className="flex min-w-0 items-center gap-3">
          <CarrierBadge flightNumber={f.flight_number} />
          <div className="min-w-0">
            <p className="text-xs font-medium" title={f.airline}>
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

export function HotelPick({ label, reason, offer: h, policy, action, sample, showDate }: PickProps<HotelOffer>) {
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
