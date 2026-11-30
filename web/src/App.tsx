import { useEffect, useLayoutEffect, useReducer, useRef, useState } from 'react';
import Markdown from 'react-markdown';
import { decideProposal, fetchHistory, ReplyLost, startNewConversation, streamChat } from './api';
import { CardView, type Decide } from './cards';
import { chatReducer, initialState, pickState, retryText, TOO_FAST, type Message, type Run } from './chat';

const TOOL_LINES: Record<string, string> = {
  search_flights: 'Searching flights',
  search_hotels: 'Searching hotels',
  propose_trip: 'Preparing the trip proposal',
  propose_flight_change: 'Preparing the flight change',
  propose_trip_cancellation: 'Preparing the cancellation',
  get_my_trips: 'Looking up your trips',
  get_my_expenses: 'Looking up your expenses',
};

// A turn usually ends within this many seconds; past it the progress line says so (the server gives up at 90).
const SLOW_AFTER_S = 20;

// How long to wait before each look at the history for a reply still being worked on (about a minute in all).
const RECHECK_MS = [1000, 2000, 3000, 5000, 8000, 13000, 20000];

const EXAMPLES = ['Flights from Tel Aviv to Berlin on 8 December', 'Hotels in central Berlin from 8 to 11 December'];

export default function App() {
  const [state, dispatch] = useReducer(chatReducer, initialState);
  const [notice, setNotice] = useState<string | null>(null);
  const [loadingEarlier, setLoadingEarlier] = useState(false);
  const scroller = useRef<HTMLDivElement>(null);
  const heightBeforePrepend = useRef<number | null>(null);
  const [checks, setChecks] = useState(0);
  const checking = state.awaitingReply && checks < RECHECK_MS.length;
  // Nothing new may start while the history can still replace the messages, or while a reply is on its way.
  const busy = state.run !== null || state.historyStatus === 'loading' || checking;

  const loadLatest = (signal?: AbortSignal) =>
    fetchHistory(null, signal)
      .then((page) => dispatch({ type: 'history_loaded', messages: page.messages, hasMore: page.has_more, earlier: false }))
      .catch((error) => {
        if (error.name !== 'AbortError') dispatch({ type: 'history_failed' });
      });

  useEffect(() => {
    const controller = new AbortController();
    loadLatest(controller.signal);
    return () => controller.abort();
  }, []);

  // A reply still being worked on lands in the history; look there a few times, slower each time.
  useEffect(() => {
    if (!checking) return;
    const timer = setTimeout(() => loadLatest().finally(() => setChecks((n) => n + 1)), RECHECK_MS[checks]);
    return () => clearTimeout(timer);
  }, [checking, checks]);

  // Earlier messages keep the view where it was; anything new scrolls to the bottom.
  useLayoutEffect(() => {
    const el = scroller.current;
    if (!el) return;
    if (heightBeforePrepend.current !== null) {
      el.scrollTop += el.scrollHeight - heightBeforePrepend.current;
      heightBeforePrepend.current = null;
    } else {
      el.scrollTop = el.scrollHeight;
    }
  }, [state.messages, state.run]);

  async function send(text: string) {
    if (busy || !text.trim()) return;
    setNotice(null);
    dispatch({ type: 'sent', text: text.trim(), now: Date.now() });
    try {
      await streamChat(text.trim(), (event) => dispatch({ type: 'event', event }));
    } catch (error) {
      if (error instanceof ReplyLost) {
        setChecks(0);
        dispatch({ type: 'reply_lost' });
      } else {
        dispatch({ type: 'failed', message: error instanceof Error ? error.message : 'The reply did not arrive.' });
      }
    }
  }

  const decide: Decide = async (proposalId, action) => {
    try {
      const reply = await decideProposal(proposalId, action);
      dispatch({ type: 'proposal_decided', card: reply.card, message: reply.message });
      return reply.detail;
    } catch (error) {
      return error instanceof Error ? error.message : 'The request did not go through. Try again.';
    }
  };

  async function loadEarlier() {
    setLoadingEarlier(true);
    try {
      const page = await fetchHistory(state.oldestId);
      heightBeforePrepend.current = scroller.current?.scrollHeight ?? null;
      dispatch({ type: 'history_loaded', messages: page.messages, hasMore: page.has_more, earlier: true });
    } catch {
      setNotice('Earlier messages could not be loaded. Try again.');
    } finally {
      setLoadingEarlier(false);
    }
  }

  async function newConversation() {
    try {
      await startNewConversation();
      setNotice(null);
      dispatch({ type: 'new_conversation' });
    } catch {
      setNotice('A new conversation could not be started. Try again.');
    }
  }

  const retry = retryText(state.messages);
  const empty = state.historyStatus === 'ready' && state.messages.length === 0 && !busy;

  return (
    <div className="mx-auto flex h-dvh max-w-[45rem] flex-col">
      <header className="flex items-center justify-between gap-4 border-b border-rule px-4 py-3">
        <h1 className="text-lg font-semibold">Travel assistant</h1>
        <button
          type="button"
          onClick={newConversation}
          disabled={busy}
          className="min-h-11 rounded-md border border-rule bg-white px-3 text-sm font-semibold hover:border-muted disabled:opacity-40"
        >
          New conversation
        </button>
      </header>

      <div ref={scroller} className="relative flex-1 overflow-y-auto px-4 py-6">
        {state.hasMore ? (
          <div className="mb-6 text-center">
            <button type="button" onClick={loadEarlier} disabled={loadingEarlier} className="text-sm font-semibold text-route underline-offset-4 hover:underline disabled:opacity-40">
              {loadingEarlier ? 'Loading earlier messages' : 'Load earlier messages'}
            </button>
          </div>
        ) : null}

        {state.historyStatus === 'failed' ? (
          <p className="mb-6 text-sm text-muted">
            Earlier messages could not be loaded.{' '}
            <button type="button" disabled={busy} className="font-semibold text-route underline disabled:opacity-40" onClick={() => loadLatest()}>
              Try again
            </button>
          </p>
        ) : null}

        {state.historyStatus === 'loading' && state.messages.length === 0 ? <HistoryLoading /> : null}
        {empty ? <EmptyState onPick={send} /> : null}

        <ol className="space-y-6" role="log" aria-label="Conversation">
          {state.messages.map((m, i) => (
            <MessageView
              key={m.id}
              message={m}
              {...pickState(state.messages, i)}
              busy={busy}
              onChoose={send}
              onDecide={decide}
              onRetry={i === state.messages.length - 1 && retry ? () => send(retry) : null}
            />
          ))}
          {state.run ? <RunView run={state.run} /> : null}
          {state.awaitingReply && !state.run ? <AwaitingView checking={checking} onCheck={() => setChecks(0)} /> : null}
        </ol>
      </div>

      <footer className="border-t border-rule px-4 py-3">
        {notice ? <p className="mb-2 text-xs text-danger" role="alert">{notice}</p> : null}
        <Composer busy={busy} onSend={send} />
      </footer>
    </div>
  );
}

