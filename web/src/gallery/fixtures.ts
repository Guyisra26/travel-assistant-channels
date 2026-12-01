// Dev-only sample cards for gallery.html. Never imported by the app, so none of this reaches dist/.
// Shapes follow the wire types; a few fields the server only recently added (duration_minutes, title, dates)
// are left out on purpose in the "older card" samples, because history keeps cards stored before them.
import type { Card, Expense, FlightOffer, HotelOffer, Trip, TripProposal } from '../types';

const flight = (over: Partial<FlightOffer>): FlightOffer => ({
  id: 'f-ly2371',
  origin: 'TLV',
  destination: 'BER',
  depart_at: '2026-12-08T07:10:00',
  arrive_at: '2026-12-08T10:35:00',
  airline: 'El Al',
  flight_number: 'LY 2371',
  stops: 0,
  cabin: 'economy',
  price_cents: 28400,
  currency: 'EUR',
  source: 'live',
  duration_minutes: 265,
  ...over,
});

const hotel = (over: Partial<HotelOffer>): HotelOffer => ({
  id: 'h-motel-one',
  name: 'Motel One Berlin-Alexanderplatz',
  city: 'Berlin',
  check_in: '2026-12-08',
  check_out: '2026-12-11',
  nightly_cents: 11900,
  total_cents: 35700,
  currency: 'EUR',
  rating: 4.5,
  distance_to_center_km: 1.2,
  lat: 52.52,
  lng: 13.41,
  source: 'live',
  ...over,
});

const outbound = flight({});
const later = flight({ id: 'f-ly2373', flight_number: 'LY 2373', depart_at: '2026-12-08T14:00:00', arrive_at: '2026-12-08T17:25:00', price_cents: 29700 });
const back = flight({
  id: 'f-ly2372', origin: 'BER', destination: 'TLV', flight_number: 'LY 2372',
  depart_at: '2026-12-11T12:05:00', arrive_at: '2026-12-11T17:15:00', price_cents: 26900, duration_minutes: 250,
});
const stay = hotel({});

export const flightPicks: Card = {
  kind: 'flight_picks',
  picks: [
    { label: 'best_overall', reason: 'Best balance of price and travel time. Also the shortest trip.', offer: outbound, policy: { level: 'ok', rule: null, message: null } },
    {
      label: 'most_convenient',
      reason: 'Shortest trip.',
      offer: flight({ id: 'f-lh691', airline: 'Lufthansa', flight_number: 'LH 691', depart_at: '2026-12-08T09:45:00', arrive_at: '2026-12-08T12:55:00', cabin: 'business', price_cents: 61500, duration_minutes: 250 }),
      policy: { level: 'soft', rule: 'cabin', message: 'Business class needs a business reason on flights under 6 hours.' },
    },
    {
      label: 'cheapest',
      reason: 'Lowest price.',
      offer: flight({
        id: 'f-pc785', airline: 'Pegasus Hava Taşımacılığı Anonim Şirketi', flight_number: 'PC 785',
        depart_at: '2026-12-08T22:40:00', arrive_at: '2026-12-09T06:15:00', stops: 1, price_cents: 13900, source: 'fallback', duration_minutes: 515,
      }),
      policy: { level: 'ok', rule: null, message: null },
    },
  ],
};

/** A pick card saved before durations and policy existed: still in history, must still render. */
export const olderFlightPicks: Card = {
  kind: 'flight_picks',
  picks: [{ label: 'alternative', reason: 'Another good balance of price and travel time.', offer: { ...later, duration_minutes: undefined } }],
};

/** "A different flight that day": the one already on the trip is marked, with nothing to choose. */
export const picksWithBooked: Card = {
  kind: 'flight_picks',
  picks: [
    { label: 'best_overall', reason: 'Best balance of price and travel time.', offer: outbound, policy: { level: 'ok', rule: null, message: null }, booked: true },
    { label: 'alternative', reason: 'Another good balance of price and travel time.', offer: later, policy: { level: 'ok', rule: null, message: null }, booked: false },
  ],
};

export const hardPolicyPicks: Card = {
  kind: 'flight_picks',
  picks: [
    {
      label: 'alternative',
      reason: 'Another good balance of price and travel time.',
      offer: flight({ id: 'f-ly2379', flight_number: 'LY 2379', depart_at: '2026-12-08T19:30:00', arrive_at: '2026-12-08T22:55:00', cabin: 'business', price_cents: 124000 }),
      policy: { level: 'hard', rule: 'fare_cap', message: 'Fares over €1,000 are never allowed.' },
    },
  ],
};

