import { describe, expect, it } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { CardView, flightChoice, proposalChip, timeLeft, tripChip } from './cards';
import type { Card, FlightOffer } from './types';

const render = (card: unknown, choose: { answer?: string | null; live?: boolean } = {}) =>
  renderToStaticMarkup(<CardView card={card as Card} {...choose} onChoose={() => {}} onDecide={async () => null} disabled={false} />);

const expense = (id: number, currency: string) => ({ id, trip_id: 1, description: `Item ${id}`, amount_cents: 10000, currency, created_at: '2026-11-29T18:00:00+00:00' });

const flight = (id: string, number: string, price_cents: number) => ({
  id, origin: 'TLV', destination: 'BER', depart_at: '2026-12-08T07:10:00', arrive_at: '2026-12-08T10:35:00',
  airline: 'EL AL', flight_number: number, stops: 0, cabin: 'economy', price_cents, currency: 'EUR', source: 'live',
});
const hotel = (id: string, name: string, total_cents: number) => ({
  id, name, city: 'Berlin', check_in: '2026-12-08', check_out: '2026-12-10', nightly_cents: total_cents / 2, total_cents,
  currency: 'EUR', rating: 4.1, distance_to_center_km: 1.2, lat: null, lng: null, source: 'live',
});
const proposal = (extra: object) => ({
  kind: 'trip_proposal', proposal_id: 'p1', status: 'pending', outbound: flight('f1', 'LY2371', 30000), return_flight: null, hotel: null,
  total_cents: 61100, currency: 'EUR', policy: { level: 'ok', violations: [] }, business_reason: null,
  expires_at: '2099-01-01T00:00:00Z', confirmation_code: null, simulated: true, ...extra,
});

