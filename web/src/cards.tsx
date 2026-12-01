// The cards a tool result becomes. Every value shown here comes from the card, never from the reply text.
import type { Card, FlightOffer, HotelOffer } from './types';
import { clockTime, shortDate } from './format';
import { stay } from './card-parts';
import { FlightPick, HotelPick, OnTrip, PickAction, PickGroup, type Choose } from './picks';
import { ProposalCard } from './proposal';
import { ExpensesCard, TripsCard } from './lists';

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

const options = (n: number) => (n === 1 ? '1 option' : `${n} options`);
