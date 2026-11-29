import asyncio
import uuid
from datetime import date

import pytest
from pydantic_ai.messages import ToolCallPart
from slack_sdk.errors import SlackApiError

from app.assistant.agent import build_agent
from app.assistant.runner import APOLOGY, Runner
from app.channels.slack import NEW_CONVERSATION_DONE, TOO_LONG, WORKING, SlackChannel
from app.channels.slack_blocks import blocks_for_reply
from app.channels.web import MAX_TEXT_CHARS
from app.services.booking import Booking
from app.services.catalog import Catalog
from app.services.providers.fallback import FallbackProvider
from app.storage.bookings import Bookings
from app.storage.conversations import Conversations
from app.storage.db import connect
from tests.fakes import broken_model, scripted

FLIGHT_ARGS = {"origin": "Tel Aviv", "destination": "Berlin", "day": "2026-12-07"}


class RecordingClient:
    """Stands in for Slack's AsyncWebClient: records each call in the order Slack receives it.

    `progress_delay` makes every update without blocks (a progress line) slow to
    arrive, so a test can see whether one could land after the final answer.
    """

    def __init__(self, progress_delay: float = 0.0) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.progress_delay = progress_delay

    async def chat_postMessage(self, **kwargs) -> dict:
        self.calls.append(("chat_postMessage", kwargs))
        return {"ok": True, "channel": kwargs["channel"], "ts": f"ts-{len(self.calls)}"}

    async def chat_update(self, **kwargs) -> dict:
        if "blocks" not in kwargs:
            await asyncio.sleep(self.progress_delay)
        self.calls.append(("chat_update", kwargs))
        return {"ok": True}


class UpdateFailsClient(RecordingClient):
    async def chat_update(self, **kwargs) -> dict:
        raise SlackApiError("The request to the Slack API failed.", {"ok": False, "error": "message_not_found"})


def make_channel(tmp_path, model) -> SlackChannel:
    runner = Runner(
        agent=build_agent(model),
        conversations=Conversations(connect(tmp_path / "slack.db")),
        catalog=Catalog(FallbackProvider()),
        booking=Booking(Bookings(connect(tmp_path / "slack.db"))),
        today=lambda: date(2026, 11, 29),
    )
    return SlackChannel(runner)


def saved(tmp_path, key: str) -> list[tuple[str, str, str]]:
    """What the conversation shows, read through a separate connection to the database."""
    return [(m.role, m.text, m.status) for m in Conversations(connect(tmp_path / "slack.db")).history(key)]


def dm(text: str, user: str = "U1", **extra) -> dict:
    """A message.im event as Slack sends it for a person's message to the bot."""
    return {
        "type": "message", "channel": "D1", "channel_type": "im", "user": user, "text": text,
        "ts": f"{uuid.uuid4().int % 10**10}.000100", "client_msg_id": str(uuid.uuid4()), **extra,
    }


def updates(client: RecordingClient) -> list[dict]:
    return [kwargs for name, kwargs in client.calls if name == "chat_update"]


async def test_a_dm_gets_a_placeholder_then_one_final_update_with_the_reply_and_its_cards(tmp_path):
    channel = make_channel(tmp_path, scripted(ToolCallPart("search_flights", FLIGHT_ARGS), "Three picks.").model)
    client = RecordingClient()
    await channel.handle_message(dm("flights to Berlin on Dec 7"), "T1", client)
    (first_call, placeholder), *_ = client.calls
    assert first_call == "chat_postMessage"
    assert placeholder == {"channel": "D1", "text": WORKING}
    [final] = [u for u in updates(client) if "blocks" in u]
    [_, card_message] = Conversations(connect(tmp_path / "slack.db")).history("slack:T1:U1")
    assert card_message.cards and card_message.cards[0]["kind"] == "flight_picks"
    assert final == {
        "channel": "D1", "ts": "ts-1", "text": "Three picks.",
        "blocks": blocks_for_reply("Three picks.", card_message.cards),
    }


async def test_the_progress_line_comes_before_the_final_update_and_never_after_it(tmp_path):
    channel = make_channel(tmp_path, scripted(ToolCallPart("search_flights", FLIGHT_ARGS), "Three picks.").model)
    client = RecordingClient(progress_delay=0.05)  # the progress line is slow; the answer must still land last
    await channel.handle_message(dm("flights to Berlin"), "T1", client)
    *progress, final = updates(client)
    assert progress == [{"channel": "D1", "ts": "ts-1", "text": "Searching flights…"}]
    assert final["text"] == "Three picks."
    assert client.calls[-1] == ("chat_update", final)


