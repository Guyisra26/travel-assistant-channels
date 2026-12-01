import { createSseParser } from './sse';
import type { AguiEvent, HistoryPage, ProposalReply } from './types';

// Paths are relative: Vite proxies /api in dev, FastAPI serves both in production.
// The identity cookie travels by itself (same origin); the client never sends a user id.

export async function fetchHistory(before: number | null, signal?: AbortSignal): Promise<HistoryPage> {
  // The page size is the server's (30).
  const response = await fetch(before === null ? '/api/history' : `/api/history?before=${before}`, { signal });
  if (!response.ok) throw new Error(`history ${response.status}`);
  return response.json();
}

export async function startNewConversation(): Promise<void> {
  const response = await fetch('/api/conversation/new', { method: 'POST' });
  if (!response.ok) throw new Error(`new conversation ${response.status}`);
}

const UNREACHABLE = 'The assistant could not be reached. Check your connection and try again.';

/**
 * The stream broke off after the server accepted the message. The server finishes and saves the turn
 * anyway, so the reply is to be read from the history, not asked for again (that would run the turn twice).
 */
export class ReplyLost extends Error {
  constructor() {
    super('The connection broke off before the reply arrived.');
  }
}

/**
 * Sends one user message and calls onEvent for each AG-UI event of the reply.
 * Resolves after RUN_FINISHED or RUN_ERROR. Throws Error if the message did not reach the server,
 * and ReplyLost if it did but the stream broke off.
 */
export async function streamChat(text: string, onEvent: (event: AguiEvent) => void): Promise<void> {
  const response = await fetch('/api/chat', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
    body: JSON.stringify({
      threadId: 'web',
      runId: crypto.randomUUID(),
      state: {},
      // The server reads only the last message; the conversation so far lives on the server.
      messages: [{ id: crypto.randomUUID(), role: 'user', content: text }],
      tools: [],
      context: [],
      forwardedProps: {},
    }),
  }).catch(() => {
    throw new Error(UNREACHABLE);
  });
  if (!response.ok || !response.body) {
    // A 400 carries the reason in `detail` (message too long, empty); anything else means the server is not there.
    const body = await response.json().catch(() => null);
    throw new Error(typeof body?.detail === 'string' ? body.detail : UNREACHABLE);
  }

  let finished = false;
  const feed = createSseParser((event) => {
    if (event.type === 'RUN_FINISHED' || event.type === 'RUN_ERROR') finished = true;
    onEvent(event);
  });
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  try {
    for (let read = await reader.read(); !read.done; read = await reader.read()) feed(read.value);
  } catch {
    throw new ReplyLost(); // a network drop or a garbled event: never show the raw browser error
  } finally {
    reader.cancel().catch(() => {});
  }
  if (!finished) throw new ReplyLost();
}

/**
 * Confirm or cancel a proposal. The click goes straight to the server, never through the model.
 * A 409 (already cancelled, expired...) still carries the current card, plus a sentence saying why.
 */
export async function decideProposal(proposalId: string, action: 'confirm' | 'cancel'): Promise<ProposalReply> {
  const response = await fetch(`/api/proposals/${encodeURIComponent(proposalId)}/${action}`, { method: 'POST' }).catch(() => {
    throw new Error(UNREACHABLE);
  });
  const body = await response.json().catch(() => null);
  if (response.ok) return { card: body.card, message: body.message, detail: null };
  if (response.status === 409 && body?.card) return { card: body.card, message: null, detail: body.detail };
  throw new Error(typeof body?.detail === 'string' ? body.detail : UNREACHABLE);
}
