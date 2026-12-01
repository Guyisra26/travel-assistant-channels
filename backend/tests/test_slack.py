import asyncio
import uuid
from datetime import UTC, date, datetime

import pytest
from pydantic_ai.messages import ToolCallPart
from slack_sdk.errors import SlackApiError

from app.assistant.agent import build_agent
from app.assistant.cards import refresh
from app.assistant.runner import APOLOGY, Runner
from app.channels.slack import NEW_CONVERSATION_DONE, TOO_LONG, WORKING, SlackChannel
from app.channels.slack_blocks import blocks_for_reply, chosen
from app.channels.web import MAX_TEXT_CHARS
from app.domain.policy import check_hotel
from app.services.booking import CANCELLED, NOT_FOUND, Booking
from app.services.catalog import Catalog
from app.services.providers.fallback import FallbackProvider
from app.storage.bookings import Bookings
from app.storage.conversations import Conversations
from app.storage.db import connect
from tests.fakes import broken_model, scripted

FLIGHT_ARGS = {"origin": "Tel Aviv", "destination": "Berlin", "day": "2026-12-07"}
NOW = datetime(2026, 11, 29, 10, tzinfo=UTC)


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

    async def chat_postEphemeral(self, **kwargs) -> dict:
        self.calls.append(("chat_postEphemeral", kwargs))
        return {"ok": True}


class UpdateFailsClient(RecordingClient):
    async def chat_update(self, **kwargs) -> dict:
        raise SlackApiError("The request to the Slack API failed.", {"ok": False, "error": "message_not_found"})


class BlocksRejectedClient(RecordingClient):
    """Slack refuses any update with blocks (a card it cannot show) and takes plain text."""

    async def chat_update(self, **kwargs) -> dict:
        if "blocks" in kwargs:
            raise SlackApiError("The request to the Slack API failed.", {"ok": False, "error": "invalid_blocks"})
        return await super().chat_update(**kwargs)


def make_channel(tmp_path, model) -> SlackChannel:
    conversations, booking = Conversations(connect(tmp_path / "slack.db")), Booking(Bookings(connect(tmp_path / "slack.db")), now=lambda: NOW)
    runner = Runner(
        agent=build_agent(model),
        conversations=conversations,
        catalog=Catalog(FallbackProvider()),
        booking=booking,
        today=lambda: date(2026, 11, 29),
    )
    return SlackChannel(runner, conversations, booking)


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


async def test_a_rejected_card_still_replaces_the_placeholder_with_the_reply_text(tmp_path, caplog):
    channel = make_channel(tmp_path, scripted(ToolCallPart("search_flights", FLIGHT_ARGS), "Three picks.").model)
    client = BlocksRejectedClient()
    await channel.handle_message(dm("flights to Berlin on Dec 7"), "T1", client)
    assert updates(client)[-1] == {"channel": "D1", "ts": "ts-1", "text": "Three picks."}
    assert any(record.exc_info for record in caplog.records)  # the rejected card is logged


async def test_over_long_text_is_refused_and_nothing_is_saved(tmp_path):
    script = scripted("never")
    channel = make_channel(tmp_path, script.model)
    client = RecordingClient()
    await channel.handle_message(dm("x" * (MAX_TEXT_CHARS + 1)), "T1", client)
    assert client.calls == [("chat_postMessage", {"channel": "D1", "text": TOO_LONG})]
    assert script.user_texts_seen == []
    assert saved(tmp_path, "slack:T1:U1") == []


# Confirm and Cancel buttons

HOTEL_ARGS = {"city": "Berlin", "check_in": "2026-12-07", "check_out": "2026-12-09"}
HOTELS = [p.offer for p in Catalog(FallbackProvider()).hotels("Berlin", date(2026, 12, 7), date(2026, 12, 9))]
IN_POLICY_HOTEL = next(h.id for h in HOTELS if check_hotel(h).level == "ok")
KEY = "slack:T1:U1"
REPLY = "Here is the trip. Confirm it with the button."


def proposing_channel(tmp_path) -> SlackChannel:
    script = scripted(
        ToolCallPart("search_hotels", HOTEL_ARGS), ToolCallPart("propose_trip", {"hotel_offer_id": IN_POLICY_HOTEL}), REPLY
    )
    return make_channel(tmp_path, script.model)


async def propose(channel: SlackChannel) -> tuple[str, str]:
    """A real turn that proposes a trip. Returns the proposal id, as the Confirm button carries it, and the reply's ts."""
    client = RecordingClient()
    await channel.handle_message(dm("book the best hotel in Berlin"), "T1", client)
    [final] = [u for u in updates(client) if "blocks" in u]
    [actions] = [b for b in final["blocks"] if b["type"] == "actions"]
    return actions["elements"][0]["value"], final["ts"]


def store(tmp_path) -> Bookings:
    return Bookings(connect(tmp_path / "slack.db"))


