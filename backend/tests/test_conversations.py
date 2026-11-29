from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, UserPromptPart

from app.storage.conversations import Conversations
from app.storage.db import connect


def turn(user: str, reply: str):
    return [ModelRequest(parts=[UserPromptPart(user)]), ModelResponse(parts=[TextPart(reply)])]


def texts(messages) -> list[str]:
    return [p.content for m in messages for p in m.parts]


def test_saved_turns_come_back_in_order(tmp_path):
    store = Conversations(connect(tmp_path / "t.db"))
    store.append("slack:U1", turn("hi", "hello"))
    store.append("slack:U1", turn("flights?", "three picks"))
    assert texts(store.context("slack:U1")) == ["hi", "hello", "flights?", "three picks"]


def test_two_conversations_do_not_see_each_other(tmp_path):
    store = Conversations(connect(tmp_path / "t.db"))
    store.append("slack:U1", turn("alice secret", "ok"))
    store.append("web:w-42", turn("bob question", "ok"))
    assert texts(store.context("slack:U1")) == ["alice secret", "ok"]
    assert texts(store.context("web:w-42")) == ["bob question", "ok"]


def test_unknown_conversation_is_empty(tmp_path):
    assert Conversations(connect(tmp_path / "t.db")).context("slack:nobody") == []


def test_history_survives_a_restart(tmp_path):
    Conversations(connect(tmp_path / "t.db")).append("slack:U1", turn("hi", "hello"))
    reopened = Conversations(connect(tmp_path / "t.db"))
    assert texts(reopened.context("slack:U1")) == ["hi", "hello"]


def test_new_conversation_clears_the_context_but_keeps_the_transcript(tmp_path):
    store = Conversations(connect(tmp_path / "t.db"))
    store.append("slack:U1", turn("old topic", "ok"))
    store.start_new_context("slack:U1")
    store.append("slack:U1", turn("new topic", "ok"))
    assert texts(store.context("slack:U1")) == ["new topic", "ok"]
    assert texts(store.transcript("slack:U1")) == ["old topic", "ok", "new topic", "ok"]


def test_starting_a_new_context_does_not_touch_other_conversations(tmp_path):
    store = Conversations(connect(tmp_path / "t.db"))
    store.append("slack:U1", turn("a", "ok"))
    store.append("slack:U2", turn("b", "ok"))
    store.start_new_context("slack:U1")
    assert texts(store.context("slack:U2")) == ["b", "ok"]
