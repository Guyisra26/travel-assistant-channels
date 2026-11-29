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

export type Pick<O> = { label: PickLabel; reason: string; offer: O };

export type Card =
  | { kind: 'flight_picks'; picks: Pick<FlightOffer>[] }
  | { kind: 'hotel_picks'; picks: Pick<HotelOffer>[] };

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
