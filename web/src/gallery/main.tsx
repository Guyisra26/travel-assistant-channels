// Dev-only card gallery: every card kind and state, drawn with the production components.
// Open /gallery.html on the Vite dev server. `vite build` only bundles index.html, so this page and
// its fixtures never reach dist/ (checked after each build: no fixture string may appear there).
import { StrictMode, useState, type ReactNode } from 'react';
import { createRoot } from 'react-dom/client';
import { AwaitingView, HistoryLoading, MessageView, RunView } from '../App';
import { CardView, flightChoice, hotelChoice, type Decide } from '../cards';
import type { Card } from '../types';
import * as F from './fixtures';
import '../style.css';

const decide: Decide = async () => null;
const choose = (text: string) => console.info('Choose sends:', text);

const card = (c: Card, answer: string | null = null, live = true) => (
  <CardView card={c} answer={answer} live={live} onChoose={choose} onDecide={decide} disabled={false} />
);
const pickOffer = (c: Card, i: number) => (c.kind === 'flight_picks' || c.kind === 'hotel_picks' ? c.picks[i].offer : null);

const WIDTHS = { phone: '380px', desktop: '60rem' } as const;

function Gallery() {
  const [width, setWidth] = useState<keyof typeof WIDTHS>(() => (location.hash === '#phone' ? 'phone' : 'desktop'));
  const pick = (w: keyof typeof WIDTHS) => {
    setWidth(w);
    history.replaceState(null, '', `#${w}`);
  };
  const now = Date.now();
  return (
    <>
      <header className="sticky top-0 z-10 flex flex-wrap items-center gap-3 border-b border-rule bg-paper px-4 py-2">
        <h1 className="font-semibold">Card gallery</h1>
        <span className="text-xs text-muted">Dev only. Sample data, nothing is sent.</span>
        <div className="ml-auto flex gap-1" role="group" aria-label="Width">
          {(Object.keys(WIDTHS) as (keyof typeof WIDTHS)[]).map((w) => (
            <button
              key={w}
              type="button"
              aria-pressed={width === w}
              onClick={() => pick(w)}
              className={`rounded-md border px-3 py-1 text-xs font-semibold ${width === w ? 'border-route bg-route text-white' : 'border-rule bg-white'}`}
            >
              {w === 'phone' ? '380 px' : 'Desktop'}
            </button>
          ))}
        </div>
      </header>

      <main className="mx-auto space-y-10 px-4 py-6" style={{ maxWidth: WIDTHS[width] }}>
        <Section title="Flight picks">{card(F.flightPicks)}</Section>
        <Section title="Flight picks, after the user chose the second">
          {card(F.flightPicks, flightChoice(pickOffer(F.flightPicks, 1) as never), false)}
        </Section>
        <Section title="Flight picks in an older reply (no choice made)">{card(F.flightPicks, 'Something cheaper please', false)}</Section>
        <Section title="Flight picks, the first already on your trip">{card(F.picksWithBooked)}</Section>
        <Section title="Flight pick, hard policy">{card(F.hardPolicyPicks)}</Section>
        <Section title="Flight pick, older card (no duration, no policy)">{card(F.olderFlightPicks)}</Section>
        <Section title="Hotel picks">{card(F.hotelPicks)}</Section>
        <Section title="Hotel picks, after the user chose the cheapest">
          {card(F.hotelPicks, hotelChoice(pickOffer(F.hotelPicks, 2) as never), false)}
        </Section>
        <Section title="Empty picks (flights, then hotels)">
          {card(F.emptyFlightPicks)}
          {card(F.emptyHotelPicks)}
        </Section>

        {F.proposals.map(({ kind, cards }) => (
          <Section key={kind} title={`Proposal: ${kind}`}>
            {cards.map(({ status, card: c }) => (
              <Labelled key={status} label={status}>
                {card(c)}
              </Labelled>
            ))}
          </Section>
        ))}
        {F.tripUpdates.map(({ title, cards }) => (
          <Section key={title} title={`Proposal: ${title}`}>
            {cards.map((c) => (
              <Labelled key={c.status} label={c.status}>
                {card(c)}
              </Labelled>
            ))}
          </Section>
        ))}
        <Section title="Proposal: trip, pending, outside policy">{card(F.pendingOutsidePolicy)}</Section>
        <Section title="Proposal: older card (no kind, title or dates)">{card(F.olderProposal)}</Section>

        <Section title="Trips (booked, sent for review, cancelled, flight-only, hotel-only, no title)">{card(F.trips)}</Section>
        <Section title="Expenses, with a refund">{card(F.expenses)}</Section>
        <Section title="Expenses, mixed currencies (no total)">{card(F.mixedExpenses)}</Section>

        <Section title="Chat views">
          <ol className="space-y-6">
            <Labelled label="Run: before any tool" as="li">
              <ol><RunView run={{ tool: null, startedAt: now - 2_000, cards: [], text: '' }} /></ol>
            </Labelled>
            <Labelled label="Run: search_flights" as="li">
              <ol><RunView run={{ tool: 'search_flights', startedAt: now - 6_000, cards: [], text: '' }} /></ol>
            </Labelled>
            {['search_hotels', 'propose_trip', 'propose_trip_update', 'propose_trip_cancellation', 'get_my_trips', 'get_my_expenses'].map((tool) => (
              <Labelled key={tool} label={`Run: ${tool}`} as="li">
                <ol><RunView run={{ tool, startedAt: now - 3_000, cards: [], text: '' }} /></ol>
              </Labelled>
            ))}
            <Labelled label="Run: slow (25 s)" as="li">
              <ol><RunView run={{ tool: 'search_flights', startedAt: now - 25_000, cards: [], text: '' }} /></ol>
            </Labelled>
            <Labelled label="History loading" as="li">
              <HistoryLoading />
            </Labelled>
            <Labelled label="Reply still on its way" as="li">
              <ol><AwaitingView checking onCheck={() => {}} /></ol>
            </Labelled>
            <Labelled label="Reply not arrived" as="li">
              <ol><AwaitingView checking={false} onCheck={() => {}} /></ol>
            </Labelled>
            <Labelled label="Error, last message" as="li">
              <ol>
                <MessageView message={{ id: 'e1', role: 'assistant', text: F.ERROR_TEXT, status: 'error', cards: [] }} busy={false} onChoose={choose} onDecide={decide} onRetry={() => {}} />
              </ol>
            </Labelled>
            <Labelled label="Rate limit, last message" as="li">
              <ol>
                <MessageView message={{ id: 'e2', role: 'assistant', text: F.RATE_LIMIT_TEXT, status: 'rate_limited', cards: [] }} busy={false} onChoose={choose} onDecide={decide} onRetry={null} />
              </ol>
            </Labelled>
            <Labelled label="A turn: user, reply, cards" as="li">
              <ol className="space-y-6">
                <MessageView message={{ id: 'u1', role: 'user', text: 'Flights from Tel Aviv to Berlin on 8 December' }} busy={false} onChoose={choose} onDecide={decide} onRetry={null} />
                <MessageView message={{ id: 'a1', role: 'assistant', text: 'Three flights fit your dates.', status: 'ok', cards: [F.flightPicks] }} live busy={false} onChoose={choose} onDecide={decide} onRetry={null} />
              </ol>
            </Labelled>
          </ol>
        </Section>
      </main>
    </>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="space-y-3">
      <h2 className="border-b border-rule pb-1 text-xs font-semibold text-muted">{title}</h2>
      {children}
    </section>
  );
}

function Labelled({ label, children, as: Tag = 'div' }: { label: string; children: ReactNode; as?: 'div' | 'li' }) {
  return (
    <Tag className="block space-y-1">
      <p className="font-mono text-xs text-muted">{label}</p>
      {children}
    </Tag>
  );
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <Gallery />
  </StrictMode>,
);
