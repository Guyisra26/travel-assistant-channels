// The cards a tool result becomes. Every value shown here comes from the card, never from the reply text.
import type { Card, FlightOffer, HotelOffer, PickLabel, Source } from './types';
import { clockTime, daysBetween, formatMoney, shortDate } from './format';

const LABELS: Record<PickLabel, string> = {
  best_overall: 'Best overall',
  most_convenient: 'Most convenient',
  cheapest: 'Cheapest',
  alternative: 'Alternative',
};

type Choose = { onChoose: (text: string) => void; disabled: boolean };

export function CardView({ card, ...choose }: { card: Card } & Choose) {
  return (
    <ul className="space-y-3">
      {card.kind === 'flight_picks'
        ? card.picks.map((p) => <FlightCard key={p.offer.id} label={p.label} reason={p.reason} offer={p.offer} {...choose} />)
        : card.picks.map((p) => <HotelCard key={p.offer.id} label={p.label} reason={p.reason} offer={p.offer} {...choose} />)}
    </ul>
  );
}

/** A fallback offer gets a dashed edge and a tag, so "this is sample data" is visible in the card's shape. */
function Shell({ source, children }: { source: Source; children: React.ReactNode }) {
  return (
    <li className={`rounded-lg border bg-white p-4 ${source === 'fallback' ? 'border-dashed border-muted/60' : 'border-rule'}`}>
      {children}
    </li>
  );
}

function PickHeader({ label, reason, source }: { label: PickLabel; reason: string; source: Source }) {
  return (
    <div className="mb-3 flex items-start justify-between gap-3">
      <p className="text-sm">
        <span className="font-semibold">{LABELS[label]}.</span> <span className="text-muted">{reason}</span>
      </p>
      {source === 'fallback' ? (
        <span className="shrink-0 rounded border border-muted/40 px-1.5 text-xs text-muted">Sample data</span>
      ) : null}
    </div>
  );
}

function ChooseButton({ text, onChoose, disabled, children }: Choose & { text: string; children: string }) {
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={() => onChoose(text)}
      className="min-h-11 rounded-md bg-route px-4 text-sm font-semibold text-white hover:bg-route-dark disabled:cursor-not-allowed disabled:opacity-40"
    >
      {children}
    </button>
  );
}

const stopsText = (stops: number) => (stops === 0 ? 'Nonstop' : stops === 1 ? '1 stop' : `${stops} stops`);

function FlightCard({ label, reason, offer: f, ...choose }: { label: PickLabel; reason: string; offer: FlightOffer } & Choose) {
  const extraDays = daysBetween(f.depart_at, f.arrive_at);
  return (
    <Shell source={f.source}>
      <PickHeader label={label} reason={reason} source={f.source} />
      <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
        {/* The timetable row: the one large element on the card. */}
        <div className="grid min-w-[16rem] flex-1 grid-cols-[auto_1fr_auto] items-center gap-x-3 tabular-nums">
          <span className="text-xl font-semibold">{clockTime(f.depart_at)}</span>
          <span className="flex items-center gap-2 text-xs text-muted" aria-label={stopsText(f.stops)}>
            <span className="h-px flex-1 bg-route/50" />
            <span aria-hidden="true">{stopsText(f.stops)}</span>
            <span className="h-px flex-1 bg-route/50" />
          </span>
          <span className="text-xl font-semibold">
            {clockTime(f.arrive_at)}
            {extraDays > 0 ? <sup className="ml-0.5 text-xs font-normal text-muted">+{extraDays}</sup> : null}
          </span>
          <span className="text-xs text-muted">{f.origin}</span>
          <span />
          <span className="text-xs text-muted">{f.destination}</span>
        </div>
        <div className="flex items-center gap-4">
          <span className="text-lg font-semibold tabular-nums">{formatMoney(f.price_cents, f.currency)}</span>
          <ChooseButton text={`I'll take ${f.airline} ${f.flight_number} on ${shortDate(f.depart_at)}.`} {...choose}>
            Choose this flight
          </ChooseButton>
        </div>
      </div>
      <p className="mt-3 text-xs text-muted">
        {f.airline} {f.flight_number}, <span className="capitalize">{f.cabin}</span>, {shortDate(f.depart_at)}
      </p>
    </Shell>
  );
}

function HotelCard({ label, reason, offer: h, ...choose }: { label: PickLabel; reason: string; offer: HotelOffer } & Choose) {
  const nights = daysBetween(h.check_in, h.check_out);
  return (
    <Shell source={h.source}>
      <PickHeader label={label} reason={reason} source={h.source} />
      <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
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
