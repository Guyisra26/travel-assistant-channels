import { createSseParser } from './sse';
import type { AguiEvent, HistoryPage } from './types';

// Paths are relative: Vite proxies /api in dev, FastAPI serves both in production.
// The identity cookie travels by itself (same origin); the client never sends a user id.

export async function fetchHistory(before: number | null, signal?: AbortSignal): Promise<HistoryPage> {
  const query = before === null ? 'limit=30' : `limit=30&before=${before}`;
  const response = await fetch(`/api/history?${query}`, { signal });
  if (!response.ok) throw new Error(`history ${response.status}`);
  return response.json();
}

export async function startNewConversation(): Promise<void> {
  const response = await fetch('/api/conversation/new', { method: 'POST' });
  if (!response.ok) throw new Error(`new conversation ${response.status}`);
}

/**
 * Sends one user message and calls onEvent for each AG-UI event of the reply.
 * Resolves after RUN_FINISHED or RUN_ERROR; throws if the run cannot start or the stream breaks off.
 */
const UNREACHABLE = 'The assistant could not be reached. Check your connection and try again.';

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
  for (let read = await reader.read(); !read.done; read = await reader.read()) feed(read.value);
  if (!finished) throw new Error('The connection closed before the reply arrived. Try again.');
}