def redrawn(tmp_path) -> dict:
    """The chat_update a click should make: the stored reply, its cards as they are now."""
    booking = Booking(Bookings(connect(tmp_path / "slack.db")), now=lambda: NOW)
    [message] = [m for m in Conversations(connect(tmp_path / "slack.db")).history(KEY) if m.cards]
    return {"channel": "D1", "ts": "ts-1", "text": REPLY,
            "blocks": blocks_for_reply(REPLY, refresh(message.cards, booking, KEY), choosable=False)}


async def test_a_confirm_click_books_once_redraws_the_card_without_buttons_and_says_the_outcome(tmp_path):
    channel = proposing_channel(tmp_path)
    proposal_id, ts = await propose(channel)
    client = RecordingClient()
    await channel.handle_decision("confirm", proposal_id, "T1", "U1", "D1", ts, client)
    [trip] = store(tmp_path).trips(KEY)
    *_, (_, outcome, _) = saved(tmp_path, KEY)
    assert outcome.startswith(f"Your trip is booked, confirmation {trip['confirmation_code']}, ")
    assert client.calls == [("chat_update", redrawn(tmp_path)), ("chat_postMessage", {"channel": "D1", "text": outcome})]
    blocks = client.calls[0][1]["blocks"]
    assert not any(b["type"] == "actions" for b in blocks)
    assert f"Booked. Confirmation {trip['confirmation_code']}." in str(blocks)


async def test_the_live_reply_has_choose_buttons_and_the_redraw_after_confirm_has_none(tmp_path):
    channel = proposing_channel(tmp_path)
    live = RecordingClient()
    await channel.handle_message(dm("book the best hotel in Berlin"), "T1", live)
    assert "pick_choose" in str(updates(live)[-1]["blocks"])  # the hotel picks the proposal came from
    [actions] = [b for b in updates(live)[-1]["blocks"] if b["type"] == "actions"]
    client = RecordingClient()
    await channel.handle_decision("confirm", actions["elements"][0]["value"], "T1", "U1", "D1", "ts-1", client)
    [(_, redraw)] = [call for call in client.calls if call[0] == "chat_update"]
    assert "Market Suites Berlin" in str(redraw["blocks"])  # the picks are still shown
    assert "pick_choose" not in str(redraw["blocks"])


async def test_a_second_confirm_click_books_nothing_and_posts_nothing(tmp_path):
    channel = proposing_channel(tmp_path)
    proposal_id, ts = await propose(channel)
    await channel.handle_decision("confirm", proposal_id, "T1", "U1", "D1", ts, RecordingClient())
    before = saved(tmp_path, KEY)
    client = RecordingClient()
    await channel.handle_decision("confirm", proposal_id, "T1", "U1", "D1", ts, client)
    assert client.calls == [("chat_update", redrawn(tmp_path))]
    assert saved(tmp_path, KEY) == before
    assert len(store(tmp_path).trips(KEY)) == 1


async def test_a_cancel_click_cancels_redraws_and_says_so_once(tmp_path):
    channel = proposing_channel(tmp_path)
    proposal_id, ts = await propose(channel)
    client = RecordingClient()
    await channel.handle_decision("cancel", proposal_id, "T1", "U1", "D1", ts, client)
    assert client.calls == [("chat_update", redrawn(tmp_path)), ("chat_postMessage", {"channel": "D1", "text": CANCELLED})]
    assert "Cancelled." in str(client.calls[0][1]["blocks"])
    assert not any(b["type"] == "actions" for b in client.calls[0][1]["blocks"])
    again = RecordingClient()
    await channel.handle_decision("cancel", proposal_id, "T1", "U1", "D1", ts, again)
    assert [name for name, _ in again.calls] == ["chat_update"]
    assert store(tmp_path).trips(KEY) == []
    assert [text for _, text, _ in saved(tmp_path, KEY)].count(CANCELLED) == 1


@pytest.mark.parametrize("action", ["confirm", "cancel"])
@pytest.mark.parametrize(("team", "user"), [("T1", "U2"), ("T2", "U1")], ids=["another user", "same user id in another team"])
async def test_a_click_by_anyone_else_books_nothing_and_reveals_nothing(tmp_path, action, team, user):
    channel = proposing_channel(tmp_path)
    proposal_id, ts = await propose(channel)
    stolen, unknown = RecordingClient(), RecordingClient()
    await channel.handle_decision(action, proposal_id, team, user, "D1", ts, stolen)
    await channel.handle_decision(action, "no-such-proposal", team, user, "D1", ts, unknown)
    assert stolen.calls == unknown.calls == [("chat_postEphemeral", {"channel": "D1", "user": user, "text": NOT_FOUND})]
    assert store(tmp_path).proposal(KEY, proposal_id)["status"] == "pending"
    assert store(tmp_path).trips(KEY) == [] and store(tmp_path).trips(f"slack:{team}:{user}") == []
    assert saved(tmp_path, f"slack:{team}:{user}") == []


