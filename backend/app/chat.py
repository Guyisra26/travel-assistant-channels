"""Talk to the agent in a terminal:  uv run python -m app.chat

The simplest possible "channel". It shows the whole loop with nothing around it:
you type, the agent may call tools, the agent replies. The conversation history
lives in a plain list for as long as the program runs.
"""

import asyncio
import os
import sys
from collections.abc import Callable
from datetime import date

from dotenv import load_dotenv
from pydantic_ai import Agent, AgentRunResultEvent, FunctionToolCallEvent
from pydantic_ai.messages import ModelMessage

from app.assistant.agent import build_agent
from app.assistant.deps import Deps
from app.services.catalog import Catalog
from app.services.providers.fallback import FallbackProvider

OnTool = Callable[[str, dict], None]


async def run_turn(
    agent: Agent[Deps, str],
    deps: Deps,
    text: str,
    history: list[ModelMessage],
    on_tool: OnTool,
) -> tuple[str, list[ModelMessage]]:
    """Run one turn. Returns the reply and the full history including this turn.

    `history` is everything said before this turn. The agent has no memory of
    its own: what it "remembers" is exactly what is passed here.
    """
    reply = ""
    new_history = history
    async with agent.run_stream_events(text, message_history=history, deps=deps) as events:
        async for event in events:
            if isinstance(event, FunctionToolCallEvent):
                on_tool(event.part.tool_name, event.part.args_as_dict())
            elif isinstance(event, AgentRunResultEvent):
                reply = event.result.output
                new_history = event.result.all_messages()
    return reply, new_history


APOLOGY = "Something went wrong on my side and I could not finish that. Nothing was lost; please try again."


async def answer(
    agent: Agent[Deps, str],
    deps: Deps,
    text: str,
    history: list[ModelMessage],
    on_tool: OnTool,
) -> tuple[str, list[ModelMessage]]:
    """run_turn, but a failure becomes a sentence instead of ending the conversation.

    On failure the history is returned unchanged, so the failed turn leaves no
    half-finished messages behind. (Naming each kind of failure comes in the
    reliability milestone; this is the floor.)
    """
    try:
        return await run_turn(agent, deps, text, history, on_tool)
    except Exception as error:  # noqa: BLE001 - the terminal must survive any failure
        print(f"      [error] {type(error).__name__}: {error}", file=sys.stderr)
        return APOLOGY, history


def _print_tool(name: str, args: dict) -> None:
    rendered = ", ".join(f"{key}={value!r}" for key, value in args.items())
    print(f"      [tool] {name}({rendered})")


async def main() -> int:
    load_dotenv()
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("ANTHROPIC_API_KEY is not set. Copy .env.example to backend/.env and put your key there.")
        return 1

    agent = build_agent()
    deps = Deps(user_id="terminal", catalog=Catalog(FallbackProvider()), today=date.today())
    history: list[ModelMessage] = []
    print('Travel assistant. Type "exit" to quit.')
    while True:
        try:
            text = input("You:  ").strip()
        except EOFError:
            break
        if text.lower() in {"exit", "quit"}:
            break
        if not text:
            continue
        reply, history = await answer(agent, deps, text, history, _print_tool)
        print(f"Ava:  {reply}\n")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
