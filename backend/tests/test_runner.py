import asyncio
from datetime import date

from pydantic_ai.messages import ToolCallPart
from pydantic_ai.models.function import FunctionModel

from app.assistant.agent import build_agent
from app.assistant.runner import APOLOGY, Runner
from app.services.catalog import Catalog
from app.services.providers.fallback import FallbackProvider
from app.storage.conversations import Conversations
from app.storage.db import connect
from tests.fakes import scripted

HOTEL_ARGS = {"city": "Berlin", "check_in": "2026-12-07", "check_out": "2026-12-09"}


def make_runner(tmp_path, model) -> Runner:
    return Runner(
        agent=build_agent(model),
        conversations=Conversations(connect(tmp_path / "t.db")),
        catalog=Catalog(FallbackProvider()),
        today=lambda: date(2026, 11, 29),
    )


async def test_turn_reports_the_tool_call_and_returns_the_reply(tmp_path):
    runner = make_runner(tmp_path, scripted(ToolCallPart("search_hotels", HOTEL_ARGS), "done").model)
    seen = []
    reply = await runner.run_turn("slack:U1", "hotels in Berlin", lambda name, args: seen.append((name, args)))
    assert seen == [("search_hotels", HOTEL_ARGS)]
    assert reply == "done"


async def test_follow_up_sees_the_previous_turn_even_after_a_restart(tmp_path):
    script = scripted("first reply", "second reply")
    await make_runner(tmp_path, script.model).run_turn("slack:U1", "hotels in Berlin")
    restarted = make_runner(tmp_path, script.model)  # a new Runner and a new DB connection
    reply = await restarted.run_turn("slack:U1", "and in Rome?")
    assert reply == "second reply"
    assert script.user_texts_seen[1] == ["hotels in Berlin", "and in Rome?"]


async def test_two_users_never_see_each_others_messages(tmp_path):
    script = scripted("a", "b", "c")
    runner = make_runner(tmp_path, script.model)
    await runner.run_turn("slack:ALICE", "alice secret plan")
    await runner.run_turn("web:bob", "bob question")
    await runner.run_turn("slack:ALICE", "alice again")
    assert script.user_texts_seen[1] == ["bob question"]
    assert script.user_texts_seen[2] == ["alice secret plan", "alice again"]


async def test_new_conversation_makes_the_model_forget(tmp_path):
    script = scripted("a", "b")
    runner = make_runner(tmp_path, script.model)
    await runner.run_turn("slack:U1", "old topic")
    runner.start_new_conversation("slack:U1")
    await runner.run_turn("slack:U1", "new topic")
    assert script.user_texts_seen[1] == ["new topic"]


async def test_a_failing_turn_gives_an_apology_and_saves_nothing(tmp_path):
    def broken(messages, info):
        raise RuntimeError("provider exploded")

    async def broken_stream(messages, info):
        raise RuntimeError("provider exploded")
        yield ""

    good = scripted("first reply", "third reply")
    await make_runner(tmp_path, good.model).run_turn("slack:U1", "hotels in Berlin")
    reply = await make_runner(tmp_path, FunctionModel(broken, stream_function=broken_stream)).run_turn("slack:U1", "this one fails")
    assert reply == APOLOGY
    await make_runner(tmp_path, good.model).run_turn("slack:U1", "and in Rome?")
    assert good.user_texts_seen[1] == ["hotels in Berlin", "and in Rome?"]


async def test_two_rejected_tool_calls_in_a_row_do_not_end_the_conversation(tmp_path):
    atlantis = ToolCallPart("search_hotels", {**HOTEL_ARGS, "city": "Atlantis"})
    mars = ToolCallPart("search_hotels", {**HOTEL_ARGS, "city": "Mars"})
    runner = make_runner(tmp_path, scripted(atlantis, mars, "Which city did you mean?").model)
    assert await runner.run_turn("slack:U1", "hotels") == "Which city did you mean?"


async def test_two_messages_sent_at_once_are_answered_one_after_the_other(tmp_path):
    script = scripted("a", "b")
    runner = make_runner(tmp_path, script.model)
    await asyncio.gather(
        runner.run_turn("slack:U1", "first message"),
        runner.run_turn("slack:U1", "second message"),
    )
    # The second turn waited for the first, so it was shown the first turn's message too.
    assert script.user_texts_seen == [["first message"], ["first message", "second message"]]
