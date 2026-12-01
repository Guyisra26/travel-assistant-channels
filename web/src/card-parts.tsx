// What several card kinds share: the frame, the tags and chips, the price scale, and a flight or hotel as a line in a list.

import type { ReactNode } from 'react';
import type { FlightOffer, HotelOffer } from './types';
import { clockTime, daysBetween, formatDuration, formatMoney, shortDate } from './format';

// One price scale for every card: the price that decides (a pick, a total, a refund) and the price of a line in a list.
export const HERO_PRICE = 'text-lg font-semibold tabular-nums';
const ROW_PRICE = 'font-medium tabular-nums';

/** The one frame every card kind uses: white, 1px rule, 8px radius. Content sets its own 16px sides. */
export function CardShell({ as: Tag = 'article', className = '', children }: { as?: 'article' | 'section'; className?: string; children: ReactNode }) {
  return <Tag className={`overflow-hidden rounded-xl border border-rule bg-white ${className}`}>{children}</Tag>;
}

/** Shown once per card when any offer in it came from the sample provider. Live data gets no tag. */
export function SampleTag({ show }: { show: boolean }) {
  return show ? <span className="shrink-0 rounded bg-caution-tint px-1.5 text-xs font-medium text-caution">Sample data</span> : null;
}

/** "3 nights, Tue 8 Dec to Fri 11 Dec" */
export const stay = (h: HotelOffer) => {
  const nights = daysBetween(h.check_in, h.check_out);
  return `${nights} ${nights === 1 ? 'night' : 'nights'}, ${shortDate(h.check_in)} to ${shortDate(h.check_out)}`;
};

export const CheckIcon = () => (
  <svg viewBox="0 0 16 16" aria-hidden="true" className="size-4">
    <path d="M3 8.5l3.2 3.2L13 5" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
  </svg>
);

export const stopsText = (stops: number) => (stops === 0 ? 'Nonstop' : stops === 1 ? '1 stop' : `${stops} stops`);

type Tone = 'route' | 'success' | 'caution' | 'danger' | 'muted';
const TONES: Record<Tone, string> = {
  route: 'bg-route-tint text-route-dark',
  success: 'bg-success-tint text-success',
  caution: 'bg-caution-tint text-caution',
  danger: 'bg-danger-tint text-danger',
  muted: 'bg-paper text-muted ring-1 ring-inset ring-rule',
};
export type Chip = { label: string; tone: Tone };

export function StatusChip({ chip }: { chip: Chip }) {
  return <span className={`shrink-0 rounded px-2 py-0.5 text-xs font-medium ${TONES[chip.tone]}`}>{chip.label}</span>;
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
export function FlightLine({ title, flight: f, was, sample }: { title: string; flight: FlightOffer; was?: FlightOffer | null; sample?: boolean }) {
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
export function HotelLine({ hotel: h, was, sample }: { hotel: HotelOffer; was?: HotelOffer | null; sample?: boolean }) {
  return (
    <Line
      title="Hotel"
      main={h.name}
      detail={stay(h)}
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