export const hotelPicks: Card = {
  kind: 'hotel_picks',
  picks: [
    { label: 'best_overall', reason: 'Best balance of price and location.', offer: stay, policy: { level: 'ok', rule: null, message: null } },
    {
      label: 'most_convenient',
      reason: 'Closest to the center.',
      offer: hotel({
        id: 'h-adlon', name: 'Hotel Adlon Kempinski Berlin am Pariser Platz, Unter den Linden',
        nightly_cents: 39500, total_cents: 118500, rating: 4.8, distance_to_center_km: 0.3,
      }),
      policy: { level: 'soft', rule: 'hotel_cap', message: 'Nightly rate €395 is over the €180 cap for Berlin.' },
    },
    {
      label: 'cheapest',
      reason: 'Lowest price.',
      offer: hotel({ id: 'h-ibis', name: 'ibis Berlin Mitte', nightly_cents: 8900, total_cents: 26700, rating: 3.6, distance_to_center_km: 2.1, source: 'fallback' }),
      policy: { level: 'ok', rule: null, message: null },
    },
  ],
};

export const emptyFlightPicks: Card = { kind: 'flight_picks', picks: [] };
export const emptyHotelPicks: Card = { kind: 'hotel_picks', picks: [] };

const inHalfAnHour = () => new Date(Date.now() + 25 * 60_000).toISOString();
const anHourAgo = () => new Date(Date.now() - 60 * 60_000).toISOString();

const baseProposal = (): TripProposal => ({
  kind: 'trip_proposal',
  proposal_id: 'p-1',
  title: 'Tel Aviv to Berlin',
  dates: '8–11 Dec 2026',
  proposal_kind: 'trip',
  variant: 'trip',
  trip_id: null,
  difference_cents: null,
  changes: [],
  status: 'pending',
  outbound,
  return_flight: back,
  hotel: stay,
  total_cents: outbound.price_cents + back.price_cents + stay.total_cents,
  currency: 'EUR',
  policy: { level: 'ok', violations: [] },
  business_reason: null,
  expires_at: inHalfAnHour(),
  confirmation_code: null,
  simulated: true,
});

const STATES = ['pending', 'confirmed', 'sent_for_review', 'cancelled', 'expired'] as const;

const soft = { level: 'soft' as const, violations: [{ rule: 'hotel_cap', message: 'Nightly rate €395 is over the €180 cap for Berlin.' }] };

function proposalIn(kind: TripProposal['proposal_kind'], status: (typeof STATES)[number]): TripProposal {
  const p = baseProposal();
  p.proposal_id = `p-${kind}-${status}`;
  p.proposal_kind = kind;
  p.variant = kind;
  p.status = status;
  if (status === 'expired') p.expires_at = anHourAgo();
  if (status === 'confirmed') p.confirmation_code = 'SIM-BER-4821';
  if (status === 'sent_for_review') {
    p.policy = soft;
    p.business_reason = 'Client meeting at the Adlon on the morning of the 9th.';
    p.confirmation_code = 'SIM-BER-4822';
  }
  if (kind === 'flight_change') {
    p.trip_id = 7;
    p.changes = [{ item: 'outbound', previous: outbound }];
    p.outbound = later;
    p.difference_cents = later.price_cents - outbound.price_cents;
    p.total_cents += p.difference_cents;
  }
  if (kind === 'trip_cancellation') {
    p.trip_id = 7;
    p.difference_cents = -p.total_cents;
  }
  return p;
}

export const proposals = (['trip', 'flight_change', 'trip_cancellation'] as const).map((kind) => ({
  kind,
  cards: STATES.filter((s) => s !== 'sent_for_review' || kind === 'trip').map((status) => ({ status, card: proposalIn(kind, status) })),
}));

/** More updates of a booked trip. Like a flight change they are stored as a flight_change; their variant tells them apart. */
const otherStay = hotel({ id: 'h-ibis', name: 'ibis Berlin Mitte', nightly_cents: 8900, total_cents: 26700, rating: 3.6, distance_to_center_km: 2.1 });
const tripUpdate = (status: 'pending' | 'confirmed', id: string, change: Partial<TripProposal>): TripProposal => ({
  ...proposalIn('trip', status),
  proposal_id: `p-${id}-${status}`,
  proposal_kind: 'flight_change',
  trip_id: 7,
  ...change,
});
// The trip had its outbound only: the return is added, so nothing is replaced and the difference is the new fare.
const addReturn = (status: 'pending' | 'confirmed') =>
  tripUpdate(status, 'add-return', { variant: 'add_return', changes: [{ item: 'return', previous: null }], hotel: null, difference_cents: back.price_cents, total_cents: outbound.price_cents + back.price_cents });
const hotelChange = (status: 'pending' | 'confirmed') =>
  tripUpdate(status, 'hotel-change', {
    variant: 'hotel_change', changes: [{ item: 'hotel', previous: stay }], hotel: otherStay, difference_cents: otherStay.total_cents - stay.total_cents,
    total_cents: outbound.price_cents + back.price_cents + otherStay.total_cents,
  });