async def test_two_slack_users_never_see_each_others_context(tmp_path):
    script = scripted("for one", "for two", "for the other team")
    channel = make_channel(tmp_path, script.model)
    await channel.handle_message(dm("alice secret plan", user="U1"), "T1", RecordingClient())
    await channel.handle_message(dm("bob question", user="U2"), "T1", RecordingClient())
    await channel.handle_message(dm("same id elsewhere", user="U1"), "T2", RecordingClient())
    assert script.user_texts_seen[1] == ["bob question"]
    assert script.user_texts_seen[2] == ["same id elsewhere"]  # same user id, other workspace: another person
    assert saved(tmp_path, "slack:T2:U1") == [("user", "same id elsewhere", "ok"), ("assistant", "for the other team", "ok")]


async def test_a_follow_up_reaches_the_model_with_the_earlier_turn(tmp_path):
    script = scripted("Where from?", "Got it.")
    channel = make_channel(tmp_path, script.model)
    await channel.handle_message(dm("a flight to Berlin"), "T1", RecordingClient())
    await channel.handle_message(dm("from Tel Aviv"), "T1", RecordingClient())
    assert script.user_texts_seen[-1] == ["a flight to Berlin", "from Tel Aviv"]


@pytest.mark.parametrize("command", ["new conversation", "New", "  NEW Conversation  "])
async def test_new_conversation_resets_what_the_model_remembers(tmp_path, command):
    script = scripted("about the old topic", "about the new topic")
    channel = make_channel(tmp_path, script.model)
    await channel.handle_message(dm("old topic"), "T1", RecordingClient())
    client = RecordingClient()
    await channel.handle_message(dm(command), "T1", client)
    assert client.calls == [("chat_postMessage", {"channel": "D1", "text": NEW_CONVERSATION_DONE})]
    await channel.handle_message(dm("new topic"), "T1", RecordingClient())
    assert script.user_texts_seen[-1] == ["new topic"]


@pytest.mark.parametrize(
    "event",
    [
        dm("I am the bot", bot_id="B1"),
        dm("edited text", subtype="message_changed"),
        dm("in a channel", channel_type="channel"),
        dm("   "),
        {key: value for key, value in dm("no user").items() if key != "user"},
    ],
    ids=["bot message", "subtype", "not a DM", "empty text", "no user"],
)
async def test_events_that_are_not_a_persons_dm_are_ignored(tmp_path, event):
    script = scripted("never")
    channel = make_channel(tmp_path, script.model)
    client = RecordingClient()
    await channel.handle_message(event, "T1", client)
    assert client.calls == []
    assert script.user_texts_seen == []
    assert saved(tmp_path, f"slack:T1:{event.get('user')}") == []


@pytest.mark.parametrize("has_client_msg_id", [True, False])
async def test_a_redelivered_event_is_answered_once(tmp_path, has_client_msg_id):
    script = scripted("once", "twice")
    channel = make_channel(tmp_path, script.model)
    event = dm("flights to Berlin")
    if not has_client_msg_id:
        del event["client_msg_id"]  # then channel + ts identify the message
    client = RecordingClient()
    # Slack's retry can arrive while the first delivery is still being answered.
    await asyncio.gather(channel.handle_message(event, "T1", client), channel.handle_message(dict(event), "T1", client))
    await channel.handle_message(dict(event), "T1", client)
    assert [name for name, _ in client.calls] == ["chat_postMessage", "chat_update"]
    assert saved(tmp_path, "slack:T1:U1") == [("user", "flights to Berlin", "ok"), ("assistant", "once", "ok")]


async def test_a_failing_model_shows_the_apology(tmp_path):
    channel = make_channel(tmp_path, broken_model())
    client = RecordingClient()
    await channel.handle_message(dm("this one fails"), "T1", client)
    [final] = updates(client)
    assert final == {"channel": "D1", "ts": "ts-1", "text": APOLOGY, "blocks": blocks_for_reply(APOLOGY, [])}


async def test_a_slack_failure_does_not_raise_and_the_turn_is_still_saved(tmp_path, caplog):
    channel = make_channel(tmp_path, scripted("Three picks.").model)
    await channel.handle_message(dm("flights to Berlin"), "T1", UpdateFailsClient())
    assert saved(tmp_path, "slack:T1:U1") == [("user", "flights to Berlin", "ok"), ("assistant", "Three picks.", "ok")]
    assert any(record.exc_info for record in caplog.records)  # logged with its traceback


async def test_over_long_text_is_refused_and_nothing_is_saved(tmp_path):
    script = scripted("never")
    channel = make_channel(tmp_path, script.model)
    client = RecordingClient()
    await channel.handle_message(dm("x" * (MAX_TEXT_CHARS + 1)), "T1", client)
    assert client.calls == [("chat_postMessage", {"channel": "D1", "text": TOO_LONG})]
    assert script.user_texts_seen == []
    assert saved(tmp_path, "slack:T1:U1") == []
