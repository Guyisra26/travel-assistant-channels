"""Settings read from environment variables. The one place that knows their names."""

import os
from dataclasses import dataclass

DEFAULT_MODEL_ID = "anthropic:claude-opus-5-5"


@dataclass(frozen=True)
class Settings:
    model_id: str


def load_settings() -> Settings:
    return Settings(model_id=os.environ.get("MODEL_ID") or DEFAULT_MODEL_ID)
