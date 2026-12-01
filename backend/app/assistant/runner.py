"""Run one turn of one conversation: save the user's message for display, load the
model's context, run the agent, save the result.

Every channel (terminal, web, Slack) calls this and nothing else. A channel's
only jobs are to decide the conversation key and to show the reply.

While a turn runs, the runner reports what happens as it happens: each tool
call, and each card built from a tool's result. A card's data comes from the
tool's result, never from the model's text, and the same cards are saved with
the reply, so a card looks the same live and later from history.

The agent has no memory of its own. What it "remembers" is exactly the context
this runner loads for the conversation key and hands to it. What the user sees
is stored separately, so a failed turn can stay on screen without the model
ever being shown it.
"""

import asyncio
import logging
import time
from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date

from pydantic_ai import Agent, AgentRunResultEvent, FunctionToolCallEvent, FunctionToolResultEvent

from app.assistant.cards import card_for
from app.assistant.deps import Deps
from app.services.booking import Booking
from app.services.catalog import Catalog
from app.storage.conversations import Conversations

log = logging.getLogger(__name__)

APOLOGY = "Something went wrong on my side and I could not finish that. Nothing was lost; please try again."
TOO_FAST = "You are sending messages too fast. Please wait a minute and try again."
RATE_LIMIT, RATE_WINDOW = 20, 300  # at most 20 turns per conversation in any 300 seconds


@dataclass(frozen=True)
class ToolCalled:
    """The model called a tool. `id` is the model's own id for this call."""

    id: str
    name: str
    args: dict


@dataclass(frozen=True)
class CardReady:
    """A tool returned a result that is shown as a card. `tool_call_id` is the id of the call it answers."""

    tool_call_id: str
    card: dict


OnEvent = Callable[[ToolCalled | CardReady], None]


@dataclass(frozen=True)
class Reply:
    """What a turn produced. `ok` is False when `text` is the apology, so a channel
    can show a failure as a failure instead of as an ordinary answer. `cards` are
    the turn's cards in the order they were made; the apology has none."""

    text: str
    ok: bool
    cards: list[dict] = field(default_factory=list)


def _ignore(event: ToolCalled | CardReady) -> None:
    pass


class Runner:
    def __init__(
        self,
        agent: Agent[Deps, str],
        conversations: Conversations,
        catalog: Catalog,
        booking: Booking,
        today: Callable[[], date] = date.today,
        turn_timeout: float = 90,  # seconds; a model that hangs longer gets the apology instead of holding the conversation
        now: Callable[[], float] = time.monotonic,  # seconds, for the rate limit
    ) -> None:
        self._agent = agent
        self._conversations = conversations
        self._catalog = catalog
        self._booking = booking
        self._today = today
        self._turn_timeout = turn_timeout
        self._now = now
        # When each conversation's last RATE_LIMIT turns started, oldest first.
        # shortcut: per-process and per key only; a real deployment would limit per IP at the proxy.
        self._recent: defaultdict[str, deque[float]] = defaultdict(lambda: deque(maxlen=RATE_LIMIT))
        # One lock per conversation: two messages in the same conversation are
        # answered one after the other, so the second sees the first's result.
        self._locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def run_turn(self, key: str, text: str, on_event: OnEvent = _ignore) -> Reply:
        """Answer `text` in the conversation `key`. Returns the reply.

        `key` identifies the conversation and the user, and its prefix names
        the channel, e.g. "slack:T1:U123". It comes from the channel, never from the model.

        The user's message is always saved for display. If anything fails, the
        user gets an apology, which is saved for display with status "error",
        and nothing enters the model's context, so a failed turn leaves no
        half-finished messages for the model to see. Any proposal the failed
        turn made is cancelled, as the user has no card to confirm it with.
        Past RATE_LIMIT turns in RATE_WINDOW seconds the model is not called:
        the user gets TOO_FAST, saved the same way.

        `on_event` is told of each tool call and each card while the turn runs.
        """
        async with self._locks[key]:
            self._conversations.add_message(key, "user", text)
            recent, now = self._recent[key], self._now()
            if len(recent) == RATE_LIMIT and now - recent[0] < RATE_WINDOW:  # the window already holds RATE_LIMIT turns
                self._conversations.add_message(key, "assistant", TOO_FAST, status="error")
                return Reply(TOO_FAST, ok=False)
            recent.append(now)  # the deque drops the oldest
            deps = Deps(
                user_id=key, channel=key.split(":", 1)[0], catalog=self._catalog, booking=self._booking, today=self._today()
            )
            history = self._conversations.context(key)
            reply, new_messages, cards = "", [], []
            try:
                # Past the limit the run is cancelled and raises TimeoutError, which takes the apology path below.
                async with asyncio.timeout(self._turn_timeout), self._agent.run_stream_events(
                    text, message_history=history, deps=deps
                ) as events:
                    async for event in events:
                        if isinstance(event, FunctionToolCallEvent):
                            part = event.part
                            log.info("tool_call conversation=%s tool=%s args=%s", key, part.tool_name, part.args_as_dict())
                            on_event(ToolCalled(id=part.tool_call_id, name=part.tool_name, args=part.args_as_dict()))
                        elif isinstance(event, FunctionToolResultEvent) and event.part.outcome != "success":
                            # Why the tool said no: the one line that explains a turn that went a strange way.
                            log.info("tool_refused conversation=%s tool=%s said=%s", key, event.part.tool_name, event.part.content)
                        elif isinstance(event, FunctionToolResultEvent):
                            # Only a result the tool returned: a rejected ("retried") or failed call has no card.
                            card = card_for(event.part.tool_name, event.part.content)
                            if card is not None:
                                cards.append(card)
                                on_event(CardReady(tool_call_id=event.part.tool_call_id, card=card))
                        elif isinstance(event, AgentRunResultEvent):
                            reply = event.result.output
                            new_messages = event.result.new_messages()
            except Exception:  # a channel must always get an answer back
                log.exception("turn_failed conversation=%s", key)
                self._cancel_proposals(key, cards)
                self._conversations.add_message(key, "assistant", APOLOGY, status="error")
                return Reply(APOLOGY, ok=False)
            self._conversations.save_turn(key, new_messages, reply, cards)
            return Reply(reply, ok=True, cards=cards)

    def _cancel_proposals(self, key: str, cards: list[dict]) -> None:
        """Cancel the proposals a failed turn made: its reply has no cards, so the user could never confirm them."""
        for card in cards:
            if card["kind"] == "trip_proposal":
                try:
                    self._booking.cancel(key, card["proposal_id"])
                except Exception:  # the user must still get the apology
                    log.exception("cancel_failed conversation=%s proposal=%s", key, card["proposal_id"])

    def start_new_conversation(self, key: str) -> None:
        """Start afresh: the model forgets what was said so far, and the user is shown only what comes next."""
        self._conversations.start_new_context(key)