function EmptyState({ onPick }: { onPick: (text: string) => void }) {
  return (
    <section className="mb-8">
      <h2 className="text-xl font-semibold">Where are you travelling?</h2>
      <p className="mt-2 text-muted">Ask for flights or hotels. Nothing is booked until you confirm it.</p>
      <div className="mt-5 flex flex-col items-start gap-2">
        {EXAMPLES.map((text) => (
          <button key={text} type="button" onClick={() => onPick(text)} className="min-h-11 rounded-md border border-rule bg-white px-3 text-left hover:border-route">
            {text}
          </button>
        ))}
      </div>
    </section>
  );
}

type MessageProps = { message: Message; answer?: string | null; live?: boolean; busy: boolean; onChoose: (text: string) => void; onDecide: Decide; onRetry: (() => void) | null };

export function MessageView({ message: m, answer = null, live = false, busy, onChoose, onDecide, onRetry }: MessageProps) {
  if (m.role === 'divider') {
    return (
      <li className="flex items-center gap-3 text-xs text-muted">
        <span className="h-px flex-1 bg-rule" />
        New conversation. The assistant starts fresh from here.
        <span className="h-px flex-1 bg-rule" />
      </li>
    );
  }
  if (m.role === 'user') {
    return (
      <li className="ml-auto w-fit max-w-[85%] whitespace-pre-wrap rounded-lg bg-route-tint px-3 py-2">
        <span className="sr-only">You: </span>
        {m.text}
      </li>
    );
  }
  if (m.status === 'error') {
    const wait = m.text === TOO_FAST; // not a failure: the user only has to wait
    return (
      <li className={`border-l-2 pl-3 ${wait ? 'border-caution' : 'border-danger'}`}>
        <p className={wait ? 'text-caution' : 'text-danger'}>{m.text}</p>
        {onRetry ? (
          <button type="button" onClick={onRetry} disabled={busy} className="mt-2 min-h-11 rounded-md border border-rule bg-white px-3 text-sm font-semibold hover:border-muted disabled:opacity-40">
            Try again
          </button>
        ) : null}
      </li>
    );
  }
  return (
    <li className="space-y-3">
      <div className="reply">
        <Markdown>{m.text}</Markdown>
      </div>
      {m.cards.map((card, i) => (
        <CardView key={i} card={card} answer={answer} live={live} onChoose={onChoose} onDecide={onDecide} disabled={busy} />
      ))}
    </li>
  );
}