describe('CardView', () => {
  const picks = { kind: 'flight_picks', picks: [
    { label: 'best_overall', reason: 'Lowest price.', offer: flight('f1', 'LY 2371', 28400) },
    { label: 'cheapest', reason: 'Lowest price.', offer: flight('f2', 'LY 2373', 21000) },
  ] };

  it('groups the picks of one search under what was searched', () => {
    const html = render(picks, { live: true });
    expect(html).toContain('Flights from TLV to BER');
    expect(html).toContain('Tue 8 Dec, 2 options');
    expect(render({ kind: 'flight_picks', picks: [] })).toBe('');
  });

  it('offers Choose on every pick of the latest reply', () => {
    expect(render(picks, { live: true }).match(/>Choose</g)).toHaveLength(2);
  });

  it('marks the chosen pick and drops the other Choose buttons', () => {
    const second = { ...picks.picks[1], offer: { ...picks.picks[1].offer, flight_number: picks.picks[0].offer.flight_number, arrive_at: '2026-12-08T19:05:00' } };
    const sameFirstFlight = { ...picks, picks: [picks.picks[0], second] }; // one first flight, two connections
    const html = render(sameFirstFlight, { live: false, answer: flightChoice(second.offer as FlightOffer) });
    expect(html.match(/Chosen/g)).toHaveLength(1);
    expect(html).toContain('Chosen');
    expect(html).not.toContain('>Choose<');
  });

  it('marks a pick already on the trip instead of offering Choose, even if its sentence was sent', () => {
    const booked = { ...picks, picks: [{ ...picks.picks[0], booked: true }, { ...picks.picks[1], booked: false }] };
    const html = render(booked, { live: true });
    expect(html).toContain('On your trip');
    expect(html.match(/>Choose</g)).toHaveLength(1);
    expect(render(booked, { live: false, answer: flightChoice(picks.picks[0].offer as FlightOffer) })).not.toContain('Chosen');
  });

  it('has no Choose buttons in an older reply the user did not choose from', () => {
    expect(render(picks, { live: false, answer: 'Something else' })).not.toContain('>Choose<');
  });

  it('says a proposal within policy is within policy, and when it expires as time left', () => {
    const html = render(proposal({ expires_at: new Date(Date.now() + 29 * 60_000 + 5_000).toISOString() }));
    expect(html).toContain('Within travel policy');
    expect(html).toContain('Expires in 30 min');
  });

  it('reads a stored proposal with no proposal_kind as a booking', () => {
    const html = render(proposal({}));
    expect(html).toContain('Trip proposal');
    expect(html).toContain('Confirm booking');
  });

  it('shows the replaced flight and the signed fare difference for a change', () => {
    const html = render(proposal({ proposal_kind: 'flight_change', trip_id: 3, changed_leg: 'outbound', difference_cents: 4000, previous_flight: flight('f0', 'LY2373', 26000) }));
    expect(html).toContain('Flight change');
    expect(html).not.toMatch(/trip 3/i); // the id is internal: the model's, never the user's
    expect(html).toContain('LY2373');
    expect(html).toContain('+€40');
    expect(html).toContain('Confirm change');
  });

  it('shows the refund for a cancellation', () => {
    const html = render(proposal({ proposal_kind: 'trip_cancellation', trip_id: 3, difference_cents: -61100 }));
    expect(html).toContain('Refund');
    expect(html).toContain('€611');
    expect(html).toContain('Keep trip');
    expect(html).toContain('Confirm cancellation');
  });

  it('reads a confirmed proposal as a receipt: code once, the simulated note once', () => {
    const html = render(proposal({ status: 'confirmed', confirmation_code: 'SIM-BER-4821' }));
    expect(html.match(/SIM-BER-4821/g)).toHaveLength(1);
    expect(html.match(/nothing was purchased/g)).toHaveLength(1);
    expect(html).not.toContain('Confirm booking');
  });

  it('strikes the replaced flight through next to the new one', () => {
    const html = render(proposal({ proposal_kind: 'flight_change', changed_leg: 'outbound', difference_cents: 4000, previous_flight: flight('f0', 'LY 2373', 26000) }));
    expect(html).toMatch(/<del>EL AL LY 2373/);
  });

  it('draws a flight change card saved in an older shape (changed_item or changed_leg) exactly like a new one', () => {
    const was = flight('f0', 'LY 2373', 26000);
    const now = render(proposal({ proposal_kind: 'flight_change', changes: [{ item: 'outbound', previous: was }], difference_cents: 4000 }));
    expect(render(proposal({ proposal_kind: 'flight_change', changed_item: 'outbound', previous: was, difference_cents: 4000 }))).toBe(now);
    expect(render(proposal({ proposal_kind: 'flight_change', changed_leg: 'outbound', previous_flight: was, difference_cents: 4000 }))).toBe(now);
  });

  it('draws an update of several items as one trip update: each replaced item struck, the difference once', () => {
    const html = render(proposal({
      proposal_kind: 'flight_change', trip_id: 3, hotel: hotel('h1', 'New Inn', 10000), difference_cents: 6000,
      changes: [{ item: 'outbound', previous: flight('f0', 'LY 2373', 26000) }, { item: 'hotel', previous: hotel('h0', 'Old Inn', 8000) }],
    }));
    expect(html).toContain('Trip update');
    expect(html).not.toMatch(/Flight change|Hotel change/);
    expect(html).toMatch(/<del>EL AL LY 2373/);
    expect(html).toMatch(/<del>Old Inn/);
    expect(html.match(/difference/g)).toHaveLength(1);
    expect(html).toContain('+€60');
    expect(html).toContain('Confirm change');
    expect(html).not.toMatch(/trip 3/i);
  });

  it('titles an added return flight as an addition, with no replaced item and what it adds', () => {
    const back = { ...flight('f2', 'LY 2372', 18000), origin: 'BER', destination: 'TLV' };
    const html = render(proposal({ proposal_kind: 'flight_change', trip_id: 3, changed_item: 'return', previous: null, return_flight: back, difference_cents: 18000 }));
    expect(html).toContain('Add return flight');
    expect(html).not.toContain('Flight change');
    expect(html).not.toContain('<del>');
    expect(html).toContain('+€180');
    expect(html).not.toMatch(/trip 3/i);
  });

  it.each([['outbound', 'Add outbound flight'], ['hotel', 'Add hotel']])('titles an added %s as %s', (item, title) => {
    expect(render(proposal({ proposal_kind: 'flight_change', changed_item: item, previous: null, hotel: hotel('h1', 'New Inn', 8000), difference_cents: 8000 }))).toContain(title);
  });

  it('strikes the replaced hotel through for a hotel change', () => {
    const html = render(proposal({ proposal_kind: 'flight_change', changed_item: 'hotel', previous: hotel('h0', 'Old Inn', 8000), hotel: hotel('h1', 'New Inn', 10000), difference_cents: 2000 }));
    expect(html).toContain('Hotel change');
    expect(html).toMatch(/<del>Old Inn/);
    expect(html).toContain('+€20');
    expect(html).toContain('Keep current hotel');
  });

  it('says "1 night", not "1 nights", for a one-night stay on a proposal', () => {
    const html = render(proposal({ outbound: null, hotel: { ...hotel('h1', 'Inn', 10000), check_out: '2026-12-09' } }));
    expect(html).toContain('1 night, Tue 8 Dec to Wed 9 Dec');
  });

  it('shows an expired pending proposal as expired, with no buttons', () => {
    const html = render(proposal({ expires_at: '2020-01-01T00:00:00Z' }));
    expect(html).toContain('Expired');
    expect(html).not.toContain('Confirm booking');
  });

  it('marks a cancelled trip in the trips card', () => {
    const trip = { id: 3, status: 'cancelled', confirmation_code: 'RM18ZQ', total_cents: 61100, currency: 'EUR', created_at: '2026-11-29T18:00:00+00:00', outbound: null, return_flight: null, hotel: null };
    expect(render({ kind: 'trips', trips: [trip] })).toContain('Cancelled');
  });

  it('names a trip by its route and confirmation code, never by its internal id', () => {
    const trip = { id: 3, status: 'booked', confirmation_code: 'RM18ZQ', total_cents: 61100, currency: 'EUR', created_at: '2026-11-29T18:00:00+00:00', outbound: null, return_flight: null, hotel: null };
    const html = render({ kind: 'trips', trips: [{ ...trip, title: 'Tel Aviv to Berlin' }, { ...trip, id: 4 }] });
    expect(html).toContain('Tel Aviv to Berlin');
    expect(html).toContain('RM18ZQ');
    expect(html).not.toMatch(/trip [34]/i);
    const expenses = render({ kind: 'expenses', expenses: [{ ...expense(1, 'EUR'), trip_id: 3 }], total_cents: 10000, currency: 'EUR' });
    expect(expenses).not.toMatch(/>3</);
  });

  it('shows nothing for a card kind it does not know', () => {
    expect(render({ kind: 'flight_change', anything: 1 })).toBe('');
  });

  it('shows the total of expenses in one currency', () => {
    expect(render({ kind: 'expenses', expenses: [expense(1, 'EUR'), expense(2, 'EUR')], total_cents: 20000, currency: 'EUR' })).toContain('€200');
  });

  it('shows no total when the expenses mix currencies', () => {
    const html = render({ kind: 'expenses', expenses: [expense(1, 'EUR'), expense(2, 'USD')], total_cents: 0, currency: null });
    expect(html).not.toContain('Total');
  });
});