async def test_a_proposal_with_no_stored_message_gets_its_outcome_as_a_new_message(tmp_path):
    channel = make_channel(tmp_path, scripted("never").model)
    booking = Booking(Bookings(connect(tmp_path / "slack.db")), now=lambda: NOW)
    booking.remember_offers(KEY, HOTELS)
    proposal_id = booking.propose_trip(KEY, hotel_offer_id=IN_POLICY_HOTEL).proposal.id
    client = RecordingClient()
    await channel.handle_decision("confirm", proposal_id, "T1", "U1", "D1", "ts-9", client)
    [(_, outcome, _)] = saved(tmp_path, KEY)
    assert outcome.startswith("Your trip is booked, ")
    assert client.calls == [("chat_postMessage", {"channel": "D1", "text": outcome})]


async def test_a_slack_failure_on_a_click_does_not_raise_and_the_booking_stands(tmp_path, caplog):
    channel = proposing_channel(tmp_path)
    proposal_id, ts = await propose(channel)
    await channel.handle_decision("confirm", proposal_id, "T1", "U1", "D1", ts, UpdateFailsClient())
    assert len(store(tmp_path).trips(KEY)) == 1
    assert any(record.exc_info for record in caplog.records)


# Choose buttons on picks

CHOSEN_REPLY = "Good choice. Shall I book it?"


async def picks_message(tmp_path) -> tuple[SlackChannel, object, dict]:
    """A real turn that shows flight picks. Returns the channel, its script and the message as Slack sends it back in a click."""
    script = scripted(ToolCallPart("search_flights", FLIGHT_ARGS), "Three picks.", CHOSEN_REPLY)
    channel = make_channel(tmp_path, script.model)
    client = RecordingClient()
    await channel.handle_message(dm("flights to Berlin on Dec 7"), "T1", client)
    final = updates(client)[-1]
    return channel, script, {"type": "message", "ts": final["ts"], "text": final["text"], "blocks": final["blocks"]}


def choose_values(blocks: list[dict]) -> list[str]:
    return [b["accessory"]["value"] for b in blocks if b.get("accessory", {}).get("action_id") == "pick_choose"]


async def test_a_choose_click_marks_the_pick_then_answers_its_sentence_as_the_clicking_users_message(tmp_path):
    channel, script, message = await picks_message(tmp_path)
    value = choose_values(message["blocks"])[1]
    assert value == "I'll take Air France AF 681 on Mon 7 Dec, 17:45 to 00:15."
    client = RecordingClient()
    await channel.handle_choice(value, "T1", "U1", "D1", message, client)
    marked, placeholder, *_, final = client.calls
    assert marked == ("chat_update", {"channel": "D1", "ts": "ts-1", "text": "Three picks.", "blocks": chosen(message["blocks"], value)})
    assert choose_values(marked[1]["blocks"]) == [] and "Chosen: Air France AF 681" in str(marked[1]["blocks"])
    # Then exactly as a typed message: a placeholder, replaced by the reply and its cards.
    assert placeholder == ("chat_postMessage", {"channel": "D1", "text": WORKING})
    assert final == ("chat_update", {"channel": "D1", "ts": "ts-2", "text": CHOSEN_REPLY, "blocks": blocks_for_reply(CHOSEN_REPLY, [])})
    assert script.user_texts_seen[-1][-1] == value
    assert saved(tmp_path, KEY)[-2:] == [("user", value, "ok"), ("assistant", CHOSEN_REPLY, "ok")]
    assert all(kwargs.get("text") for _, kwargs in client.calls)  # every call keeps its text, what notifications show


async def test_a_choose_click_is_answered_in_the_clicking_users_conversation(tmp_path):
    channel, _, message = await picks_message(tmp_path)
    before = saved(tmp_path, KEY)
    await channel.handle_choice(choose_values(message["blocks"])[0], "T1", "U2", "D1", message, RecordingClient())
    assert saved(tmp_path, KEY) == before
    assert [role for role, _, _ in saved(tmp_path, "slack:T1:U2")] == ["user", "assistant"]


async def test_a_choose_click_is_still_answered_when_slack_refuses_to_update_the_clicked_message(tmp_path, caplog):
    channel, _, message = await picks_message(tmp_path)
    client = BlocksRejectedClient()
    await channel.handle_choice(choose_values(message["blocks"])[0], "T1", "U1", "D1", message, client)
    assert updates(client)[-1] == {"channel": "D1", "ts": "ts-1", "text": CHOSEN_REPLY}
    assert saved(tmp_path, KEY)[-1] == ("assistant", CHOSEN_REPLY, "ok")
    assert any(record.exc_info for record in caplog.records)
