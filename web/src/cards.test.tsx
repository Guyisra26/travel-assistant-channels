import { describe, expect, it } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { CardView } from './cards';
import type { Card } from './types';

const render = (card: unknown) =>
  renderToStaticMarkup(<CardView card={card as Card} onChoose={() => {}} onDecide={async () => null} disabled={false} />);

const expense = (id: number, currency: string) => ({ id, trip_id: 1, description: `Item ${id}`, amount_cents: 10000, currency, created_at: '2026-11-29T18:00:00+00:00' });

describe('CardView', () => {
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
