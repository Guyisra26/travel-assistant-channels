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


def load_settings() -> Settings:
    return Settings(
        model_id=os.environ.get("MODEL_ID") or DEFAULT_MODEL_ID,
        database_path=os.environ.get("DATABASE_PATH") or DEFAULT_DATABASE_PATH,
        cookie_secure=os.environ.get("COOKIE_SECURE", "").lower() in {"1", "true"},
    )
