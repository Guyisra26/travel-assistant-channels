import sqlite3

import pytest
from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, UserPromptPart

from app.storage.conversations import Conversations
from app.storage.db import connect


CARD = {"kind": "hotel_picks", "picks": [{"label": "best_overall", "reason": "€87 a night.", "offer": {"id": "h1", "lat": None}}]}


def turn(user: str, reply: str):
    return [ModelRequest(parts=[UserPromptPart(user)]), ModelResponse(parts=[TextPart(reply)])]


def texts(messages) -> list[str]:
    return [p.content for m in messages for p in m.parts]


def shown(display_messages) -> list[tuple[str, str, str]]:
    return [(m.role, m.text, m.status) for m in display_messages]


def test_saved_turns_come_back_in_order(tmp_path):
    store = Conversations(connect(tmp_path / "t.db"))
    store.save_turn("slack:U1", turn("hi", "hello"), "hello", [])
    store.save_turn("slack:U1", turn("flights?", "three picks"), "three picks", [])
    assert texts(store.context("slack:U1")) == ["hi", "hello", "flights?", "three picks"]


def test_two_conversations_do_not_see_each_other(tmp_path):
    store = Conversations(connect(tmp_path / "t.db"))
    store.save_turn("slack:U1", turn("alice secret", "ok"), "ok", [])
    store.save_turn("web:w-42", turn("bob question", "ok"), "ok", [])
    assert texts(store.context("slack:U1")) == ["alice secret", "ok"]
    assert texts(store.context("web:w-42")) == ["bob question", "ok"]


def test_unknown_conversation_is_empty(tmp_path):
    assert Conversations(connect(tmp_path / "t.db")).context("slack:nobody") == []


def test_context_survives_a_restart(tmp_path):
    Conversations(connect(tmp_path / "t.db")).save_turn("slack:U1", turn("hi", "hello"), "hello", [])
    reopened = Conversations(connect(tmp_path / "t.db"))
    assert texts(reopened.context("slack:U1")) == ["hi", "hello"]


def test_new_conversation_clears_the_context_and_the_history_shown_but_keeps_the_rows(tmp_path):
    conn = connect(tmp_path / "t.db")
    store = Conversations(conn)
    store.add_message("slack:U1", "user", "old topic")
    store.save_turn("slack:U1", turn("old topic", "ok"), "ok", [])
    store.start_new_context("slack:U1")
    assert store.context("slack:U1") == []
    assert store.history("slack:U1") == []
    store.add_message("slack:U1", "user", "new topic")
    store.save_turn("slack:U1", turn("new topic", "sure"), "sure", [])
    assert texts(store.context("slack:U1")) == ["new topic", "sure"]
    assert shown(store.history("slack:U1")) == [("user", "new topic", "ok"), ("assistant", "sure", "ok")]
    assert shown(Conversations(connect(tmp_path / "t.db")).history("slack:U1"))[0] == ("user", "new topic", "ok")  # after a restart too
    assert conn.execute("SELECT COUNT(*) FROM messages WHERE conversation_key = 'slack:U1'").fetchone()[0] == 4


def test_starting_a_new_context_does_not_touch_other_conversations(tmp_path):
    store = Conversations(connect(tmp_path / "t.db"))
    store.save_turn("slack:U1", turn("a", "ok"), "ok", [])
    store.save_turn("slack:U2", turn("b", "ok"), "ok", [])
    store.start_new_context("slack:U1")
    assert texts(store.context("slack:U2")) == ["b", "ok"]
    assert shown(store.history("slack:U2")) == [("assistant", "ok", "ok")]


def test_a_database_made_before_the_history_start_existed_gets_it_on_connect(tmp_path):
    connect(tmp_path / "t.db").execute("DROP TABLE history_starts")  # a file made by the schema before this table
    store = Conversations(connect(tmp_path / "t.db"))
    store.add_message("slack:U1", "user", "old topic")
    store.start_new_context("slack:U1")
    assert store.history("slack:U1") == []


def test_history_comes_back_oldest_first_with_role_text_and_status(tmp_path):
    store = Conversations(connect(tmp_path / "t.db"))
    store.add_message("slack:U1", "user", "hotels in Berlin")
    store.add_message("slack:U1", "assistant", "three picks")
    store.add_message("slack:U1", "user", "and in Rome?")
    store.add_message("slack:U1", "assistant", "sorry, that failed", status="error")
    assert shown(store.history("slack:U1")) == [
        ("user", "hotels in Berlin", "ok"),
        ("assistant", "three picks", "ok"),
        ("user", "and in Rome?", "ok"),
        ("assistant", "sorry, that failed", "error"),
    ]


