"""Settings read from environment variables. The one place that knows their names."""

import os
from dataclasses import dataclass

DEFAULT_MODEL_ID = "anthropic:claude-opus-5-5"
DEFAULT_DATABASE_PATH = "data/app.db"


@dataclass(frozen=True)
class Settings:
    model_id: str
    database_path: str
    cookie_secure: bool  # send the identity cookie over https only
    # Both must be set for the Slack channel to be mounted; None means the server runs without Slack.
    slack_bot_token: str | None = None
    slack_signing_secret: str | None = None
    # Signs the web identity cookie. None: the web channel makes a random one each start.
    session_secret: str | None = None
    # Real flights from Google Flights through SerpApi. None: every flight is generated sample data.
    serpapi_api_key: str | None = None


def load_settings() -> Settings:
    return Settings(
        model_id=os.environ.get("MODEL_ID") or DEFAULT_MODEL_ID,
        database_path=os.environ.get("DATABASE_PATH") or DEFAULT_DATABASE_PATH,
        cookie_secure=os.environ.get("COOKIE_SECURE", "").lower() in {"1", "true"},
        slack_bot_token=os.environ.get("SLACK_BOT_TOKEN") or None,
        slack_signing_secret=os.environ.get("SLACK_SIGNING_SECRET") or None,
        session_secret=os.environ.get("SESSION_SECRET") or None,
        serpapi_api_key=os.environ.get("SERPAPI_API_KEY") or None,
    )
