// All chat state, changed only by this reducer. History pages and live AG-UI events both end up here.
import type { AguiEvent, Card, ServerMessage, TripProposal } from './types';

export type Message =
  | { id: string; role: 'user'; text: string }
  | { id: string; role: 'assistant'; text: string; status: 'ok' | 'error' | 'rate_limited'; cards: Card[] };

/** The turn in flight: which tool runs now, and what the reply has gathered so far. */
export type Run = { tool: string | null; startedAt: number; cards: Card[]; text: string };

export type ChatState = {
  messages: Message[];
  hasMore: boolean;
  oldestId: number | null; // the `before` cursor for "Load earlier"
  historyStatus: 'loading' | 'ready' | 'failed';
  run: Run | null;
  // The server is still working on the last user message: the page was reloaded mid-turn, or the stream broke off.
  // The server saves the user message first and always saves a reply after it, so this clears once history has one.
  awaitingReply: boolean;
};

export type Action =
  | { type: 'history_loaded'; messages: ServerMessage[]; hasMore: boolean; earlier: boolean }
  | { type: 'history_failed' }
  | { type: 'sent'; text: string; now: number }
  | { type: 'event'; event: AguiEvent }
  | { type: 'failed'; message: string }
  | { type: 'reply_lost' }
  | { type: 'new_conversation' }
  | { type: 'proposal_decided'; card: TripProposal; message: ServerMessage | null };

export const initialState: ChatState = { messages: [], hasMore: false, oldestId: null, historyStatus: 'loading', run: null, awaitingReply: false };

let localId = 0;
const nextId = () => `local-${++localId}`;

const fromServer = (m: ServerMessage): Message =>
  m.role === 'user'
    ? { id: String(m.id), role: 'user', text: m.text }
    : { id: String(m.id), role: 'assistant', text: m.text, status: m.rate_limited ? 'rate_limited' : m.status, cards: m.cards };

export function chatReducer(state: ChatState, action: Action): ChatState {
  switch (action.type) {
    case 'history_loaded': {
      const page = action.messages.map(fromServer);
      return {
        ...state,
        messages: action.earlier ? [...page, ...state.messages] : page,
        hasMore: action.hasMore,
        oldestId: action.messages.length ? action.messages[0].id : state.oldestId,
        historyStatus: 'ready',
        awaitingReply: action.earlier ? state.awaitingReply : action.messages.at(-1)?.role === 'user',
      };
    }
    case 'history_failed':
      return { ...state, historyStatus: 'failed' };
    case 'sent':
      return {
        ...state,
        messages: [...state.messages, { id: nextId(), role: 'user', text: action.text }],
        run: { tool: null, startedAt: action.now, cards: [], text: '' },
      };
    case 'event':
      return state.run ? applyEvent(state, state.run, action.event) : state;
    case 'failed':
      return state.run ? finish(state, state.run, action.message, 'error') : state;
    case 'reply_lost':
      // Keep the user's message; the reply (and any cards) will come from the history.
      return { ...state, run: null, awaitingReply: true };
    case 'new_conversation':
      // The server shows nothing from before either, so a reload draws the same empty screen.
      return { ...initialState, historyStatus: 'ready' };
    case 'proposal_decided': {
      // The server's card replaces every copy of this proposal; its message (first decision only) goes last.
      const replace = (c: Card) => (c.kind === 'trip_proposal' && c.proposal_id === action.card.proposal_id ? action.card : c);
      const messages = state.messages.map((m) => (m.role === 'assistant' ? { ...m, cards: m.cards.map(replace) } : m));
      return { ...state, messages: action.message ? [...messages, fromServer(action.message)] : messages };
    }
  }
}

function applyEvent(state: ChatState, run: Run, event: AguiEvent): ChatState {
  if (event.type === 'TOOL_CALL_START' && 'toolCallName' in event) return { ...state, run: { ...run, tool: event.toolCallName } };
  if (event.type === 'CUSTOM' && 'name' in event && event.name === 'card') {
    return { ...state, run: { ...run, cards: [...run.cards, event.value as Card] } };
  }
  if (event.type === 'TEXT_MESSAGE_CONTENT' && 'delta' in event) return { ...state, run: { ...run, text: run.text + event.delta } };
  if (event.type === 'RUN_FINISHED') return finish(state, run, run.text, 'ok');
  if (event.type === 'RUN_ERROR' && 'message' in event) {
    return finish(state, run, event.message, event.code === 'rate_limited' ? 'rate_limited' : 'error');
  }
  return state;
}

function finish(state: ChatState, run: Run, text: string, status: 'ok' | 'error' | 'rate_limited'): ChatState {
  // A failed reply is saved with no cards (the server also cancels its proposals), so a reload shows none either.
  const reply: Message = { id: nextId(), role: 'assistant', text, status, cards: status === 'ok' ? run.cards : [] };
  return { ...state, messages: [...state.messages, reply], run: null };
}

/** The text to send again after a failed turn: the user message right before the last reply, if that reply failed (not if it was the rate limit: sending again at once would only repeat it). */
export function retryText(messages: Message[]): string | null {
  const last = messages.at(-1);
  if (last?.role !== 'assistant' || last.status !== 'error') return null;
  const user = messages.findLast((m) => m.role === 'user');
  return user?.role === 'user' ? user.text : null;
}

/**
 * What the pick cards of the reply at index i may do: `answer` is the user's next message (a Choose click sends
 * one pick's sentence, so it names the chosen pick), and only picks with nothing but user messages after them are
 * `live`. Derived from the messages alone, so a reload draws the same thing.
 */
export function pickState(messages: Message[], i: number): { answer: string | null; live: boolean } {
  const next = messages[i + 1];
  return { answer: next?.role === 'user' ? next.text : null, live: messages.slice(i + 1).every((m) => m.role === 'user') };
}
