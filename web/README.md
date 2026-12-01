# Web chat

React + TypeScript + Vite + Tailwind. No component library; one reducer holds the chat state.

```
npm install
npm run dev     # http://localhost:5180, proxies /api to http://localhost:8000 (API_TARGET overrides)
npm test        # reducer, stream parser and formatting
npm run build   # static files in dist/, served by FastAPI under the same origin
```

| File | What it does |
|---|---|
| `src/api.ts` | The three calls: history page, new conversation, chat as an AG-UI event stream |
| `src/sse.ts` | Splits the event stream into events, also when a chunk ends mid-event |
| `src/chat.ts` | The reducer: history pages and live events become messages |
| `src/App.tsx` | The chat screen: history, progress line per tool, error with "Try again", composer |
| `src/cards.tsx` | Flight and hotel pick cards. Every value comes from the card, never from the reply text |
| `src/picks.tsx`, `src/proposal.tsx`, `src/lists.tsx`, `src/card-parts.tsx` | What `cards.tsx` draws: the pick cards, the proposal card, trips and expenses, and the parts they share |

Rules the UI keeps: a card's data comes from the tool result; "Choose" sends a chat message and executes nothing;
a fallback offer has a dashed edge and a "Sample data" tag; money arrives in integer cents; flight times are read
from the string as the airport's wall clock.
