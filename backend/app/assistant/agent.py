"""The agent: a model, its instructions, and the tools it may call.

This is the heart of the project. Everything else (terminal, web, Slack) is a
way to reach this object.
"""

from pathlib import Path

from pydantic_ai import Agent, RunContext
from pydantic_ai.models import Model

from app.assistant import tools
from app.assistant.deps import Deps
from app.config import load_settings

_INSTRUCTIONS = (Path(__file__).parent / "prompts" / "instructions.md").read_text(encoding="utf-8")

# Web and Slack show each search result, proposal, trip list and expense list as a card under the reply; the terminal shows only text.
_CARDS = (
    "Channel note: search results, proposals, trips and expenses are shown to the user as cards right after your "
    "message, built from the tool result. So after a tool that returned picks, a proposal, trips or expenses, write "
    "one or two short sentences: what you found or proposed and what the user should do next. Do not list the items "
    "or repeat prices, times, names or totals from the cards, and never show a proposal id or its expiry time (the card shows it in the user's own time zone). To book, change or "
    "cancel a trip, the user clicks the Confirm button on the card."
)
_TERMINAL = (
    "Channel note: this is a terminal; there are no cards, so the user sees only your text. List every pick with its "
    "label and reason exactly as given, and its key numbers (price, times, stops; or price a night, rating, distance). "
    "To book, change or cancel a trip, the user types `confirm` (or `cancel` to drop the proposal)."
)
# The model's own history still shows a proposal as pending after the user confirmed it by button; without this it warns about a "second" booking.
_DECIDED = (
    "A proposal from earlier in the conversation that is not listed as pending here is closed: the user already "
    "confirmed it (then its trip is listed above), cancelled it, or it expired. Do not mention it again."
)
_CHANNEL_NOTES = {"web": _CARDS, "slack": _CARDS, "terminal": _TERMINAL}


def build_agent(model: Model | str | None = None) -> Agent[Deps, str]:
    """Create the agent. Pass a model to override the configured one (tests pass a fake)."""
    agent = Agent(
        model or load_settings().model_id,
        deps_type=Deps,
        instructions=_INSTRUCTIONS,
        tools=[
            tools.search_flights, tools.search_hotels, tools.propose_trip, tools.propose_flight_change,
            tools.propose_trip_cancellation, tools.get_my_trips, tools.get_my_expenses,
        ],
        # How many times in a row a tool may reject the model's input before the turn fails.
        retries=3,
    )

    @agent.instructions
    def todays_date(ctx: RunContext[Deps]) -> str:
        # The model does not know what day it is. Without this, "next Monday" is a guess.
        return f"Today's date is {ctx.deps.today.isoformat()} ({ctx.deps.today:%A})."

    @agent.instructions
    def channel_note(ctx: RunContext[Deps]) -> str:
        return _CHANNEL_NOTES[ctx.deps.channel]

    @agent.instructions
    def current_state(ctx: RunContext[Deps]) -> str:
        # Read from the database on every request: what is booked is decided by confirm, not by the conversation.
        state = ctx.deps.booking.state_for(ctx.deps.user_id)
        return f"Current state (from the system, always trust this over the conversation):\n{state}\n{_DECIDED}" if state else ""

    return agent
