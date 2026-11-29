"""Run one turn of one conversation: load its history, run the agent, save the result.

Every channel (terminal, web, Slack) calls this and nothing else. A channel's
only jobs are to decide the conversation key and to show the reply.

The agent has no memory of its own. What it "remembers" is exactly the history
this runner loads for the conversation key and hands to it.
"""

import asyncio
import logging
from collections import defaultdict
from collections.abc import Callable
from datetime import date

from pydantic_ai import Agent, AgentRunResultEvent, FunctionToolCallEvent

from app.assistant.deps import Deps
from app.services.catalog import Catalog
from app.storage.conversations import Conversations

log = logging.getLogger(__name__)

OnTool = Callable[[str, dict], None]

APOLOGY = "Something went wrong on my side and I could not finish that. Nothing was lost; please try again."


def _ignore_tool(name: str, args: dict) -> None:
    pass


class Runner:
    def __init__(
        self,
        agent: Agent[Deps, str],
        conversations: Conversations,
        catalog: Catalog,
        today: Callable[[], date] = date.today,
    ) -> None:
        self._agent = agent
        self._conversations = conversations
        self._catalog = catalog
        self._today = today
        # One lock per conversation: two messages in the same conversation are
        # answered one after the other, so the second sees the first's result.
        self._locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def run_turn(self, key: str, text: str, on_tool: OnTool = _ignore_tool) -> str:
        """Answer `text` in the conversation `key`. Returns the reply.

        `key` identifies both the conversation and the user, e.g. "slack:U123".
        It comes from the channel, never from the model.

        If anything fails, the user gets an apology and nothing is saved, so a
        failed turn leaves no half-finished messages in the history.
        """
        async with self._locks[key]:
            deps = Deps(user_id=key, catalog=self._catalog, today=self._today())
            history = self._conversations.context(key)
            try:
                reply, new_messages = "", []
                async with self._agent.run_stream_events(text, message_history=history, deps=deps) as events:
                    async for event in events:
                        if isinstance(event, FunctionToolCallEvent):
                            on_tool(event.part.tool_name, event.part.args_as_dict())
                        elif isinstance(event, AgentRunResultEvent):
                            reply = event.result.output
                            new_messages = event.result.new_messages()
            except Exception:  # noqa: BLE001 - a channel must always get an answer back
                log.exception("turn_failed conversation=%s", key)
                return APOLOGY
            self._conversations.append(key, new_messages)
            return reply

    def start_new_conversation(self, key: str) -> None:
        """The model forgets what was said so far. The transcript is kept."""
        self._conversations.start_new_context(key)