def test_history_never_contains_another_conversations_messages(tmp_path):
    store = Conversations(connect(tmp_path / "t.db"))
    store.add_message("slack:ALICE", "user", "alice secret plan")
    store.add_message("web:bob", "user", "bob question")
    store.save_turn("slack:ALICE", turn("alice secret plan", "noted"), "noted", [])
    store.save_turn("web:bob", turn("bob question", "answer"), "answer", [])
    assert shown(store.history("slack:ALICE")) == [("user", "alice secret plan", "ok"), ("assistant", "noted", "ok")]
    assert shown(store.history("web:bob")) == [("user", "bob question", "ok"), ("assistant", "answer", "ok")]
    assert store.history("slack:nobody") == []


def test_history_pages_are_the_newest_first_and_contiguous(tmp_path):
    store = Conversations(connect(tmp_path / "t.db"))
    for n in range(5):
        store.add_message("slack:U1", "user", f"m{n}")
        store.add_message("slack:OTHER", "user", f"other {n}")  # ids of U1 are not consecutive
    newest = store.history("slack:U1", limit=2)
    assert [m.text for m in newest] == ["m3", "m4"]
    before = store.history("slack:U1", limit=2, before=newest[0].id)
    assert [m.text for m in before] == ["m1", "m2"]
    assert [m.text for m in before + newest] == ["m1", "m2", "m3", "m4"]
    assert [m.text for m in store.history("slack:U1", limit=2, before=before[0].id)] == ["m0"]


def test_history_survives_closing_and_reopening_the_database(tmp_path):
    conn = connect(tmp_path / "t.db")
    store = Conversations(conn)
    store.add_message("slack:U1", "user", "hi")
    store.save_turn("slack:U1", turn("hi", "hello"), "hello", [])
    conn.close()
    reopened = Conversations(connect(tmp_path / "t.db"))
    assert shown(reopened.history("slack:U1")) == [("user", "hi", "ok"), ("assistant", "hello", "ok")]


def test_save_turn_keeps_nothing_when_the_display_message_cannot_be_saved(tmp_path):
    store = Conversations(connect(tmp_path / "t.db"))
    with pytest.raises(sqlite3.IntegrityError):
        store.save_turn("slack:U1", turn("hi", "hello"), None, [CARD])  # reply is NOT NULL
    assert store.context("slack:U1") == []
    assert store.history("slack:U1") == []


def test_a_turns_cards_come_back_on_its_assistant_message(tmp_path):
    store = Conversations(connect(tmp_path / "t.db"))
    flights = {"kind": "flight_picks", "picks": [{"label": "cheapest", "reason": "€120.", "offer": {"id": "f1"}}]}
    store.add_message("slack:U1", "user", "flights and a hotel in Berlin")
    store.save_turn("slack:U1", turn("flights and a hotel in Berlin", "here"), "here", [flights, CARD])
    user, assistant = store.history("slack:U1")
    assert user.cards == []
    assert assistant.cards == [flights, CARD]


def test_a_turn_without_cards_has_an_empty_list_of_cards(tmp_path):
    store = Conversations(connect(tmp_path / "t.db"))
    store.add_message("slack:U1", "user", "hi")
    store.add_message("slack:U1", "assistant", "sorry, that failed", status="error")
    store.save_turn("slack:U1", turn("hi", "hello"), "hello", [])
    assert [m.cards for m in store.history("slack:U1")] == [[], [], []]


def test_the_message_with_a_proposal_is_found_in_its_own_conversation_only(tmp_path):
    store = Conversations(connect(tmp_path / "m.db"))
    proposal = {"kind": "trip_proposal", "proposal_id": "p_1", "status": "pending"}
    store.save_turn("web:a", [], "Picks.", [{"kind": "hotel_picks", "picks": []}])
    store.save_turn("web:a", [], "Proposed.", [{"kind": "hotel_picks", "picks": []}, proposal])
    store.add_message("web:a", "assistant", "p_1 in the text is not a card")
    found = store.message_with_proposal("web:a", "p_1")
    assert (found.text, found.cards[1]) == ("Proposed.", proposal)
    assert store.message_with_proposal("web:b", "p_1") is None
    assert store.message_with_proposal("web:a", "pX1") is None  # an exact match, not a pattern


def test_a_proposal_shown_before_a_new_conversation_is_still_found(tmp_path):
    store = Conversations(connect(tmp_path / "m.db"))
    proposal = {"kind": "trip_proposal", "proposal_id": "p_1", "status": "pending"}
    store.save_turn("web:a", [], "Proposed.", [proposal])
    store.start_new_context("web:a")
    assert store.message_with_proposal("web:a", "p_1").text == "Proposed."


def test_the_model_is_shown_only_the_last_20_turns_and_the_user_still_sees_all(tmp_path):
    store = Conversations(connect(tmp_path / "t.db"))
    for n in range(25):
        store.add_message("slack:U1", "user", f"q{n}")
        store.save_turn("slack:U1", turn(f"q{n}", f"a{n}"), f"a{n}", [])
    assert texts(store.context("slack:U1")) == [text for n in range(5, 25) for text in (f"q{n}", f"a{n}")]
    assert len(store.history("slack:U1", limit=100)) == 50
