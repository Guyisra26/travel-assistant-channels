"""Wire the app together once: database, agent, catalog, booking, runner.

Every channel (terminal, web, Slack) starts from here, so they all talk to the same
kind of runner over the same database.
"""

from dataclasses import dataclass

from app.assistant.agent import build_agent
from app.assistant.runner import Runner
from app.config import Settings
from app.services.booking import Booking
from app.services.catalog import Catalog
from app.services.providers.base import SearchProvider
from app.services.providers.fallback import FallbackProvider
from app.services.providers.serpapi import SerpApiProvider
from app.storage.bookings import Bookings
from app.storage.conversations import Conversations
from app.storage.db import connect


@dataclass(frozen=True)
class App:
    runner: Runner  # answers turns
    conversations: Conversations  # what channels read history from
    booking: Booking  # what confirm and cancel buttons call, without the model


def search_provider(settings: Settings) -> SearchProvider:
    """Live flights with a SerpApi key (sample ones when a search fails); without one, everything is sample data. Hotels always are."""
    if settings.serpapi_api_key:
        return SerpApiProvider(settings.serpapi_api_key, fallback=FallbackProvider())
    return FallbackProvider()


def build(settings: Settings) -> App:
    conn = connect(settings.database_path)
    conversations, booking = Conversations(conn), Booking(Bookings(conn))
    runner = Runner(
        agent=build_agent(settings.model_id), conversations=conversations, catalog=Catalog(search_provider(settings)), booking=booking
    )
    return App(runner, conversations, booking)
