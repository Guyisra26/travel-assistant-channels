from datetime import date

from pydantic_ai.messages import RetryPromptPart, ToolCallPart, ToolReturnPart

from app.assistant.agent import build_agent
from app.assistant.deps import Deps
from app.services.catalog import Catalog
from app.services.providers.fallback import FallbackProvider
from tests.fakes import scripted

TODAY = date(2026, 11, 29)


def deps() -> Deps:
    return Deps(user_id="u1", catalog=Catalog(FallbackProvider()), today=TODAY)


def tool_returns(result) -> list[ToolReturnPart]:
    """Tool results that succeeded."""
    return [p for m in result.all_messages() for p in m.parts
            if isinstance(p, ToolReturnPart) and p.outcome != "retried"]


def retry_prompts(result) -> list[str]:
    """Messages a tool sent back to the model because its input was rejected.

    In this library version a rejected call comes back as a tool return whose
    outcome is "retried" (older versions used a separate RetryPromptPart).
    """
    return [str(p.content) for m in result.all_messages() for p in m.parts
            if isinstance(p, RetryPromptPart) or (isinstance(p, ToolReturnPart) and p.outcome == "retried")]


HOTELS_BERLIN = ToolCallPart("search_hotels", {"city": "Berlin", "check_in": "2026-12-07", "check_out": "2026-12-09"})


async def test_agent_exposes_exactly_two_tools():
    script = scripted("hello")
    await build_agent(script.model).run("hi", deps=deps())
    assert script.tool_names_seen == {"search_flights", "search_hotels"}


async def test_model_is_told_todays_date():
    script = scripted("hello")
    await build_agent(script.model).run("hi", deps=deps())
    assert "2026-11-29" in script.instructions_seen[0]


async def test_model_calls_search_hotels_and_gets_three_fallback_picks():
    script = scripted(HOTELS_BERLIN, "done")
    result = await build_agent(script.model).run("hotels in Berlin", deps=deps())
    returned = tool_returns(result)[0].content
    assert len(returned) == 3
    assert all(p["offer"]["source"] == "fallback" for p in returned)
    assert [p["label"] for p in returned] == ["best_overall", "most_convenient", "cheapest"]
    assert result.output == "done"


async def test_model_calls_search_flights_and_gets_picks():
    call = ToolCallPart("search_flights", {"origin": "Tel Aviv", "destination": "Berlin", "day": "2026-12-07"})
    result = await build_agent(scripted(call, "done").model).run("flights", deps=deps())
    returned = tool_returns(result)[0].content
    assert len(returned) == 3 and returned[0]["offer"]["destination"] == "BER"


async def test_unknown_city_is_sent_back_to_the_model_not_raised():
    call = ToolCallPart("search_hotels", {"city": "Atlantis", "check_in": "2026-12-07", "check_out": "2026-12-09"})
    result = await build_agent(scripted(call, "Which city did you mean?").model).run("hotels in Atlantis", deps=deps())
    assert 'Unknown location: "Atlantis"' in retry_prompts(result)[0]
    assert result.output == "Which city did you mean?"


async def test_past_date_is_rejected():
    call = ToolCallPart("search_flights", {"origin": "TLV", "destination": "BER", "day": "2026-11-01"})
    result = await build_agent(scripted(call, "When?").model).run("flights", deps=deps())
    assert "is in the past" in retry_prompts(result)[0]


async def test_same_origin_and_destination_is_rejected():
    call = ToolCallPart("search_flights", {"origin": "Berlin", "destination": "BER", "day": "2026-12-07"})
    result = await build_agent(scripted(call, "Where to?").model).run("flights", deps=deps())
    assert "Origin and destination are the same" in retry_prompts(result)[0]


async def test_checkout_before_checkin_is_rejected():
    call = ToolCallPart("search_hotels", {"city": "Berlin", "check_in": "2026-12-09", "check_out": "2026-12-07"})
    result = await build_agent(scripted(call, "Which dates?").model).run("hotels", deps=deps())
    assert "check_out must be after check_in" in retry_prompts(result)[0]
