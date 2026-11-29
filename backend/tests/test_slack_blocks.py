import json
from datetime import date

import pytest

from app.channels.slack_blocks import MARKDOWN_LIMIT, blocks_for_reply, money
from app.services.catalog import Catalog
from app.services.providers.fallback import FallbackProvider


def flight_card() -> dict:
    """A flight card exactly as the runner builds it from search_flights."""
    picks = Catalog(FallbackProvider()).flights("Tel Aviv", "Berlin", date(2026, 12, 7))
    return {"kind": "flight_picks", "picks": [p.model_dump(mode="json") for p in picks]}


def hotel_card() -> dict:
    picks = Catalog(FallbackProvider()).hotels("Berlin", date(2026, 12, 7), date(2026, 12, 9))
    return {"kind": "hotel_picks", "picks": [p.model_dump(mode="json") for p in picks]}


def live(card: dict) -> dict:
    """The same card as if every offer came from a live provider."""
    return {**card, "picks": [{**p, "offer": {**p["offer"], "source": "live"}} for p in card["picks"]]}


def rendered(blocks: list[dict]) -> str:
    return json.dumps(blocks, ensure_ascii=False)


def test_text_only_is_one_markdown_block():
    assert blocks_for_reply("**Three** picks:\n- one", []) == [{"type": "markdown", "text": "**Three** picks:\n- one"}]


def test_a_flight_card_shows_each_pick_then_its_reason():
    card = flight_card()
    first, second = card["picks"][0], card["picks"][1]
    assert (first["label"], first["offer"]["stops"], first["offer"]["price_cents"]) == ("best_overall", 0, 29600)
    assert (second["label"], second["offer"]["stops"]) == ("cheapest", 1)
    blocks = blocks_for_reply("Three picks.", [card])
    assert blocks[0] == {"type": "markdown", "text": "Three picks."}
    section, context = blocks[1], blocks[2]
    assert section["type"] == "section" and section["text"]["type"] == "mrkdwn"
    for shown in ["Best overall", "El Al LY 303", "TLV → BER", "Mon 07 Dec 12:30", "Mon 07 Dec 16:38", "Nonstop", "Economy", "€296"]:
        assert shown in section["text"]["text"]
    assert context == {"type": "context", "elements": [{"type": "plain_text", "text": first["reason"]}]}
    assert "Cheapest" in blocks[3]["text"]["text"]
    assert "1 stop" in blocks[3]["text"]["text"]
    assert "best_overall" not in rendered(blocks[1:])
    assert sum(b["type"] == "section" for b in blocks) == len(card["picks"])


def test_a_flight_with_several_stops_says_how_many():
    card = flight_card()
    card["picks"][0]["offer"]["stops"] = 2
    assert "2 stops" in blocks_for_reply("x", [card])[1]["text"]["text"]


def test_a_hotel_card_shows_each_pick_then_its_reason():
    card = hotel_card()
    first = card["picks"][0]["offer"]
    blocks = blocks_for_reply("A hotel.", [card])
    text = blocks[1]["text"]["text"]
    for shown in ["Best overall", first["name"], f"Rated {first['rating']}", f"{first['distance_to_center_km']} km",
                  money(first["nightly_cents"], "EUR"), money(first["total_cents"], "EUR")]:
        assert shown in text
    assert blocks[2]["elements"][0]["text"] == card["picks"][0]["reason"]


def test_sample_data_line_appears_only_for_fallback_offers():
    note = "Sample data, not live prices."
    assert rendered(blocks_for_reply("x", [flight_card()])).count(note) == 1
    assert rendered(blocks_for_reply("x", [flight_card(), hotel_card()])).count(note) == 2  # one per card
    assert note not in rendered(blocks_for_reply("x", [live(flight_card()), live(hotel_card())]))


def test_an_unknown_card_kind_renders_nothing():
    assert blocks_for_reply("x", [{"kind": "trip_proposal", "picks": []}]) == [{"type": "markdown", "text": "x"}]


def test_long_text_is_cut_to_slacks_markdown_limit():
    blocks = blocks_for_reply("a" * (MARKDOWN_LIMIT + 500), [])
    assert len(blocks) == 1
    assert len(blocks[0]["text"]) <= MARKDOWN_LIMIT
    assert blocks[0]["text"].startswith("a" * 1000)
    assert "too long" in blocks[0]["text"]  # the reader is told it was cut
    exactly = "b" * MARKDOWN_LIMIT
    assert blocks_for_reply(exactly, []) == [{"type": "markdown", "text": exactly}]


@pytest.mark.parametrize(
    ("cents", "currency", "shown"),
    [(29600, "EUR", "€296"), (29650, "EUR", "€296.50"), (29605, "EUR", "€296.05"), (0, "EUR", "€0"),
     (29650, "USD", "296.50 USD"), (29600, "USD", "296 USD")],
)
def test_money(cents, currency, shown):
    assert money(cents, currency) == shown


def test_names_from_a_provider_cannot_inject_slack_markup():
    card = hotel_card()
    card["picks"][0]["offer"]["name"] = "Bed & Breakfast <!channel>"
    text = blocks_for_reply("x", [card])[1]["text"]["text"]
    assert "Bed &amp; Breakfast &lt;!channel&gt;" in text