/** The turn in flight: one line naming the current step, then any cards that already arrived. */
export function RunView({ run }: { run: Run }) {
  const seconds = useElapsedSeconds(run.startedAt);
  return (
    <li className="space-y-3">
      <p role="status" className="flex items-center gap-2 text-muted">
        <span className="spinner" aria-hidden="true" />
        {run.tool ? (TOOL_LINES[run.tool] ?? 'Working') : 'Thinking'}
        <span className="tabular-nums text-xs" aria-hidden="true">
          {seconds} s
        </span>
      </p>
      {seconds >= SLOW_AFTER_S ? <p className="text-xs text-muted">This is taking longer than usual. The reply will still come here.</p> : null}
      {run.cards.map((card, i) => (
        <CardView key={i} card={card} live={false} onChoose={() => {}} onDecide={async () => null} disabled />
      ))}
    </li>
  );
}

/** Shown until the first history page arrives, so an empty page does not read as an empty conversation. */
export function HistoryLoading() {
  return (
    <p role="status" className="flex items-center gap-2 text-muted">
      <span className="spinner" aria-hidden="true" />
      Loading the conversation
    </p>
  );
}

/** The reply is being worked on by the server, but not through this page's stream. Never a resend. */
export function AwaitingView({ checking, onCheck }: { checking: boolean; onCheck: () => void }) {
  return checking ? (
    <li role="status" className="flex items-center gap-2 text-muted">
      <span className="spinner" aria-hidden="true" />
      The reply is still on its way.
    </li>
  ) : (
    <li className="text-muted">
      The reply has not arrived yet. It may still come.{' '}
      <button type="button" onClick={onCheck} className="font-semibold text-route underline">
        Check again
      </button>
    </li>
  );
}

function useElapsedSeconds(since: number) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  return Math.max(0, Math.floor((now - since) / 1000));
}

function Composer({ busy, onSend }: { busy: boolean; onSend: (text: string) => void }) {
  const [draft, setDraft] = useState('');
  const submit = () => {
    if (busy || !draft.trim()) return;
    onSend(draft);
    setDraft('');
  };
  return (
    <form
      className="flex items-end gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        submit();
      }}
    >
      <label htmlFor="composer" className="sr-only">
        Message
      </label>
      <textarea
        id="composer"
        rows={1}
        maxLength={4000}
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={(e) => {
          if (e.key !== 'Enter' || e.shiftKey) return;
          e.preventDefault();
          // Enter also confirms an IME candidate (Japanese, Chinese...); that Enter must not send.
          if (e.nativeEvent.isComposing || e.keyCode === 229) return;
          submit();
        }}
        placeholder="Ask about flights or hotels"
        className="composer w-full flex-1 resize-none rounded-md border border-rule bg-white px-3 py-2.5 placeholder:text-muted/70"
      />
      <button type="submit" disabled={busy || !draft.trim()} className="min-h-11 rounded-md bg-route px-4 font-semibold text-white hover:bg-route-dark disabled:opacity-40">
        Send
      </button>
    </form>
  );
}
