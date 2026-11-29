from datetime import date

from pydantic_ai.messages import ToolCallPart

from app.assistant.agent import build_agent
from app.assistant.deps import Deps
from app.chat import run_turn
from app.services.catalog import Catalog
from app.services.providers.fallback import FallbackProvider
from tests.fakes import scripted

HOTEL_ARGS = {"city": "Berlin", "check_in": "2026-12-07", "check_out": "2026-12-09"}


def deps() -> Deps:
    return Deps(user_id="u1", catalog=Catalog(FallbackProvider()), today=date(2026, 11, 29))


async def test_run_turn_reports_the_tool_call_and_returns_the_reply():
    agent = build_agent(scripted(ToolCallPart("search_hotels", HOTEL_ARGS), "done").model)
    seen = []
    reply, history = await run_turn(agent, deps(), "hotels in Berlin", [], lambda name, args: seen.append((name, args)))
    assert seen == [("search_hotels", HOTEL_ARGS)]
    assert reply == "done"
    assert history


async def test_second_turn_is_sent_with_the_first_turns_history():
    script = scripted("first reply", "second reply")
    agent = build_agent(script.model)
    _, history = await run_turn(agent, deps(), "hotels in Berlin", [], lambda n, a: None)
    reply, _ = await run_turn(agent, deps(), "and in Rome?", history, lambda n, a: None)
    assert reply == "second reply"
    assert script.user_texts_seen[1] == ["hotels in Berlin", "and in Rome?"]


async def test_a_turn_without_history_does_not_see_other_turns():
    script = scripted("a", "b")
    agent = build_agent(script.model)
    await run_turn(agent, deps(), "secret plan", [], lambda n, a: None)
    await run_turn(agent, deps(), "hello", [], lambda n, a: None)
    assert script.user_texts_seen[1] == ["hello"]
