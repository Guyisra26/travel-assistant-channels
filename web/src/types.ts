// Wire types. Field names are exactly what the backend sends (backend/app/domain/models.py).

export type Source = 'live' | 'fallback';
export type PickLabel = 'best_overall' | 'most_convenient' | 'cheapest' | 'alternative';

export type FlightOffer = {
  id: string;
  origin: string;
  destination: string;
  depart_at: string; // ISO datetime, airport-local wall clock, no offset
  arrive_at: string;
  airline: string;
  flight_number: string;
  stops: number;
  cabin: 'economy' | 'business';
  price_cents: number;
  currency: string;
  source: Source;
  duration_minutes?: number; // gate to gate; cards stored before the server sent it have none
};

export type HotelOffer = {
  id: string;
  name: string;
  city: string;
  check_in: string; // ISO date
  check_out: string;
  nightly_cents: number;
  total_cents: number;
  currency: string;
  rating: number;
  distance_to_center_km: number;
  lat: number | null;
  lng: number | null;
  source: Source;
};

/** The travel policy result the server attached to an offer. Older history cards have none. */
export type PickPolicy = { level: 'ok' | 'soft' | 'hard'; rule: string | null; message: string | null };

export type Pick<O> = { label: PickLabel; reason: string; offer: O; policy?: PickPolicy };

export type ProposalStatus = 'pending' | 'confirmed' | 'sent_for_review' | 'cancelled' | 'expired';

/**
 * What confirming does: book a new trip, update a booked trip, or cancel a booked trip.
 * 'flight_change' is every update (add a missing flight or hotel, or replace one): the name it is stored under.
 */
export type ProposalKind = 'trip' | 'flight_change' | 'trip_cancellation';

/**
 * A trip the user can confirm or cancel. Its status is the server's; the browser only shows it.
 * outbound / return_flight / hotel are the plan after the change (for a cancellation: the plan being cancelled).
 * Cards stored before changes and cancellations existed have no proposal_kind and the fields after it: read them as a booking.
 */
export type TripProposal = {
  kind: 'trip_proposal';
  proposal_id: string;
  title?: string; // "Tel Aviv to Berlin"; older cards have none
  dates?: string; // "8–11 Dec 2026"
  proposal_kind?: ProposalKind;
  trip_id?: number | null;
  difference_cents?: number | null; // price difference for an update (may be negative); minus the trip total for a cancellation
  changed_item?: 'outbound' | 'return' | 'hotel' | null; // the item an update sets
  previous?: FlightOffer | HotelOffer | null; // the offer an update replaces; null when it adds the item
  // Cards saved before hotels and additions name a changed flight with these instead.
  changed_leg?: 'outbound' | 'return' | null;
  previous_flight?: FlightOffer | null;
  status: ProposalStatus;
  outbound: FlightOffer | null;
  return_flight: FlightOffer | null;
  hotel: HotelOffer | null;
  total_cents: number;
  currency: string;
  policy: { level: 'ok' | 'soft'; violations: { rule: string; message: string }[] };
  business_reason: string | null;
  expires_at: string; // ISO UTC
  confirmation_code: string | null;
  simulated: boolean;
};

/** A booked trip, newest first in the trips card. */
export type Trip = {
  id: number;
  status: 'booked' | 'sent_for_review' | 'cancelled';
  confirmation_code: string;
  total_cents: number;
  currency: string;
  created_at: string;
  title?: string;
  dates?: string;
  outbound: FlightOffer | null;
  return_flight: FlightOffer | null;
  hotel: HotelOffer | null;
};

export type Expense = { id: number; trip_id: number; description: string; amount_cents: number; currency: string; created_at: string };

export type Card =
  | { kind: 'flight_picks'; picks: Pick<FlightOffer>[] }
  | { kind: 'hotel_picks'; picks: Pick<HotelOffer>[] }
  | TripProposal
  | { kind: 'trips'; trips: Trip[] }
  // currency is null when the expenses mix currencies: then there is no single total to show.
  | { kind: 'expenses'; expenses: Expense[]; total_cents: number; currency: string | null };

/** What confirm and cancel answer: the card as it is now, and the message to append the first time. */
export type ProposalReply = { card: TripProposal; message: ServerMessage | null; detail: string | null };

/** One message as /api/history returns it. */
export type ServerMessage = {
  id: number;
  role: 'user' | 'assistant';
  text: string;
  status: 'ok' | 'error';
  created_at: string;
  cards: Card[];
};

export type HistoryPage = { messages: ServerMessage[]; has_more: boolean };

/** The AG-UI events this client acts on. Others (RUN_STARTED, TOOL_CALL_ARGS...) are ignored. */
export type AguiEvent =
  | { type: 'TOOL_CALL_START'; toolCallId: string; toolCallName: string }
  | { type: 'CUSTOM'; name: string; value: unknown }
  | { type: 'TEXT_MESSAGE_CONTENT'; messageId: string; delta: string }
  | { type: 'RUN_FINISHED' }
  | { type: 'RUN_ERROR'; message: string }
  | { type: string };
