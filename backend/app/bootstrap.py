"""Wire the app together once: database, agent, catalog, runner.

Every channel (terminal, web, Slack) starts from here, so they all talk to the same
kind of runner over the same database.
"""

from app.assistant.agent import build_agent
from app.assistant.runner import Runner
from app.config import Settings
from app.services.catalog import Catalog
from app.services.providers.fallback import FallbackProvider
from app.storage.conversations import Conversations
from app.storage.db import connect


def build(settings: Settings) -> tuple[Runner, Conversations]:
    """The runner that answers turns, and the conversations it saves to (channels read history from it)."""
    conversations = Conversations(connect(settings.database_path))
    runner = Runner(agent=build_agent(settings.model_id), conversations=conversations, catalog=Catalog(FallbackProvider()))
    return runner, conversations
