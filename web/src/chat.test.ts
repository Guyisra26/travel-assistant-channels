import { afterEach, describe, expect, it, vi } from 'vitest';
import { ReplyLost, streamChat } from './api';
import { chatReducer, initialState, retryText, type ChatState } from './chat';
import { daysBetween, formatMoney, clockTime } from './format';
import { createSseParser } from './sse';
import type { AguiEvent, Card, ServerMessage } from './types';

const card: Card = { kind: 'flight_picks', picks: [] };
const run = (state: ChatState, ...events: AguiEvent[]) =>
  events.reduce((s, event) => chatReducer(s, { type: 'event', event }), chatReducer(state, { type: 'sent', text: 'Fly to Berlin', now: 0 }));

describe('chatReducer', () => {
  it('turns a finished run into one assistant message with its cards', () => {
    const state = run(
      initialState,
      { type: 'TOOL_CALL_START', toolCallId: 't1', toolCallName: 'search_flights' },
      { type: 'CUSTOM', name: 'card', value: card },
      { type: 'TEXT_MESSAGE_CONTENT', messageId: 'm', delta: 'Three flights fit.' },
      { type: 'RUN_FINISHED' },
    );
    expect(state.run).toBeNull();
    expect(state.messages.map((m) => m.role)).toEqual(['user', 'assistant']);
    expect(state.messages[1]).toMatchObject({ text: 'Three flights fit.', status: 'ok', cards: [card] });
  });

  it('shows the tool that is running', () => {
    const state = run(initialState, { type: 'TOOL_CALL_START', toolCallId: 't1', toolCallName: 'search_hotels' });
    expect(state.run?.tool).toBe('search_hotels');
  });

  it('turns RUN_ERROR into an error message that can be retried', () => {
    const state = run(initialState, { type: 'RUN_ERROR', message: 'Something went wrong.' });
    expect(state.messages[1]).toMatchObject({ status: 'error', text: 'Something went wrong.' });
    expect(retryText(state.messages)).toBe('Fly to Berlin');
  });

  it('ignores events that arrive with no run in flight', () => {
    const state = chatReducer(initialState, { type: 'event', event: { type: 'RUN_FINISHED' } });
    expect(state).toBe(initialState);
  });

  it('puts an earlier history page before the messages and moves the cursor', () => {
    const msg = (id: number): ServerMessage => ({ id, role: 'user', text: `m${id}`, status: 'ok', created_at: '', cards: [] });
    let state = chatReducer(initialState, { type: 'history_loaded', messages: [msg(40), msg(41)], hasMore: true, earlier: false });
    state = chatReducer(state, { type: 'history_loaded', messages: [msg(10), msg(11)], hasMore: false, earlier: true });
    expect(state.messages.map((m) => m.id)).toEqual(['10', '11', '40', '41']);
    expect(state.oldestId).toBe(10);
    expect(state.hasMore).toBe(false);
  });
});

describe('createSseParser', () => {
  it('reassembles an event split across chunks', () => {
    const seen: AguiEvent[] = [];
    const feed = createSseParser((e) => seen.push(e));
    feed('data: {"type":"RUN_STA');
    feed('RTED"}\n\ndata: {"type":"RUN_FINISHED"}\n');
    expect(seen.map((e) => e.type)).toEqual(['RUN_STARTED']);
    feed('\n');
    expect(seen.map((e) => e.type)).toEqual(['RUN_STARTED', 'RUN_FINISHED']);
  });
});

describe('format', () => {
  it('formats integer cents', () => {
    expect(formatMoney(28400, 'EUR')).toBe('€284');
    expect(formatMoney(28450, 'EUR')).toBe('€284.50');
  });
  it('reads the wall clock and counts days from the string', () => {
    expect(clockTime('2026-12-08T23:40:00')).toBe('23:40');
    expect(daysBetween('2026-12-08T23:40:00', '2026-12-09T02:10:00')).toBe(1);
    expect(daysBetween('2026-12-08', '2026-12-11')).toBe(3);
  });
});