describe('proposalChip', () => {
  it('says what the status means for each kind, green only when done', () => {
    expect(proposalChip('trip', 'pending')).toEqual({ label: 'Proposed', tone: 'route' });
    expect(proposalChip('trip', 'confirmed')).toEqual({ label: 'Booked', tone: 'success' });
    expect(proposalChip('flight_change', 'confirmed')).toEqual({ label: 'Changed', tone: 'success' });
    expect(proposalChip('trip_cancellation', 'confirmed')).toEqual({ label: 'Trip cancelled', tone: 'success' });
    expect(proposalChip('trip', 'sent_for_review')).toEqual({ label: 'Sent for review', tone: 'caution' });
    expect(proposalChip('trip', 'cancelled')).toEqual({ label: 'Cancelled', tone: 'muted' });
    expect(proposalChip('trip_cancellation', 'cancelled')).toEqual({ label: 'Dropped', tone: 'muted' });
    expect(proposalChip('flight_change', 'expired')).toEqual({ label: 'Expired', tone: 'muted' });
    expect(proposalChip('hotel_change', 'confirmed')).toEqual({ label: 'Changed', tone: 'success' });
    expect(proposalChip('add_return', 'confirmed')).toEqual({ label: 'Added', tone: 'success' });
    expect(proposalChip('add_hotel', 'cancelled')).toEqual({ label: 'Dropped', tone: 'muted' });
    expect(proposalChip('trip_update', 'confirmed')).toEqual({ label: 'Updated', tone: 'success' });
  });

  it('marks a cancelled trip red, not only grey', () => {
    expect(tripChip('cancelled')).toEqual({ label: 'Cancelled', tone: 'danger' });
    expect(tripChip('booked').tone).toBe('success');
  });
});

describe('timeLeft', () => {
  it('rounds up to whole minutes and switches to hours past an hour', () => {
    expect([timeLeft(30_000), timeLeft(29 * 60_000), timeLeft(28 * 60_000 + 1), timeLeft(65 * 60_000), timeLeft(120 * 60_000)]).toEqual([
      'in under a minute', 'in 29 min', 'in 29 min', 'in 1 h 5 min', 'in 2 h',
    ]);
  });

  it('says which item of a proposal is sample data when the flights are live', () => {
    const sampleHotel = { ...hotel('h1', 'Royal House Helsinki', 78800), source: 'fallback' };
    const html = render(proposal({ hotel: sampleHotel }));
    expect(html.match(/Sample data/g)).toHaveLength(1);
    expect(html.indexOf('Sample data')).toBeGreaterThan(html.indexOf('Royal House Helsinki')); // on the hotel's line, not in the header
    const allSample = render(proposal({ outbound: { ...flight('f1', 'LY2371', 30000), source: 'fallback' }, hotel: sampleHotel }));
    expect(allSample.match(/Sample data/g)).toHaveLength(1);
    expect(allSample.indexOf('Sample data')).toBeLessThan(allSample.indexOf('Royal House Helsinki')); // all of it: once, in the header
  });
});