// The outbound moves a day later and the hotel with it: one proposal, one confirm.
const nextDay = flight({ id: 'f-ly2371-9', depart_at: '2026-12-09T07:10:00', arrive_at: '2026-12-09T10:35:00', price_cents: 31200 });
const shorterStay = hotel({ id: 'h-motel-one-9', check_in: '2026-12-09', total_cents: 23800 });
const outboundAndHotel = (status: 'pending' | 'confirmed') =>
  tripUpdate(status, 'trip-update', {
    dates: '9–11 Dec 2026',
    variant: 'trip_update',
    changes: [{ item: 'outbound', previous: outbound }, { item: 'hotel', previous: stay }],
    outbound: nextDay, hotel: shorterStay,
    difference_cents: nextDay.price_cents - outbound.price_cents + shorterStay.total_cents - stay.total_cents,
    total_cents: nextDay.price_cents + back.price_cents + shorterStay.total_cents,
  });
export const tripUpdates = [
  { title: 'Add return flight', cards: [addReturn('pending'), addReturn('confirmed')] },
  { title: 'Hotel change', cards: [hotelChange('pending'), hotelChange('confirmed')] },
  { title: 'Trip update (outbound and hotel)', cards: [outboundAndHotel('pending'), outboundAndHotel('confirmed')] },
];

/** A booking outside policy, before the user decides: the button sends it for review. */
export const pendingOutsidePolicy: TripProposal = { ...proposalIn('trip', 'pending'), policy: soft, proposal_id: 'p-soft' };

/** A proposal saved before titles and durations existed. */
export const olderProposal: TripProposal = (() => {
  const { title: _t, dates: _d, ...rest } = proposalIn('trip', 'pending');
  return { ...rest, proposal_id: 'p-old', outbound: { ...outbound, duration_minutes: undefined }, return_flight: null, hotel: null, total_cents: outbound.price_cents };
})();

const trip = (over: Partial<Trip>): Trip => ({
  id: 7,
  status: 'booked',
  confirmation_code: 'SIM-BER-4821',
  total_cents: outbound.price_cents + back.price_cents + stay.total_cents,
  currency: 'EUR',
  created_at: '2026-11-29T18:00:00+00:00',
  title: 'Tel Aviv to Berlin',
  dates: '8–11 Dec 2026',
  outbound,
  return_flight: back,
  hotel: stay,
  ...over,
});

export const trips: Card = {
  kind: 'trips',
  trips: [
    trip({}),
    trip({ id: 6, status: 'sent_for_review', confirmation_code: 'SIM-LON-1190', title: 'London', dates: '14–16 Dec 2026', outbound: null, return_flight: null, hotel: hotel({ id: 'h-lon', name: 'The Hoxton, Holborn', city: 'London', check_in: '2026-12-14', check_out: '2026-12-16', nightly_cents: 24500, total_cents: 49000, currency: 'GBP' }), total_cents: 49000, currency: 'GBP' }),
    trip({ id: 5, status: 'cancelled', confirmation_code: 'SIM-PAR-0457', title: 'Tel Aviv to Paris', dates: '2 Dec 2026', return_flight: null, hotel: null, outbound: flight({ id: 'f-af1621', airline: 'Air France', flight_number: 'AF 1621', destination: 'CDG', depart_at: '2026-12-02T06:00:00', arrive_at: '2026-12-02T10:05:00', price_cents: 32100 }), total_cents: 32100 }),
    trip({ id: 4, confirmation_code: 'SIM-ROM-3310', title: undefined, dates: undefined, return_flight: null, hotel: null, outbound: flight({ id: 'f-az809', airline: 'ITA Airways', flight_number: 'AZ 809', destination: 'FCO', depart_at: '2026-12-20T16:20:00', arrive_at: '2026-12-20T19:30:00', price_cents: 24800 }), total_cents: 24800 }),
  ],
};

const expense = (over: Partial<Expense>): Expense => ({ id: 1, trip_id: 7, description: 'El Al LY 2371, TLV to BER', amount_cents: 28400, currency: 'EUR', created_at: '2026-11-29T18:00:00+00:00', ...over });

export const expenses: Card = {
  kind: 'expenses',
  expenses: [
    expense({}),
    expense({ id: 2, description: 'El Al LY 2372, BER to TLV', amount_cents: 26900 }),
    expense({ id: 3, description: 'Motel One Berlin-Alexanderplatz, 3 nights', amount_cents: 35700 }),
    expense({ id: 4, trip_id: 5, description: 'Air France AF 1621, TLV to CDG', amount_cents: 32100, created_at: '2026-11-27T09:00:00+00:00' }),
    expense({ id: 5, trip_id: 5, description: 'Refund: trip cancelled', amount_cents: -32100, created_at: '2026-11-28T09:00:00+00:00' }),
  ],
  total_cents: 91000,
  currency: 'EUR',
};

export const mixedExpenses: Card = {
  kind: 'expenses',
  expenses: [expense({}), expense({ id: 6, trip_id: 6, description: 'The Hoxton, Holborn, 2 nights', amount_cents: 49000, currency: 'GBP' })],
  total_cents: 0,
  currency: null,
};

export const RATE_LIMIT_TEXT = 'You are sending messages too fast. Please wait a minute and try again.';
export const ERROR_TEXT = 'Something went wrong on my side and I could not finish that. Nothing was lost; please try again.';