describe('proposal decisions', () => {
  const proposal = (status: 'pending' | 'confirmed'): Card => ({
    kind: 'trip_proposal', proposal_id: 'p1', status, outbound: null, return_flight: null, hotel: null,
    total_cents: 30000, currency: 'EUR', policy: { level: 'ok', violations: [] }, business_reason: null,
    expires_at: '2026-11-29T20:00:00+00:00', confirmation_code: status === 'confirmed' ? 'ABC123' : null, simulated: true,
  });
  const withProposal = () =>
    run(initialState, { type: 'CUSTOM', name: 'card', value: proposal('pending') }, { type: 'TEXT_MESSAGE_CONTENT', messageId: 'm', delta: 'Here it is.' }, { type: 'RUN_FINISHED' });
  const booked: ServerMessage = { id: 99, role: 'assistant', text: 'Booked.', status: 'ok', created_at: '', cards: [] };

  it('replaces the card in place and appends the server message', () => {
    const state = chatReducer(withProposal(), { type: 'proposal_decided', card: proposal('confirmed') as never, message: booked });
    expect(state.messages[1]).toMatchObject({ cards: [{ status: 'confirmed', confirmation_code: 'ABC123' }] });
    expect(state.messages.at(-1)).toMatchObject({ id: '99', text: 'Booked.' });
  });

  it('appends nothing on a repeated click', () => {
    const state = chatReducer(withProposal(), { type: 'proposal_decided', card: proposal('confirmed') as never, message: null });
    expect(state.messages).toHaveLength(2);
  });
});

const serverMessage = (id: number, role: 'user' | 'assistant'): ServerMessage => ({ id, role, text: `m${id}`, status: 'ok', created_at: '', cards: [] });

describe('a reply the server is still working on', () => {
  it('keeps the user message and waits for the history when the stream breaks off', () => {
    const state = chatReducer(run(initialState), { type: 'reply_lost' });
    expect(state.run).toBeNull();
    expect(state.awaitingReply).toBe(true);
    expect(state.messages.map((m) => m.role)).toEqual(['user']);
    expect(retryText(state.messages)).toBeNull(); // no one-click resend
  });

  it('waits while the latest history ends with a user message, and stops once the reply is there', () => {
    const load = (messages: ServerMessage[]) => chatReducer(initialState, { type: 'history_loaded', messages, hasMore: false, earlier: false });
    expect(load([serverMessage(1, 'user')]).awaitingReply).toBe(true);
    expect(load([serverMessage(1, 'user'), serverMessage(2, 'assistant')]).awaitingReply).toBe(false);
  });
});

describe('streamChat', () => {
  afterEach(() => vi.unstubAllGlobals());
  const serve = (body: ReadableStream<Uint8Array>) => vi.stubGlobal('fetch', async () => new Response(body, { status: 200 }));
  const encode = (text: string) => new TextEncoder().encode(text);

  it('reports a stream that ends before RUN_FINISHED as a lost reply', async () => {
    serve(new ReadableStream({ start: (c) => (c.enqueue(encode('data: {"type":"RUN_STARTED"}\n\n')), c.close()) }));
    await expect(streamChat('hi', () => {})).rejects.toBeInstanceOf(ReplyLost);
  });

  it('turns a broken read or a garbled event into a lost reply, not the raw error', async () => {
    serve(new ReadableStream({ start: (c) => c.error(new TypeError('network error')) }));
    await expect(streamChat('hi', () => {})).rejects.toBeInstanceOf(ReplyLost);
    serve(new ReadableStream({ start: (c) => (c.enqueue(encode('data: {not json\n\n')), c.close()) }));
    await expect(streamChat('hi', () => {})).rejects.toThrow('The connection broke off before the reply arrived.');
  });
});
