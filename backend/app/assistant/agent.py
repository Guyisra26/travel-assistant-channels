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


def build_agent(model: Model | str | None = None) -> Agent[Deps, str]:
    """Create the agent. Pass a model to override the configured one (tests pass a fake)."""
    agent = Agent(
        model or load_settings().model_id,
        deps_type=Deps,
        instructions=_INSTRUCTIONS,
        tools=[tools.search_flights, tools.search_hotels, tools.propose_trip],
        # How many times in a row a tool may reject the model's input before the turn fails.
        retries=3,
    )

    @agent.instructions
    def todays_date(ctx: RunContext[Deps]) -> str:
        # The model does not know what day it is. Without this, "next Monday" is a guess.
        return f"Today's date is {ctx.deps.today.isoformat()} ({ctx.deps.today:%A})."

    @agent.instructions
    def current_state(ctx: RunContext[Deps]) -> str:
        # Read from the database on every request: what is booked is decided by confirm, not by the conversation.
        state = ctx.deps.booking.state_for(ctx.deps.user_id)
        return f"Current state (from the system, always trust this over the conversation):\n{state}" if state else ""

    return agent
