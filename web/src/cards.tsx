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
    <ul className="picks space-y-3">
      {card.kind === 'flight_picks'
        ? card.picks.map((p) => <FlightCard key={p.offer.id} label={p.label} reason={p.reason} offer={p.offer} {...choose} />)
        : card.picks.map((p) => <HotelCard key={p.offer.id} label={p.label} reason={p.reason} offer={p.offer} {...choose} />)}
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
function PickHeader({ label, reason, source }: { label: PickLabel; reason: string; source: Source }) {
  const featured = label === 'best_overall';
  return (
    <div className={`px-4 pb-2 pt-3 ${featured ? 'bg-route-tint' : ''}`}>
      <div className="flex items-baseline justify-between gap-3">
        <p className={`text-sm font-semibold ${featured ? 'text-route-dark' : ''}`}>{LABELS[label]}</p>
        <SourceTag source={source} />
      </div>
      <p className="mt-0.5 text-xs text-muted">{reason}</p>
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
function FlightCard({ label, reason, offer: f, ...choose }: { label: PickLabel; reason: string; offer: FlightOffer } & Choose) {
  const extraDays = daysBetween(f.depart_at, f.arrive_at);
  return (
    <Shell featured={label === 'best_overall'}>
      <PickHeader label={label} reason={reason} source={f.source} />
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

function HotelCard({ label, reason, offer: h, ...choose }: { label: PickLabel; reason: string; offer: HotelOffer } & Choose) {
  const nights = daysBetween(h.check_in, h.check_out);
  return (
    <Shell featured={label === 'best_overall'}>
      <PickHeader label={label} reason={reason} source={h.source} />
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
